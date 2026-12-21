"""One-sentence AI IP Scenario & Character Card Generator (pure Python stdlib).

Generates playable AGY-Tavern scenarios (director card + acts + lorebook + persona)
or rich multi-greeting character cards in a single fast LLM call, with optional auto-start.
"""
from __future__ import annotations

import re
import time
from typing import Any

from .direct_read import _save_character_file, _save_lorebook_file, _save_persona_file
from .models import normalize_character_card, slugify


def _parse_json_lenient(raw_text: str) -> dict[str, Any]:
    from .novel_distill import _loads_tolerant_json

    cleaned = str(raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```\s*$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    candidate = cleaned[start : end + 1] if (start >= 0 and end > start) else cleaned
    parsed = _loads_tolerant_json(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("AI 返回格式不是合法 JSON 对象，请重试")
    return parsed


def _call_quick_llm(store: Any, sys_prompt: str, user_prompt: str, *, profile_id: str | None = None, max_tokens: int = 3600) -> dict[str, Any]:
    from .llm_api import LLMApiManager, stream_llm_completion

    api_mgr = LLMApiManager(store)
    profile = api_mgr.get_active_profile(profile_id or None)
    if not profile or not str(profile.get("model") or "").strip():
        raise ValueError("请先在「🔌 API 接入」配置可用的大模型与密钥")
    run_prof = dict(profile)
    user_max_tok = int(profile.get("max_tokens") or 0)
    run_prof["max_tokens"] = max(2400, user_max_tok if user_max_tok > 0 else max_tokens)
    run_prof["temperature"] = 0.72
    run_prof["timeout"] = max(60, min(int(profile.get("timeout") or 120), 120))
    raw_out = "".join(
        stream_llm_completion(
            run_prof,
            sys_prompt,
            [{"role": "user", "content": user_prompt}],
        )
    )
    if not raw_out.strip():
        raise RuntimeError("模型返回了空内容，请检查 API 配置或稍后重试")
    return _parse_json_lenient(raw_out)


def build_agy_quick_gen_prompt(kind: str, prompt_text: str, auto_start: bool = False) -> str:
    """Build a crisp ready-to-paste Antigravity prompt when user is in Antigravity mode."""
    idea = str(prompt_text or "").strip()
    if kind == "character":
        extra = "生成完毕后顺手帮我直接开启一局对话！" if auto_start else ""
        return (
            f"请帮我用一句话设定在 AGY-Tavern 里创建一张高质量角色卡：「{idea}」。\n"
            "要求：\n"
            "1. 在 `data/characters/` 写入规范的 V2 角色卡 JSON（包含还原度极高的性格底色、外貌描写、口癖台词示例 `mes_example`、1 条主开场白 `first_mes` + 2 条不同情境的备选开场白 `alternate_greetings`，以及 3 个有张力的 `initial_choices`）；\n"
            "2. 如涉及知名 IP 世界观或关键关系，可在卡内 `character_book` 附带 2~4 条关键词触发设定词条（勿设常驻以免浪费上下文）；\n"
            f"3. 写完即可在角色卡库刷新看到。{extra}"
        )
    extra = "生成完毕后顺手帮我直接以该剧本开局！" if auto_start else ""
    return (
        f"请帮我根据一句话脑洞在 AGY-Tavern 里创建一套可玩的主线剧本四件套：「{idea}」。\n"
        "要求：\n"
        "1. 在 `data/lorebooks/` 写入世界观总纲（1 条常驻总纲 + 3~5 条核心角色/势力关键词词条）；\n"
        "2. 在 `data/personas/` 写入贴合该世界线的主角人设卡；\n"
        "3. 在 `data/characters/` 写入对应的导演/世界卡（含沉浸式开场白与 3 个开局行动选项）；\n"
        "4. 在 `data/scenarios/` 写入 5~7 幕结构清晰的主线剧本（含各幕标题、目标、导演提示与 `recommended_char`/`recommended_persona`/`recommended_lorebooks`）；\n"
        f"5. 写完即可在剧本库直接开玩。{extra}"
    )


def generate_ip_scenario(
    store: Any,
    prompt_text: str,
    *,
    profile_id: str | None = None,
    auto_start: bool = False,
    source_novel_id: str | None = None,
) -> dict[str, Any]:
    """Generate a full playable IP Scenario bundle (scenario + director card + lorebook + persona)."""
    idea = str(prompt_text or "").strip()
    if not idea:
        raise ValueError("请输入你想玩的动漫、小说、游戏 IP 或原创剧本脑洞")

    sys_prompt = (
        "你是 AGY-Tavern 顶级交互式剧本架构师。用户会给你一句话（知名动漫/游戏/小说 IP 或原创脑洞），"
        "请你一次性输出一份结构紧凑、高还原度、立刻能开玩的主线剧本四件套 JSON。\n"
        "硬性规则：\n"
        "1. 紧扣原著或脑洞的标志性氛围、核心冲突与角色魅力，拒绝空洞大纲。\n"
        "2. 规划 5~6 幕节奏明快的章节（acts），每幕有清晰目标与导演提示。\n"
        "3. 只输出一个合法 JSON 对象，字符串内严禁出现未转义英文双引号 \"，台词请用中文引号 “”。"
    )
    user_prompt = (
        f"玩家想玩的题材/脑洞：{idea}\n\n"
        "请严格返回如下结构 JSON：\n"
        "{\n"
        '  "name": "剧本标题（10-22字，带鲜明IP或故事感）",\n'
        '  "world": "所属世界观/IP名",\n'
        '  "summary": "80-160字引人入胜的剧本简介",\n'
        '  "world_rules": "220-450字世界观铁律、时代背景、力量体系与叙事基调",\n'
        '  "protagonist": {"name": "主角名/代号", "description": "80-160字主角身份、初始能力与处境"},\n'
        '  "opening": "220-420字极富画面感的开局首幕正文，自然引出当下危机或奇遇",\n'
        '  "initial_choices": ["A. 选项1", "B. 选项2", "C. 选项3"],\n'
        '  "acts": [\n'
        '    {"id": "act1", "title": "第一幕 · 标题", "goal": "本幕核心目标", "hints": "本幕关键出场人物、伏笔与转折提示"}\n'
        "  ],\n"
        '  "lore_entries": [\n'
        '    {"comment": "重要角色或势力名", "keys": ["关键词1", "别名"], "content": "80-160字精准设定与性格底色"}\n'
        "  ],\n"
        '  "director_rules": ["2-3条贴合该世界线的导演风格准则"]\n'
        "}"
    )

    parsed = _call_quick_llm(store, sys_prompt, user_prompt, profile_id=profile_id, max_tokens=3800)

    sc_name = str(parsed.get("name") or f"《{idea[:18]}》主线剧本").strip()
    world_name = str(parsed.get("world") or idea[:20]).strip()
    summary = str(parsed.get("summary") or f"根据「{idea}」一键生成的互动主线剧本。").strip()
    world_rules = str(parsed.get("world_rules") or summary).strip()
    opening = str(parsed.get("opening") or f"你在「{world_name}」的世界中睁开双眼，一场命运的冒险正要拉开帷幕。").strip()
    raw_choices = parsed.get("initial_choices")
    choices = [str(c).strip() for c in raw_choices if str(c).strip()][:4] if isinstance(raw_choices, list) else []
    if not choices:
        choices = ["A. 立刻展开调查与行动", "B. 先观察周围局势与人物动向", "C. 顺着直觉做出大胆尝试"]

    raw_acts = parsed.get("acts") if isinstance(parsed.get("acts"), list) else []
    acts: list[dict[str, Any]] = []
    for idx, a in enumerate(raw_acts[:8]):
        if not isinstance(a, dict):
            continue
        acts.append(
            {
                "id": str(a.get("id") or f"act{idx + 1}").strip(),
                "title": str(a.get("title") or f"第{idx + 1}幕").strip(),
                "goal": str(a.get("goal") or "推进主线剧情").strip(),
                "hints": str(a.get("hints") or "").strip(),
            }
        )
    if not acts:
        acts = [
            {"id": "act1", "title": "第一幕 · 序章启程", "goal": "熟悉局势并卷入主线核心事件", "hints": ""},
            {"id": "act2", "title": "第二幕 · 暗流涌动", "goal": "结识关键同伴并追查背后真相", "hints": ""},
            {"id": "act3", "title": "第三幕 · 命运交锋", "goal": "直面高潮抉择并改写世界线", "hints": ""},
        ]

    suffix = str(int(time.time()))[-4:]
    base_slug = slugify(f"ai_{world_name}_{suffix}")
    lore_id = f"{base_slug}_lore"
    char_id = f"{base_slug}_world"
    persona_id = f"{base_slug}_mc"
    scen_id = f"{base_slug}_sc"

    # 1. Lorebook (1 constant world overview + keyword-triggered entries for 97%+ prefix cache)
    lore_entries: list[dict[str, Any]] = [
        {
            "uid": 1,
            "comment": f"《{world_name}》世界观总纲（常驻）",
            "keys": [world_name],
            "content": world_rules,
            "constant": True,
            "enabled": True,
            "order": 100,
        }
    ]
    raw_lore = parsed.get("lore_entries") if isinstance(parsed.get("lore_entries"), list) else []
    for idx, le in enumerate(raw_lore[:8], start=2):
        if not isinstance(le, dict):
            continue
        cm = str(le.get("comment") or "").strip()
        ct = str(le.get("content") or "").strip()
        if not cm or not ct:
            continue
        ks = le.get("keys")
        if isinstance(ks, list):
            keys = [str(k).strip() for k in ks if str(k).strip()]
        else:
            keys = [cm]
        lore_entries.append(
            {
                "uid": idx,
                "comment": cm,
                "keys": keys or [cm],
                "content": ct,
                "constant": False,
                "enabled": True,
                "order": 85,
            }
        )
    lorebook = {
        "id": lore_id,
        "name": f"✨ 《{world_name}》AI 世界书",
        "description": f"由一句话提示「{idea[:40]}」自动生成",
        "entries": lore_entries,
    }
    _save_lorebook_file(store, lorebook)

    # 2. Protagonist Persona
    prot = parsed.get("protagonist") if isinstance(parsed.get("protagonist"), dict) else {}
    persona_name = str(prot.get("name") or f"《{world_name}》主角").strip()
    persona_desc = str(prot.get("description") or f"身处《{world_name}》世界线的核心主角。").strip()
    persona_obj = {
        "id": persona_id,
        "name": persona_name,
        "world": world_name,
        "description": persona_desc,
        "default_lorebooks": [lore_id],
        "tags": ["AI生成", world_name],
    }
    _save_persona_file(store, persona_obj)

    # 3. Director World Card
    char_card = normalize_character_card(
        {
            "name": f"《{world_name}》· 导演世界卡",
            "description": world_rules,
            "personality": f"忠实还原《{world_name}》的世界观质感与核心群像性格。",
            "scenario": summary,
            "first_mes": opening,
            "alternate_greetings": [],
            "tags": ["世界卡", "AI生成", world_name],
            "initial_choices": choices,
        },
        card_id=char_id,
    )
    _save_character_file(store, char_card)

    # 4. Scenario
    raw_rules = parsed.get("director_rules") if isinstance(parsed.get("director_rules"), list) else []
    d_rules = [str(r).strip() for r in raw_rules if str(r).strip()][:5] or [
        "严格遵循当前分幕节奏推进剧情，同时允许玩家自由破局引发蝴蝶效应。",
        "首次登场的重要角色自动收录进人物图鉴并保持原著口癖与性格底色。",
    ]
    from .codex_schema import detect_genre_id

    detected_genre = detect_genre_id(character=char_card, scenario={"name": sc_name, "world": world_name, "summary": summary})
    neutral_preset = "galgame_sweet"
    if detected_genre == "arknights" and (store.presets_dir / "arknights_story.json").exists():
        neutral_preset = "arknights_story"
    elif not (store.presets_dir / f"{neutral_preset}.json").exists():
        neutral_preset = "literary_immersion"

    scenario_obj = {
        "id": scen_id,
        "name": sc_name,
        "world": world_name,
        "category": "AI主线",
        "summary": summary,
        "description": summary,
        "recommended_char": char_id,
        "recommended_persona": persona_id,
        "recommended_preset": neutral_preset,
        "recommended_lorebooks": [lore_id],
        "opening": opening,
        "initial_choices": choices,
        "acts": acts,
        "director_rules": d_rules,
    }
    clean_nid = str(source_novel_id or "").strip()
    if clean_nid:
        scenario_obj["source_novel_id"] = clean_nid
        scenario_obj["source_novel"] = clean_nid
        scenario_obj["workshop_prefetch_enabled"] = True
    saved_sc = store.save_scenario(scenario_obj)
    scen_id = saved_sc["id"]

    session_id = None
    if auto_start:
        cfg = store.get_config()
        start_persona = persona_id
        start_preset = neutral_preset
        if detected_genre != "arknights":
            if start_persona == "doctor" or (not start_persona and cfg.get("active_persona") == "doctor"):
                start_persona = "default_user"
            if start_preset == "arknights_story" or (not start_preset and cfg.get("default_preset") == "arknights_story"):
                start_preset = "galgame_sweet"
        started = store.start_session(scenario_id=scen_id, persona_id=start_persona, preset_id=start_preset)
        session_id = started.get("session_id") or started.get("id")

    return {
        "ok": True,
        "kind": "scenario",
        "scenario_id": scen_id,
        "scenario_name": sc_name,
        "character_id": char_id,
        "lorebook_id": lore_id,
        "persona_id": persona_id,
        "acts_count": len(acts),
        "session_id": session_id,
    }


def generate_ip_character(
    store: Any,
    prompt_text: str,
    *,
    profile_id: str | None = None,
    auto_start: bool = False,
) -> dict[str, Any]:
    """Generate a rich playable character card (with 3 total greetings & optional embedded lore)."""
    idea = str(prompt_text or "").strip()
    if not idea:
        raise ValueError("请输入你想生成的知名角色名或原创人设脑洞")

    sys_prompt = (
        "你是 AGY-Tavern 顶级角色卡写手。用户会给你一句话（知名动漫/游戏/小说角色或原创角色设定），"
        "请你输出一张活人感拉满、高还原度、附带 3 条不同情境开场白的角色卡 JSON。\n"
        "硬性规则：\n"
        "1. 精准抓住角色的标志性外貌、性格反差、说话口癖与核心羁绊，杜绝千篇一律的模板词。\n"
        "2. 提供 1 条主开场白 `first_mes` + 2 条截然不同情境的备选开场白 `alternate_greetings`，每条 180~360 字。\n"
        "3. 只输出一个合法 JSON 对象，字符串内严禁出现未转义英文双引号 \"，台词请用中文引号 “”。"
    )
    user_prompt = (
        f"玩家想生成的角色：{idea}\n\n"
        "请严格返回如下结构 JSON：\n"
        "{\n"
        '  "name": "角色名称",\n'
        '  "tags": ["作品或题材标签", "性格标签1", "性格标签2"],\n'
        '  "personality": "30-80字精准性格关键词与核心反差",\n'
        '  "description": "220-450字完整外貌、背景故事、行为习惯与说话风格",\n'
        '  "scenario": "60-140字与主角的初始关系与相处舞台",\n'
        '  "mes_example": "2-3句极具辨识度的角色原声口癖台词示例",\n'
        '  "first_mes": "180-360字主开场白（经典初次邂逅或高光瞬间）",\n'
        '  "alternate_greetings": ["180-340字备选开场白2（轻松日常/反差萌情境）", "180-340字备选开场白3（危机并肩/深夜独处情境）"],\n'
        '  "initial_choices": ["A. 互动选项1", "B. 互动选项2", "C. 互动选项3"],\n'
        '  "lore_entries": [\n'
        '    {"comment": "角色专属背景/道具/关系词条", "keys": ["关键词"], "content": "80-150字补充设定"}\n'
        "  ]\n"
        "}"
    )

    parsed = _call_quick_llm(store, sys_prompt, user_prompt, profile_id=profile_id, max_tokens=3600)

    c_name = str(parsed.get("name") or idea[:18]).strip()
    tags = [str(t).strip() for t in (parsed.get("tags") or []) if str(t).strip()][:6]
    if "AI生成" not in tags:
        tags.append("AI生成")
    alt_raw = parsed.get("alternate_greetings")
    alt_greetings = [str(g).strip() for g in alt_raw if str(g).strip()][:3] if isinstance(alt_raw, list) else []
    raw_choices = parsed.get("initial_choices")
    choices = [str(c).strip() for c in raw_choices if str(c).strip()][:4] if isinstance(raw_choices, list) else []

    embedded_entries: list[dict[str, Any]] = []
    raw_lore = parsed.get("lore_entries") if isinstance(parsed.get("lore_entries"), list) else []
    for idx, le in enumerate(raw_lore[:5], start=1):
        if not isinstance(le, dict):
            continue
        cm = str(le.get("comment") or "").strip()
        ct = str(le.get("content") or "").strip()
        if not cm or not ct:
            continue
        ks = le.get("keys")
        keys = [str(k).strip() for k in ks if str(k).strip()] if isinstance(ks, list) else [cm]
        embedded_entries.append(
            {
                "uid": idx,
                "comment": cm,
                "keys": keys or [cm],
                "content": ct,
                "constant": False,
                "enabled": True,
                "order": 85,
            }
        )

    suffix = str(int(time.time()))[-4:]
    char_id = slugify(f"ai_{c_name}_{suffix}")
    card_payload: dict[str, Any] = {
        "name": c_name,
        "description": str(parsed.get("description") or f"根据「{idea}」生成的专属角色卡。").strip(),
        "personality": str(parsed.get("personality") or "鲜明立体、富有活人感").strip(),
        "scenario": str(parsed.get("scenario") or "").strip(),
        "first_mes": str(parsed.get("first_mes") or f"「你好呀，终于等到你了。」{c_name}抬起头望向你。").strip(),
        "alternate_greetings": alt_greetings,
        "mes_example": str(parsed.get("mes_example") or "").strip(),
        "tags": tags,
        "initial_choices": choices,
    }
    if embedded_entries:
        card_payload["character_book"] = {
            "name": f"{c_name} · 专属设定书",
            "entries": embedded_entries,
        }

    card = normalize_character_card(card_payload, card_id=char_id)
    _save_character_file(store, card)

    session_id = None
    if auto_start:
        from .codex_schema import detect_genre_id

        char_genre = detect_genre_id(character=card)
        cfg = store.get_config()
        start_persona = None
        start_preset = None
        if char_genre != "arknights":
            if cfg.get("active_persona") == "doctor":
                start_persona = "default_user"
            if cfg.get("default_preset") == "arknights_story":
                start_preset = "galgame_sweet"
        started = store.start_session(char_id=char_id, persona_id=start_persona, preset_id=start_preset)
        session_id = started.get("session_id") or started.get("id")

    return {
        "ok": True,
        "kind": "character",
        "character_id": char_id,
        "character_name": c_name,
        "greetings_count": 1 + len(alt_greetings),
        "session_id": session_id,
    }
