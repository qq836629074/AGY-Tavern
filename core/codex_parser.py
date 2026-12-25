"""Unified Pro Codex Parser & Merger for all 4 bars: Player, Character, Companion, and Offspring.

Key guarantees:
1. Whitelist `key=value` parsing (ASCII `=` only) -> NEVER mis-splits on Chinese colons `：` inside prose!
2. Identity resolution & true-name merging (`原称=旧称呼` or alias lookup) -> zero duplicate cards when a mystery NPC reveals their real name!
3. Non-destructive incremental merging -> skills, items, relations, aliases, and events accumulate cleanly without overwriting prior facts!
4. Blank placeholder hygiene -> never forces noisy "未知" / "待观察" when a detail hasn't been revealed in-story yet!
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from .models import slugify

_PAREN_SEGMENT_RE = re.compile(r"[（(]([^（）()]+)[）)]")
_DEFAULT_CHARS_DIR = Path(__file__).resolve().parent.parent / "data" / "characters"
_DEFAULT_AVATARS_DIR = Path(__file__).resolve().parent.parent / "data" / "avatars"

PLACEHOLDERS = {"", "未知", "待观察", "待探明", "暂无", "无", "—", "-"}

# Whitelist keys for `key=value` tagged segments (ASCII `=` only to avoid splitting dialogue containing `：`)
TAG_KEY_MAP: dict[str, str] = {
    "姓名": "name", "名字": "name", "名称": "name",
    "原称": "rename_from", "原名": "rename_from", "更名自": "rename_from", "曾用名": "rename_from",
    "别名": "aliases", "外号": "aliases",
    "身份": "role", "阵营": "role", "职业": "role",
    "背景": "race", "年龄": "race", "种族": "race", "出身": "race", "灵根": "race", "体质": "race",
    "外貌": "summary", "性格": "summary", "印象": "summary", "简介": "summary",
    "态度": "attitude",
    "动向": "status", "近况": "status", "状态": "status",
    "好感": "affection", "好感度": "affection",
    "定位": "combat_class", "领域": "combat_class", "境界": "combat_class",
    "评级": "combat_power", "战力": "combat_power", "影响力": "combat_power",
    "技能": "combat_skills", "专长": "combat_skills", "战斗": "combat_skills", "武装": "combat_skills", "功法": "combat_skills",
    "健康": "combat_condition", "体征": "combat_condition",
    "事件": "events", "经历": "events",
    "羁绊": "bond",
    "看法": "to_player", "心声": "to_player", "对主角": "to_player",
    "人际": "others", "关系网": "others", "其他人": "others", "关系": "others_or_bond",
    "物品": "items", "装备": "items", "信物": "items", "随身物品": "items",
    "父母": "parent_name", "伴侣": "parent_name", "另一半": "parent_name",
    "阶段": "age_stage", "年龄阶段": "age_stage", "成长阶段": "age_stage",
    "天赋": "talent", "血脉": "talent", "血脉天赋": "talent",
}

PLAYER_KEY_MAP: dict[str, str] = {
    "name": "name", "姓名": "name", "代号": "name",
    "title": "title", "称号": "title", "职业": "title", "身份": "title", "境界": "title",
    "race": "race", "背景": "race", "年龄": "race", "种族": "race", "灵根": "race", "出身": "race",
    "faction": "faction", "阵营": "faction", "单位": "faction", "宗门": "faction", "圈层": "faction",
    "appearance": "appearance", "外貌": "appearance", "简介": "appearance",
    "status": "status", "状态": "status", "身心状态": "status",
}


def is_placeholder(val: Any) -> bool:
    return str(val or "").strip() in PLACEHOLDERS


def clean_str(val: Any) -> str:
    s = str(val or "").strip()
    return "" if s in PLACEHOLDERS else s


def split_tokens(raw: str) -> list[str]:
    return [x.strip() for x in re.split(r"[/／,，、;；]", raw) if x.strip() and not is_placeholder(x)]


def merge_delimited_text(existing: str, incoming: str, sep: str = " / ", replace: bool = False) -> str:
    """Incrementally merge slash/comma-separated skills/traits without losing previous entries."""
    inc_clean = clean_str(incoming)
    if not inc_clean:
        return clean_str(existing)
    if replace or is_placeholder(existing):
        return inc_clean
    old_items = split_tokens(existing)
    new_items = split_tokens(inc_clean)
    merged = list(dict.fromkeys(old_items + new_items))
    return sep.join(merged) if merged else inc_clean


def _split_tagged_and_positional(spec: str) -> tuple[list[str], dict[str, str], set[str]]:
    """Split pipe string into positional segments + whitelisted `key=val` tags + explicit-replace flags (`key!=val`)."""
    raw_parts = [p.strip() for p in re.split(r"[|｜]", spec) if p.strip()]
    pos: list[str] = []
    kv: dict[str, str] = {}
    replace_keys: set[str] = set()

    for idx, part in enumerate(raw_parts):
        matched = False
        if idx > 0 and "=" in part:
            m = re.match(r"^([^=\s!]{1,12})(!)?=(.*)$", part)
            if m:
                raw_k, bang, val = m.group(1).strip(), bool(m.group(2)), m.group(3).strip()
                canon = TAG_KEY_MAP.get(raw_k)
                if canon == "others_or_bond":
                    # Disambiguate "关系=": "白雅：母亲" belongs to `others`; pure sentiment like "深切依赖" belongs to `bond`
                    canon = "others" if (":" in val or "：" in val) else "bond"
                if canon:
                    matched = True
                    if val:
                        if bang:
                            replace_keys.add(canon)
                            kv[canon] = val
                        elif canon in kv:
                            joiner = " / " if canon in ("combat_skills", "items", "others", "aliases", "events") else " · "
                            kv[canon] = f"{kv[canon]}{joiner}{val}"
                        else:
                            kv[canon] = val
        if not matched:
            pos.append(part)
    return pos, kv, replace_keys


def parse_entity_spec(spec: str, default_tier: str = "character") -> dict[str, Any]:
    """Parse `--npc`, `--companion`, or `--child` specs into a normalized partial-update entity dict."""
    pos, kv, replace_keys = _split_tagged_and_positional(spec)
    name = kv.get("name") or (pos[0] if pos else "")
    if not name:
        return {"name": ""}

    out: dict[str, Any] = {
        "name": name,
        "kind": "NPC",
        "tier": default_tier,
        "auto_discovered": True,
        "_replace_keys": replace_keys,
    }

    if kv.get("rename_from"):
        out["rename_from"] = kv["rename_from"]
    if kv.get("aliases"):
        out["aliases"] = split_tokens(kv["aliases"])
    if kv.get("affection") and re.match(r"^-?\d+$", kv["affection"]):
        out["affection"] = max(-100, min(100, int(kv["affection"])))

    if default_tier == "character":
        # Positional: 姓名 | 身份 | 外貌性格 | 态度 | 动向 | 技能/战斗 | 经历事件
        role = kv.get("role") or (pos[1] if len(pos) > 1 else "")
        summary = kv.get("summary") or (pos[2] if len(pos) > 2 else "")
        attitude = kv.get("attitude") or (pos[3] if len(pos) > 3 else "")
        status = kv.get("status") or (pos[4] if len(pos) > 4 else "")
        skills = kv.get("combat_skills") or (pos[5] if len(pos) > 5 else "")
        events_raw = kv.get("events") or (pos[6] if len(pos) > 6 else "")
        race = kv.get("race") or ""
        if role:
            out["role"] = role
        if race:
            out["race"] = race
        if summary:
            out["summary"] = summary
        if attitude:
            out["attitude"] = attitude
        if status:
            out["status"] = status
        combat: dict[str, str] = {}
        if kv.get("combat_class"):
            combat["class"] = kv["combat_class"]
        if kv.get("combat_power"):
            combat["power"] = kv["combat_power"]
        if skills:
            combat["skills"] = skills
        if kv.get("combat_condition"):
            combat["condition"] = kv["combat_condition"]
        if combat:
            out["combat"] = combat
        if events_raw:
            out["events"] = [e.strip() for e in re.split(r"[;；]", events_raw) if e.strip()]
        if kv.get("items"):
            out["items"] = split_tokens(kv["items"])
        if kv.get("others") or kv.get("bond") or kv.get("to_player"):
            out["relations"] = {
                k: v for k, v in (
                    ("bond", kv.get("bond", "")),
                    ("to_player", kv.get("to_player", "")),
                    ("others", split_tokens(kv["others"]) if kv.get("others") else []),
                ) if v
            }

    elif default_tier == "companion":
        # Positional: 姓名 | 羁绊定位 | 对主角看法 | 随身物品 | 经历事件 | 技能/战斗
        bond = kv.get("bond") or (pos[1] if len(pos) > 1 else "") or "信赖伙伴"
        to_player = kv.get("to_player") or (pos[2] if len(pos) > 2 else "")
        items_raw = kv.get("items") or (pos[3] if len(pos) > 3 else "")
        events_raw = kv.get("events") or (pos[4] if len(pos) > 4 else "")
        skills = kv.get("combat_skills") or (pos[5] if len(pos) > 5 else "")
        out["attitude"] = kv.get("attitude") or bond
        rel: dict[str, Any] = {"bond": bond}
        if to_player:
            rel["to_player"] = to_player
        if kv.get("others"):
            rel["others"] = split_tokens(kv["others"])
        out["relations"] = rel
        for fld in ("role", "race", "summary", "status"):
            if kv.get(fld):
                out[fld] = kv[fld]
        if items_raw:
            out["items"] = split_tokens(items_raw)
        if events_raw:
            out["events"] = [e.strip() for e in re.split(r"[;；]", events_raw) if e.strip()]
        combat = {}
        if kv.get("combat_class"):
            combat["class"] = kv["combat_class"]
        if kv.get("combat_power"):
            combat["power"] = kv["combat_power"]
        if skills:
            combat["skills"] = skills
        if kv.get("combat_condition"):
            combat["condition"] = kv["combat_condition"]
        if combat:
            out["combat"] = combat

    elif default_tier == "offspring":
        # Positional: 子嗣名 | 伴侣名 | 外貌性格/背景 | 年龄阶段 | 天赋特长 | 随身信物 | 成长事件
        parent_name = kv.get("parent_name") or (pos[1] if len(pos) > 1 else "")
        summary = kv.get("summary") or (pos[2] if len(pos) > 2 else "")
        age_stage = kv.get("age_stage") or (pos[3] if len(pos) > 3 else "") or "幼年期"
        talent = kv.get("talent") or (pos[4] if len(pos) > 4 else "")
        items_raw = kv.get("items") or (pos[5] if len(pos) > 5 else "")
        events_raw = kv.get("events") or (pos[6] if len(pos) > 6 else "")
        if parent_name:
            out["parent_name"] = parent_name
            out["role"] = kv.get("role") or f"主角与{parent_name}之子嗣"
        if kv.get("race"):
            out["race"] = kv["race"]
        if summary:
            out["summary"] = summary
        out["age_stage"] = age_stage
        if talent:
            out["talent"] = talent
        out["attitude"] = kv.get("attitude") or "亲昵依恋"
        out["status"] = kv.get("status") or f"{age_stage} · 健康成长中"
        rel = {
            "bond": kv.get("bond") or "血脉骨肉",
            "to_player": kv.get("to_player") or "最敬爱依赖的父母",
            "others": split_tokens(kv["others"]) if kv.get("others") else ([f"{parent_name}：另一位双亲"] if parent_name else []),
        }
        out["relations"] = rel
        skills = kv.get("combat_skills") or talent
        if skills or kv.get("combat_class") or kv.get("combat_power"):
            out["combat"] = {
                k: v for k, v in (
                    ("class", kv.get("combat_class") or "新生代"),
                    ("power", kv.get("combat_power") or "成长中"),
                    ("skills", skills),
                    ("condition", kv.get("combat_condition") or "健康"),
                ) if v
            }
        if items_raw:
            out["items"] = split_tokens(items_raw)
        if events_raw:
            out["events"] = [e.strip() for e in re.split(r"[;；]", events_raw) if e.strip()]

    return out


def _safe_int(val: Any, default: int = 0) -> int:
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
        return default


def normalize_entity_name(raw_name: Any) -> tuple[str, list[str]]:
    """Strip fullwidth/halfwidth parenthetical notes from a character name.

    Example: ``"阿米娅（罗德岛领袖）"`` -> ``("阿米娅", ["阿米娅（罗德岛领袖）", "罗德岛领袖"])``.
    """
    raw_s = str(raw_name or "").strip()
    if not raw_s:
        return "", []

    notes: list[str] = []
    cur = raw_s
    # Iteratively extract parenthetical segments from innermost/leftmost outward
    for _ in range(4):
        found = _PAREN_SEGMENT_RE.findall(cur)
        if not found:
            break
        for seg in found:
            seg_c = seg.strip()
            if seg_c and not is_placeholder(seg_c):
                notes.append(seg_c)
        cur = _PAREN_SEGMENT_RE.sub(" ", cur)

    base = re.sub(r"\s+", " ", cur).strip(" \t\r\n·\\-—/／:：")
    if not base:
        base = raw_s

    aliases: list[str] = []
    if raw_s != base and not is_placeholder(raw_s):
        aliases.append(raw_s)
    for n in notes:
        if n != base and n not in aliases:
            aliases.append(n)
    return base, aliases


def _load_character_cards_index(
    character_cards: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    store: Any = None,
    chars_dir: Path | str | None = None,
    avatars_dir: Path | str | None = None,
) -> tuple[list[dict[str, Any]], Path | None]:
    """Collect accessible character cards from explicit arg, store, or chars_dir."""
    av_dir: Path | None = Path(avatars_dir) if avatars_dir is not None else None
    if character_cards is not None:
        cards: list[dict[str, Any]] = []
        if isinstance(character_cards, dict):
            for k, v in character_cards.items():
                if not isinstance(v, dict):
                    continue
                c = dict(v)
                if not c.get("id") and not c.get("name"):
                    c["name"] = str(k)
                c.setdefault("id", str(k))
                c.setdefault("name", str(k))
                cards.append(c)
        elif isinstance(character_cards, (list, tuple)):
            cards = [dict(v) for v in character_cards if isinstance(v, dict)]
        if av_dir is None and store is not None and getattr(store, "avatars_dir", None):
            av_dir = Path(store.avatars_dir)
        elif av_dir is None and chars_dir is not None:
            av_dir = Path(chars_dir).parent / "avatars"
        return cards, av_dir

    if store is not None:
        if av_dir is None and getattr(store, "avatars_dir", None):
            av_dir = Path(store.avatars_dir)
        if hasattr(store, "list_characters"):
            try:
                res = store.list_characters()
                if isinstance(res, list):
                    return [dict(c) for c in res if isinstance(c, dict)], av_dir
            except Exception:
                pass
        if getattr(store, "chars_dir", None):
            chars_dir = store.chars_dir

    target_dir = Path(chars_dir) if chars_dir is not None else (_DEFAULT_CHARS_DIR if _DEFAULT_CHARS_DIR.is_dir() else None)
    if av_dir is None:
        if chars_dir is not None:
            av_dir = Path(chars_dir).parent / "avatars"
        elif _DEFAULT_AVATARS_DIR.is_dir():
            av_dir = _DEFAULT_AVATARS_DIR

    loaded: list[dict[str, Any]] = []
    if target_dir is not None and target_dir.is_dir():
        for fp in sorted(target_dir.glob("*.json")):
            try:
                obj = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    obj.setdefault("id", fp.stem)
                    loaded.append(obj)
            except Exception:
                continue
    return loaded, av_dir


def _resolve_linked_character_card(
    candidate_names: list[str],
    *,
    promoted_card_id: str | None = None,
    character_cards: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    store: Any = None,
    chars_dir: Path | str | None = None,
    avatars_dir: Path | str | None = None,
) -> tuple[str | None, str | None]:
    """Look up matching character card and return `(promoted_card_id, avatar_url)`."""
    cards, av_dir = _load_character_cards_index(
        character_cards=character_cards,
        store=store,
        chars_dir=chars_dir,
        avatars_dir=avatars_dir,
    )
    if not cards:
        return promoted_card_id, None

    pid = str(promoted_card_id or "").strip()
    norm_cands: set[str] = set()
    for n in candidate_names:
        s = str(n or "").strip()
        if not s:
            continue
        norm_cands.add(s)
        norm_cands.add(s.lower())
        b, _ = normalize_entity_name(s)
        if b:
            norm_cands.add(b)
            norm_cands.add(b.lower())

    matched: dict[str, Any] | None = None
    if pid:
        for c in cards:
            cid = str(c.get("id") or "").strip()
            if cid and cid == pid:
                matched = c
                break

    if matched is None and norm_cands:
        for c in cards:
            cname = str(c.get("name") or "").strip()
            cbase, cparen = normalize_entity_name(cname)
            calts = [str(a).strip() for a in (c.get("aliases") or []) if str(a).strip()]
            card_keys = {x for x in (cname, cbase, *cparen, *calts) if x}
            card_keys_low = {x.lower() for x in card_keys}
            if norm_cands & card_keys or norm_cands & card_keys_low:
                matched = c
                break

    if matched is None:
        return promoted_card_id, None

    cid = str(matched.get("id") or pid or "").strip() or None
    avatar = clean_str(matched.get("avatar")) or None
    if not avatar and cid and av_dir is not None and av_dir.is_dir():
        for ext in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
            cand_p = av_dir / f"{cid}{ext}"
            if cand_p.is_file():
                avatar = f"/api/avatars/{cid}{ext}"
                break
    return cid, avatar


def find_existing_entity_key(
    ents: dict[str, dict[str, Any]],
    name: str,
    explicit_id: str | None = None,
    rename_from: str | None = None,
    promoted_card_id: str | None = None,
) -> str | None:
    """Resolve existing entity by rename_from, promoted_card_id, explicit_id, normalized name, slug, or aliases."""
    # 1. Explicit rename_from takes top priority (e.g. 原称=赵汉威的姐姐 -> rename to 赵可唯)
    if rename_from:
        rf_raw = str(rename_from).strip()
        rf_base, _ = normalize_entity_name(rf_raw)
        rf_slugs = {slugify(x) for x in (rf_raw, rf_base) if x}
        for k, e in ents.items():
            if not isinstance(e, dict):
                continue
            e_name = str(e.get("name") or "").strip()
            e_base, _ = normalize_entity_name(e_name)
            e_aliases = [str(a).strip() for a in (e.get("aliases") or []) if str(a).strip()]
            e_alias_bases = {normalize_entity_name(a)[0] for a in e_aliases}
            if (
                k in rf_slugs
                or rf_raw in (e_name, e_base, *e_aliases)
                or (rf_base and rf_base in (e_name, e_base, *e_aliases) | e_alias_bases)
            ):
                return k

    # 2. Match by promoted_card_id
    pid = str(promoted_card_id or "").strip()
    if pid:
        for k, e in ents.items():
            if isinstance(e, dict) and str(e.get("promoted_card_id") or "").strip() == pid:
                return k

    raw_name = str(name or "").strip()
    base_name, _ = normalize_entity_name(raw_name)

    # 3. Exact explicit_id or slug(base_name) or slug(raw_name)
    for cand in (explicit_id, base_name, raw_name):
        if cand:
            cand_id = slugify(str(cand))
            if cand_id in ents:
                return cand_id

    # 4. Exact match on normalized main name, existing aliases, or promoted_card_id
    exp_s = str(explicit_id or "").strip()
    for k, e in ents.items():
        if not isinstance(e, dict):
            continue
        if exp_s and str(e.get("promoted_card_id") or "").strip() == exp_s:
            return k
        e_name = str(e.get("name") or "").strip()
        e_base, _ = normalize_entity_name(e_name)
        e_aliases = [str(a).strip() for a in (e.get("aliases") or []) if str(a).strip()]
        e_alias_bases = {normalize_entity_name(a)[0] for a in e_aliases}
        if raw_name and (raw_name == e_name or raw_name == e_base or raw_name in e_aliases):
            return k
        if base_name and (
            base_name == e_name
            or base_name == e_base
            or base_name in e_aliases
            or base_name in e_alias_bases
        ):
            return k
    return None


def infer_initial_affection(
    attitude: str = "",
    bond: str = "",
    tier: str = "character",
) -> int:
    """Infer a sensible initial affection (-100..100) from attitude/bond when explicit 好感= is omitted."""
    if tier == "offspring":
        return 80
    if tier == "companion":
        return 65

    text = f"{attitude or ''} {bond or ''}".strip()
    if not text:
        return 0

    # Check hostile / negative sentiments first
    if any(k in text for k in ("死敌", "不共戴天", "必杀", "猎杀", "杀意", "痛恨", "仇深似海", "血海深仇")):
        return -60
    if any(k in text for k in ("敌对", "截杀", "追杀", "仇视", "憎恨", "敌视", "怨恨", "敌军", "死磕")):
        return -40
    if any(k in text for k in ("敌意", "厌恶", "反感", "排斥", "轻蔑", "憎恶", "鄙夷", "不满", "嫌弃", "挑衅")):
        return -20

    # Deep trust / devotion
    if any(k in text for k in ("毫无保留", "全然信赖", "绝对信赖", "绝对信任", "生死相托", "挚爱", "深爱", "死忠", "视若至亲", "无条件信任")):
        return 72

    # Warm trust / loyalty
    if any(k in text for k in ("信赖", "信任", "敬重", "仰慕", "亲近", "关心", "守护", "保护", "忠诚", "亲昵", "爱慕", "倾心", "倚重")):
        return 55

    # Friendly / cooperative
    if any(k in text for k in ("友善", "友好", "合作", "热情", "欣赏", "认可", "战友", "同僚", "温和", "善意", "好感", "熟络", "客气")):
        return 25

    # Wary / cold / guarded
    if any(k in text for k in ("警惕", "戒备", "怀疑", "审视", "防备", "冷淡", "疏离", "戒心", "冷漠", "猜忌", "提防", "忌惮")):
        return -5

    # Neutral / stranger / first meeting
    return 0


def merge_entity_record(
    ents: dict[str, dict[str, Any]],
    item: dict[str, Any],
    target_floor: int,
    *,
    character_cards: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    store: Any = None,
    chars_dir: Path | str | None = None,
    avatars_dir: Path | str | None = None,
) -> tuple[dict[str, Any], dict[str, bool]]:
    """Non-destructively merge an entity update into `ents` in-place.

    Returns `(merged_record, flags)` where flags has `is_new`, `promoted_companion`, `newly_married`, `newly_born`, `renamed`.
    """
    raw_name = str(item.get("name") or "").strip()
    base_name, paren_aliases = normalize_entity_name(raw_name)
    rename_from = str(item.get("rename_from") or "").strip() or None
    replace_keys: set[str] = set(item.get("_replace_keys") or set())
    req_promoted_id = clean_str(item.get("promoted_card_id")) or None

    raw_in_aliases = item.get("aliases") or []
    if isinstance(raw_in_aliases, str):
        raw_in_aliases = split_tokens(raw_in_aliases)

    old_key = find_existing_entity_key(
        ents,
        name=raw_name,
        explicit_id=item.get("id"),
        rename_from=rename_from,
        promoted_card_id=req_promoted_id,
    )

    # Backfill promoted_card_id & avatar from accessible character cards before final dedup check
    prev_cand = ents.get(old_key, {}) if old_key else {}
    lookup_names = [
        x
        for x in [base_name, raw_name, *(prev_cand.get("aliases") or []), *list(raw_in_aliases)]
        if str(x or "").strip()
    ]
    matched_card_id, matched_avatar = _resolve_linked_character_card(
        lookup_names,
        promoted_card_id=req_promoted_id or clean_str(prev_cand.get("promoted_card_id")) or None,
        character_cards=character_cards,
        store=store,
        chars_dir=chars_dir,
        avatars_dir=avatars_dir,
    )
    if old_key is None and matched_card_id:
        old_key = find_existing_entity_key(
            ents,
            name=raw_name,
            explicit_id=item.get("id"),
            rename_from=rename_from,
            promoted_card_id=matched_card_id,
        )

    is_new = old_key is None
    prev_e = copy.deepcopy(ents[old_key]) if old_key else {}
    renamed = False

    # Determine canonical ID & name (handle true-name reveal cleanly!)
    if old_key and rename_from:
        final_name = base_name or raw_name
        new_id = slugify(final_name)
        old_name = str(prev_e.get("name") or rename_from).strip()
        if new_id != old_key:
            ents.pop(old_key, None)
            renamed = True
        extra_alias = [a for a in ([old_name, raw_name] + paren_aliases) if a and a != final_name and not is_placeholder(a)]
    elif old_key:
        new_id = old_key
        prev_name = str(prev_e.get("name") or "").strip()
        final_name = prev_name or base_name or raw_name
        extra_alias = [a for a in ([raw_name, base_name] + paren_aliases) if a and a != final_name and not is_placeholder(a)]
    else:
        final_name = base_name or raw_name
        new_id = slugify(str(item.get("id") or final_name))
        extra_alias = [a for a in ([raw_name] + paren_aliases) if a and a != final_name and not is_placeholder(a)]

    prev_tier = prev_e.get("tier") or "character"
    prev_married = bool((prev_e.get("relations") or {}).get("married", False))
    req_tier = item.get("tier")
    if req_tier == "offspring" or prev_tier == "offspring":
        final_tier = "offspring"
    elif req_tier == "companion" or prev_tier == "companion":
        final_tier = "companion"
    else:
        final_tier = req_tier or "character"

    # Aliases (incremental dedup)
    raw_al = item.get("aliases") or []
    if isinstance(raw_al, str):
        raw_al = split_tokens(raw_al)
    role_val = clean_str(item.get("role")) or clean_str(prev_e.get("role"))
    auto_al = [role_val] if (is_new and role_val and len(role_val) <= 12 and role_val != final_name) else []
    merged_aliases = list(
        dict.fromkeys([a for a in (prev_e.get("aliases") or []) + list(raw_al) + extra_alias + auto_al if a and a != final_name])
    )

    # Non-destructive scalar merges (never overwrite real data with empty or placeholder!)
    def pick_scalar(new_v: Any, old_v: Any, field_key: str, default: str = "") -> str:
        nc = clean_str(new_v)
        oc = clean_str(old_v)
        if field_key in replace_keys:
            return nc or default
        return nc or oc or default

    merged_race = pick_scalar(item.get("race"), prev_e.get("race"), "race")
    merged_summary = pick_scalar(item.get("summary"), prev_e.get("summary"), "summary")
    merged_attitude = pick_scalar(item.get("attitude"), prev_e.get("attitude"), "attitude", default="初见/中立")
    merged_status = pick_scalar(item.get("status"), prev_e.get("status"), "status")

    # Combat / Specialty (incremental skill merging; auto-sync class if role evolved and class mirrored old role)
    prev_cb = dict(prev_e.get("combat") or {})
    new_cb = item.get("combat") if isinstance(item.get("combat"), dict) else {}
    old_cb_cls = clean_str(prev_cb.get("class"))
    if not clean_str(new_cb.get("class")) and clean_str(item.get("role")) and old_cb_cls == clean_str(prev_e.get("role")):
        old_cb_cls = role_val
    merged_cb = {
        "class": pick_scalar(new_cb.get("class"), old_cb_cls, "combat_class", default=role_val),
        "power": pick_scalar(new_cb.get("power"), prev_cb.get("power"), "combat_power"),
        "skills": merge_delimited_text(
            prev_cb.get("skills", ""),
            new_cb.get("skills", ""),
            replace=("combat_skills" in replace_keys),
        ),
        "condition": pick_scalar(new_cb.get("condition"), prev_cb.get("condition"), "combat_condition", default="良好"),
    }

    # Events (incremental append with floor tag, dedup, and chronological floor sorting)
    prev_events = list(prev_e.get("events") or [])
    for ev in item.get("events") or []:
        ev_s = clean_str(ev)
        if not ev_s:
            continue
        tagged = ev_s if re.match(r"^F\d+\b", ev_s) else f"F{target_floor} · {ev_s}"
        if tagged not in prev_events:
            prev_events.append(tagged)
    if is_new and not prev_events:
        hint = merged_status or merged_summary or "首次登场"
        prev_events.append(f"F{target_floor} · 初遇：{hint[:60]}")

    def _ev_sort_key(idx_ev: tuple[int, str]) -> tuple[int, int]:
        idx, text = idx_ev
        m_fl = re.match(r"^F(\d+)\b", text.strip())
        return (int(m_fl.group(1)), idx) if m_fl else (10**9, idx)

    prev_events = [ev for _, ev in sorted(enumerate(prev_events), key=_ev_sort_key)]

    # Relations (incremental others, or force replace with `人际!=...`)
    prev_rel = dict(prev_e.get("relations") or {})
    new_rel = item.get("relations") if isinstance(item.get("relations"), dict) else {}
    default_bond = "血脉骨肉" if final_tier == "offspring" else ("信赖伙伴" if final_tier == "companion" else "初识")
    inc_others = [x for x in (new_rel.get("others") or []) if clean_str(x)]
    if "others" in replace_keys:
        merged_others = list(dict.fromkeys(inc_others))
    else:
        merged_others = list(dict.fromkeys((prev_rel.get("others") or []) + inc_others))
    merged_rel = {
        "bond": pick_scalar(new_rel.get("bond"), prev_rel.get("bond"), "bond", default=default_bond),
        "married": bool(new_rel.get("married", prev_married)),
        "to_player": pick_scalar(new_rel.get("to_player"), prev_rel.get("to_player"), "to_player"),
        "others": merged_others,
    }

    # Items (incremental dedup)
    prev_items = list(prev_e.get("items") or [])
    raw_items = item.get("items") or []
    if isinstance(raw_items, str):
        raw_items = split_tokens(raw_items)
    merged_items = list(dict.fromkeys(prev_items + [clean_str(x) for x in raw_items if clean_str(x)]))

    if item.get("affection") is not None:
        aff_val = _safe_int(item["affection"], 0)
    elif not is_new and prev_e.get("affection") is not None:
        aff_val = _safe_int(prev_e["affection"], 0)
    else:
        aff_val = infer_initial_affection(
            attitude=merged_attitude,
            bond=merged_rel.get("bond", ""),
            tier=final_tier,
        )

    final_promoted_id = req_promoted_id or clean_str(prev_e.get("promoted_card_id")) or matched_card_id or None
    final_avatar = clean_str(item.get("avatar")) or clean_str(prev_e.get("avatar")) or matched_avatar or None

    record = {
        "id": new_id,
        "name": final_name,
        "kind": str(item.get("kind") or prev_e.get("kind") or "NPC"),
        "tier": final_tier,
        "role": role_val,
        "race": merged_race,
        "parent_name": pick_scalar(item.get("parent_name"), prev_e.get("parent_name"), "parent_name"),
        "age_stage": pick_scalar(item.get("age_stage"), prev_e.get("age_stage"), "age_stage", default=("幼年期" if final_tier == "offspring" else "")),
        "talent": merge_delimited_text(prev_e.get("talent", ""), item.get("talent", ""), replace=("talent" in replace_keys)),
        "affection": max(-100, min(100, aff_val)),
        "aliases": merged_aliases,
        "summary": merged_summary,
        "attitude": merged_attitude,
        "status": merged_status,
        "combat": merged_cb,
        "events": prev_events[-30:],
        "relations": merged_rel,
        "items": merged_items,
        "custom_sections": (
            item.get("custom_sections")
            if isinstance(item.get("custom_sections"), dict)
            else copy.deepcopy(prev_e.get("custom_sections") or {})
        ),
        "auto_discovered": bool(item.get("auto_discovered", prev_e.get("auto_discovered", False))),
        "promoted_card_id": final_promoted_id,
        "avatar": final_avatar,
        "avatar_key": clean_str(item.get("avatar_key")) or prev_e.get("avatar_key"),
        "manual_tier_lock": bool(prev_e.get("manual_tier_lock", False)),
        "first_floor": prev_e.get("first_floor", target_floor),
        "last_floor": target_floor,
    }
    ents[new_id] = record

    flags = {
        "is_new": is_new,
        "renamed": renamed,
        "newly_born": final_tier == "offspring" and is_new,
        "newly_married": merged_rel["married"] and not prev_married,
        "promoted_companion": final_tier == "companion" and (is_new or prev_tier != "companion"),
    }
    return record, flags


def merge_player_updates(
    player_profile: dict[str, Any],
    player_info: list[str] | None = None,
    player_abilities: list[str] | None = None,
) -> dict[str, Any]:
    """Uniform non-destructive updater for the Player Codex Bar (supports Chinese & English keys)."""
    basic = player_profile.setdefault("basic", {})
    for kv in player_info or []:
        s = str(kv or "").strip()
        if not s or "=" not in s:
            continue
        raw_k, val = s.split("=", 1)
        canon = PLAYER_KEY_MAP.get(raw_k.strip())
        if canon and clean_str(val):
            basic[canon] = val.strip()

    if player_abilities:
        ab_list = list(player_profile.get("abilities") or [])
        by_name = {a["name"]: a for a in ab_list if isinstance(a, dict) and a.get("name")}
        for raw_ab in player_abilities:
            s = str(raw_ab or "").strip()
            if not s:
                continue
            # Prefer pipe splitting; fall back to ASCII colon only (protects Chinese colons in descriptions)
            bits = [x.strip() for x in re.split(r"[|｜]", s, maxsplit=2)]
            if len(bits) == 1 and ":" in s:
                bits = [x.strip() for x in s.split(":", 2)]
            aname = bits[0]
            if not aname:
                continue
            if len(bits) == 3:
                alev, adesc = bits[1], bits[2]
            elif len(bits) == 2:
                alev, adesc = "已掌握", bits[1]
            else:
                alev, adesc = "已掌握", ""
            if aname in by_name:
                if clean_str(alev):
                    by_name[aname]["level"] = alev
                if clean_str(adesc):
                    by_name[aname]["desc"] = adesc
            else:
                rec = {"name": aname, "level": alev or "已掌握", "desc": adesc}
                ab_list.append(rec)
                by_name[aname] = rec
        player_profile["abilities"] = ab_list

    return player_profile
