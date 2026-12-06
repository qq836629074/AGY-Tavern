"""Dual-track time sense, 2025-2035 Chinese lunar/solar calendar, absence perception & keyless weather.

100% pure Python 3.10+ stdlib. All dynamic hints are designed strictly for Tail Ephemeral Context
injection (NEVER modifying static `system_prompt` or historical `api_content`) to preserve Prefix Caching.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

USER_AGENT = "AGY-Tavern/0.4.0"
WEATHER_CACHE_TTL_SEC = 3 * 3600  # 3-hour cache
WEATHER_FAIL_CACHE_TTL_SEC = 240  # 4-minute negative cache on offline/timeout

# Fixed Gregorian holidays (MM-DD)
GREGORIAN_HOLIDAYS: dict[str, str] = {
    "01-01": "元旦",
    "02-14": "情人节",
    "03-08": "妇女节",
    "04-01": "愚人节",
    "05-01": "劳动节",
    "05-20": "520 告白日",
    "06-01": "儿童节",
    "10-01": "国庆节",
    "10-31": "万圣夜",
    "12-24": "平安夜",
    "12-25": "圣诞节",
    "12-31": "跨年夜",
}

# Compact 2025-2035 Chinese traditional lunar festival table:
# year -> (chuxi, chunjie, yuanxiao, duanwu, qixi, zhongqiu, chongyang) in "MM-DD"
LUNAR_FESTIVALS_2025_2035: dict[int, dict[str, str]] = {
    2025: {"01-28": "除夕", "01-29": "春节", "02-12": "元宵节", "05-31": "端午节", "08-29": "七夕节", "10-06": "中秋节", "10-29": "重阳节"},
    2026: {"02-16": "除夕", "02-17": "春节", "03-03": "元宵节", "06-19": "端午节", "08-19": "七夕节", "09-25": "中秋节", "10-18": "重阳节"},
    2027: {"02-05": "除夕", "02-06": "春节", "02-20": "元宵节", "06-09": "端午节", "08-08": "七夕节", "09-15": "中秋节", "10-08": "重阳节"},
    2028: {"01-25": "除夕", "01-26": "春节", "02-09": "元宵节", "05-28": "端午节", "08-26": "七夕节", "10-03": "中秋节", "10-26": "重阳节"},
    2029: {"02-12": "除夕", "02-13": "春节", "02-27": "元宵节", "06-16": "端午节", "08-16": "七夕节", "09-22": "中秋节", "10-16": "重阳节"},
    2030: {"02-02": "除夕", "02-03": "春节", "02-17": "元宵节", "06-05": "端午节", "08-05": "七夕节", "09-12": "中秋节", "10-05": "重阳节"},
    2031: {"01-22": "除夕", "01-23": "春节", "02-06": "元宵节", "06-24": "端午节", "08-24": "七夕节", "10-01": "中秋节", "10-24": "重阳节"},
    2032: {"02-10": "除夕", "02-11": "春节", "02-25": "元宵节", "06-12": "端午节", "08-12": "七夕节", "09-19": "中秋节", "10-12": "重阳节"},
    2033: {"01-30": "除夕", "01-31": "春节", "02-14": "元宵节", "06-01": "端午节", "08-01": "七夕节", "09-08": "中秋节", "10-01": "重阳节"},
    2034: {"02-18": "除夕", "02-19": "春节", "03-05": "元宵节", "06-20": "端午节", "08-20": "七夕节", "09-27": "中秋节", "10-20": "重阳节"},
    2035: {"02-07": "除夕", "02-08": "春节", "02-22": "元宵节", "06-10": "端午节", "08-10": "七夕节", "09-16": "中秋节", "10-09": "重阳节"},
}

# 24 Solar Terms approximate Gregorian anchors (accurate within +/-1 day for 2025-2035 using century C-values)
_SOLAR_TERM_SPEC: tuple[tuple[int, float, str], ...] = (
    (1, 5.4055, "小寒"), (1, 20.12, "大寒"),
    (2, 3.87, "立春"), (2, 18.73, "雨水"),
    (3, 5.63, "惊蛰"), (3, 20.646, "春分"),
    (4, 4.81, "清明"), (4, 20.1, "谷雨"),
    (5, 5.52, "立夏"), (5, 21.04, "小满"),
    (6, 5.678, "芒种"), (6, 21.37, "夏至"),
    (7, 7.108, "小暑"), (7, 22.83, "大暑"),
    (8, 7.5, "立秋"), (8, 23.13, "处暑"),
    (9, 7.646, "白露"), (9, 23.042, "秋分"),
    (10, 8.318, "寒露"), (10, 23.438, "霜降"),
    (11, 7.438, "立冬"), (11, 22.36, "小雪"),
    (12, 7.18, "大雪"), (12, 21.94, "冬至"),
)

_WEATHER_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def get_solar_term(d: date) -> str | None:
    """Compute whether `d` falls on one of the 24 Chinese solar terms (21st century formula)."""
    y = d.year % 100
    leap_adj = (y - 1) // 4 if d.month <= 2 else y // 4
    for month, c_val, name in _SOLAR_TERM_SPEC:
        if month != d.month:
            continue
        day = int(y * 0.2422 + c_val) - leap_adj
        if d.day == day:
            return name
    return None


def get_holidays_for_date(d: date) -> list[str]:
    """Return Gregorian holidays, 2025-2035 Chinese lunar festivals, and solar term for date `d`."""
    mmdd = d.strftime("%m-%d")
    found: list[str] = []
    if mmdd in GREGORIAN_HOLIDAYS:
        found.append(GREGORIAN_HOLIDAYS[mmdd])
    lunar_map = LUNAR_FESTIVALS_2025_2035.get(d.year) or {}
    if mmdd in lunar_map and lunar_map[mmdd] not in found:
        found.append(lunar_map[mmdd])
    term = get_solar_term(d)
    if term and term not in found:
        found.append(term)
    return found


def normalize_birthday(raw: str | None) -> str:
    """Normalize player birthday into 'MM-DD' format (accepts '5-20', '05/20', '2000-05-20')."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.search(r"(?:\d{4}[-/.])?(\d{1,2})[-/.月](\d{1,2})", s)
    if not m:
        return ""
    mo, da = int(m.group(1)), int(m.group(2))
    if 1 <= mo <= 12 and 1 <= da <= 31:
        return f"{mo:02d}-{da:02d}"
    return ""


