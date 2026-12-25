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


# ---------------------------------------------------------------------------
# Data-driven customizable Codex Templates (stored in data/codex_templates.json)
# ---------------------------------------------------------------------------

import json
import os
from pathlib import Path

CODEX_TEMPLATES_REL = "data/codex_templates.json"
VALID_SECTION_TYPES: tuple[str, ...] = ("kv_slots", "tags", "textarea")

DEFAULT_CODEX_BLOCKS: list[dict[str, Any]] = [
    {"id": "basic", "label": "📋 基本信息", "enabled": True},
    {"id": "combat", "label": "⚔️ 战斗 / 专长信息", "enabled": True},
    {"id": "events", "label": "📖 经历事件", "enabled": True},
    {"id": "relations", "label": "💞 角色关系", "enabled": True},
    {"id": "items", "label": "🎒 随身物品", "enabled": True},
]

BUILTIN_CODEX_TEMPLATES: dict[str, dict[str, Any]] = {
    "general_trpg": {
        "id": "general_trpg",
        "name": "🎲 通用跑团",
        "blocks": copy.deepcopy(DEFAULT_CODEX_BLOCKS),
        "custom_sections": [
            {
                "id": "notes",
                "title": "📝 备注与线索",
                "type": "textarea",
                "enabled": True,
                "slots": [],
                "ai_sync": False,
            }
        ],
    },
    "western_rpg": {
        "id": "western_rpg",
        "name": "⚔️ 西幻 RPG 装备栏",
        "blocks": copy.deepcopy(DEFAULT_CODEX_BLOCKS),
        "custom_sections": [
            {
                "id": "equip_slots",
                "title": "🛡️ 装备槽位",
                "type": "kv_slots",
                "enabled": True,
                "slots": ["主手", "副手", "护甲", "饰品", "魔导具"],
                "ai_sync": True,
            },
            {
                "id": "skills_titles",
                "title": "✨ 技能与称号",
                "type": "tags",
                "enabled": True,
                "slots": [],
                "ai_sync": True,
            },
            {
                "id": "guild_notes",
                "title": "📜 冒险备注",
                "type": "textarea",
                "enabled": True,
                "slots": [],
                "ai_sync": False,
            },
        ],
    },
    "xianxia_cultivation": {
        "id": "xianxia_cultivation",
        "name": "☯️ 修仙功法与法宝",
        "blocks": copy.deepcopy(DEFAULT_CODEX_BLOCKS),
        "custom_sections": [
            {
                "id": "artifacts_slots",
                "title": "🗡️ 本命法宝与灵器",
                "type": "kv_slots",
                "enabled": True,
                "slots": ["本命法宝", "护身灵宝", "丹药储备", "洞府/灵脉"],
                "ai_sync": True,
            },
            {
                "id": "techniques_titles",
                "title": "📿 主修功法与道号",
                "type": "tags",
                "enabled": True,
                "slots": [],
                "ai_sync": True,
            },
            {
                "id": "karma_notes",
                "title": "🔮 因果与心境备注",
                "type": "textarea",
                "enabled": True,
                "slots": [],
                "ai_sync": False,
            },
        ],
    },
}


