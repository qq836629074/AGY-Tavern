"""API-driven one-click novel distillation engine (create 4-piece kit or incremental append)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Iterator

from .llm_api import stream_llm_events
from .models import normalize_character_card, normalize_lorebook, safe_id_path, slugify
from .novel import CHAPTER_RE, NovelWorkshop, split_chapters
from .session import TavernStore


_SPEECH_QUOTE_RE = re.compile(r"“[^”\n]{2,}”|「[^」\n]{2,}」|『[^』\n]{2,}』|\"[^\"\n]{2,}\"")
_FINAL_SPOILER_TITLE_RE = re.compile(r"(?:终章|大结局|尾声|结局篇|后记|完本感言|番外)")
_FINAL_SPOILER_TEXT_RE = re.compile(r"(?:全书完|【完】|（完）|大结局|终章)")
_NON_CHAR_LORE_TITLE_RE = re.compile(
    r"(?:核心法则|世界观|力量体系|修炼体系|境界|等级|法则|规则|系统|设定|地点|地图|疆域|"
    r"势力|宗门|组织|家族|帝国|王朝|门派|学院|物品|道具|法宝|神器|功法|技能|历史|时间线|编年)"
)
_CHAR_HINT_RE = re.compile(
    r"(?:人物|角色|性格|外貌|衣着|态度|好感|关系|身份|少女|少年|青年|女子|男子|老者|"
    r"师尊|师姐|师妹|学姐|学妹|女主|女配|男主|男配|反派|同伴|挚友|宿敌|她|他)"
)
_ACTION_SPEECH_CUE_RE = re.compile(
    r"(?:道|说|笑|叹|哼|问|答|睨|瞥|挑眉|微怔|轻声|冷声|低声|缓声|沉声|开口|摇头|点头|"
    r"抬眼|垂眸|蹙眉|勾唇|转身|迈步|握|看|望|抿|顿了顿|沉默)"
)


def _safe_int(val: Any, default: int = 0) -> int:
    """Safely parse integer fields (chapter index, order, uid) without crashing on strings."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    s = str(val).strip()
    if not s:
        return default
    try:
        return int(s)
    except (TypeError, ValueError):
        try:
            return int(float(s))
        except (TypeError, ValueError):
            return default


def _clean_distilled_char_name(raw_comment: str, keys: list[str] | None = None) -> tuple[str, list[str]]:
    """Extract canonical character name + aliases from a lorebook entry comment & keys."""
    cmt = str(raw_comment or "").strip()
    cmt = re.sub(r"^(?:核心人物|主要人物|登场人物|人物档案|人物词条|角色档案|角色|人物)\s*[:：·\-—]\s*", "", cmt)
    cmt = re.split(r"[\(（【\[·\-—:：/｜|]", cmt, maxsplit=1)[0].strip()

    clean_keys = [str(k).strip() for k in (keys or []) if 2 <= len(str(k).strip()) <= 12]
    primary = cmt if (2 <= len(cmt) <= 12 and not _NON_CHAR_LORE_TITLE_RE.search(cmt)) else ""
    if not primary and clean_keys:
        primary = clean_keys[0]
    aliases = [k for k in clean_keys if k != primary]
    return primary, aliases


