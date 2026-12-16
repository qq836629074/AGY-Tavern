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
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

_LIVE_RECOVER_LOCK = threading.Lock()
_LIVE_RECOVER_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_LIVE_RECOVER_MAX = 32

# Per-transcript-file commit index cache:
# path_str -> (mtime_ns, size, list[(line_idx, commit_dict, step_ts, cleaned_prose)], mention_text_excerpt_or_none)
# Keeping only extracted commits (never raw multi-MB buffers) avoids re-reading unchanged brain/ logs.
_FILE_COMMIT_CACHE_LOCK = threading.Lock()
_FILE_COMMIT_CACHE: dict[str, tuple[int, int, list[tuple[int, dict[str, Any], float | None, str]], bool]] = {}
_FILE_COMMIT_CACHE_MAX = 256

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
        if dt.tzinfo is not None:
            return dt.astimezone().timestamp()
        return dt.timestamp()
    except ValueError:
        return None


def _extract_completed_ts(generic_content: str, obj: dict[str, Any]) -> float | None:
    m = re.search(r"Completed At:\s*([0-9T:\-+Z]+)", generic_content)
    if m:
        ts = _parse_iso_ts(m.group(1))
        if ts is not None:
            return ts
    return _parse_iso_ts(str(obj.get("created_at") or ""))