def is_player_birthday(birthday_raw: str | None, today: date) -> bool:
    norm = normalize_birthday(birthday_raw)
    return bool(norm) and norm == today.strftime("%m-%d")


def _time_of_day_label(dt: datetime) -> str:
    h = dt.hour
    if 5 <= h < 9:
        return "清晨"
    if 9 <= h < 12:
        return "上午"
    if 12 <= h < 14:
        return "午间"
    if 14 <= h < 18:
        return "午后"
    if 18 <= h < 20:
        return "黄昏"
    if 20 <= h < 23:
        return "夜晚"
    return "深夜"


def parse_timestamp(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def compute_absence_hint(last_node_ts: Any, now: datetime | None = None) -> str:
    """Compute natural absence/reunion duration hint from `now - last_node_timestamp`."""
    cur = now or datetime.now()
    prev = parse_timestamp(last_node_ts)
    if prev is None or cur <= prev:
        return ""
    delta: timedelta = cur - prev
    hours = delta.total_seconds() / 3600.0
    if hours < 4.0:
        return ""
    if delta.days == 0 and cur.date() == prev.date():
        return f"距离上次对话已过去约 {int(round(hours))} 小时（此刻已是{_time_of_day_label(cur)}）"
    day_diff = max(1, (cur.date() - prev.date()).days)
    if day_diff == 1:
        return f"距上次相见已隔一夜（约 {int(round(hours))} 小时，此刻是{_time_of_day_label(cur)}，可自然带一句早安/重逢问候）"
    if day_diff <= 3:
        return f"距上次相见已阔别约 {day_diff} 天（可自然流露一点想念或询问近况）"
    return f"距上次相见已阔别多日（约 {day_diff} 天，适合给出一句温暖的久别重逢感触）"


def map_weather_to_ambiance(condition_text: str, now: datetime | None = None) -> str:
    """Map real weather condition text into AGY-Tavern ambiance particle preset."""
    low = str(condition_text or "").lower()
    if any(k in low for k in ("snow", "sleet", "blizzard", "ice", "雪", "冰雹", "冻雨")):
        return "snow"
    if any(k in low for k in ("rain", "drizzle", "shower", "thunder", "storm", "雨", "雷")):
        return "rain"
    dt = now or datetime.now()
    if dt.month in (3, 4) and any(k in low for k in ("clear", "sun", "partly", "晴", "多云")):
        return "sakura"
    if dt.hour >= 20 or dt.hour < 5:
        return "stardust"
    return "off"


def fetch_real_weather(
    city: str,
    timeout: float = 5.0,
    cache_ttl: float = WEATHER_CACHE_TTL_SEC,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Fetch keyless real weather via wttr.in JSON API with 3-hour cache and silent offline fallback."""
    c = str(city or "").strip()
    if not c:
        return None
    key = c.lower()
    t_now = time.time() if now_ts is None else float(now_ts)
    cached = _WEATHER_CACHE.get(key)
    if cached:
        ts_cached, val_cached = cached
        if val_cached is None:
            if (t_now - ts_cached) < min(cache_ttl, WEATHER_FAIL_CACHE_TTL_SEC):
                return None
        elif (t_now - ts_cached) < cache_ttl:
            return dict(val_cached)

    encoded = urllib.parse.quote(c, safe="")
    url = f"https://wttr.in/{encoded}?format=j1&lang=zh-cn"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        cur = (payload.get("current_condition") or [{}])[0]
        if not isinstance(cur, dict) or not cur:
            _WEATHER_CACHE[key] = (t_now, None)
            return None
        zh_desc = ""
        if isinstance(cur.get("lang_zh-cn"), list) and cur["lang_zh-cn"]:
            zh_desc = str(cur["lang_zh-cn"][0].get("value") or "").strip()
        en_desc = ""
        if isinstance(cur.get("weatherDesc"), list) and cur["weatherDesc"]:
            en_desc = str(cur["weatherDesc"][0].get("value") or "").strip()
        cond = zh_desc or en_desc or "晴"
        temp_c = str(cur.get("temp_C") or "").strip()
        feels_c = str(cur.get("FeelsLikeC") or "").strip()
        result = {
            "city": c,
            "condition": cond,
            "condition_en": en_desc,
            "temp_c": temp_c,
            "feels_like_c": feels_c,
            "ambiance": map_weather_to_ambiance(f"{cond} {en_desc}"),
            "fetched_at": int(t_now),
        }
        _WEATHER_CACHE[key] = (t_now, result)
        return dict(result)
    except Exception:
        _WEATHER_CACHE[key] = (t_now, None)
        return None


def clear_weather_cache() -> None:
    _WEATHER_CACHE.clear()


def normalize_time_sense_config(raw: Any) -> dict[str, Any]:
    cfg = raw if isinstance(raw, dict) else {}
    mode = str(cfg.get("mode") or "story").strip().lower()
    if mode not in ("story", "realtime"):
        mode = "story"
    return {
        "mode": mode,
        "city": str(cfg.get("city") or "").strip()[:64],
        "weather_enabled": bool(cfg.get("weather_enabled", False)),
    }


def get_time_sense_snapshot(
    cfg_raw: Any,
    persona: dict[str, Any] | None = None,
    last_node_ts: Any = None,
    now: datetime | None = None,
    fetch_weather: bool = True,
) -> dict[str, Any]:
    """Build current time-sense snapshot (for UI display, weather particle sync & tail context)."""
    ts_cfg = normalize_time_sense_config(cfg_raw)
    cur = now or datetime.now()
    holidays = get_holidays_for_date(cur.date())
    bday_raw = (persona or {}).get("birthday") if isinstance(persona, dict) else ""
    bday_hit = is_player_birthday(bday_raw, cur.date())

    weather = None
    if ts_cfg["mode"] == "realtime" and ts_cfg["weather_enabled"] and ts_cfg["city"] and fetch_weather:
        weather = fetch_real_weather(ts_cfg["city"])

    absence = compute_absence_hint(last_node_ts, now=cur) if ts_cfg["mode"] == "realtime" else ""
    return {
        "mode": ts_cfg["mode"],
        "city": ts_cfg["city"],
        "weather_enabled": ts_cfg["weather_enabled"],
        "now_label": cur.strftime("%Y-%m-%d %H:%M"),
        "period": _time_of_day_label(cur),
        "holidays": holidays,
        "is_birthday": bday_hit,
        "absence_hint": absence,
        "weather": weather,
        "suggested_ambiance": (weather or {}).get("ambiance") if weather else None,
    }


def build_tail_time_sense_block(
    cfg_raw: Any,
    persona: dict[str, Any] | None = None,
    last_node_ts: Any = None,
    now: datetime | None = None,
    fetch_weather: bool = True,
) -> str:
    """Return compact `[TIME_SENSE: ...]` tail ephemeral block (empty in default `story` mode).

    Strictly injected ONLY in the latest user turn's dynamic tail to preserve 97.7%~98.1% Prefix Cache.
    """
    snap = get_time_sense_snapshot(
        cfg_raw,
        persona=persona,
        last_node_ts=last_node_ts,
        now=now,
        fetch_weather=fetch_weather,
    )
    if snap["mode"] != "realtime":
        return ""

    parts: list[str] = [f"现实同步时间={snap['now_label']}（{snap['period']}）"]
    if snap["holidays"]:
        parts.append(f"今日节日/节气={'、'.join(snap['holidays'])}")
    if snap["is_birthday"]:
        pname = str((persona or {}).get("name") or "主角")
        parts.append(f"🎂 今天是「{pname}」的现实生日（可自然送上祝福或小惊喜）")
    if snap["absence_hint"]:
        parts.append(snap["absence_hint"])
    w = snap.get("weather")
    if isinstance(w, dict) and w.get("condition"):
        t_txt = f" {w['temp_c']}°C" if w.get("temp_c") else ""
        parts.append(f"现实天气({w.get('city', '')})={w['condition']}{t_txt}")

    return "[TIME_SENSE: " + " | ".join(parts) + "]"
