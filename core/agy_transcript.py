"""Antigravity Transcript Prose Recovery for AGY-Tavern Story Exporter.

When users play RP in Antigravity fast-play mode (turn-commit --brief),
session JSON nodes store compact ~50-char summaries (summary_only=True) while
the full multi-thousand-character literary prose lives in Antigravity's local
conversation transcript logs.

This module locates matching local Antigravity transcripts (zero external
dependencies), verifies session ownership to avoid cross-session leakage,
strips chat-only choice menus & collapsible status footers, and recovers the
complete novel prose on demand for HTML/Markdown ebook export.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import TavernStore


_CHOICE_HEAD_RE = re.compile(
    r"\n+(?:---+\s*\n+)?(?:#{1,4}\s*)?(?:\*\*|__)?"
    r"(?:[⚡🧭🎯✨✦🎭]?\s*)?"
    r"(?:接下来你可以|你可以选择|可选行动|行动选项|你的选择|接下来你打算|下一步行动|请选择你的行动|请选择)"
    r"[^\n]*"
)

_TRAILING_QUESTION_RE = re.compile(
    r"\n+(?:---+\s*\n+)?(?:\*\*|__)[^*\n]{0,48}你(?:接下来|现在|此刻|此时)?(?:打算|准备|想要|会怎么|怎么|先做)[^*\n]{0,36}[？?：:](?:\*\*|__)\s*$"
)

_TRAILING_HR_CHOICES_RE = re.compile(
    r"\n+---+\s*\n+(?=(?:[-*]\s*)?(?:\*\*)?(?:[A-Da-d1-4])[\.\、\)]\s*)"
)

_TRAILING_BARE_CHOICES_RE = re.compile(
    r"\n+(?:(?:[-*]\s*)?(?:\*\*)?(?:A|1)[\.\、\)]\s*(?:\*\*)?[^\n]+\n+){1}"
    r"(?:(?:[-*]\s*)?(?:\*\*)?(?:B|2)[\.\、\)]\s*(?:\*\*)?[^\n]+\n*)+"
    r"(?:(?:[-*]\s*)?(?:\*\*)?(?:C|D|3|4)[\.\、\)]\s*(?:\*\*)?[^\n]+\n*)*$"
)

_STATUS_EMOJI_CLS = r"📍🕒📖💰💳💗🎨🎤🖌️🎁⚡✨✦🎬👔💡🎒🗓️🌤️☀️🌙"
_TRAILING_BACKTICK_HUD_RE = re.compile(
    rf"(?:\n+---+\s*)?(?:\n+`[{_STATUS_EMOJI_CLS}][^`\n]*`)+\s*$"
)
_TRAILING_QUOTE_HUD_RE = re.compile(
    rf"(?:\n+---+\s*)?(?:\n+>\s*[{_STATUS_EMOJI_CLS}][^\n]*)+\s*$"
)


def locate_agy_brain_dir(
    store: TavernStore,
    brain_dir: Path | str | None = None,
) -> Path | None:
    """Locate Antigravity's local brain directory containing conversation logs."""
    if brain_dir is not None:
        raw = str(brain_dir).strip()
        if not raw:
            return None
        p = Path(raw)
        return p if p.exists() and p.is_dir() else None

    env_val = os.environ.get("AGY_BRAIN_DIR")
    if env_val is not None:
        raw = env_val.strip()
        if not raw:
            return None
        p = Path(raw)
        return p if p.exists() and p.is_dir() else None

    candidates: list[Path] = []
    try:
        # Typical path: <appDataDir>/scratch/agy-tavern -> <appDataDir>/brain
        cand = store.root.resolve().parent.parent / "brain"
        candidates.append(cand)
    except OSError:
        pass
    try:
        candidates.append(Path.home() / ".gemini" / "antigravity" / "brain")
    except RuntimeError:
        pass

    for c in candidates:
        if c.exists() and c.is_dir():
            return c
    return None