def _parse_jsonl_line_bytes(raw_line: bytes) -> dict[str, Any] | None:
    if not raw_line or not raw_line.strip():
        return None
    try:
        obj = json.loads(raw_line.decode("utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


_NON_LOCAL_AGY_BOUND_IDS = frozenset(("gemini_web", "web", "api", "manual", "browser"))


def _extract_file_commits(
    transcript_path: Path,
    *,
    require_bytes_needle: bytes | None = None,
) -> tuple[list[tuple[int, dict[str, Any], float | None, str]], bool]:
    """Extract and cache valid tavern commit records from one transcript JSONL.

    Only decodes/parses JSONL lines that actually look like GENERIC Command output
    blocks containing ``"floor"``, plus their ±10 neighboring lines — avoiding
    full-file JSON parsing on multi-tens-of-MB coding transcripts. Prose cleanup
    is deferred until a commit actually matches the requested session & floor.
    """
    cache_key = str(transcript_path)
    try:
        st = transcript_path.stat()
    except OSError:
        return ([], False)
    mtime_ns = st.st_mtime_ns
    size = st.st_size

    with _FILE_COMMIT_CACHE_LOCK:
        cached = _FILE_COMMIT_CACHE.get(cache_key)
        if cached and cached[0] == mtime_ns and cached[1] == size:
            return (cached[2], cached[3])

    try:
        raw_bytes = transcript_path.read_bytes()
    except OSError:
        return ([], False)

    # Ultra-fast byte-level prefilter before line splitting or JSON parsing
    if (
        b"Command output:" not in raw_bytes
        or b"PLANNER_RESPONSE" not in raw_bytes
        or (b'\\"floor\\"' not in raw_bytes and b'"floor"' not in raw_bytes)
    ):
        with _FILE_COMMIT_CACHE_LOCK:
            if len(_FILE_COMMIT_CACHE) >= _FILE_COMMIT_CACHE_MAX:
                _FILE_COMMIT_CACHE.pop(next(iter(_FILE_COMMIT_CACHE)))
            _FILE_COMMIT_CACHE[cache_key] = (mtime_ns, size, [], False)
        return ([], False)

    # For huge non-bound logs in live polling, skip line-splitting if session_id isn't even present
    if require_bytes_needle and len(raw_bytes) > 4 * 1024 * 1024 and require_bytes_needle not in raw_bytes:
        return ([], False)

    has_tavern_marker = (b"turn-commit" in raw_bytes) or (b"tavern.py" in raw_bytes)
    raw_lines = raw_bytes.splitlines()
    dec = json.JSONDecoder()
    parsed_cache: dict[int, dict[str, Any] | None] = {}

    def _get_obj(idx: int) -> dict[str, Any] | None:
        if idx not in parsed_cache:
            parsed_cache[idx] = _parse_jsonl_line_bytes(raw_lines[idx])
        return parsed_cache[idx]

    extracted: list[tuple[int, dict[str, Any], float | None, str]] = []
    total_lines = len(raw_lines)

    for i, raw_ln in enumerate(raw_lines):
        if (
            b"GENERIC" not in raw_ln
            or b"Command output:" not in raw_ln
            or (b'\\"floor\\"' not in raw_ln and b'"floor"' not in raw_ln)
        ):
            continue
        obj = _get_obj(i)
        if not obj or obj.get("type") != "GENERIC":
            continue
        content = str(obj.get("content") or "")
        if "Command output:" not in content or '"floor"' not in content:
            continue

        # Extract all JSON commit payloads after every "Command output:" block,
        # skipping leading stderr/launcher warnings (e.g. Python 3.14 "Failed to find real location...")
        parsed_commits: list[dict[str, Any]] = []
        search_pos = 0
        while True:
            idx = content.find("Command output:", search_pos)
            if idx < 0:
                break
            search_pos = idx + len("Command output:")
            next_hdr = content.find("\nCreated At:", search_pos)
            block = content[search_pos:next_hdr] if next_hdr > search_pos else content[search_pos:]
            for m_brace in re.finditer(r"(?:^|\n)\s*(\{)", block):
                try:
                    cand_obj, _ = dec.raw_decode(block, m_brace.start(1))
                except json.JSONDecodeError:
                    continue
                if (
                    isinstance(cand_obj, dict)
                    and "floor" in cand_obj
                    and (cand_obj.get("ok") or cand_obj.get("session_id") or cand_obj.get("branch"))
                ):
                    parsed_commits.append(cand_obj)
                    break

        if not parsed_commits:
            continue

        best_prose = ""
        for j in range(i + 1, min(total_lines, i + 10)):
            if b"USER_INPUT" not in raw_lines[j] and b"PLANNER_RESPONSE" not in raw_lines[j]:
                continue
            nxt = _get_obj(j)
            if not nxt:
                continue
            if nxt.get("type") == "USER_INPUT":
                break
            if nxt.get("type") == "PLANNER_RESPONSE":
                cand = str(nxt.get("content") or "").strip()
                if len(cand) >= 100 and len(cand) > len(best_prose):
                    best_prose = cand
        if not best_prose:
            # Fallback for models that emit prose before invoking turn-commit
            for j in range(i - 1, max(-1, i - 6), -1):
                if b"USER_INPUT" not in raw_lines[j] and b"PLANNER_RESPONSE" not in raw_lines[j]:
                    continue
                prv = _get_obj(j)
                if not prv:
                    continue
                if prv.get("type") == "USER_INPUT":
                    break
                if prv.get("type") == "PLANNER_RESPONSE":
                    cand = str(prv.get("content") or "").strip()
                    if len(cand) >= 100 and len(cand) > len(best_prose):
                        best_prose = cand
        if not best_prose:
            continue

        step_ts = _extract_completed_ts(content, obj)
        for res in parsed_commits:
            extracted.append((i, res, step_ts, best_prose))

    with _FILE_COMMIT_CACHE_LOCK:
        if len(_FILE_COMMIT_CACHE) >= _FILE_COMMIT_CACHE_MAX:
            _FILE_COMMIT_CACHE.pop(next(iter(_FILE_COMMIT_CACHE)))
        _FILE_COMMIT_CACHE[cache_key] = (mtime_ns, size, extracted, has_tavern_marker)
    return (extracted, has_tavern_marker)


def _scan_transcript_file(
    transcript_path: Path,
    session_id: str,
    active_branch: str,
    target_floors: dict[int, dict[str, Any]],
    is_bound: bool,
    *,
    fast_live: bool = False,
) -> dict[int, tuple[float, int, str]]:
    """Scan one transcript JSONL and return {floor: (score, order, cleaned_prose)}."""
    needle = (session_id.encode("utf-8") if (fast_live and not is_bound and session_id) else None)
    extracted, has_tavern_marker = _extract_file_commits(transcript_path, require_bytes_needle=needle)
    if not extracted:
        return {}

    has_sid_in_commits = any(
        str(res.get("session_id") or "").strip() == session_id
        for _, res, _, _ in extracted
    )
    if not is_bound and not has_sid_in_commits and not has_tavern_marker:
        return {}

    conv_owns_session = is_bound or has_sid_in_commits
    checked_raw_sid = False
    found: dict[int, tuple[float, int, str]] = {}

    for i, res, step_ts, raw_prose in extracted:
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
            if not checked_raw_sid and session_id:
                checked_raw_sid = True
                try:
                    if session_id.encode("utf-8") in transcript_path.read_bytes():
                        conv_owns_session = True
                except OSError:
                    pass
            if not conv_owns_session:
                continue

        cleaned = clean_antigravity_prose(raw_prose)
        if not cleaned:
            continue

        # Lower score is better: prioritize timestamp proximity & explicit session_id
        node_ts = _parse_iso_ts(str(node.get("timestamp") or ""))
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


def needs_prose_recovery(node: dict[str, Any]) -> bool:
    """Return True when an assistant node needs prose recovery from Antigravity logs.

    Covers both explicit fast-play ``summary_only=True`` floors and Antigravity
    ``turn-commit`` floors where ``--brief``/``--reply`` was omitted (empty active swipe).
    """
    if str(node.get("role") or "assistant") != "assistant":
        return False
    if bool(node.get("summary_only")):
        return True
    swipes = node.get("swipes") or [""]
    aidx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1) if swipes else 0
    raw = str(swipes[aidx] if swipes else "").strip()
    return not raw


def recover_antigravity_prose(
    store: TavernStore,
    session: dict[str, Any],
    chain: list[dict[str, Any]],
    brain_dir: Path | str | None = None,
    *,
    max_unbound_scan: int | None = None,
    fast_live: bool = False,
) -> dict[str, Any]:
    """Recover full Antigravity narrative prose for summary_only or empty floors on a branch."""
    target_floors: dict[int, dict[str, Any]] = {}
    for node in chain:
        if needs_prose_recovery(node):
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
    bound_cids: list[str] = []
    sess_bound = str(session.get("bound_conv_id") or "").strip()
    if sess_bound:
        bound_cids.append(sess_bound)
    for cid, info in bindings.items():
        if isinstance(info, dict) and str(info.get("session_id") or "") == session_id:
            scid = str(cid).strip()
            if scid and scid not in bound_cids:
                bound_cids.append(scid)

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

    if max_unbound_scan is None or max_unbound_scan > 0:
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
        if max_unbound_scan is not None:
            others = others[:max_unbound_scan]
        for _, cid, lp in others:
            ordered_candidates.append((cid, lp, False))

    best_by_floor: dict[int, tuple[float, int, str]] = {}
    sources: list[str] = []

    for cid, lp, is_bound in ordered_candidates:
        # Stop scanning non-bound transcripts once every target floor is matched
        if not is_bound and len(best_by_floor) >= len(target_floors):
            break
        hits = _scan_transcript_file(
            lp,
            session_id,
            active_branch,
            target_floors,
            is_bound,
            fast_live=fast_live,
        )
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


def _build_transcript_fingerprint(
    store: TavernStore,
    session: dict[str, Any],
    target_floors: tuple[int, ...],
    brain_root: Path,
) -> tuple[Any, ...]:
    """Compute a fast stat-only fingerprint for live Web UI polling cache."""
    session_id = str(session.get("id") or "")
    active_branch = str(session.get("active_branch") or "main")
    cfg = store.get_config()
    bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), dict) else {}
    bound_cids: list[str] = []
    sess_bound = str(session.get("bound_conv_id") or "").strip()
    if sess_bound:
        bound_cids.append(sess_bound)
    for cid, info in bindings.items():
        if isinstance(info, dict) and str(info.get("session_id") or "") == session_id:
            scid = str(cid).strip()
            if scid and scid not in bound_cids:
                bound_cids.append(scid)

    def _stat_log(cid_dir: Path) -> tuple[str, int, int] | None:
        logs = cid_dir / ".system_generated" / "logs"
        for fname in ("transcript_full.jsonl", "transcript.jsonl"):
            p = logs / fname
            try:
                st = p.stat()
                return (f"{cid_dir.name}/{fname}", st.st_mtime_ns, st.st_size)
            except OSError:
                continue
        return None

    sig_entries: list[tuple[str, int, int]] = []
    seen: set[str] = set()
    for cid in bound_cids:
        entry = _stat_log(brain_root / cid)
        if entry:
            sig_entries.append(entry)
            seen.add(cid)

    recent: list[tuple[int, str, int]] = []
    try:
        for d in brain_root.iterdir():
            if not d.is_dir() or d.name in seen:
                continue
            entry = _stat_log(d)
            if entry:
                recent.append((entry[1], entry[0], entry[2]))
    except OSError:
        pass
    recent.sort(key=lambda x: x[0], reverse=True)
    for mtime_ns, name, size in recent[:6]:
        sig_entries.append((name, mtime_ns, size))

    return (str(brain_root), session_id, active_branch, target_floors, tuple(sig_entries))


