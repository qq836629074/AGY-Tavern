"""Omnimundia / TRPG style true-random attribute check & dice engine (zero dependencies)."""

from __future__ import annotations

import random
import re
from typing import Any

TIERS = {
    "crit_success": {"label": "大成功", "emoji": "🌟", "color": "gold", "guidance": "远超预期的突破性成功，触发额外正向收获、隐藏线索或好感暴涨。"},
    "success": {"label": "成功", "emoji": "✨", "color": "green", "guidance": "行动顺利达成预期目标，局势朝有利方向推进。"},
    "partial": {"label": "代价成功", "emoji": "⚖️", "color": "accent", "guidance": "勉强达成目标，但必须伴随一个清晰而合理的代价、风险或意外波折。"},
    "failure": {"label": "失败", "emoji": "💨", "color": "muted", "guidance": "行动受挫未能达成目标，但不会直接终结故事，引出新的障碍或转机。"},
    "crit_failure": {"label": "大失败", "emoji": "💥", "color": "red", "guidance": "戏剧性的严重失误或突发危机，带来明显的负面后果、暴露或局势恶化。"},
}


DC_TIERS: dict[str, int] = {
    "easy": 30,
    "normal": 45,
    "hard": 60,
    "extreme": 75,
}
DEFAULT_DC = DC_TIERS["normal"]


def roll_raw_d100(seed: int | None = None) -> int:
    """Roll a single cryptographically fair 1..100 raw d100 integer."""
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    return rng.randint(1, 100)


def roll_check(
    action: str = "自由行动",
    stat_name: str = "综合",
    stat_bonus: int = 0,
    difficulty: int = DEFAULT_DC,
    seed: int | None = None,
    raw_roll: int | None = None,
) -> dict[str, Any]:
    """Perform a true d100 + stat_bonus check against `difficulty` (default 45).

    Standard 4-tier DC scale:
    - Easy (简单): 30 | Normal (常规): 45 | Hard (困难): 60 | Extreme (极难): 75

    Rules:
    - Natural roll >= 95 -> Critical Success (大成功)
    - Natural roll <= 5  -> Critical Failure (大失败)
    - Total >= difficulty + 35 -> Critical Success (大成功)
    - Total >= difficulty -> Success (成功)
    - Total >= difficulty - 12 -> Success at a Cost (代价成功)
    - Otherwise -> Failure (失败)
    """
    if raw_roll is not None:
        rolled = max(1, min(100, int(raw_roll)))
    else:
        rolled = roll_raw_d100(seed=seed)
    dc = max(10, min(95, int(difficulty)))
    bonus = int(stat_bonus)
    total = rolled + bonus

    if rolled >= 95:
        tier_key = "crit_success"
    elif rolled <= 5:
        tier_key = "crit_failure"
    elif total >= dc + 35:
        tier_key = "crit_success"
    elif total >= dc:
        tier_key = "success"
    elif total >= dc - 12:
        tier_key = "partial"
    else:
        tier_key = "failure"

    meta = TIERS[tier_key]
    return {
        "action": action.strip() or "自由行动",
        "stat_name": stat_name.strip() or "综合",
        "stat_bonus": bonus,
        "difficulty": dc,
        "raw_roll": rolled,
        "total": total,
        "tier": tier_key,
        "label": meta["label"],
        "emoji": meta["emoji"],
        "color": meta["color"],
        "guidance": meta["guidance"],
    }


_RANK_BONUS: dict[str, int] = {
    "EX": 18,
    "SSS": 18,
    "SS": 15,
    "S+": 15,
    "S": 12,
    "A+": 10,
    "A": 8,
    "B+": 6,
    "B": 4,
    "C+": 2,
    "C": 0,
    "D": -2,
    "E": -5,
    "F": -5,
    "神级": 18,
    "传说": 18,
    "宗师": 15,
    "大师": 12,
    "精通": 8,
    "精英": 8,
    "熟练": 4,
    "良好": 4,
    "普通": 0,
    "一般": 0,
    "入门": 2,
    "薄弱": -2,
}

_STAT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "交涉": ("交涉", "说服", "口才", "话术", "魅力", "情商", "社交", "谈判"),
    "观察": ("观察", "洞察", "侦察", "感知", "警觉", "直觉"),
    "战术": ("战术", "指挥", "策略", "谋略", "布局", "统筹"),
    "潜行": ("潜行", "隐匿", "暗杀", "轻功", "匿踪"),
    "体能": ("体能", "格斗", "力量", "敏捷", "身手", "武艺", "剑术"),
    "法术": ("法术", "施法", "魔法", "灵力", "术法", "术式", "超凡", "源石", "源石技艺"),
}