def clean_antigravity_prose(raw: str) -> str:
    """Strip Antigravity chat-only choices, <details> HUDs, and /compact tips."""
    txt = str(raw or "").replace("\r\n", "\n")
    txt = re.sub(r"<!--\s*META[\s\S]*?META\s*-->", "", txt)

    for _ in range(5):
        before = txt
        txt = re.sub(r"\n*<details>[\s\S]*?</details>\s*$", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\n+\*?[^\n]*?/compact[^\n]*\*?\s*$", "", txt, flags=re.IGNORECASE)
        txt = re.sub(
            r"\n+>?\s*\*?[（(][^)\n]*(?:回复|自由输入|选项|A\s*/\s*B|1\s*/\s*2)[^)\n]*[)）]\*?\s*$",
            "",
            txt,
        )
        txt = _TRAILING_BACKTICK_HUD_RE.sub("", txt)
        txt = _TRAILING_QUOTE_HUD_RE.sub("", txt)

        m_head = None
        for m in _CHOICE_HEAD_RE.finditer(txt):
            m_head = m
        if m_head and (len(txt) - m_head.start()) <= 2600:
            txt = txt[: m_head.start()]
        else:
            m_hr = None
            for m in _TRAILING_HR_CHOICES_RE.finditer(txt):
                m_hr = m
            if m_hr and (len(txt) - m_hr.start()) <= 2400:
                txt = txt[: m_hr.start()]
            else:
                m_list = _TRAILING_BARE_CHOICES_RE.search(txt)
                if m_list and (len(txt) - m_list.start()) <= 2000:
                    txt = txt[: m_list.start()]

        txt = _TRAILING_QUESTION_RE.sub("", txt)
        txt = re.sub(r"(?:\n+---+\s*)+$", "", txt)
        if txt == before:
            break

    cleaned = txt.strip()
    return cleaned if len(cleaned) >= 40 else str(raw or "").strip()


def _parse_iso_ts(raw: str | None) -> float | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        # Normalize trailing Z or timezone offsets safely on Python 3.10+
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=None).timestamp()
    except ValueError:
        return None


def _extract_completed_ts(generic_content: str, obj: dict[str, Any]) -> float | None:
    m = re.search(r"Completed At:\s*([0-9T:\-+Z]+)", generic_content)
    if m:
        ts = _parse_iso_ts(m.group(1))
        if ts is not None:
            return ts
    return _parse_iso_ts(str(obj.get("created_at") or ""))


def _scan_transcript_file(
    transcript_path: Path,
    session_id: str,
    active_branch: str,
    target_floors: dict[int, dict[str, Any]],
    is_bound: bool,
) -> dict[int, tuple[float, int, str]]:
    """Scan one transcript JSONL and return {floor: (score, order, cleaned_prose)}."""
    try:
        raw_text = transcript_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}

    if "turn-commit" not in raw_text and "floor" not in raw_text:
        return {}

    conv_owns_session = is_bound or (session_id in raw_text)
    objs: list[dict[str, Any]] = []
    for ln in raw_text.splitlines():
        if not ln.strip():
            continue
        try:
            item = json.loads(ln)
            if isinstance(item, dict):
                objs.append(item)
        except json.JSONDecodeError:
            continue

    dec = json.JSONDecoder()
    found: dict[int, tuple[float, int, str]] = {}

    for i, obj in enumerate(objs):
        if obj.get("type") != "GENERIC":
            continue
        content = str(obj.get("content") or "")
        idx = content.find("Command output:")
        if idx < 0:
            continue
        body = content[idx + len("Command output:") :].lstrip()
        if not body.startswith("{"):
            continue
        try:
            res, _ = dec.raw_decode(body)
        except json.JSONDecodeError:
            continue
        if not isinstance(res, dict) or "floor" not in res:
            continue
        if not (res.get("ok") or res.get("session_id") or res.get("branch")):
            continue

        res_sid = str(res.get("session_id") or "").strip()
        if res_sid and res_sid != session_id:
            continue

        try:
            fl = int(res["floor"])
        except (TypeError, ValueError):
            continue
        if fl not in target_floors:
            continue

        res_branch = str(res.get("branch") or "").strip()
        if res_branch and res_branch != active_branch:
            continue

        node = target_floors[fl]
        st = node.get("state") or {}
        loc_match = bool(res.get("loc")) and str(res.get("loc")) == str(st.get("location") or "")
        time_match = bool(res.get("time")) and str(res.get("time")) == str(st.get("time") or "")
        if not (res_sid == session_id or conv_owns_session or (loc_match and time_match)):
            continue

        best_prose = ""
        for j in range(i + 1, min(len(objs), i + 10)):
            nxt = objs[j]
            if nxt.get("type") == "USER_INPUT":
                break
            if nxt.get("type") == "PLANNER_RESPONSE":
                cand = str(nxt.get("content") or "").strip()
                if len(cand) >= 100 and len(cand) > len(best_prose):
                    best_prose = cand
        if not best_prose:
            continue

        cleaned = clean_antigravity_prose(best_prose)
        if not cleaned:
            continue

        # Lower score is better: prioritize timestamp proximity & explicit session_id
        node_ts = _parse_iso_ts(str(node.get("timestamp") or ""))
        step_ts = _extract_completed_ts(content, obj)
        if node_ts is not None and step_ts is not None:
            delta = abs(node_ts - step_ts)
        else:
            delta = 86400.0
        bonus = 0.0 if (res_sid == session_id or is_bound) else 600.0
        score = delta + bonus

        prev = found.get(fl)
        if prev is None or score < prev[0] or (score == prev[0] and i > prev[1]):
            found[fl] = (score, i, cleaned)

    return found


