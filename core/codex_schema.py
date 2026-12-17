"""World-adaptive Codex Schema engine: auto-matches Player/Character/Companion/Offspring labels to any genre."""

from __future__ import annotations

import copy
from typing import Any


GENRE_SCHEMAS: dict[str, dict[str, Any]] = {
    "arknights": {
        "id": "arknights",
        "label": "明日方舟 · 泰拉战纪",
        "player": {
            "name": "代号 / 姓名",
            "title": "职务 / 称号",
            "trait_a": "种族",
            "faction": "所属阵营",
            "status": "当前状态",
            "location": "所在区域",
            "appearance": "外貌与履历简介",
            "abilities_title": "⚡ 战术与能力信息",
            "items_title": "🎒 随身装备与物品",
        },
        "entity": {
            "role": "身份 / 阵营",
            "trait_a": "种族",
            "attitude": "当前态度",
            "status": "最新动向",
            "summary": "外貌与性格印象",
            "sec2_title": "⚔️ 战斗信息",
            "sec2_class": "职业定位",
            "sec2_power": "战力评级",
            "sec2_skills": "源石技艺 / 武器",
            "sec2_condition": "健康 / 感染状态",
            "events_title": "📖 经历事件",
            "relations_title": "💞 角色关系",
            "items_title": "🎒 随身装备与信物",
        },
        "offspring": {
            "sec2_title": "🧬 血脉天赋与战斗潜力",
            "talent_label": "继承血脉 / 天赋",
            "stage_label": "成长阶段",
        },
        "prompt_hint": "本世界为【明日方舟·泰拉】风格：trait填种族，战斗信息填干员定位/战力/源石技艺与武器。",
    },
    "urban": {
        "id": "urban",
        "label": "现代都市 · 日常 / 职场 / 悬疑",
        "player": {
            "name": "姓名",
            "title": "职业 / 身份",
            "trait_a": "年龄 / 背景",
            "faction": "单位 / 圈层",
            "status": "身心状态",
            "location": "当前地点",
            "appearance": "外貌、气质与背景简介",
            "abilities_title": "✨ 专长与技能",
            "items_title": "👜 随身物品与资产",
        },
        "entity": {
            "role": "职业 / 社会身份",
            "trait_a": "年龄 / 出身背景",
            "attitude": "对主角态度",
            "status": "近期动向",
            "summary": "外貌、气质与性格印象",
            "sec2_title": "✨ 专长与社会背景",
            "sec2_class": "擅长领域 / 行业",
            "sec2_power": "社会影响力 / 资源",
            "sec2_skills": "拿手技能 / 隐藏底牌",
            "sec2_condition": "近况 / 精神状态",
            "events_title": "📖 共同经历与交集",
            "relations_title": "💞 感情与人际关系",
            "items_title": "👜 随身物品与赠礼",
        },
        "offspring": {
            "sec2_title": "🌟 天赋特长与成长方向",
            "talent_label": "继承特长 / 性格闪光点",
            "stage_label": "年龄阶段",
        },
        "prompt_hint": "本世界为【现代都市】风格：严禁出现种族/战力/源石技艺等奇幻词！基本信息填年龄/职业/圈层，第二区块填职业专长、社会资源与技能。",
    },
    "xianxia": {
        "id": "xianxia",
        "label": "修仙玄幻 · 仙侠武侠",
        "player": {
            "name": "姓名 / 道号",
            "title": "境界 / 身份",
            "trait_a": "灵根 / 体质",
            "faction": "宗门 / 势力",
            "status": "气血 / 心境",
            "location": "所在地域",
            "appearance": "相貌风骨与出身",
            "abilities_title": "☯️ 功法、神通与天赋",
            "items_title": "🎒 储物袋与法宝",
        },
        "entity": {
            "role": "宗门 / 江湖身份",
            "trait_a": "灵根 / 血脉体质",
            "attitude": "态度与因果",
            "status": "当前行踪",
            "summary": "容貌气质与心性",
            "sec2_title": "⚔️ 修为与战力信息",
            "sec2_class": "修炼体系 / 境界",
            "sec2_power": "同阶战力评估",
            "sec2_skills": "主修功法 / 本命法宝",
            "sec2_condition": "气血 / 伤势状态",
            "events_title": "📖 因果与经历事件",
            "relations_title": "💞 道侣 / 羁绊关系",
            "items_title": "🎒 法宝、灵丹与信物",
        },
        "offspring": {
            "sec2_title": "🧬 灵根资质与血脉传承",
            "talent_label": "先天灵根 / 体质",
            "stage_label": "成长阶段",
        },
        "prompt_hint": "本世界为【修仙/玄幻/武侠】风格：trait填灵根/体质/出身，战斗信息填境界修为、功法神通与法宝。",
    },
    "fantasy": {
        "id": "fantasy",
        "label": "西幻异世界 · 剑与魔法",
        "player": {
            "name": "姓名",
            "title": "职业 / 称号",
            "trait_a": "种族",
            "faction": "公会 / 阵营",
            "status": "当前状态",
            "location": "所在地区",
            "appearance": "外貌与冒险背景",
            "abilities_title": "✨ 技能、魔法与天赋",
            "items_title": "🎒 装备与行囊",
        },
        "entity": {
            "role": "阵营 / 身份",
            "trait_a": "种族",
            "attitude": "当前态度",
            "status": "最新动向",
            "summary": "外貌与性格印象",
            "sec2_title": "⚔️ 战斗与魔法信息",
            "sec2_class": "职业 / 阶位",
            "sec2_power": "冒险者等级 / 威胁度",
            "sec2_skills": "擅长魔法 / 武技装备",
            "sec2_condition": "生命 / 状态",
            "events_title": "📖 冒险经历事件",
            "relations_title": "💞 羁绊与人际关系",
            "items_title": "🎒 装备与纪念品",
        },
        "offspring": {
            "sec2_title": "🧬 血脉与魔力资质",
            "talent_label": "继承血脉 / 魔力亲和",
            "stage_label": "成长阶段",
        },
        "prompt_hint": "本世界为【奇幻异世界】风格：trait填种族，战斗信息填职业阶位、魔法与武技装备。",
    },
    "scifi": {
        "id": "scifi",
        "label": "科幻星际 · 赛博废土",
        "player": {
            "name": "代号 / 姓名",
            "title": "职级 / 身份",
            "trait_a": "基因 / 义体规格",
            "faction": "所属公司 / 舰队",
            "status": "生理 / 同步状态",
            "location": "所在扇区",
            "appearance": "外貌特征与档案",
            "abilities_title": "⚡ 义体专长与权限",
            "items_title": "🎒 随身武装与数据芯片",
        },
        "entity": {
            "role": "组织 / 职能身份",
            "trait_a": "改造 / 出身",
            "attitude": "当前立场",
            "status": "实时动向",
            "summary": "外貌与行为特征",
            "sec2_title": "🔫 武装与义体信息",
            "sec2_class": "战术定位",
            "sec2_power": "威胁评级",
            "sec2_skills": "核心武装 / 义体与黑客能力",
            "sec2_condition": "生命体征",
            "events_title": "📖 行动记录",
            "relations_title": "💞 信任与关系网",
            "items_title": "🎒 随身装备与芯片",
        },
        "offspring": {
            "sec2_title": "🧬 基因潜能与成长方向",
            "talent_label": "遗传潜能 / 神经亲和",
            "stage_label": "成长阶段",
        },
        "prompt_hint": "本世界为【科幻/赛博】风格：trait填义体/基因背景，第二区块填武装、义体与技术专长。",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def detect_genre_id(
    character: dict[str, Any] | None = None,
    scenario: dict[str, Any] | None = None,
    persona: dict[str, Any] | None = None,
    preset: dict[str, Any] | None = None,
    lorebooks: list[dict[str, Any]] | None = None,
) -> str:
    """Automatically infer the best-fitting Codex genre template from active session metadata."""
    # 1. Explicit genre/schema id declared on scenario or character wins immediately
    # (Do not let a global persona override the world's genre when scenario/character is present.)
    explicit_objs = (scenario, character) if (scenario or character) else (persona,)
    for obj in explicit_objs:
        if isinstance(obj, dict):
            g = obj.get("genre") or (obj.get("codex_schema") or {}).get("id")
            if isinstance(g, str) and g in GENRE_SCHEMAS:
                return g

    # 2. Keyword scoring across world tags, names, descriptions, preset (exclude global persona to avoid genre bleed)
    blob_parts: list[str] = []
    for obj in (scenario, character, preset):
        if isinstance(obj, dict):
            for k in ("id", "name", "world", "summary", "description", "scenario"):
                val = obj.get(k)
                if val:
                    blob_parts.append(str(val))
            tags = obj.get("tags") or []
            if tags:
                blob_parts.append(" ".join(str(t) for t in tags))
    for b in lorebooks or []:
        if isinstance(b, dict):
            blob_parts.append(str(b.get("id", "")) + " " + str(b.get("name", "")))
    blob = " ".join(blob_parts).lower()

    if any(k in blob for k in ("arknights", "明日方舟", "泰拉", "罗德岛", "源石技艺", "矿石病", "切尔诺伯格", "伦蒂尼姆")):
        return "arknights"
    if any(k in blob for k in ("修仙", "仙侠", "修真", "玄幻", "宗门", "筑基", "金丹", "灵气", "武侠", "江湖", "丹田", "渡劫")):
        return "xianxia"
    if any(k in blob for k in ("赛博", "cyberpunk", "星际", "科幻", "义体", "机甲", "太空", "废土", "殖民星")):
        return "scifi"
    if any(k in blob for k in ("西幻", "魔法", "剑与魔法", "冒险者公会", "地牢", "龙与地下城", "异世界", "精灵", "魔王", "trpg_adventure")):
        return "fantasy"
    if any(k in blob for k in ("都市", "现代", "校园", "职场", "恋爱", "galgame", "雾港", "书馆", "咖啡", "日常", "商战", "豪门", "刑侦", "侦探")):
        return "urban"
    return "urban"


def resolve_codex_schema(
    session: dict[str, Any] | None = None,
    character: dict[str, Any] | None = None,
    scenario: dict[str, Any] | None = None,
    persona: dict[str, Any] | None = None,
    preset: dict[str, Any] | None = None,
    lorebooks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the active merged Codex Schema for this session (supports full auto-detect + custom overrides)."""
    explicit_override: dict[str, Any] = {}
    if isinstance(session, dict) and isinstance(session.get("codex_schema"), dict):
        explicit_override = session["codex_schema"]
    elif isinstance(scenario, dict) and isinstance(scenario.get("codex_schema"), dict):
        explicit_override = scenario["codex_schema"]
    elif isinstance(character, dict) and isinstance(character.get("codex_schema"), dict):
        explicit_override = character["codex_schema"]

    genre_id = (
        (session.get("codex_genre") if isinstance(session, dict) else None)
        or explicit_override.get("id")
        or detect_genre_id(character=character, scenario=scenario, persona=persona, preset=preset, lorebooks=lorebooks)
    )
    if genre_id not in GENRE_SCHEMAS:
        genre_id = "urban"
    base = GENRE_SCHEMAS[genre_id]
    return _deep_merge(base, explicit_override) if explicit_override else copy.deepcopy(base)


def list_genre_presets() -> list[dict[str, str]]:
    return [{"id": k, "label": v["label"]} for k, v in GENRE_SCHEMAS.items()]