def _parse_skill_level_bonus(raw: str, *, treat_plain_int_as_skill: bool = False) -> int | None:
    """Convert an ability/stat value string into a d100 modifier (-10..+20)."""
    s = str(raw or "").split("/")[0].strip()
    if not s:
        return None
    up = s.upper()
    if up in _RANK_BONUS:
        return _RANK_BONUS[up]
    for zh_rank, val in _RANK_BONUS.items():
        if not zh_rank.isascii() and zh_rank in s:
            return val
    if re.fullmatch(r"[+-]\d+", s):
        return max(-10, min(20, int(s)))
    m_lv = re.match(r"^(?:lv\.?|level\s*|等级\s*)(\d+)$", s, re.IGNORECASE)
    if m_lv:
        lv = int(m_lv.group(1))
        if lv <= 0:
            return 0
        if lv <= 10:
            return max(1, min(20, lv * 2))
        return max(1, min(20, lv // 5))
    if re.fullmatch(r"\d+", s):
        num = int(s)
        if treat_plain_int_as_skill:
            if num <= 0:
                return 0
            if num <= 10:
                return max(1, min(20, num * 2))
            return max(1, min(20, num // 5))
        # Standard 0..100 attribute scale: 50 is baseline (0 bonus), <50 penalty, >50 bonus
        return max(-10, min(20, (num - 50) // 3))
    return None


def _stat_terms(stat_name: str) -> tuple[str, ...]:
    sn = stat_name.strip()
    for group in _STAT_SYNONYMS.values():
        if sn in group or any(g in sn for g in group):
            return (sn, *group)
    return (sn,)


def extract_stat_bonus(
    state: dict[str, Any] | None,
    stat_name: str,
    player_profile: dict[str, Any] | None = None,
    is_world_card: bool = False,
) -> int:
    """Derive a fair d100 modifier (-10..+20) from player abilities or state stats.

    - Checks `player_profile.abilities` first (supports `Lv.N`, letter ranks `EX/S/A/B`, `+N`).
    - Then checks `state.custom` (direct keys and compound slash-separated skill strings).
    - Uses `state.affection` ONLY for explicit affection/bond checks on non-World-Card 1v1 sessions.
    - Returns `0` cleanly when no matching stat/skill is registered (never a bogus `-10`).
    """
    sn = str(stat_name or "").strip()
    if not sn:
        return 0
    terms = _stat_terms(sn)

    # 1. Check player_profile.abilities first (real player skills & talents)
    if isinstance(player_profile, dict):
        best_ab: int | None = None
        for ab in player_profile.get("abilities") or []:
            if not isinstance(ab, dict):
                continue
            ab_name = str(ab.get("name") or "").strip()
            if not ab_name:
                continue
            if any(t in ab_name or ab_name in t for t in terms):
                lv_str = str(ab.get("level") or "").strip()
                parsed = _parse_skill_level_bonus(lv_str, treat_plain_int_as_skill=True)
                val = parsed if parsed is not None else 5  # Non-numeric owned talent/perk grants modest +5
                if best_ab is None or val > best_ab:
                    best_ab = val
        if best_ab is not None:
            return best_ab

    # 2. Check state.custom (direct stat key or compound skill list like "绘画39 / 唱歌56 / 书法55")
    if isinstance(state, dict):
        custom = state.get("custom") or {}
        if isinstance(custom, dict):
            for k, v in custom.items():
                k_str = str(k)
                if any(t in k_str for t in terms):
                    parsed = _parse_skill_level_bonus(str(v), treat_plain_int_as_skill=False)
                    if parsed is not None:
                        return parsed
            for v in custom.values():
                v_str = str(v or "")
                if "/" not in v_str and "／" not in v_str and "、" not in v_str:
                    continue
                for tok in re.split(r"[/／,，、]", v_str):
                    m_sk = re.match(r"^\s*([\u4e00-\u9fffA-Za-z]+?)\s*(?:Lv\.?)?(\d+)\s*$", tok.strip(), re.IGNORECASE)
                    if not m_sk:
                        continue
                    sk_name, sk_num = m_sk.group(1), m_sk.group(2)
                    if any(t in sk_name or sk_name in t for t in terms):
                        parsed = _parse_skill_level_bonus(sk_num, treat_plain_int_as_skill=True)
                        if parsed is not None:
                            return parsed

        # 3. Pure 1v1 character card affection/bond check ONLY (never hijack "交涉" or World Card dummy affection!)
        if not is_world_card and sn in ("好感", "好感度", "羁绊"):
            raw_aff = state.get("affection", 50)
            if isinstance(raw_aff, dict):
                nums = []
                for v in raw_aff.values():
                    try:
                        nums.append(int(round(float(v))))
                    except (TypeError, ValueError):
                        pass
                aff = (sum(nums) // len(nums)) if nums else 50
            else:
                try:
                    aff = int(round(float(raw_aff)))
                except (TypeError, ValueError):
                    aff = 50
            return max(-10, min(20, (aff - 50) // 3))

    return 0