def normalize_codex_template(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    tid = str(src.get("id") or "custom").strip() or "custom"
    name = str(src.get("name") or tid).strip() or tid

    default_by_id = {b["id"]: b for b in DEFAULT_CODEX_BLOCKS}
    raw_blocks = src.get("blocks") if isinstance(src.get("blocks"), list) else []
    blocks: list[dict[str, Any]] = []
    seen_bids: set[str] = set()
    for b in raw_blocks:
        if not isinstance(b, dict):
            continue
        bid = str(b.get("id") or "").strip()
        if bid not in default_by_id or bid in seen_bids:
            continue
        seen_bids.add(bid)
        blocks.append(
            {
                "id": bid,
                "label": str(b.get("label") or default_by_id[bid]["label"]).strip(),
                "enabled": bool(b.get("enabled", True)),
            }
        )
    for d in DEFAULT_CODEX_BLOCKS:
        if d["id"] not in seen_bids:
            blocks.append(copy.deepcopy(d))

    raw_sections = src.get("custom_sections") if isinstance(src.get("custom_sections"), list) else []
    custom_sections: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for i, sec in enumerate(raw_sections):
        if not isinstance(sec, dict):
            continue
        sec_id = str(sec.get("id") or f"sec_{i + 1}").strip()
        if not sec_id or sec_id in seen_sids:
            sec_id = f"sec_{i + 1}"
        seen_sids.add(sec_id)
        stype = str(sec.get("type") or "textarea").strip().lower()
        if stype not in VALID_SECTION_TYPES:
            stype = "textarea"
        raw_slots = sec.get("slots")
        if isinstance(raw_slots, str):
            slots = [x.strip() for x in raw_slots.replace("，", ",").replace("、", ",").split(",") if x.strip()]
        elif isinstance(raw_slots, list):
            slots = [str(x).strip() for x in raw_slots if str(x).strip()]
        else:
            slots = []
        custom_sections.append(
            {
                "id": sec_id,
                "title": str(sec.get("title") or sec_id).strip(),
                "type": stype,
                "enabled": bool(sec.get("enabled", True)),
                "slots": list(dict.fromkeys(slots))[:20],
                "ai_sync": bool(sec.get("ai_sync", False)),
            }
        )

    return {
        "id": tid,
        "name": name,
        "blocks": blocks,
        "custom_sections": custom_sections,
    }


def normalize_custom_sections_values(raw: Any) -> dict[str, Any]:
    """Normalize an entity's `custom_sections` value dictionary safely."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        key = str(k or "").strip()
        if not key:
            continue
        if isinstance(v, dict):
            out[key] = {str(sk).strip(): str(sv or "").strip() for sk, sv in v.items() if str(sk).strip()}
        elif isinstance(v, list):
            out[key] = list(dict.fromkeys(str(item).strip() for item in v if str(item).strip()))
        elif v is None:
            continue
        else:
            out[key] = str(v)
    return out


def merge_custom_sections_values(existing: Any, incoming: Any, template: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge incoming custom_sections values (by section id or title) into existing values."""
    base = normalize_custom_sections_values(existing)
    if not isinstance(incoming, dict):
        return base
    sec_by_id: dict[str, dict[str, Any]] = {}
    sec_by_title: dict[str, dict[str, Any]] = {}
    if isinstance(template, dict):
        for s in template.get("custom_sections") or []:
            if isinstance(s, dict) and s.get("id"):
                sec_by_id[str(s["id"])] = s
                if s.get("title"):
                    sec_by_title[str(s["title"]).strip().lower()] = s
    for raw_k, raw_v in incoming.items():
        k = str(raw_k or "").strip()
        if not k:
            continue
        sec_meta = sec_by_id.get(k) or sec_by_title.get(k.lower())
        target_key = str(sec_meta["id"]) if sec_meta else k
        if isinstance(raw_v, dict):
            cur = base.get(target_key) if isinstance(base.get(target_key), dict) else {}
            merged = dict(cur)
            for sk, sv in raw_v.items():
                sk_s = str(sk).strip()
                if sk_s:
                    merged[sk_s] = str(sv or "").strip()
            base[target_key] = merged
        elif isinstance(raw_v, list):
            cur_list = base.get(target_key) if isinstance(base.get(target_key), list) else []
            items = [str(x).strip() for x in raw_v if str(x).strip()]
            base[target_key] = list(dict.fromkeys(cur_list + items))
        elif raw_v is not None:
            base[target_key] = str(raw_v).strip()
    return base


def _default_codex_templates_config() -> dict[str, Any]:
    return {
        "version": 1,
        "active_template_id": "general_trpg",
        "templates": {k: copy.deepcopy(v) for k, v in BUILTIN_CODEX_TEMPLATES.items()},
        "session_overrides": {},
    }


def load_codex_templates_config(root: Path) -> dict[str, Any]:
    path = Path(root).resolve() / CODEX_TEMPLATES_REL
    cfg = _default_codex_templates_config()
    if not path.is_file():
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return cfg
    if not isinstance(raw, dict):
        return cfg
    active_id = str(raw.get("active_template_id") or "general_trpg").strip() or "general_trpg"
    templates: dict[str, dict[str, Any]] = {k: copy.deepcopy(v) for k, v in BUILTIN_CODEX_TEMPLATES.items()}
    if isinstance(raw.get("templates"), dict):
        for tk, tv in raw["templates"].items():
            if isinstance(tv, dict):
                norm = normalize_codex_template({**tv, "id": tv.get("id") or tk})
                templates[norm["id"]] = norm
    if active_id not in templates:
        active_id = "general_trpg"
    overrides: dict[str, dict[str, Any]] = {}
    if isinstance(raw.get("session_overrides"), dict):
        for sid, ov in raw["session_overrides"].items():
            sid_s = str(sid or "").strip()
            if sid_s and isinstance(ov, dict):
                overrides[sid_s] = normalize_codex_template(ov)
    return {
        "version": 1,
        "active_template_id": active_id,
        "templates": templates,
        "session_overrides": overrides,
    }


def save_codex_templates_config(root: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    path = Path(root).resolve() / CODEX_TEMPLATES_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "version": 1,
        "active_template_id": str(cfg.get("active_template_id") or "general_trpg").strip() or "general_trpg",
        "templates": {},
        "session_overrides": {},
    }
    for tk, tv in (cfg.get("templates") or {}).items():
        if isinstance(tv, dict):
            norm = normalize_codex_template({**tv, "id": tv.get("id") or tk})
            clean["templates"][norm["id"]] = norm
    for k, v in BUILTIN_CODEX_TEMPLATES.items():
        clean["templates"].setdefault(k, copy.deepcopy(v))
    for sid, ov in (cfg.get("session_overrides") or {}).items():
        sid_s = str(sid or "").strip()
        if sid_s and isinstance(ov, dict):
            clean["session_overrides"][sid_s] = normalize_codex_template(ov)
    if clean["active_template_id"] not in clean["templates"]:
        clean["active_template_id"] = "general_trpg"
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return clean


def resolve_active_codex_template(root: Path, session_id: str | None = None) -> dict[str, Any]:
    cfg = load_codex_templates_config(root)
    sid = str(session_id or "").strip()
    if sid and sid in cfg["session_overrides"]:
        return copy.deepcopy(cfg["session_overrides"][sid])
    active_id = cfg.get("active_template_id") or "general_trpg"
    tpl = cfg["templates"].get(active_id) or BUILTIN_CODEX_TEMPLATES["general_trpg"]
    return copy.deepcopy(tpl)


def format_custom_sections_prompt_hint(template: dict[str, Any] | None) -> str:
    """Return a compact 1-line hint telling the extractor which custom codex sections may be updated."""
    if not isinstance(template, dict):
        return ""
    sync_secs = [
        s
        for s in (template.get("custom_sections") or [])
        if isinstance(s, dict) and s.get("enabled", True) and s.get("ai_sync", False) and s.get("id")
    ]
    if not sync_secs:
        return ""
    parts = [f"{s['id']}({s.get('title') or s['id']})" for s in sync_secs[:6]]
    return (
        '可选字段 entity_custom_sections: {"角色名":{"栏目id": 值}}（如装备槽/标签/备注有实质变动时更新，无变动省略；'
        f"可同步栏目：{'、'.join(parts)}）。"
    )