def recover_antigravity_prose(
    store: TavernStore,
    session: dict[str, Any],
    chain: list[dict[str, Any]],
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Recover full Antigravity narrative prose for summary_only floors on a branch."""
    target_floors: dict[int, dict[str, Any]] = {}
    for node in chain:
        if str(node.get("role") or "assistant") == "assistant" and bool(node.get("summary_only")):
            target_floors[int(node.get("floor", 0))] = node

    if not target_floors:
        return {
            "prose_by_floor": {},
            "summary_only_total": 0,
            "recovered_count": 0,
            "missing_floors": [],
            "sources": [],
        }

    brain_root = locate_agy_brain_dir(store, brain_dir=brain_dir)
    if brain_root is None:
        return {
            "prose_by_floor": {},
            "summary_only_total": len(target_floors),
            "recovered_count": 0,
            "missing_floors": sorted(target_floors.keys()),
            "sources": [],
        }

    session_id = str(session.get("id") or "")
    active_branch = str(session.get("active_branch") or "main")

    cfg = store.get_config()
    bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), dict) else {}
    bound_cids = [
        str(cid)
        for cid, info in bindings.items()
        if isinstance(info, dict) and str(info.get("session_id") or "") == session_id
    ]

    def _pick_log(cid_dir: Path) -> Path | None:
        logs = cid_dir / ".system_generated" / "logs"
        for fname in ("transcript_full.jsonl", "transcript.jsonl"):
            p = logs / fname
            if p.exists() and p.is_file():
                return p
        return None

    ordered_candidates: list[tuple[str, Path, bool]] = []
    seen_cids: set[str] = set()
    for cid in bound_cids:
        lp = _pick_log(brain_root / cid)
        if lp is not None:
            ordered_candidates.append((cid, lp, True))
            seen_cids.add(cid)

    others: list[tuple[float, str, Path]] = []
    try:
        for d in brain_root.iterdir():
            if not d.is_dir() or d.name in seen_cids:
                continue
            lp = _pick_log(d)
            if lp is not None:
                try:
                    mtime = lp.stat().st_mtime
                except OSError:
                    mtime = 0.0
                others.append((mtime, d.name, lp))
    except OSError:
        pass
    others.sort(key=lambda x: x[0], reverse=True)
    for _, cid, lp in others:
        ordered_candidates.append((cid, lp, False))

    best_by_floor: dict[int, tuple[float, int, str]] = {}
    sources: list[str] = []

    for cid, lp, is_bound in ordered_candidates:
        # Stop scanning non-bound transcripts once every target floor is matched
        if not is_bound and len(best_by_floor) >= len(target_floors):
            break
        hits = _scan_transcript_file(lp, session_id, active_branch, target_floors, is_bound)
        if not hits:
            continue
        used_this_source = False
        for fl, triple in hits.items():
            prev = best_by_floor.get(fl)
            if prev is None or triple[0] < prev[0]:
                best_by_floor[fl] = triple
                used_this_source = True
        if used_this_source:
            sources.append(cid)

    prose_by_floor = {fl: triple[2] for fl, triple in best_by_floor.items()}
    missing = sorted(set(target_floors.keys()) - set(prose_by_floor.keys()))
    return {
        "prose_by_floor": prose_by_floor,
        "summary_only_total": len(target_floors),
        "recovered_count": len(prose_by_floor),
        "missing_floors": missing,
        "sources": sources,
    }