def recover_antigravity_prose_cached(
    store: TavernStore,
    session: dict[str, Any],
    chain: list[dict[str, Any]],
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Cached live prose recovery safe for frequent Web UI state polling."""
    target_floors = tuple(
        sorted(
            int(n.get("floor", 0))
            for n in chain
            if needs_prose_recovery(n)
        )
    )
    if not target_floors:
        return {
            "prose_by_floor": {},
            "summary_only_total": 0,
            "recovered_count": 0,
            "missing_floors": [],
            "sources": [],
        }

    sess_bound_low = str(session.get("bound_conv_id") or "").strip().lower()
    if sess_bound_low in _NON_LOCAL_AGY_BOUND_IDS:
        return {
            "prose_by_floor": {},
            "summary_only_total": len(target_floors),
            "recovered_count": 0,
            "missing_floors": list(target_floors),
            "sources": [],
        }

    brain_root = locate_agy_brain_dir(store, brain_dir=brain_dir)
    if brain_root is None:
        return {
            "prose_by_floor": {},
            "summary_only_total": len(target_floors),
            "recovered_count": 0,
            "missing_floors": list(target_floors),
            "sources": [],
        }

    cache_key = f"{session.get('id', '')}::{session.get('active_branch', 'main')}"
    fp = _build_transcript_fingerprint(store, session, target_floors, brain_root)
    with _LIVE_RECOVER_LOCK:
        hit = _LIVE_RECOVER_CACHE.get(cache_key)
        if hit and hit[0] == fp:
            return hit[1]

    result = recover_antigravity_prose(
        store,
        session,
        chain,
        brain_dir=brain_root,
        max_unbound_scan=6,
        fast_live=True,
    )
    with _LIVE_RECOVER_LOCK:
        if len(_LIVE_RECOVER_CACHE) >= _LIVE_RECOVER_MAX:
            _LIVE_RECOVER_CACHE.pop(next(iter(_LIVE_RECOVER_CACHE)))
        _LIVE_RECOVER_CACHE[cache_key] = (fp, result)
    return result
