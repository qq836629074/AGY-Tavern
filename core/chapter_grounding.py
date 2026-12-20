"""Zero-dependency Chapter Grounding engine: on-demand BM25 retrieval of original novel excerpts
for the active scenario act, preserving Prefix Caching and avoiding spoiler/railroading drift.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .memory import tokenize
from .models import safe_id_path

GROUNDING_CHAR_BUDGETS: dict[str, int] = {
    "off": 0,
    "compact": 3000,
    "rich": 6000,
    "full": 14000,
}

_ACT_ID_RANGE_RE = re.compile(r"ch0*(\d+)(?:[_\-～~]0*(\d+))?", re.IGNORECASE)
_CN_OR_ARABIC_NUM_RE = r"[0-9零〇一二两三四五六七八九十百千]+"
_ACT_TITLE_RANGE_RE = re.compile(
    rf"第\s*({_CN_OR_ARABIC_NUM_RE})\s*(?:[\-—～~到至]\s*({_CN_OR_ARABIC_NUM_RE}))?\s*[章回话节]"
)
_CN_DIGITS: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNITS: dict[str, int] = {"十": 10, "百": 100, "千": 1000}
_DIALOGUE_MARKS = ("「", "」", "“", "”", '"')
_CHAPTER_DOCS_CACHE: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
_CHAPTER_DOCS_CACHE_MAX = 256


def _cn_num_to_int(token: str | None) -> int | None:
    """Parse an Arabic or Chinese numeral (e.g. '12', '三', '十五', '一百零八') into a positive int."""
    s = str(token or "").strip()
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if val > 0 else None
    has_unit = any(ch in _CN_UNITS for ch in s)
    if not has_unit:
        # Pure digit sequence like '一零五' or single numeral '四'
        out = 0
        for ch in s:
            if ch not in _CN_DIGITS:
                return None
            out = out * 10 + _CN_DIGITS[ch]
        return out if out > 0 else None
    total = 0
    num = 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if num == 0 and unit == 10:
                num = 1
            total += num * unit
            num = 0
        else:
            return None
    total += num
    return total if total > 0 else None


def normalize_grounding_level(level: str | None) -> str:
    lv = str(level or "full").strip().lower()
    return lv if lv in GROUNDING_CHAR_BUDGETS else "full"


def parse_chapter_range_text(text: Any, *, max_chapters: int = 200) -> list[int]:
    """Parse flexible chapter specs like '1-4', '1, 2, 5-7', '第1~3章', or [1, 2, 3] into sorted positive ints."""
    if text is None:
        return []
    if isinstance(text, (list, tuple, set)):
        out_set: set[int] = set()
        for item in text:
            if isinstance(item, bool):
                continue
            if isinstance(item, int) and item > 0:
                out_set.add(item)
            else:
                s = str(item or "").strip()
                if s.isdigit() and int(s) > 0:
                    out_set.add(int(s))
        return sorted(out_set)[:max_chapters]

    raw = str(text or "").strip()
    if not raw:
        return []
    nums: set[int] = set()
    # Try Chinese/Arabic '第X-Y章' style first if present
    for m in _ACT_TITLE_RANGE_RE.finditer(raw):
        s_val = _cn_num_to_int(m.group(1))
        if s_val is not None:
            e_val = _cn_num_to_int(m.group(2)) if m.group(2) else s_val
            e_val = max(s_val, e_val) if e_val is not None else s_val
            for ch in range(s_val, min(e_val, s_val + max_chapters - 1) + 1):
                nums.add(ch)
    if nums:
        return sorted(nums)[:max_chapters]

    # Plain numeric specs: '1-4', '1~4', '1,2,3', '5'
    for part in re.split(r"[,，、;\s]+", raw):
        part = part.strip()
        if not part:
            continue
        m_rng = re.fullmatch(r"(\d+)\s*[\-—～~到至]\s*(\d+)", part)
        if m_rng:
            a, b = int(m_rng.group(1)), int(m_rng.group(2))
            if a > 0 and b > 0:
                lo, hi = (a, b) if a <= b else (b, a)
                for ch in range(lo, min(hi, lo + max_chapters - 1) + 1):
                    nums.add(ch)
            continue
        if part.isdigit() and int(part) > 0:
            nums.add(int(part))
    return sorted(nums)[:max_chapters]


def parse_act_chapter_range(act: dict[str, Any] | None) -> tuple[int, int] | None:
    """Extract inclusive `(start_ch, end_ch)` from `source_chapters`, `chapter_range`, `id`, or `title`."""
    if not isinstance(act, dict):
        return None
    src_chs = parse_chapter_range_text(act.get("source_chapters"))
    if src_chs:
        return src_chs[0], src_chs[-1]
    raw_rng = act.get("chapter_range")
    if isinstance(raw_rng, (list, tuple)) and len(raw_rng) >= 2:
        rng_nums = parse_chapter_range_text(raw_rng)
        if rng_nums:
            return rng_nums[0], rng_nums[-1]
    elif isinstance(raw_rng, str) and raw_rng.strip():
        rng_nums = parse_chapter_range_text(raw_rng)
        if rng_nums:
            return rng_nums[0], rng_nums[-1]
    m_id = _ACT_ID_RANGE_RE.search(str(act.get("id") or ""))
    if m_id:
        s = max(1, int(m_id.group(1)))
        e = max(s, int(m_id.group(2))) if m_id.group(2) else s
        return s, e
    m_title = _ACT_TITLE_RANGE_RE.search(str(act.get("title") or ""))
    if m_title:
        s_val = _cn_num_to_int(m_title.group(1))
        if s_val is not None:
            e_val = _cn_num_to_int(m_title.group(2)) if m_title.group(2) else s_val
            e_val = max(s_val, e_val) if e_val is not None else s_val
            return s_val, e_val
    return None


def resolve_source_novel_id(
    root: Path,
    scenario: dict[str, Any] | None,
    scenario_id: str | None = None,
) -> str | None:
    """Resolve the local novel ID on disk for a scenario (supports both `source_novel_id` & legacy `source_novel`)."""
    novels_dir = root / "data" / "novels"
    if not novels_dir.exists():
        return None

    sc_obj = scenario or {}
    for key in ("source_novel_id", "source_novel"):
        cand = str(sc_obj.get(key) or "").strip()
        if cand:
            try:
                ndir = safe_id_path(novels_dir, cand, suffix="")
                if (ndir / "chapters").is_dir():
                    return cand
            except ValueError:
                pass

    target_sid = str(scenario_id or (scenario or {}).get("id") or "").strip()
    if not target_sid:
        return None

    for mf in sorted(novels_dir.glob("*/manifest.json")):
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        targets = m.get("targets") or {}
        if targets.get("scenario_id") == target_sid and (mf.parent / "chapters").is_dir():
            return str(m.get("id") or mf.parent.name)
    return None


def _split_scene_blocks(chapter_text: str, min_chars: int = 160, max_chars: int = 440) -> tuple[str, list[str]]:
    """Group consecutive paragraphs into coherent ~200-440 char scene/dialogue blocks."""
    lines = [ln.strip() for ln in (chapter_text or "").splitlines() if ln.strip()]
    if not lines:
        return "", []
    title = lines[0][:60]
    body_lines = lines[1:] if len(lines) > 1 else lines

    blocks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for para in body_lines:
        if len(para) > max_chars + 120:
            if buf:
                blocks.append("\n".join(buf))
                buf, buf_len = [], 0
            # Soft sentence split for oversized single paragraphs
            for start in range(0, len(para), max_chars):
                chunk = para[start : start + max_chars].strip()
                if chunk:
                    blocks.append(chunk)
            continue
        if buf and buf_len + len(para) > max_chars:
            blocks.append("\n".join(buf))
            buf, buf_len = [], 0
        buf.append(para)
        buf_len += len(para)
        if buf_len >= min_chars and buf_len >= 280:
            blocks.append("\n".join(buf))
            buf, buf_len = [], 0
    if buf:
        if blocks and buf_len < 90 and len(blocks[-1]) + buf_len <= max_chars + 100:
            blocks[-1] = blocks[-1] + "\n" + "\n".join(buf)
        else:
            blocks.append("\n".join(buf))
    return title, blocks


def retrieve_chapter_excerpts(
    root: Path,
    novel_id: str,
    start_ch: int,
    end_ch: int,
    query_text: str,
    budget_chars: int = 3000,
    prefer_full: bool = False,
) -> dict[str, Any] | None:
    """Retrieve original novel text for chapters `[start_ch..end_ch]`.

    - When the combined chapters fit inside `budget_chars` (typical for `full` mode on 1-4 chapter acts),
      returns the complete, verbatim chapter texts in reading order (`is_full_act=True`).
    - Otherwise performs two-phase balanced retrieval across ALL chapters in `[start_ch..end_ch]`
      so later chapters in a multi-chapter act are never starved out by earlier chapters.
    """
    if budget_chars <= 0:
        return None
    novels_dir = root / "data" / "novels"
    try:
        ch_dir = safe_id_path(novels_dir, novel_id, suffix="") / "chapters"
    except ValueError:
        return None
    if not ch_dir.is_dir():
        return None

    s = max(1, int(start_ch))
    e = min(s + 11, max(s, int(end_ch)))  # Safety cap at 12 chapters per act

    docs: list[dict[str, Any]] = []
    full_chapters: list[dict[str, Any]] = []
    total_raw_chars = 0
    for ch_idx in range(s, e + 1):
        fp = ch_dir / f"ch_{ch_idx:04d}.txt"
        try:
            st = fp.stat()
        except OSError:
            continue
        cache_key = (str(fp), st.st_mtime_ns, st.st_size)
        cached_docs = _CHAPTER_DOCS_CACHE.get(cache_key)
        if cached_docs is None:
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ch_title, blocks = _split_scene_blocks(raw)
            cached_docs = []
            for b_idx, blk in enumerate(blocks):
                toks = tokenize(blk)
                if not toks:
                    continue
                cached_docs.append(
                    {
                        "chapter": ch_idx,
                        "chapter_title": ch_title,
                        "order": (ch_idx, b_idx),
                        "text": blk,
                        "tf": Counter(toks),
                        "dl": len(toks),
                        "has_dialogue": any(m in blk for m in _DIALOGUE_MARKS),
                    }
                )
            if len(_CHAPTER_DOCS_CACHE) >= _CHAPTER_DOCS_CACHE_MAX:
                _CHAPTER_DOCS_CACHE.clear()
            _CHAPTER_DOCS_CACHE[cache_key] = cached_docs
        if cached_docs:
            docs.extend(cached_docs)
            ch_body = "\n".join(d["text"] for d in cached_docs)
            total_raw_chars += len(ch_body)
            full_chapters.append(
                {
                    "chapter": ch_idx,
                    "chapter_title": cached_docs[0]["chapter_title"],
                    "text": ch_body,
                }
            )

    if not docs:
        return None

    # Fast path: entire act fits cleanly within budget -> feed complete verbatim chapters once per act!
    if (prefer_full or total_raw_chars <= budget_chars) and total_raw_chars <= budget_chars:
        return {
            "novel_id": novel_id,
            "chapter_range": [s, e],
            "chars": total_raw_chars,
            "budget_chars": budget_chars,
            "is_full_act": True,
            "excerpts": full_chapters,
        }

    q_toks = tokenize(query_text or "")
    n_docs = len(docs)
    avgdl = sum(d["dl"] for d in docs) / max(1, n_docs)

    scored: list[tuple[float, int, dict[str, Any]]] = []
    if q_toks:
        q_counts = Counter(q_toks)
        df: dict[str, int] = {}
        for qt in q_counts:
            df[qt] = sum(1 for d in docs if qt in d["tf"])
        k1, b = 1.4, 0.7
        for idx, d in enumerate(docs):
            score = 0.0
            for qt, qf in q_counts.items():
                f = d["tf"].get(qt, 0)
                if not f:
                    continue
                idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
                denom = f + k1 * (1.0 - b + b * d["dl"] / max(1.0, avgdl))
                score += idf * (f * (k1 + 1.0) / denom) * (1.0 + 0.15 * min(qf - 1, 3))
            if score > 0 and d["has_dialogue"]:
                score *= 1.12  # Mildly favor dialogue/banter scenes
            scored.append((score, idx, d))
        scored.sort(key=lambda x: (-x[0], x[1]))
    else:
        scored = [(0.0, idx, d) for idx, d in enumerate(docs)]

    # Two-phase cross-chapter balanced selection:
    # Phase 1: guarantee at least 1 representative block from EVERY chapter in `[s..e]`
    # (prevents early chapters from starving out climax chapters like Ch. 3!)
    picked: list[dict[str, Any]] = []
    picked_orders: set[tuple[int, int]] = set()
    used = 0

    present_chapters = sorted({d["chapter"] for d in docs})
    per_ch_floor = max(260, min(600, budget_chars // max(1, len(present_chapters))))
    for ch_idx in present_chapters:
        ch_scored = [d for sc, _, d in scored if d["chapter"] == ch_idx and sc > 0]
        if not ch_scored:
            # Prefer opening or dialogue-rich block if BM25 had zero hits for this chapter
            ch_all = [d for d in docs if d["chapter"] == ch_idx]
            ch_scored = sorted(ch_all, key=lambda d: (0 if d["has_dialogue"] else 1, d["order"][1]))
        if not ch_scored:
            continue
        best = ch_scored[0]
        rem = budget_chars - used
        if rem < 140:
            break
        cap = min(rem, per_ch_floor)
        snippet = best["text"] if len(best["text"]) <= cap else (best["text"][:cap].rstrip() + "……")
        picked.append(
            {
                "chapter": best["chapter"],
                "chapter_title": best["chapter_title"],
                "order": best["order"],
                "text": snippet,
            }
        )
        picked_orders.add(best["order"])
        used += len(snippet)

    # Phase 2: fill remaining budget with highest-scoring blocks (or chronological blocks if prefer_full)
    top_score = scored[0][0] if scored else 0.0
    if prefer_full:
        # Round-robin across chapters in chronological order so every chapter keeps balanced coverage
        ch_buckets: dict[int, list[dict[str, Any]]] = {
            c: [d for d in docs if d["chapter"] == c and d["order"] not in picked_orders]
            for c in present_chapters
        }
        candidates: list[dict[str, Any]] = []
        while True:
            progressed = False
            for c in present_chapters:
                if ch_buckets[c]:
                    candidates.append(ch_buckets[c].pop(0))
                    progressed = True
            if not progressed:
                break
    else:
        candidates = [d for sc, _, d in scored if (sc > 0 or top_score <= 0) and d["order"] not in picked_orders]

    for d in candidates:
        tlen = len(d["text"])
        if picked and used + tlen > budget_chars:
            if budget_chars - used < 180:
                break
            continue
        snippet = d["text"][:budget_chars] if not picked and tlen > budget_chars else d["text"]
        picked.append({"chapter": d["chapter"], "chapter_title": d["chapter_title"], "order": d["order"], "text": snippet})
        picked_orders.add(d["order"])
        used += len(snippet)
        if used >= budget_chars:
            break

    # Restore chronological reading order for smooth LLM comprehension
    picked.sort(key=lambda x: x["order"])
    excerpts = [{"chapter": x["chapter"], "chapter_title": x["chapter_title"], "text": x["text"]} for x in picked]
    return {
        "novel_id": novel_id,
        "chapter_range": [s, e],
        "chars": used,
        "budget_chars": budget_chars,
        "is_full_act": False,
        "excerpts": excerpts,
    }


def get_chapter_grounding_for_turn(
    root: Path,
    session: dict[str, Any],
    recent_history: list[dict[str, Any]],
    user_input: str,
    *,
    ignore_last_user: bool = False,
) -> dict[str, Any] | None:
    """Resolve active act & retrieve on-demand chapter excerpts for `prepare_turn`."""
    sc = session.get("scenario")
    if not isinstance(sc, dict):
        return None
    level = normalize_grounding_level(session.get("chapter_grounding"))
    budget = GROUNDING_CHAR_BUDGETS.get(level, 0)
    if budget <= 0:
        return None

    novel_id = resolve_source_novel_id(root, sc, scenario_id=session.get("scenario_id"))
    if not novel_id:
        return None

    acts = sc.get("acts") or []
    cur_act = next((a for a in acts if a.get("status") == "active"), None)
    if not cur_act:
        return None
    ch_range = parse_act_chapter_range(cur_act)
    if not ch_range:
        return None

    # O(1) short-circuit: when the current act's briefing tag at the same level is already
    # cached in recent history's user api_content, skip disk reads & BM25 scoring entirely.
    act_id_key = str(cur_act.get("id") or cur_act.get("title") or "").strip()
    if act_id_key and recent_history:
        briefing_tag = f"[ACT_BRIEFING:{act_id_key}:{level}]"
        user_items = [m for m in recent_history if isinstance(m, dict) and m.get("role") == "user"]
        if ignore_last_user and user_items:
            user_items = user_items[:-1]
        for m in user_items:
            if briefing_tag in str(m.get("api_content") or ""):
                return {
                    "novel_id": novel_id,
                    "chapter_range": [ch_range[0], ch_range[1]],
                    "chars": 0,
                    "budget_chars": budget,
                    "is_full_act": (level == "full"),
                    "level": level,
                    "already_cached": True,
                    "excerpts": [],
                }

    # Build focused query from user input + last 2 dialogue turns + active act title/hints
    q_parts = [
        str(user_input or ""),
        *[str(m.get("content") or "")[-400:] for m in (recent_history or [])[-2:]],
        str(cur_act.get("title") or ""),
        str(cur_act.get("hints") or "")[:240],
    ]
    res = retrieve_chapter_excerpts(
        root=root,
        novel_id=novel_id,
        start_ch=ch_range[0],
        end_ch=ch_range[1],
        query_text="\n".join(q_parts),
        budget_chars=budget,
        prefer_full=(level == "full"),
    )
    if res:
        res["level"] = level
        res["act_id"] = cur_act.get("id")
        res["act_title"] = cur_act.get("title")
        try:
            from .direct_read import scan_foreshadowing_radar

            raw_ents = session.get("entities")
            ent_iter = raw_ents.values() if isinstance(raw_ents, dict) else (raw_ents if isinstance(raw_ents, list) else [])
            known = {
                str(e.get("name") or "").strip()
                for e in ent_iter
                if isinstance(e, dict) and e.get("name")
            }
            radar = scan_foreshadowing_radar(
                root, novel_id, ch_range[0], ch_range[1], known_names=known
            )
            if radar:
                res["foreshadowing_radar"] = radar
        except Exception:
            pass
    return res