def _discover_distilled_characters(
    entries: list[dict[str, Any]],
    explicit_cards: list[dict[str, Any]] | None = None,
    exclude_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Identify distilled characters (name + aliases) from lore entries and optional character cards."""
    excluded = {n.strip() for n in (exclude_names or set()) if n and n.strip()}
    discovered: list[dict[str, Any]] = []
    seen: set[str] = set()

    for card in explicit_cards or []:
        if not isinstance(card, dict):
            continue
        nm = str(card.get("name") or "").strip()
        nm = re.split(r"[\(（【\[·]", nm, maxsplit=1)[0].strip()
        if not nm or len(nm) < 2 or nm in excluded or nm in seen:
            continue
        aliases = [str(a).strip() for a in (card.get("aliases") or card.get("keys") or []) if 2 <= len(str(a).strip()) <= 12 and str(a).strip() != nm]
        seen.add(nm)
        discovered.append({"name": nm, "aliases": aliases})

    for entry in entries or []:
        if not isinstance(entry, dict) or bool(entry.get("constant", False)):
            continue
        cmt_raw = str(entry.get("comment") or "").strip()
        content_raw = str(entry.get("content") or "").strip()
        keys_raw = [str(k).strip() for k in (entry.get("keys") or []) if str(k).strip()]

        if _NON_CHAR_LORE_TITLE_RE.search(cmt_raw) and not re.search(r"(?:人物|角色)", cmt_raw):
            continue
        primary, aliases = _clean_distilled_char_name(cmt_raw, keys_raw)
        if not primary or primary in excluded or primary in seen:
            continue
        if _NON_CHAR_LORE_TITLE_RE.search(primary):
            continue
        if content_raw and not _CHAR_HINT_RE.search(cmt_raw + " " + content_raw):
            continue
        seen.add(primary)
        discovered.append({"name": primary, "aliases": aliases})

    return discovered


def _split_paragraph_keep_quotes(para: str) -> list[str]:
    """Split a long paragraph into sentence units without ever slicing inside quoted dialogue."""
    units: list[str] = []
    buf: list[str] = []
    close_expected = ""
    quote_pairs = {"“": "”", "「": "」", "『": "』", '"': '"'}

    for ch in para:
        buf.append(ch)
        if close_expected:
            if ch == close_expected:
                close_expected = ""
            continue
        if ch in quote_pairs:
            close_expected = quote_pairs[ch]
            continue
        if ch in "。！？!?；;":
            seg = "".join(buf).strip()
            if seg:
                units.append(seg)
            buf = []
    tail = "".join(buf).strip()
    if tail:
        units.append(tail)
    return units


def _is_only_object_target(narr_text: str, names: list[str]) -> bool:
    """Return True if every mention of the character in narration is an object addressed by someone else."""
    found_any = False
    for nm in names:
        for m in re.finditer(re.escape(nm), narr_text):
            found_any = True
            prefix = narr_text[max(0, m.start() - 6) : m.start()]
            # If preceded by prepositions like 对/向/朝/冲/问/看着/望着 + name, this occurrence is an object target
            if re.search(r"(?:对|向|朝|冲|问|看着|望着|盯着|看向|扶起|拉住|喊|叫)着?$", prefix):
                continue
            return False
    return found_any


def _extract_safe_chapter_texts(
    source: str | list[Any],
    avoid_final_chapter: bool = True,
    total_chapters: int | None = None,
) -> list[str]:
    """Normalize raw text or chapter list into safe chapter texts (excluding final chapter spoilers)."""
    chapters: list[dict[str, Any]] = []
    if isinstance(source, list):
        for idx, item in enumerate(source, start=1):
            if isinstance(item, dict):
                chapters.append(
                    {
                        "index": _safe_int(item.get("index"), idx),
                        "title": str(item.get("title") or ""),
                        "content": str(item.get("content") or ""),
                    }
                )
            elif isinstance(item, str) and item.strip():
                first_ln = item.strip().splitlines()[0][:60]
                chapters.append({"index": idx, "title": first_ln, "content": item})
    else:
        raw = str(source or "").strip()
        if not raw:
            return []
        bundle_parts = re.split(r"(?:^|\n)={3,}\s*第\s*\d+\s*章[^\n]*={3,}\s*\n", raw)
        if len(bundle_parts) > 2:
            for idx, part in enumerate([p for p in bundle_parts if p.strip()], start=1):
                first_ln = part.strip().splitlines()[0][:60]
                chapters.append({"index": idx, "title": first_ln, "content": part})
        elif len(list(CHAPTER_RE.finditer(raw))) >= 2:
            chapters = split_chapters(raw)
        else:
            chapters = [{"index": 1, "title": "", "content": raw}]

    if not chapters:
        return []

    if avoid_final_chapter:
        if len(chapters) >= 2:
            raw_total = _safe_int(total_chapters, 0)
            eff_total = raw_total if raw_total >= 2 else None
            filtered: list[dict[str, Any]] = []
            for i, ch in enumerate(chapters):
                if eff_total is not None and _safe_int(ch.get("index"), i + 1) >= eff_total:
                    continue
                if eff_total is None and i == len(chapters) - 1:
                    continue
                if _FINAL_SPOILER_TITLE_RE.search(str(ch.get("title") or "")):
                    continue
                filtered.append(ch)
            if filtered:
                return [c["content"] for c in filtered if str(c.get("content") or "").strip()]
        else:
            # Single-chapter text: trim obvious ending spoiler paragraphs & last 15% tail if multi-paragraph
            paras = [p.strip() for p in str(chapters[0]["content"]).splitlines() if p.strip()]
            paras = [p for p in paras if not _FINAL_SPOILER_TEXT_RE.search(p)]
            if len(paras) >= 7:
                cutoff = max(1, int(len(paras) * 0.85))
                return ["\n".join(paras[:cutoff])]
            return ["\n".join(paras)]

    return [str(c.get("content") or "") for c in chapters if str(c.get("content") or "").strip()]


def extract_character_dialogue_quotes(
    source: str | list[Any],
    char_name: str,
    aliases: list[str] | None = None,
    max_quotes: int = 5,
    min_len: int = 25,
    max_len: int = 120,
    avoid_final_chapter: bool = True,
    total_chapters: int | None = None,
) -> list[str]:
    """Extract up to `max_quotes` (default 5) authentic original dialogue passages for `char_name`.

    Prefers 25-120 char passages containing BOTH character action/expression AND quoted speech
    spoken by that character, avoiding pure narration and final-chapter spoilers.
    """
    primary = str(char_name or "").strip()
    names = [n for n in [primary, *[str(a).strip() for a in (aliases or [])]] if len(n) >= 2]
    # Deduplicate names longest-first
    names = sorted(set(names), key=len, reverse=True)
    if not names or max_quotes <= 0:
        return []

    chapter_texts = _extract_safe_chapter_texts(
        source, avoid_final_chapter=avoid_final_chapter, total_chapters=total_chapters
    )
    if not chapter_texts:
        return []

    candidates: list[tuple[float, int, str, str]] = []  # (score, order, passage, quote_sig)
    order_counter = 0

    def _evaluate_passage(raw_cand: str) -> None:
        nonlocal order_counter
        cand = re.sub(r"\s+", " ", raw_cand).strip()
        c_len = len(cand)
        if c_len < 18 or c_len > max_len:
            return
        if _FINAL_SPOILER_TEXT_RE.search(cand):
            return

        quotes = _SPEECH_QUOTE_RE.findall(cand)
        if not quotes:
            return

        narr_part = _SPEECH_QUOTE_RE.sub(" ", cand)
        if not any(nm in narr_part for nm in names):
            return
        if _is_only_object_target(narr_part, names):
            return

        narr_clean = re.sub(r"[\s，,。！？!?：:；;——…\-—（）()《》〈〉·]+", "", narr_part)
        # Ensure real action/description exists alongside the character's name (never bare "Name：“...”")
        longest_hit = max((len(nm) for nm in names if nm in narr_part), default=0)
        if len(narr_clean) < longest_hit + 3:
            return

        score = 0.0
        if min_len <= c_len <= max_len:
            score += 100.0
            # Gentle preference for rich mid-range 35..105 char beats
            if 32 <= c_len <= 108:
                score += 15.0
        else:
            score += 20.0  # 18..24 fallback only when strict 25..120 passages are scarce

        if primary and primary in narr_part:
            score += 12.0
        if _ACTION_SPEECH_CUE_RE.search(narr_part):
            score += 18.0
        # Reward when character name appears directly in the clause adjacent to the quote
        for nm in names:
            if re.search(rf"{re.escape(nm)}[^。！？!?\n]{{0,28}}[：:，“「『\"]", cand):
                score += 20.0
                break
            if re.search(rf"[”」』\"][^。！？!?\n]{{0,14}}{re.escape(nm)}", cand):
                score += 14.0
                break

        quote_sig = "".join(q.strip("“”「」『』\" ") for q in quotes)
        if len(quote_sig) < 2:
            return
        order_counter += 1
        candidates.append((score, order_counter, cand, quote_sig))

    for ch_text in chapter_texts:
        paras = [ln.strip() for ln in ch_text.splitlines() if ln.strip() and not CHAPTER_RE.match(ln.strip())]
        for p_idx, para in enumerate(paras):
            has_q = bool(_SPEECH_QUOTE_RE.search(para))
            if has_q:
                if len(para) <= max_len:
                    _evaluate_passage(para)
                    if len(para) < min_len and p_idx > 0 and not _SPEECH_QUOTE_RE.search(paras[p_idx - 1]):
                        joined_prev = f"{paras[p_idx - 1]} {para}".strip()
                        if len(joined_prev) <= max_len:
                            _evaluate_passage(joined_prev)
                else:
                    units = _split_paragraph_keep_quotes(para)
                    for i in range(len(units)):
                        acc = ""
                        for j in range(i, min(len(units), i + 4)):
                            acc = f"{acc}{units[j]}" if acc else units[j]
                            if len(acc) > max_len:
                                break
                            if len(acc) >= min_len:
                                _evaluate_passage(acc)

    if not candidates:
        return []

    # Sort best score first, preserving narrative order on ties
    candidates.sort(key=lambda item: (-item[0], item[1]))
    selected: list[tuple[int, str]] = []
    seen_sigs: set[str] = set()
    for _sc, ord_idx, passage, q_sig in candidates:
        if q_sig in seen_sigs or any(q_sig in prev or prev in q_sig for prev in seen_sigs if len(prev) >= 6):
            continue
        seen_sigs.add(q_sig)
        selected.append((ord_idx, passage))
        if len(selected) >= max_quotes:
            break

    # Emit selected quotes in natural story chronology
    selected.sort(key=lambda item: item[0])
    return [p for _, p in selected]


def format_mes_example_blocks(quotes: list[str]) -> str:
    """Format extracted authentic dialogue passages as SillyTavern `<START>` example blocks."""
    blocks = [f"<START>\n{str(q).strip()}" for q in (quotes or []) if str(q).strip()]
    return "\n".join(blocks)


def _load_novel_chapters_for_distill_quotes(
    nw: NovelWorkshop,
    manifest: dict[str, Any],
    end_ch: int,
) -> list[dict[str, Any]]:
    """Load imported novel chapters up to `end_ch` for authentic quote extraction (excluding final chapter)."""
    novel_id = str(manifest.get("id") or "")
    ch_meta_list = list(manifest.get("chapters") or [])
    if not novel_id or not ch_meta_list:
        return []
    ch_dir = nw._novel_dir(novel_id) / "chapters"
    loaded: list[dict[str, Any]] = []
    max_idx = max(1, _safe_int(end_ch, 1))
    for cm in ch_meta_list:
        idx = _safe_int(cm.get("index"), 0)
        if idx <= 0 or idx > max_idx:
            continue
        fp = ch_dir / str(cm.get("file") or f"ch_{idx:04d}.txt")
        if not fp.exists():
            continue
        try:
            loaded.append(
                {
                    "index": idx,
                    "title": str(cm.get("title") or ""),
                    "content": fp.read_text(encoding="utf-8"),
                }
            )
        except OSError:
            continue
    return loaded


def _repair_json_strings_and_delimiters(candidate: str) -> str:
    """State-machine repair for LLM-generated long Chinese JSON:
    1. Escapes raw newlines/tabs and unescaped ASCII double quotes inside string values
       (the #1 root cause of `Expecting ',' delimiter` in novel distillation).
    2. Inserts missing commas between adjacent object properties or array items across newlines
       outside string literals, and strips trailing commas before `}` / `]`.
    """
    src = str(candidate or "").replace("\r\n", "\n").replace("\r", "\n")
    n = len(src)
    out: list[str] = []
    in_string = False
    escape = False
    i = 0

    def _next_non_ws(pos: int) -> tuple[int, str]:
        j = pos
        while j < n and src[j] in " \t\n":
            j += 1
        return (j, src[j]) if j < n else (n, "")

    while i < n:
        ch = src[i]
        if in_string:
            if escape:
                out.append(ch)
                escape = False
            elif ch == "\\":
                out.append(ch)
                escape = True
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\t":
                out.append("\\t")
            elif ch == '"':
                j, nxt = _next_non_ws(i + 1)
                is_closing = False
                if nxt in ("", ":", "}", "]"):
                    is_closing = True
                elif nxt == ",":
                    # Confirm the token after `,` can legitimately start a JSON key or value,
                    # guarding against Chinese prose like `"他说"好吧",然后转身离开"`.
                    _, after_comma = _next_non_ws(j + 1)
                    if after_comma in ("", '"', "{", "[", "-", "}", "]") or after_comma.isdigit() or after_comma in "tfn":
                        is_closing = True
                elif nxt in ('"', "{", "[") and "\n" in src[i + 1 : j]:
                    # Missing comma before next JSON key/item on a new line -> treat as valid close
                    is_closing = True
                if is_closing:
                    in_string = False
                    out.append('"')
                else:
                    out.append('\\"')
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_string = True
                out.append(ch)
            else:
                out.append(ch)
        i += 1

    text = "".join(out)

    # Pass 2: Fix missing commas & trailing commas strictly OUTSIDE string literals.
    tokens_out: list[str] = []
    m = len(text)
    in_str = False
    esc = False
    k = 0
    while k < m:
        ch = text[k]
        if in_str:
            tokens_out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                # String just closed: if followed by a newline and a new key/element without comma, insert `,`
                p = k + 1
                saw_nl = False
                while p < m and text[p] in " \t\n":
                    if text[p] == "\n":
                        saw_nl = True
                    p += 1
                if saw_nl and p < m and text[p] in ('"', "{", "["):
                    tokens_out.append(",")
            k += 1
            continue

        if ch == '"':
            in_str = True
            tokens_out.append(ch)
            k += 1
            continue

        # Strip trailing comma before `}` or `]`
        if ch == ",":
            p = k + 1
            while p < m and text[p] in " \t\n":
                p += 1
            if p < m and text[p] in "}]":
                k += 1
                continue

        tokens_out.append(ch)

        # Insert missing comma across newline when a value ends (`"`, `}`, `]`, digit, or e/l from true/false/null)
        # and the next line immediately starts a new key/element (`"`, `{`, `[`).
        if ch in ('"', "}", "]") or ch.isdigit() or ch in ("e", "l"):
            # Only trigger for `e`/`l` when preceded by true/false/null
            val_end = True
            if ch in ("e", "l"):
                tail = "".join(tokens_out[-5:])
                val_end = tail.endswith("true") or tail.endswith("false") or tail.endswith("null")
            if val_end:
                p = k + 1
                saw_nl = False
                while p < m and text[p] in " \t\n":
                    if text[p] == "\n":
                        saw_nl = True
                    p += 1
                if saw_nl and p < m and text[p] in ('"', "{", "["):
                    # Avoid inserting a comma after an object key that has `:` on the next line
                    if ch == '"' and text[p] == '"':
                        # Ensure the previous `"` wasn't a key followed by `:` (already handled since text[p] != ':')
                        tokens_out.append(",")
                    elif ch != '"' or text[p] in ("{", "["):
                        tokens_out.append(",")
        k += 1

    return "".join(tokens_out)


def _loads_tolerant_json(candidate: str) -> Any:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    # Tier 2: tolerate unescaped control chars & trailing commas
    stripped_trailing = re.sub(r",\s*([}\]])", r"\1", candidate)
    try:
        return json.loads(stripped_trailing, strict=False)
    except json.JSONDecodeError:
        pass
    # Tier 3: full state-machine self-healing (unescaped quotes + missing commas + control chars)
    repaired = _repair_json_strings_and_delimiters(candidate)
    try:
        return json.loads(repaired, strict=False)
    except json.JSONDecodeError:
        repaired_no_trailing = re.sub(r",\s*([}\]])", r"\1", repaired)
        return json.loads(repaired_no_trailing, strict=False)


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly extract a JSON object from LLM output (handles markdown fences, trailing commas & surrounding prose)."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("模型未返回有效内容")
    # 1. Try fenced ```json ... ``` blocks first
    for m in re.finditer(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE):
        try:
            obj = _loads_tolerant_json(m.group(1))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # 2. Try raw full text
    try:
        obj = _loads_tolerant_json(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # 3. Scan from first '{' to matching last '}'
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidate = text[start : end + 1]
        try:
            obj = _loads_tolerant_json(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError as exc:
            raise ValueError(f"模型返回的 JSON 格式解析失败：{exc}") from exc
    raise ValueError("未能从模型输出中解析出 JSON 对象，请调大最大输出 Tokens 或换更稳的模型重试")


def _build_distill_prompts(
    store: TavernStore,
    manifest: dict[str, Any],
    slice_text: str,
    start_ch: int,
    end_ch: int,
    mode: str,
    player_role: str,
    extra_note: str,
    *,
    workshop_initial_acts: int | None = None,
) -> tuple[str, str]:
    from .session import get_distill_prefetch_config

    title = manifest["title"]
    novel_id = manifest["id"]
    targets = manifest.get("targets") or {}
    role_hint = player_role.strip() or "按原著最自然的主角身份（支持自由改写命运）"
    note_hint = f"\n额外要求：{extra_note.strip()}" if extra_note.strip() else ""
    cfg_pf = get_distill_prefetch_config(store)
    init_acts_n = max(1, min(5, _safe_int(workshop_initial_acts, cfg_pf.get("workshop_initial_acts", 3)) or 3))

    if mode == "append" and targets:
        lore_id = targets.get("lorebook_id") or f"{novel_id}_lore"
        scen_id = targets.get("scenario_id") or f"{novel_id}_main"
        existing_lore_names: list[str] = []
        existing_act_titles: list[str] = []
        try:
            lb = store.get_lorebook(lore_id)
            existing_lore_names = [str(e.get("comment") or "") for e in lb.get("entries", [])][:60]
        except Exception:
            pass
        try:
            sc = store.get_scenario(scen_id)
            existing_act_titles = [str(a.get("title") or "") for a in sc.get("acts", [])]
        except Exception:
            pass

        sys_prompt = (
            "你是 AGY-Tavern 专业小说增量蒸馏师。严格输出一个合法的 JSON 对象（不要任何解释文字），"
            "只提取本段新出现的设定与剧情幕，不要重复已有词条和已有章节。"
            "JSON 字符串正文内严禁出现未转义的英文半角双引号 \"，台词/强调/专名请一律使用中文弯引号 “” 或直角引号 「」。"
        )
        user_prompt = f"""请对《{title}》第 {start_ch}～{end_ch} 章进行【增量蒸馏】，返回严格 JSON：
已有世界书词条（勿重复）：{", ".join(existing_lore_names) or "无"}
已有剧本章节（请顺延编号）：{", ".join(existing_act_titles) or "无"}{note_hint}

JSON 结构要求：
{{
  "new_lore_entries": [
    {{"comment": "词条标题", "keys": ["精准多字关键词1", "关键词2"], "content": "详细背景/人物阶段设定", "constant": false, "order": 100}}
  ],
  "new_acts": [
    {{"id": "chX_Y", "title": "第X-Y章 · 幕标题", "goal": "本幕核心目标", "hints": "原著关键节拍与首次登场人物提示", "location": "主要地点", "time": "时间点", "opening": "本幕开场描写"}}
  ],
  "summary_append": "一句话概括本段新增主线推进"
}}
注意：请将本次蒸馏区间第 {start_ch}～{end_ch} 章按剧情推进拆分为若干连续子章节区间分配给各幕，每幕 `id` 必须按实际覆盖的子章节填写 `"ch起始章_结束章"`（例如 `"ch11_13"`），`title` 必须带 `"第X-Y章 · 幕标题"`（单章写 `"第X章 · 幕标题"`），严禁把所有幕都填成整个批次的起止章！

=== 原文切片（第 {start_ch}～{end_ch} 章） ===
{slice_text}
"""
        return sys_prompt, user_prompt

    sys_prompt = (
        "你是 AGY-Tavern 专业原创小说世界观蒸馏师。请将给定小说片段蒸馏成可直接开玩的四件套"
        "（世界线导演卡 + 精准世界书 + 分章主线剧本 + 主角人设卡）。"
        "必须只输出一个严格合法的 JSON 对象（可用 ```json 包裹），不要输出多余解释。"
        "JSON 字符串正文内严禁出现未转义的英文半角双引号 \"，台词/强调/专名请一律使用中文弯引号 “” 或直角引号 「」。"
    )
    user_prompt = f"""请将《{title}》第 {start_ch}～{end_ch} 章蒸馏为 AGY-Tavern 四件套 JSON：
- 主角定位：{role_hint}{note_hint}
- 世界书规则：常驻核心规则设 `"constant": true`，人物/地点/体系词条的 `keys` 必须使用精准专有名词（2字以上防误触），每个主要角色写清当前阶段性格与关系。
- 剧本要求：将本次蒸馏区间第 {start_ch}～{end_ch} 章按剧情推进聚焦拆分为 {init_acts_n}～{max(init_acts_n, 5)} 个连续子章节区间分配给各 `acts`（先聚焦前 {init_acts_n} 幕让开局即可畅玩，后续幕次支持后台按需预蒸馏），首幕 `status` 为 `"active"`，其余为 `"pending"`，附带 3 个风格各异的 `initial_choices`（A/B/C）；每个 `act` 的 `id` 必须命名为 `"ch起始章_结束章"`（如 `"ch01_04"`），`title` 必须带 `"第X-Y章 · 幕标题"`（单章写 `"第X章 · 幕标题"`）。

必须严格遵循此 JSON 结构：
{{
  "world_name": "《{title}》· 世界副标题",
  "recommended_preset": "galgame_sweet 或 literary_immersion 或 trpg_adventure 之一",
  "world_card": {{
    "name": "🌏 《{title}》· 通用世界线",
    "description": "世界观总览、核心机制、主要势力与群像导演法则",
    "personality": "叙事基调与人物质感",
    "scenario": "故事开端背景",
    "first_mes": "沉浸式第一幕开场白（第二人称「你」，带画面感与对话）",
    "alternate_greetings": ["备选降落点开场白1", "备选降落点开场白2"],
    "system_prompt": "作为本世界GM导演的核心铁律（场景隔离、防OOC、首次登场角色自动建档、绝不代写玩家台词）",
    "initial_choices": ["A. 选项一", "B. 选项二", "C. 选项三"],
    "initial_state": {{"time": "开局时间", "location": "开局地点", "weather": "天气", "mood": "情绪", "outfit": "穿着", "inventory": ["初始物品"], "custom": {{"核心状态": "初始值"}}}},
    "tags": ["世界卡", "原创小说"]
  }},
  "lore_entries": [
    {{"comment": "世界观核心法则（常驻）", "keys": [], "content": "核心底层设定与力量/系统规则", "constant": true, "order": 120}},
    {{"comment": "核心人物/势力/地点词条", "keys": ["专有名词1", "别名"], "content": "人物性格、外貌、背景与开局态度", "constant": false, "order": 100}}
  ],
  "scenario": {{
    "name": "《{title}》主线（第{start_ch}～{end_ch}章）",
    "summary": "本卷主线梗概",
    "opening": "剧本开场白",
    "initial_choices": ["A. 选项一", "B. 选项二", "C. 选项三"],
    "acts": [
      {{"id": "ch01_04", "title": "第1-4章 · 幕标题", "goal": "核心目标", "hints": "关键名场面与人物提示", "location": "地点", "time": "时间", "status": "active"}}
    ]
  }},
  "persona": {{
    "name": "主角姓名",
    "description": "主角身份、性格、能力与背景简介",
    "tags": ["原著主角", "{title}"]
  }}
}}

=== 原文切片（第 {start_ch}～{end_ch} 章） ===
{slice_text}
"""
    return sys_prompt, user_prompt


def _calibrate_act_chapter_ranges(
    acts: list[dict[str, Any]],
    start_ch: int,
    end_ch: int,
    existing_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Ensure every distilled act carries a valid chapter range for `chapter_grounding`."""
    from .chapter_grounding import parse_act_chapter_range

    if not acts:
        return acts

    s_ch = max(1, _safe_int(start_ch, 1))
    e_ch = max(s_ch, _safe_int(end_ch, s_ch))
    n = len(acts)
    total = e_ch - s_ch + 1
    parsed = [parse_act_chapter_range(a) for a in acts]
    all_full_batch = n > 1 and all(r == (s_ch, e_ch) for r in parsed)

    used_ids: set[str] = set(existing_ids or ())
    for idx, act in enumerate(acts):
        need_fix = all_full_batch or (parsed[idx] is None)
        if need_fix:
            sub_s = min(e_ch, s_ch + (idx * total) // n)
            sub_e = max(sub_s, min(e_ch, s_ch + ((idx + 1) * total) // n - 1))
            base_id = f"ch{sub_s:02d}_{sub_e:02d}"
            cand_id = base_id
            suffix = 2
            while cand_id in used_ids:
                cand_id = f"{base_id}_{suffix}"
                suffix += 1
            act["id"] = cand_id
            used_ids.add(cand_id)

            title = str(act.get("title") or "").strip()
            if parse_act_chapter_range({"title": title}) is None:
                prefix = f"第{sub_s}章 · " if sub_s == sub_e else f"第{sub_s}-{sub_e}章 · "
                act["title"] = f"{prefix}{title}" if title else prefix.rstrip(" ·")
        else:
            p_rng = parsed[idx]
            fallback_id = f"ch{p_rng[0]:02d}_{p_rng[1]:02d}" if p_rng else f"ch{s_ch:02d}_{e_ch:02d}"
            aid = str(act.get("id") or "").strip() or fallback_id
            cand_id = aid
            suffix = 2
            while cand_id in used_ids:
                cand_id = f"{aid}_{suffix}"
                suffix += 1
            act["id"] = cand_id
            used_ids.add(cand_id)
    return acts


def _apply_distilled_result(
    store: TavernStore,
    nw: NovelWorkshop,
    manifest: dict[str, Any],
    data: dict[str, Any],
    start_ch: int,
    end_ch: int,
    mode: str,
    *,
    workshop_initial_acts: int | None = None,
) -> dict[str, Any]:
    from .chapter_grounding import parse_act_chapter_range
    from .session import get_distill_prefetch_config

    novel_id = manifest["id"]
    title = manifest["title"]
    targets = dict(manifest.get("targets") or {})
    world_id = targets.get("world_id") or f"{novel_id}_world"
    lore_id = targets.get("lorebook_id") or f"{novel_id}_lore"
    scen_id = targets.get("scenario_id") or f"{novel_id}_main"
    persona_id = f"{novel_id}_mc"
    cfg_pf = get_distill_prefetch_config(store)
    init_acts_n = max(1, min(5, _safe_int(workshop_initial_acts, cfg_pf.get("workshop_initial_acts", 3)) or 3))
    total_novel_ch = _safe_int(manifest.get("chapter_count"), 0) or len(manifest.get("chapters") or [])

    if mode == "append" and targets:
        added_lore = 0
        added_acts = 0
        with store._store_lock():
            # 1. Append unique lorebook entries
            try:
                book = store.get_lorebook(lore_id)
            except FileNotFoundError:
                book = normalize_lorebook({"id": lore_id, "name": f"《{title}》世界书", "entries": []}, default_name=lore_id)
                book["id"] = lore_id
            existing_comments = {str(e.get("comment") or "").strip() for e in book.get("entries", [])}
            for raw_e in data.get("new_lore_entries") or []:
                if not isinstance(raw_e, dict):
                    continue
                cmt = str(raw_e.get("comment") or "").strip()
                if not cmt or cmt in existing_comments:
                    continue
                existing_comments.add(cmt)
                is_const = bool(raw_e.get("constant", False))
                book["entries"].append(
                    {
                        "uid": f"e{len(book['entries']) + 1}_{slugify(cmt)[:8]}",
                        "comment": cmt,
                        "content": str(raw_e.get("content") or "").strip(),
                        "keys": [str(k).strip() for k in (raw_e.get("keys") or []) if str(k).strip()],
                        "secondary_keys": [],
                        "selective": False,
                        "selective_logic": "AND_ANY",
                        "constant": is_const,
                        "enabled": True,
                        "order": _safe_int(raw_e.get("order"), 100),
                        "position": "before_char" if is_const else "after_char",
                        "depth": 4,
                        "sticky": 0,
                        "cooldown": 0,
                        "delay": 0,
                        "probability": 100,
                        "case_sensitive": False,
                        "exclude_recursion": is_const,
                        "prevent_recursion": is_const,
                    }
                )
                added_lore += 1
            store._write_json(safe_id_path(store.lore_dir, lore_id, ".json"), book)

            # 2. Append scenario acts
            sc = store.get_scenario(scen_id)
            if not sc.get("source_novel"):
                sc["source_novel"] = novel_id
            if not sc.get("source_novel_id"):
                sc["source_novel_id"] = novel_id
            sc["workshop_prefetch_enabled"] = True
            existing_ids = {str(a.get("id") or "") for a in sc.get("acts", [])}
            new_acts_batch: list[dict[str, Any]] = []
            for idx, raw_a in enumerate(data.get("new_acts") or [], start=1):
                if not isinstance(raw_a, dict):
                    continue
                new_acts_batch.append(
                    {
                        "id": str(raw_a.get("id") or "").strip(),
                        "title": str(raw_a.get("title") or f"新幕{idx}").strip(),
                        "goal": str(raw_a.get("goal") or ""),
                        "hints": str(raw_a.get("hints") or ""),
                        "location": str(raw_a.get("location") or ""),
                        "time": str(raw_a.get("time") or ""),
                        "opening": str(raw_a.get("opening") or ""),
                        "status": "pending",
                    }
                )
            _calibrate_act_chapter_ranges(new_acts_batch, start_ch, end_ch, existing_ids=existing_ids)
            sc.setdefault("acts", []).extend(new_acts_batch)
            added_acts += len(new_acts_batch)
            max_act_ch_app = max(
                (rng[1] for a in (sc.get("acts") or []) for rng in [parse_act_chapter_range(a)] if rng),
                default=_safe_int(end_ch, 1),
            )
            sc["sliced_until_chapter"] = max(_safe_int(sc.get("sliced_until_chapter"), 0), max_act_ch_app)
            if total_novel_ch > 0:
                sc["has_more_acts"] = sc["sliced_until_chapter"] < total_novel_ch
            extra_sum = str(data.get("summary_append") or "").strip()
            if extra_sum:
                sc["summary"] = (str(sc.get("summary") or "") + "；" + extra_sum).strip("；")
            store._write_json(safe_id_path(store.scenarios_dir, scen_id, ".json"), sc)

            # 3. Extract up to 5 authentic <START> dialogue quotes for newly distilled characters
            appended_quote_counts: dict[str, int] = {}
            ch_docs = _load_novel_chapters_for_distill_quotes(nw, manifest, end_ch)
            total_ch = _safe_int(manifest.get("chapter_count"), 0) or len(manifest.get("chapters") or [])
            if ch_docs:
                new_chars = _discover_distilled_characters(list(data.get("new_lore_entries") or []))
                if new_chars:
                    try:
                        wcard = store.get_character(world_id)
                    except Exception:
                        wcard = None
                    if isinstance(wcard, dict):
                        existing_ex = str(wcard.get("mes_example") or "").strip()
                        extra_blocks: list[str] = []
                        for ch_info in new_chars:
                            qs = extract_character_dialogue_quotes(
                                ch_docs,
                                ch_info["name"],
                                aliases=ch_info.get("aliases"),
                                max_quotes=5,
                                avoid_final_chapter=True,
                                total_chapters=total_ch,
                            )
                            fresh_qs = [q for q in qs if q not in existing_ex]
                            if fresh_qs:
                                appended_quote_counts[ch_info["name"]] = len(fresh_qs)
                                extra_blocks.append(format_mes_example_blocks(fresh_qs))
                        if extra_blocks:
                            merged_ex = "\n".join([b for b in [existing_ex, *extra_blocks] if b]).strip()
                            wcard["mes_example"] = merged_ex
                            store._write_json(safe_id_path(store.chars_dir, world_id, ".json"), wcard)

        nw.mark_distilled(novel_id, f"{start_ch}-{end_ch}", world_id=world_id, scenario_id=scen_id, lorebook_id=lore_id)
        return {
            "mode": "append",
            "world_id": world_id,
            "lorebook_id": lore_id,
            "scenario_id": scen_id,
            "added_lore": added_lore,
            "added_acts": added_acts,
            "character_quotes": appended_quote_counts,
        }

    # Full 4-piece creation
    preset_id = str(data.get("recommended_preset") or "galgame_sweet").strip()
    if preset_id == "arknights_story":
        ak_blob = (
            f"{title} {data.get('world_name') or ''} "
            f"{(data.get('world_card') or {}).get('description') or ''} "
            f"{(data.get('scenario') or {}).get('summary') or ''}"
        ).lower()
        if not any(k in ak_blob for k in ("arknights", "明日方舟", "罗德岛", "泰拉", "源石技艺", "矿石病")):
            preset_id = "literary_immersion"
    if not (store.presets_dir / f"{preset_id}.json").exists():
        preset_id = "galgame_sweet"
    world_label = str(data.get("world_name") or f"《{title}》").strip()

    wc = dict(data.get("world_card") or {})
    wc.setdefault("name", f"🌏 《{title}》· 通用世界线")
    wc["id"] = world_id
    tags = list(wc.get("tags") or [])
    if "世界卡" not in tags:
        tags.insert(0, "世界卡")
    wc["tags"] = tags
    norm_card = normalize_character_card(wc, card_id=world_id)
    if wc.get("initial_choices"):
        norm_card["initial_choices"] = [str(c) for c in wc["initial_choices"] if str(c).strip()][:5]

    raw_entries = []
    for idx, raw_e in enumerate(data.get("lore_entries") or [], start=1):
        if not isinstance(raw_e, dict):
            continue
        is_const = bool(raw_e.get("constant", False))
        raw_entries.append(
            {
                "uid": f"e{idx}_{slugify(str(raw_e.get('comment') or f'entry{idx}'))[:8]}",
                "comment": str(raw_e.get("comment") or f"词条 {idx}").strip(),
                "content": str(raw_e.get("content") or "").strip(),
                "keys": [str(k).strip() for k in (raw_e.get("keys") or []) if str(k).strip()],
                "constant": is_const,
                "enabled": True,
                "order": _safe_int(raw_e.get("order"), 120 if is_const else 100),
                "position": "before_char" if is_const else "after_char",
                "exclude_recursion": is_const,
                "prevent_recursion": is_const,
            }
        )
    norm_lore = normalize_lorebook(
        {"id": lore_id, "name": f"《{title}》世界书", "scan_depth": 5, "recursive_scanning": True, "entries": raw_entries},
        default_name=lore_id,
    )
    norm_lore["id"] = lore_id

    sc_raw = dict(data.get("scenario") or {})
    acts = []
    for idx, a in enumerate(sc_raw.get("acts") or [], start=1):
        if not isinstance(a, dict):
            continue
        acts.append(
            {
                "id": str(a.get("id") or f"act{idx}"),
                "title": str(a.get("title") or f"第 {idx} 幕"),
                "goal": str(a.get("goal") or ""),
                "hints": str(a.get("hints") or ""),
                "location": str(a.get("location") or ""),
                "time": str(a.get("time") or ""),
                "opening": str(a.get("opening") or ""),
                "status": "active" if idx == 1 else "pending",
            }
        )
    if not acts:
        acts = [{"id": f"ch{start_ch:02d}_{end_ch:02d}", "title": f"第一幕（第{start_ch}～{end_ch}章）", "goal": "开启原著主线", "status": "active"}]
    _calibrate_act_chapter_ranges(acts, start_ch, end_ch)
    sliced_until_ch = max(
        (rng[1] for a in acts for rng in [parse_act_chapter_range(a)] if rng),
        default=_safe_int(end_ch, 1),
    )
    has_more_acts = bool(total_novel_ch > sliced_until_ch)

    scenario_obj = {
        "id": scen_id,
        "category": "原创小说",
        "order": 2,
        "name": str(sc_raw.get("name") or f"《{title}》主线（第{start_ch}～{end_ch}章）"),
        "world": world_label,
        "source_novel_id": novel_id,
        "source_novel": novel_id,
        "workshop_prefetch_enabled": True,
        "workshop_initial_acts": init_acts_n,
        "sliced_until_chapter": sliced_until_ch,
        "has_more_acts": has_more_acts,
        "summary": str(sc_raw.get("summary") or f"改编自《{title}》第 {start_ch}～{end_ch} 章。"),
        "recommended_char": world_id,
        "recommended_cast": [],
        "recommended_persona": persona_id,
        "recommended_lorebooks": [lore_id],
        "recommended_preset": preset_id,
        "opening": str(sc_raw.get("opening") or norm_card.get("first_mes") or ""),
        "initial_choices": [str(c) for c in (sc_raw.get("initial_choices") or norm_card.get("initial_choices") or []) if str(c).strip()][:5],
        "initial_state": dict(norm_card.get("initial_state") or {}),
        "acts": acts,
    }

    p_raw = dict(data.get("persona") or {})
    persona_obj = {
        "id": persona_id,
        "name": str(p_raw.get("name") or "主角").strip(),
        "world": world_label,
        "description": str(p_raw.get("description") or f"《{title}》主角。").strip(),
        "default_lorebooks": [lore_id],
        "default_preset": preset_id,
        "tags": list(p_raw.get("tags") or ["原著主角", title]),
    }

    # Auto-extract up to 5 authentic original dialogue quotes (<START> blocks) per distilled character
    ch_docs = _load_novel_chapters_for_distill_quotes(nw, manifest, end_ch)
    total_ch = _safe_int(manifest.get("chapter_count"), 0) or len(manifest.get("chapters") or [])
    explicit_char_cards_raw = list(data.get("characters") or data.get("character_cards") or [])
    extra_norm_char_cards: list[dict[str, Any]] = []
    character_quotes: dict[str, int] = {}

    if ch_docs:
        distilled_chars = _discover_distilled_characters(
            list(data.get("lore_entries") or []),
            explicit_cards=explicit_char_cards_raw,
            exclude_names={persona_obj["name"]} if persona_obj["name"] != "主角" else set(),
        )
        quotes_map: dict[str, list[str]] = {}
        world_ex_blocks: list[str] = []
        for ch_info in distilled_chars:
            cname = ch_info["name"]
            qs = extract_character_dialogue_quotes(
                ch_docs,
                cname,
                aliases=ch_info.get("aliases"),
                max_quotes=5,
                avoid_final_chapter=True,
                total_chapters=total_ch,
            )
            if qs:
                quotes_map[cname] = qs
                character_quotes[cname] = len(qs)
                world_ex_blocks.append(format_mes_example_blocks(qs))

        if world_ex_blocks:
            existing_wc_ex = str(norm_card.get("mes_example") or "").strip()
            norm_card["mes_example"] = (
                f"{existing_wc_ex}\n" + "\n".join(world_ex_blocks)
                if (existing_wc_ex and "<START>" in existing_wc_ex)
                else "\n".join(world_ex_blocks)
            ).strip()

        for idx, raw_cc in enumerate(explicit_char_cards_raw, start=1):
            if not isinstance(raw_cc, dict) or not str(raw_cc.get("name") or "").strip():
                continue
            cc_id = str(raw_cc.get("id") or f"{novel_id}_char_{slugify(str(raw_cc['name'])) or idx}").strip()
            cc_norm = normalize_character_card(raw_cc, card_id=cc_id)
            cc_short = re.split(r"[\(（【\[·]", cc_norm["name"], maxsplit=1)[0].strip()
            qs_cc = quotes_map.get(cc_short) or extract_character_dialogue_quotes(
                ch_docs,
                cc_short,
                aliases=raw_cc.get("aliases") if isinstance(raw_cc.get("aliases"), list) else None,
                max_quotes=5,
                avoid_final_chapter=True,
                total_chapters=total_ch,
            )
            if qs_cc:
                cc_norm["mes_example"] = format_mes_example_blocks(qs_cc)
                character_quotes[cc_short] = len(qs_cc)
            extra_norm_char_cards.append(cc_norm)

    with store._store_lock():
        store._write_json(safe_id_path(store.chars_dir, world_id, ".json"), norm_card)
        for cc_norm in extra_norm_char_cards:
            store._write_json(safe_id_path(store.chars_dir, cc_norm["id"], ".json"), cc_norm)
        store._write_json(safe_id_path(store.lore_dir, lore_id, ".json"), norm_lore)
        store._write_json(safe_id_path(store.scenarios_dir, scen_id, ".json"), scenario_obj)
        store._write_json(safe_id_path(store.personas_dir, persona_id, ".json"), persona_obj)

    # Auto-bind embedded EPUB cover image to the generated world card if no avatar exists yet
    try:
        from .avatar_gen import avatar_url_if_exists
        import shutil as _shutil

        cover_path = nw.get_cover_path(novel_id)
        if cover_path and not avatar_url_if_exists(store.avatars_dir, world_id):
            store.avatars_dir.mkdir(parents=True, exist_ok=True)
            ext = cover_path.suffix.lower() or ".png"
            dest = safe_id_path(store.avatars_dir, world_id, ext)
            _shutil.copy2(cover_path, dest)
    except Exception:
        pass

    nw.mark_distilled(novel_id, f"{start_ch}-{end_ch}", world_id=world_id, scenario_id=scen_id, lorebook_id=lore_id)
    return {
        "mode": "create",
        "world_id": world_id,
        "lorebook_id": lore_id,
        "scenario_id": scen_id,
        "persona_id": persona_id,
        "lore_count": len(norm_lore["entries"]),
        "act_count": len(acts),
        "character_quotes": character_quotes,
    }


def run_novel_distill_stream(
    store: TavernStore,
    profile: dict[str, Any],
    novel_id: str,
    start_ch: int,
    end_ch: int,
    mode: str = "create",
    player_role: str = "",
    extra_note: str = "",
    workshop_initial_acts: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Generator yielding SSE event dicts for API one-click novel distillation."""
    nw = NovelWorkshop(store.root)
    prep = nw.prepare_distill_bundle(
        novel_id=novel_id,
        start_ch=start_ch,
        end_ch=end_ch,
        mode=mode,
        player_role=player_role,
        extra_note=extra_note,
    )
    manifest = nw.get_novel(novel_id)
    slice_text = Path(prep["bundle_path"]).read_text(encoding="utf-8")
    # Cap extreme raw length gently to protect context while warning cleanly
    max_chars = 180000
    if len(slice_text) > max_chars:
        slice_text = slice_text[:max_chars] + "\n\n[...内容超长已自动截断至前 18 万字，建议分批蒸馏...]"

    sys_prompt, user_prompt = _build_distill_prompts(
        store,
        manifest,
        slice_text,
        prep["start_ch"],
        prep["end_ch"],
        mode,
        player_role,
        extra_note,
        workshop_initial_acts=workshop_initial_acts,
    )
    yield {
        "type": "start",
        "novel_id": novel_id,
        "title": manifest["title"],
        "start_ch": prep["start_ch"],
        "end_ch": prep["end_ch"],
        "chars": prep["chars"],
        "mode": mode,
        "model": profile.get("model"),
    }

    distill_prof = copy.deepcopy(profile)
    distill_prof["max_tokens"] = max(8192, _safe_int(profile.get("max_tokens"), 8192) or 8192)
    distill_prof["temperature"] = min(0.5, float(profile.get("temperature", 0.5) or 0.5))
    distill_prof["timeout"] = max(180, _safe_int(profile.get("timeout"), 180) or 180)
    distill_prof["frequency_penalty"] = 0.0
    distill_prof["presence_penalty"] = 0.0
    # Lower excessive reasoning effort during structured JSON distillation so CoT doesn't exhaust max_tokens
    cur_eff = str(distill_prof.get("reasoning_effort") or "").strip().lower()
    if cur_eff in ("high", "max", "medium", ""):
        m_low = str(distill_prof.get("model") or "").lower()
        if m_low.startswith("glm-5.3") or cur_eff in ("high", "max"):
            distill_prof["reasoning_effort"] = "low"

    chunks: list[str] = []
    think_chars = 0
    for kind, delta in stream_llm_events(distill_prof, sys_prompt, [{"role": "user", "content": user_prompt}]):
        if kind == "thinking":
            think_chars += len(delta)
            yield {"type": "thinking", "text": delta, "total_chars": think_chars}
        elif delta:
            chunks.append(delta)
            yield {"type": "delta", "text": delta, "total_chars": sum(len(c) for c in chunks)}

    raw_output = "".join(chunks)
    if not raw_output.strip() and think_chars > 0:
        raise ValueError(
            f"推理模型思考过程已消耗全部 max_tokens（共思考 {think_chars} 字）导致未输出 JSON，请调低思考档位或将最大输出 Tokens 调大至 8192+ 后重试！"
        )
    yield {"type": "status", "message": "正在解析蒸馏结果并写入酒馆四件套…"}
    parsed = extract_json_object(raw_output)
    result = _apply_distilled_result(
        store,
        nw,
        manifest,
        parsed,
        prep["start_ch"],
        prep["end_ch"],
        mode,
        workshop_initial_acts=workshop_initial_acts,
    )
    yield {"type": "done", "result": result}
