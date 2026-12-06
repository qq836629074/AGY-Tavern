"""API-driven one-click novel distillation engine (create 4-piece kit or incremental append)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Iterator

from .llm_api import stream_llm_events
from .models import normalize_character_card, normalize_lorebook, safe_id_path, slugify
from .novel import NovelWorkshop
from .session import TavernStore


def _loads_tolerant_json(candidate: str) -> Any:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
        return json.loads(repaired)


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
) -> tuple[str, str]:
    title = manifest["title"]
    novel_id = manifest["id"]
    targets = manifest.get("targets") or {}
    role_hint = player_role.strip() or "按原著最自然的主角身份（支持自由改写命运）"
    note_hint = f"\n额外要求：{extra_note.strip()}" if extra_note.strip() else ""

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
    )
    user_prompt = f"""请将《{title}》第 {start_ch}～{end_ch} 章蒸馏为 AGY-Tavern 四件套 JSON：
- 主角定位：{role_hint}{note_hint}
- 世界书规则：常驻核心规则设 `"constant": true`，人物/地点/体系词条的 `keys` 必须使用精准专有名词（2字以上防误触），每个主要角色写清当前阶段性格与关系。
- 剧本要求：将本次蒸馏区间第 {start_ch}～{end_ch} 章按剧情推进拆分为 3～6 个连续子章节区间分配给各 `acts`，首幕 `status` 为 `"active"`，其余为 `"pending"`，附带 3 个风格各异的 `initial_choices`（A/B/C）；每个 `act` 的 `id` 必须命名为 `"ch起始章_结束章"`（如 `"ch01_04"`），`title` 必须带 `"第X-Y章 · 幕标题"`（单章写 `"第X章 · 幕标题"`）。

必须严格遵循此 JSON 结构：
{{
  "world_name": "《{title}》· 世界副标题",
  "recommended_preset": "galgame_sweet 或 literary_immersion 或 trpg_adventure 或 arknights_story 之一",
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

    s_ch = max(1, int(start_ch))
    e_ch = max(s_ch, int(end_ch))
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
) -> dict[str, Any]:
    novel_id = manifest["id"]
    title = manifest["title"]
    targets = dict(manifest.get("targets") or {})
    world_id = targets.get("world_id") or f"{novel_id}_world"
    lore_id = targets.get("lorebook_id") or f"{novel_id}_lore"
    scen_id = targets.get("scenario_id") or f"{novel_id}_main"
    persona_id = f"{novel_id}_mc"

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
                        "order": int(raw_e.get("order", 100)),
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
            extra_sum = str(data.get("summary_append") or "").strip()
            if extra_sum:
                sc["summary"] = (str(sc.get("summary") or "") + "；" + extra_sum).strip("；")
            store._write_json(safe_id_path(store.scenarios_dir, scen_id, ".json"), sc)

        nw.mark_distilled(novel_id, f"{start_ch}-{end_ch}", world_id=world_id, scenario_id=scen_id, lorebook_id=lore_id)
        return {
            "mode": "append",
            "world_id": world_id,
            "lorebook_id": lore_id,
            "scenario_id": scen_id,
            "added_lore": added_lore,
            "added_acts": added_acts,
        }

    # Full 4-piece creation
    preset_id = str(data.get("recommended_preset") or "galgame_sweet").strip()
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
                "order": int(raw_e.get("order", 120 if is_const else 100)),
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

    scenario_obj = {
        "id": scen_id,
        "category": "原创小说",
        "order": 2,
        "name": str(sc_raw.get("name") or f"《{title}》主线（第{start_ch}～{end_ch}章）"),
        "world": world_label,
        "source_novel": novel_id,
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

    with store._store_lock():
        store._write_json(safe_id_path(store.chars_dir, world_id, ".json"), norm_card)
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
        store, manifest, slice_text, prep["start_ch"], prep["end_ch"], mode, player_role, extra_note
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
    distill_prof["max_tokens"] = max(8192, int(profile.get("max_tokens", 8192)))
    distill_prof["temperature"] = min(0.5, float(profile.get("temperature", 0.5)))
    distill_prof["timeout"] = max(180, int(profile.get("timeout", 180)))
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
    result = _apply_distilled_result(store, nw, manifest, parsed, prep["start_ch"], prep["end_ch"], mode)
    yield {"type": "done", "result": result}
