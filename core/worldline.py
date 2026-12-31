"""Dynamic Worldline Overlay & Character Memoirs engine (M2 Part 1).

Provides per-branch isolated storage under:
    <sessions_dir>/<safe_sid>/branches/<safe_branch>/
        - worldline_overlay.json
        - pending_worldline_diffs.json
        - worldline_snapshots/<timestamp>_F<floor>.json (rolling cap: 20)

Zero third-party dependencies (pure Python 3.10+ stdlib).
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .session import now_iso

MAX_WORLDLINE_SNAPSHOTS = 20
VALID_OVERLAY_MODES = ("override", "suppress", "append", "add")

_WIN_RESERVED_CHARS_RE = re.compile(r'[<>:"/\\|?*]')
_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}
_SNAPSHOT_NAME_RE = re.compile(r"^.+?_F(-?\d+)(?:_\d+)?\.json$")
_FALLBACK_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Safe path & atomic I/O helpers
# ---------------------------------------------------------------------------

def sanitize_worldline_segment(raw_value: Any, *, label: str = "id") -> str:
    """Strictly validate a single path segment (session_id / branch_id).

    Blocks path traversal (`..`), path separators (`/` and `\\`), control chars,
    Windows reserved characters (`<>:"|?*`), trailing dots, and DOS device names,
    while preserving Unicode / Chinese identifiers.
    """
    ident = str(raw_value or "").strip()
    if (
        not ident
        or ident in (".", "..")
        or ".." in ident
        or "/" in ident
        or "\\" in ident
        or "\x00" in ident
        or ident.endswith(".")
        or any(ord(ch) < 32 for ch in ident)
        or _WIN_RESERVED_CHARS_RE.search(ident)
    ):
        raise ValueError(f"非法 {label}: {raw_value!r}")
    stem = ident.split(".", 1)[0].upper()
    if stem in _WIN_RESERVED_NAMES:
        raise ValueError(f"非法保留 {label}: {raw_value!r}")
    return ident


def _safe_child_file(base_dir: Path, filename: str, *, must_end_with: str = ".json") -> Path:
    """Resolve a single-level filename inside `base_dir` safely."""
    name = sanitize_worldline_segment(filename, label="filename")
    if must_end_with and not name.lower().endswith(must_end_with.lower()):
        raise ValueError(f"非法文件名后缀: {filename!r}")
    base_resolved = base_dir.resolve()
    cand = (base_resolved / name).resolve()
    if not cand.is_relative_to(base_resolved) or cand.parent != base_resolved:
        raise ValueError(f"文件路径越界被拦截: {filename!r}")
    return cand


@contextlib.contextmanager
def _with_store_lock(store: Any) -> Iterator[None]:
    """Use TavernStore._store_lock() if available, else process-local RLock."""
    lock_fn = getattr(store, "_store_lock", None)
    if callable(lock_fn):
        with lock_fn():
            yield
    else:
        with _FALLBACK_LOCK:
            yield


def _sessions_root(store: Any) -> Path:
    sdir = getattr(store, "sessions_dir", None)
    if sdir is None:
        raise ValueError("store 缺少 sessions_dir 属性")
    return Path(sdir)


def worldline_branch_dir(store: Any, session_id: str, branch_id: str = "main") -> Path:
    """Return `<sessions_dir>/<safe_sid>/branches/<safe_branch>` with traversal protection."""
    root = _sessions_root(store).resolve()
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    bdir = (root / safe_sid / "branches" / safe_branch).resolve()
    if not bdir.is_relative_to(root):
        raise ValueError(f"世界线路径越界被拦截: {session_id!r} / {branch_id!r}")
    return bdir


def _overlay_path(store: Any, session_id: str, branch_id: str = "main") -> Path:
    return worldline_branch_dir(store, session_id, branch_id) / "worldline_overlay.json"


def _pending_path(store: Any, session_id: str, branch_id: str = "main") -> Path:
    return worldline_branch_dir(store, session_id, branch_id) / "pending_worldline_diffs.json"


def _snapshots_dir(store: Any, session_id: str, branch_id: str = "main") -> Path:
    return worldline_branch_dir(store, session_id, branch_id) / "worldline_snapshots"


def _atomic_write_json(path: Path, data: Any) -> None:
    """Crash-safe atomic JSON write via unique temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(4):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return None
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else None


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------

def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _normalize_keys(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [x.strip() for x in re.split(r"[,，\n;；]+", raw) if x.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        items = []
    return list(dict.fromkeys(items))


def _normalize_entry(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    uid = str(src.get("uid") or "").strip() or f"wl_{uuid.uuid4().hex[:8]}"
    mode = str(src.get("mode") or "add").strip().lower()
    if mode not in VALID_OVERLAY_MODES:
        mode = "add"
    target_base_uid = str(src.get("target_base_uid") or "").strip()
    category = str(src.get("category") or "plot_change").strip() or "plot_change"
    keys = _normalize_keys(src.get("keys"))
    title = str(src.get("title") or src.get("comment") or "").strip()
    content = str(src.get("content") or "").strip()
    source_floor = max(0, _safe_int(src.get("source_floor"), 0))
    enabled = bool(src.get("enabled", True))
    return {
        "uid": uid,
        "mode": mode,
        "target_base_uid": target_base_uid,
        "category": category,
        "keys": keys,
        "title": title,
        "content": content,
        "source_floor": source_floor,
        "enabled": enabled,
    }


def _normalize_memoir(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    uid = str(src.get("uid") or "").strip() or f"mem_{uuid.uuid4().hex[:8]}"
    entity_name = str(src.get("entity_name") or "").strip()
    title = str(src.get("title") or "").strip()
    keys = _normalize_keys(src.get("keys"))
    raw_range = src.get("floor_range")
    if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
        f0 = max(0, _safe_int(raw_range[0], 0))
        f1 = max(f0, _safe_int(raw_range[1], f0))
    elif isinstance(raw_range, (list, tuple)) and len(raw_range) == 1:
        f0 = max(0, _safe_int(raw_range[0], 0))
        f1 = f0
    else:
        f0, f1 = 0, 0
    content = str(src.get("content") or "").strip()
    enabled = bool(src.get("enabled", True))
    user_edited = bool(src.get("user_edited", False))
    locked = bool(src.get("locked", user_edited))
    updated_at = str(src.get("updated_at") or "").strip()
    return {
        "uid": uid,
        "entity_name": entity_name,
        "title": title,
        "keys": keys,
        "floor_range": [f0, f1],
        "content": content,
        "enabled": enabled,
        "user_edited": user_edited,
        "locked": locked,
        "updated_at": updated_at,
    }


def _normalize_overlay(
    raw: Any,
    session_id: str,
    branch_id: str,
    *,
    touch_updated_at: bool = False,
) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    entries_raw = src.get("entries")
    memoirs_raw = src.get("memoirs")
    entries = [
        _normalize_entry(e)
        for e in (entries_raw if isinstance(entries_raw, list) else [])
        if isinstance(e, dict)
    ]
    memoirs = [
        _normalize_memoir(m)
        for m in (memoirs_raw if isinstance(memoirs_raw, list) else [])
        if isinstance(m, dict)
    ]
    updated_at = now_iso() if touch_updated_at else str(src.get("updated_at") or "")
    return {
        "schema_version": 1,
        "session_id": session_id,
        "branch_id": branch_id,
        "updated_at": updated_at,
        "entries": entries,
        "memoirs": memoirs,
    }


def _normalize_pending_item(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    diff_id = str(src.get("diff_id") or "").strip() or f"diff_{uuid.uuid4().hex[:8]}"
    mode = str(src.get("mode") or "add").strip().lower()
    if mode not in VALID_OVERLAY_MODES:
        mode = "add"
    return {
        "diff_id": diff_id,
        "mode": mode,
        "target_base_uid": str(src.get("target_base_uid") or "").strip(),
        "base_title": str(src.get("base_title") or "").strip(),
        "base_excerpt": str(src.get("base_excerpt") or "").strip(),
        "category": str(src.get("category") or "plot_change").strip() or "plot_change",
        "keys": _normalize_keys(src.get("keys")),
        "title": str(src.get("title") or "").strip(),
        "content": str(src.get("content") or "").strip(),
        "source_floor": max(0, _safe_int(src.get("source_floor"), 0)),
        "reason": str(src.get("reason") or "").strip(),
        "created_at": str(src.get("created_at") or "").strip() or now_iso(),
    }


def _diff_dedupe_key(item: dict[str, Any]) -> tuple[str, str, str]:
    mode = str(item.get("mode") or "").strip().lower()
    target = str(item.get("target_base_uid") or "").strip()
    title = re.sub(r"\s+", " ", str(item.get("title") or "").strip()).lower()
    return (mode, target, title)


def _memoir_dedupe_key(item: dict[str, Any]) -> tuple[str, str]:
    entity = str(item.get("entity_name") or "").strip().lower()
    content = re.sub(r"\s+", " ", str(item.get("content") or "").strip()).lower()
    return (entity, content)


# ---------------------------------------------------------------------------
# Overlay CRUD & Snapshots
# ---------------------------------------------------------------------------

def load_worldline_overlay(store: Any, session_id: str, branch_id: str = "main") -> dict[str, Any]:
    """Load and normalize `worldline_overlay.json` for a branch (empty overlay if missing)."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    path = _overlay_path(store, safe_sid, safe_branch)
    data = _read_json_dict(path)
    return _normalize_overlay(data, safe_sid, safe_branch, touch_updated_at=False)


def _prune_old_snapshots(snap_dir: Path, keep: int = MAX_WORLDLINE_SNAPSHOTS) -> None:
    if not snap_dir.is_dir():
        return
    files = [p for p in snap_dir.iterdir() if p.is_file() and p.suffix.lower() == ".json"]
    if len(files) <= keep:
        return
    files.sort(key=lambda p: (p.stat().st_mtime, p.name))
    for old_p in files[:-keep]:
        try:
            old_p.unlink()
        except OSError:
            pass


def create_worldline_snapshot(
    store: Any,
    session_id: str,
    branch_id: str = "main",
    *,
    floor: int = 0,
    overlay: dict[str, Any] | None = None,
) -> str:
    """Create a rolling backup snapshot under `worldline_snapshots/<timestamp>_F<floor>.json`."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    safe_floor = max(0, _safe_int(floor, 0))

    with _with_store_lock(store):
        snap_dir = _snapshots_dir(store, safe_sid, safe_branch)
        snap_dir.mkdir(parents=True, exist_ok=True)
        payload = (
            _normalize_overlay(overlay, safe_sid, safe_branch, touch_updated_at=False)
            if overlay is not None
            else load_worldline_overlay(store, safe_sid, safe_branch)
        )
        if not payload.get("updated_at"):
            payload["updated_at"] = now_iso()

        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        fname = f"{ts}_F{safe_floor}.json"
        target = snap_dir / fname
        idx = 1
        while target.exists():
            fname = f"{ts}_F{safe_floor}_{idx}.json"
            target = snap_dir / fname
            idx += 1

        _atomic_write_json(target, payload)
        _prune_old_snapshots(snap_dir, keep=MAX_WORLDLINE_SNAPSHOTS)
        return fname


def save_worldline_overlay(
    store: Any,
    session_id: str,
    branch_id: str,
    overlay: dict[str, Any],
    *,
    create_snapshot: bool = False,
    snapshot_floor: int = 0,
) -> dict[str, Any]:
    """Persist `worldline_overlay.json` atomically, optionally snapshotting prior state first."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    with _with_store_lock(store):
        if create_snapshot:
            prev = load_worldline_overlay(store, safe_sid, safe_branch)
            create_worldline_snapshot(
                store,
                safe_sid,
                safe_branch,
                floor=snapshot_floor,
                overlay=prev,
            )

        normalized = _normalize_overlay(overlay, safe_sid, safe_branch, touch_updated_at=True)
        _atomic_write_json(_overlay_path(store, safe_sid, safe_branch), normalized)
        return copy.deepcopy(normalized)


def list_worldline_snapshots(store: Any, session_id: str, branch_id: str = "main") -> list[dict[str, Any]]:
    """List saved snapshots newest-first with floor, updated_at, entry_count, and memoir_count."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    snap_dir = _snapshots_dir(store, safe_sid, safe_branch)
    if not snap_dir.is_dir():
        return []

    files = [p for p in snap_dir.iterdir() if p.is_file() and p.suffix.lower() == ".json"]
    files.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)

    out: list[dict[str, Any]] = []
    for p in files:
        m = _SNAPSHOT_NAME_RE.match(p.name)
        floor = _safe_int(m.group(1), 0) if m else 0
        updated_at = ""
        entry_count = 0
        memoir_count = 0
        try:
            obj = _read_json_dict(p)
            if obj is not None:
                updated_at = str(obj.get("updated_at") or "")
                entries = obj.get("entries")
                memoirs = obj.get("memoirs")
                entry_count = len(entries) if isinstance(entries, list) else 0
                memoir_count = len(memoirs) if isinstance(memoirs, list) else 0
        except Exception:
            pass
        out.append(
            {
                "name": p.name,
                "floor": floor,
                "updated_at": updated_at,
                "entry_count": entry_count,
                "memoir_count": memoir_count,
            }
        )
    return out


def rollback_worldline_snapshot(
    store: Any,
    session_id: str,
    branch_id: str,
    snapshot_name: str,
    *,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Safely restore a named snapshot, auto-snapshotting current state before rollback."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    with _with_store_lock(store):
        snap_dir = _snapshots_dir(store, safe_sid, safe_branch)
        snap_path = _safe_child_file(snap_dir, snapshot_name, must_end_with=".json")
        if not snap_path.is_file():
            raise FileNotFoundError(f"世界线快照不存在: {snapshot_name}")

        snap_obj = _read_json_dict(snap_path)
        if snap_obj is None:
            raise ValueError(f"世界线快照损坏或格式无效: {snapshot_name}")

        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            snap_obj,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


# ---------------------------------------------------------------------------
# Branch lifecycle operations
# ---------------------------------------------------------------------------

def copy_branch_worldline(
    store: Any,
    session_id: str,
    src_branch: str,
    dst_branch: str,
    *,
    max_floor: int | None = None,
) -> dict[str, Any]:
    """Deep-copy `worldline_overlay.json` from `src_branch` to `dst_branch`, optionally capping by floor."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_src = sanitize_worldline_segment(src_branch, label="src_branch")
    safe_dst = sanitize_worldline_segment(dst_branch, label="dst_branch")

    with _with_store_lock(store):
        src_path = _overlay_path(store, safe_sid, safe_src)
        src_exists = src_path.is_file()
        src_overlay = load_worldline_overlay(store, safe_sid, safe_src)
        copied = copy.deepcopy(src_overlay)

        if max_floor is not None:
            cap = _safe_int(max_floor, 0)
            copied["entries"] = [
                e for e in copied.get("entries", [])
                if _safe_int(e.get("source_floor"), 0) <= cap
            ]
            copied["memoirs"] = [
                m for m in copied.get("memoirs", [])
                if _safe_int((m.get("floor_range") or [0, 0])[0], 0) <= cap
            ]

        if not src_exists and not copied["entries"] and not copied["memoirs"]:
            return _normalize_overlay(copied, safe_sid, safe_dst, touch_updated_at=False)

        return save_worldline_overlay(
            store,
            safe_sid,
            safe_dst,
            copied,
            create_snapshot=False,
        )


def rename_branch_worldline(store: Any, session_id: str, old_branch: str, new_branch: str) -> bool:
    """Rename a branch's worldline directory and update stored branch_id metadata."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_old = sanitize_worldline_segment(old_branch, label="old_branch")
    safe_new = sanitize_worldline_segment(new_branch, label="new_branch")
    if safe_old == safe_new:
        return False

    with _with_store_lock(store):
        old_dir = worldline_branch_dir(store, safe_sid, safe_old)
        if not old_dir.exists():
            return False
        new_dir = worldline_branch_dir(store, safe_sid, safe_new)
        if new_dir.exists():
            raise ValueError(f"目标分支世界线目录已存在: {safe_new}")

        new_dir.parent.mkdir(parents=True, exist_ok=True)
        old_dir.rename(new_dir)

        ov_path = new_dir / "worldline_overlay.json"
        ov_data = _read_json_dict(ov_path)
        if ov_data is not None:
            ov_data["session_id"] = safe_sid
            ov_data["branch_id"] = safe_new
            _atomic_write_json(ov_path, ov_data)

        pd_path = new_dir / "pending_worldline_diffs.json"
        pd_data = _read_json_dict(pd_path)
        if pd_data is not None:
            pd_data["session_id"] = safe_sid
            pd_data["branch_id"] = safe_new
            _atomic_write_json(pd_path, pd_data)

        return True


def delete_branch_worldline(store: Any, session_id: str, branch_name: str) -> bool:
    """Remove a branch's isolated worldline directory if present."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_name, label="branch_name")

    with _with_store_lock(store):
        bdir = worldline_branch_dir(store, safe_sid, safe_branch)
        if not bdir.exists():
            return False
        shutil.rmtree(bdir)
        return True


def delete_session_worldlines(store: Any, session_id: str) -> bool:
    """Remove the entire per-session worldline directory tree `<sessions_dir>/<safe_sid>`."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    root = _sessions_root(store).resolve()
    sdir = (root / safe_sid).resolve()
    if not sdir.is_relative_to(root) or sdir.parent != root:
        raise ValueError(f"会话世界线目录越界被拦截: {session_id!r}")

    with _with_store_lock(store):
        if not sdir.exists():
            return False
        shutil.rmtree(sdir)
        return True


# ---------------------------------------------------------------------------
# Entry & Memoir mutations
# ---------------------------------------------------------------------------

def upsert_worldline_entry(
    store: Any,
    session_id: str,
    branch_id: str,
    entry_data: dict[str, Any],
    *,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Insert or update a worldline overlay entry by `uid` (auto-snapshotting prior state)."""
    if not isinstance(entry_data, dict):
        raise ValueError("entry_data 必须为字典对象")
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    with _with_store_lock(store):
        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        entries = list(overlay.get("entries") or [])
        raw_uid = str(entry_data.get("uid") or "").strip()

        idx_found = -1
        if raw_uid:
            for i, ex in enumerate(entries):
                if str(ex.get("uid") or "") == raw_uid:
                    idx_found = i
                    break

        if idx_found >= 0:
            merged = {**entries[idx_found], **entry_data, "uid": raw_uid}
            entries[idx_found] = _normalize_entry(merged)
        else:
            norm = _normalize_entry(entry_data)
            if current_floor > 0 and "source_floor" not in entry_data:
                norm["source_floor"] = max(0, _safe_int(current_floor, 0))
            entries.append(norm)

        overlay["entries"] = entries
        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            overlay,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


def delete_worldline_entry(
    store: Any,
    session_id: str,
    branch_id: str,
    uid: str,
    *,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Delete a worldline overlay entry by `uid` (auto-snapshotting prior state when found)."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    target_uid = str(uid or "").strip()
    if not target_uid:
        raise ValueError("uid 不能为空")

    with _with_store_lock(store):
        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        entries = list(overlay.get("entries") or [])
        remaining = [e for e in entries if str(e.get("uid") or "") != target_uid]
        if len(remaining) == len(entries):
            return overlay

        overlay["entries"] = remaining
        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            overlay,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


def _memoir_is_locked(item: dict[str, Any]) -> bool:
    return bool(item.get("locked") or item.get("user_edited"))


def _ranges_overlap(a: Any, b: Any) -> bool:
    if not (isinstance(a, (list, tuple)) and len(a) >= 2 and isinstance(b, (list, tuple)) and len(b) >= 2):
        return False
    a0, a1 = _safe_int(a[0], 0), _safe_int(a[1], 0)
    b0, b1 = _safe_int(b[0], 0), _safe_int(b[1], 0)
    if a1 == 0 and b1 == 0:
        return True
    return max(a0, b0) <= min(a1, b1)


def upsert_worldline_memoir(
    store: Any,
    session_id: str,
    branch_id: str,
    memoir_data: dict[str, Any],
    *,
    current_floor: int = 0,
    mark_user_edited: bool = True,
) -> dict[str, Any]:
    """Insert or update a character memoir by `uid` (auto-snapshotting prior state)."""
    if not isinstance(memoir_data, dict):
        raise ValueError("memoir_data 必须为字典对象")
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    with _with_store_lock(store):
        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        memoirs = list(overlay.get("memoirs") or [])
        raw_uid = str(memoir_data.get("uid") or "").strip()

        idx_found = -1
        if raw_uid:
            for i, ex in enumerate(memoirs):
                if str(ex.get("uid") or "") == raw_uid:
                    idx_found = i
                    break

        payload = dict(memoir_data)
        if mark_user_edited:
            payload["user_edited"] = True
            if "locked" not in payload:
                payload["locked"] = True
            payload["updated_at"] = now_iso()

        if idx_found >= 0:
            merged = {**memoirs[idx_found], **payload, "uid": raw_uid}
            memoirs[idx_found] = _normalize_memoir(merged)
        else:
            norm = _normalize_memoir(payload)
            if not norm["content"]:
                raise ValueError("回忆录正文不能为空")
            memoirs.append(norm)

        overlay["memoirs"] = memoirs
        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            overlay,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


def delete_worldline_memoir(
    store: Any,
    session_id: str,
    branch_id: str,
    uid: str,
    *,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Delete a character memoir by `uid` (auto-snapshotting prior state when found)."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    target_uid = str(uid or "").strip()
    if not target_uid:
        raise ValueError("uid 不能为空")

    with _with_store_lock(store):
        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        memoirs = list(overlay.get("memoirs") or [])
        remaining = [m for m in memoirs if str(m.get("uid") or "") != target_uid]
        if len(remaining) == len(memoirs):
            return overlay

        overlay["memoirs"] = remaining
        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            overlay,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


def add_character_memoirs(
    store: Any,
    session_id: str,
    branch_id: str,
    memoirs_list: list[dict[str, Any]],
) -> int:
    """Append deduplicated character memoirs to the branch overlay while respecting locked/user-edited items."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    if not memoirs_list:
        return 0

    with _with_store_lock(store):
        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        existing = list(overlay.get("memoirs") or [])
        seen_uids = {str(m.get("uid") or "").strip() for m in existing if m.get("uid")}
        seen_pairs = {_memoir_dedupe_key(m) for m in existing}
        locked_items = [m for m in existing if _memoir_is_locked(m)]

        added = 0
        for raw_m in memoirs_list:
            if not isinstance(raw_m, dict):
                continue
            m = _normalize_memoir(raw_m)
            if not m["content"]:
                continue
            pair = _memoir_dedupe_key(m)
            if m["uid"] in seen_uids or pair in seen_pairs:
                continue
            # Never duplicate/overwrite a user-edited/locked memoir for the same character & overlapping floor range
            m_name = m["entity_name"].lower()
            if m_name and any(
                str(lm.get("entity_name") or "").strip().lower() == m_name
                and _ranges_overlap(lm.get("floor_range"), m.get("floor_range"))
                for lm in locked_items
            ):
                continue
            seen_uids.add(m["uid"])
            seen_pairs.add(pair)
            existing.append(m)
            added += 1

        if added > 0:
            overlay["memoirs"] = existing
            save_worldline_overlay(
                store,
                safe_sid,
                safe_branch,
                overlay,
                create_snapshot=False,
            )
        return added


# ---------------------------------------------------------------------------
# Pending diffs queue & resolution
# ---------------------------------------------------------------------------

def load_pending_diffs(store: Any, session_id: str, branch_id: str = "main") -> list[dict[str, Any]]:
    """Load pending worldline diffs for the branch."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    data = _read_json_dict(_pending_path(store, safe_sid, safe_branch))
    if not data or not isinstance(data.get("items"), list):
        return []
    return [_normalize_pending_item(it) for it in data["items"] if isinstance(it, dict)]


def save_pending_diffs(
    store: Any,
    session_id: str,
    branch_id: str,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Atomically save normalized pending diffs to `pending_worldline_diffs.json`."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    with _with_store_lock(store):
        norm_items = [_normalize_pending_item(it) for it in (items or []) if isinstance(it, dict)]
        payload = {
            "schema_version": 1,
            "session_id": safe_sid,
            "branch_id": safe_branch,
            "updated_at": now_iso(),
            "items": norm_items,
        }
        _atomic_write_json(_pending_path(store, safe_sid, safe_branch), payload)
        return copy.deepcopy(norm_items)


def add_pending_diffs(
    store: Any,
    session_id: str,
    branch_id: str,
    new_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Append new pending diffs deduplicated by `(mode, target_base_uid, title)`.

    Returns the list of newly added diff items.
    """
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    if not new_items:
        return []

    with _with_store_lock(store):
        existing = load_pending_diffs(store, safe_sid, safe_branch)
        seen = {_diff_dedupe_key(it) for it in existing}
        added: list[dict[str, Any]] = []

        for raw_it in new_items:
            if not isinstance(raw_it, dict):
                continue
            item = _normalize_pending_item(raw_it)
            if item["mode"] != "suppress" and not item["content"]:
                continue
            if not item["title"] and not item["target_base_uid"]:
                continue
            dkey = _diff_dedupe_key(item)
            if dkey in seen:
                continue
            seen.add(dkey)
            existing.append(item)
            added.append(item)

        if added:
            save_pending_diffs(store, safe_sid, safe_branch, existing)
        return copy.deepcopy(added)


def resolve_pending_diff(
    store: Any,
    session_id: str,
    branch_id: str,
    diff_id: str,
    action: str = "accept",
    *,
    edits: dict[str, Any] | None = None,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Resolve a pending worldline diff (`accept` | `edit_accept` | `ignore`)."""
    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    act = str(action or "accept").strip().lower()
    if act not in ("accept", "edit_accept", "ignore"):
        raise ValueError(f"不支持的 diff 处理动作: {action!r}")

    target_did = str(diff_id or "").strip()
    if not target_did:
        raise ValueError("diff_id 不能为空")

    with _with_store_lock(store):
        items = load_pending_diffs(store, safe_sid, safe_branch)
        target_idx = -1
        for i, it in enumerate(items):
            if str(it.get("diff_id") or "") == target_did:
                target_idx = i
                break
        if target_idx < 0:
            raise ValueError(f"未找到待确认的世界线差异: {target_did}")

        diff_item = items.pop(target_idx)

        if act == "ignore":
            remaining = save_pending_diffs(store, safe_sid, safe_branch, items)
            return {
                "ok": True,
                "action": act,
                "diff_id": target_did,
                "entry": None,
                "overlay": load_worldline_overlay(store, safe_sid, safe_branch),
                "pending_items": remaining,
            }

        merged_raw = dict(diff_item)
        if act == "edit_accept" and isinstance(edits, dict):
            for k in (
                "uid",
                "mode",
                "target_base_uid",
                "category",
                "keys",
                "title",
                "content",
                "source_floor",
                "enabled",
            ):
                if k in edits:
                    merged_raw[k] = edits[k]

        if not _safe_int(merged_raw.get("source_floor"), 0) and current_floor > 0:
            merged_raw["source_floor"] = current_floor

        overlay = load_worldline_overlay(store, safe_sid, safe_branch)
        entries = list(overlay.get("entries") or [])

        candidate_entry = _normalize_entry(merged_raw)
        explicit_uid = str((edits or {}).get("uid") or merged_raw.get("uid") or "").strip()

        match_idx = -1
        if explicit_uid:
            for i, ex in enumerate(entries):
                if str(ex.get("uid") or "") == explicit_uid:
                    match_idx = i
                    break
        if (
            match_idx < 0
            and candidate_entry["target_base_uid"]
            and candidate_entry["mode"] in ("override", "suppress", "append")
        ):
            for i, ex in enumerate(entries):
                if (
                    str(ex.get("target_base_uid") or "") == candidate_entry["target_base_uid"]
                    and str(ex.get("mode") or "") == candidate_entry["mode"]
                ):
                    match_idx = i
                    candidate_entry["uid"] = str(ex.get("uid") or candidate_entry["uid"])
                    break

        if match_idx >= 0:
            entries[match_idx] = candidate_entry
        else:
            entries.append(candidate_entry)

        overlay["entries"] = entries
        updated_overlay = save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            overlay,
            create_snapshot=True,
            snapshot_floor=current_floor or candidate_entry["source_floor"],
        )
        remaining = save_pending_diffs(store, safe_sid, safe_branch, items)
        return {
            "ok": True,
            "action": act,
            "diff_id": target_did,
            "entry": candidate_entry,
            "overlay": updated_overlay,
            "pending_items": remaining,
        }


# ---------------------------------------------------------------------------
# Export / Import
# ---------------------------------------------------------------------------

def export_worldline_overlay(store: Any, session_id: str, branch_id: str = "main") -> dict[str, Any]:
    """Export a clean portable JSON payload of the branch worldline overlay & memoirs."""
    overlay = load_worldline_overlay(store, session_id, branch_id)
    return {
        "schema_version": 1,
        "format": "agy_tavern_worldline_overlay",
        "exported_at": now_iso(),
        "session_id": overlay["session_id"],
        "branch_id": overlay["branch_id"],
        "entries": copy.deepcopy(overlay["entries"]),
        "memoirs": copy.deepcopy(overlay["memoirs"]),
    }


def import_worldline_overlay(
    store: Any,
    session_id: str,
    branch_id: str,
    payload: dict[str, Any],
    *,
    merge: bool = False,
    current_floor: int = 0,
) -> dict[str, Any]:
    """Validate, normalize, and import a worldline overlay payload (auto-snapshotting prior state)."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"世界线导入 JSON 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("世界线导入载荷必须为 JSON 对象")
    if "entries" not in payload and "memoirs" not in payload:
        raise ValueError("世界线导入载荷缺少 entries 或 memoirs 字段")
    if "entries" in payload and not isinstance(payload["entries"], list):
        raise ValueError("entries 必须为列表")
    if "memoirs" in payload and not isinstance(payload["memoirs"], list):
        raise ValueError("memoirs 必须为列表")

    safe_sid = sanitize_worldline_segment(session_id, label="session_id")
    safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")

    incoming_entries = [
        _normalize_entry(e)
        for e in (payload.get("entries") or [])
        if isinstance(e, dict)
    ]
    incoming_memoirs = [
        _normalize_memoir(m)
        for m in (payload.get("memoirs") or [])
        if isinstance(m, dict)
    ]

    with _with_store_lock(store):
        if not merge:
            new_overlay = {
                "schema_version": 1,
                "session_id": safe_sid,
                "branch_id": safe_branch,
                "entries": incoming_entries,
                "memoirs": incoming_memoirs,
            }
            return save_worldline_overlay(
                store,
                safe_sid,
                safe_branch,
                new_overlay,
                create_snapshot=True,
                snapshot_floor=current_floor,
            )

        cur = load_worldline_overlay(store, safe_sid, safe_branch)
        entries = list(cur.get("entries") or [])
        uid_to_idx = {str(e.get("uid") or ""): i for i, e in enumerate(entries) if e.get("uid")}
        for inc in incoming_entries:
            if inc["uid"] in uid_to_idx:
                entries[uid_to_idx[inc["uid"]]] = inc
            else:
                uid_to_idx[inc["uid"]] = len(entries)
                entries.append(inc)

        memoirs = list(cur.get("memoirs") or [])
        mem_uid_to_idx = {str(m.get("uid") or ""): i for i, m in enumerate(memoirs) if m.get("uid")}
        mem_pairs = {_memoir_dedupe_key(m) for m in memoirs}
        for inc_m in incoming_memoirs:
            if not inc_m["content"]:
                continue
            if inc_m["uid"] in mem_uid_to_idx:
                existing_m = memoirs[mem_uid_to_idx[inc_m["uid"]]]
                if _memoir_is_locked(existing_m) and "locked" not in inc_m:
                    continue
                memoirs[mem_uid_to_idx[inc_m["uid"]]] = inc_m
                mem_pairs.add(_memoir_dedupe_key(inc_m))
                continue
            pair = _memoir_dedupe_key(inc_m)
            if pair in mem_pairs:
                continue
            mem_pairs.add(pair)
            mem_uid_to_idx[inc_m["uid"]] = len(memoirs)
            memoirs.append(inc_m)

        cur["entries"] = entries
        cur["memoirs"] = memoirs
        return save_worldline_overlay(
            store,
            safe_sid,
            safe_branch,
            cur,
            create_snapshot=True,
            snapshot_floor=current_floor,
        )


# ---------------------------------------------------------------------------
# LLM Canon-Divergence Detector
# ---------------------------------------------------------------------------

def _parse_llm_diffs_json(raw_text: str) -> list[dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return []
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()

    candidates = [text]
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE):
        candidates.insert(0, m.group(1).strip())
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])

    for cand in candidates:
        if not cand:
            continue
        for attempt_txt in (cand, re.sub(r",(\s*[}\]])", r"\1", cand)):
            try:
                obj = json.loads(attempt_txt, strict=False)
                if isinstance(obj, dict) and isinstance(obj.get("diffs"), list):
                    return [d for d in obj["diffs"] if isinstance(d, dict)]
                if isinstance(obj, list):
                    return [d for d in obj if isinstance(d, dict)]
            except Exception:
                continue
    return []


def propose_worldline_diffs_llm(
    store: Any,
    profile: dict[str, Any] | None,
    session: dict[str, Any] | None,
    *,
    recent_facts: list[Any] | None = None,
    base_canon_entries: list[dict[str, Any]] | None = None,
    current_floor: int = 0,
    branch_id: str = "main",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Detect substantive canon conflicts / worldline divergences via low-temp LLM.

    Never raises on LLM network or JSON parse errors; returns `(added_diffs, usage)`.
    """
    usage_out: dict[str, Any] = {}
    if not isinstance(profile, dict) or not isinstance(session, dict):
        return [], usage_out

    session_id = str(session.get("id") or "").strip()
    if not session_id or not recent_facts or not base_canon_entries:
        return [], usage_out

    try:
        safe_sid = sanitize_worldline_segment(session_id, label="session_id")
        safe_branch = sanitize_worldline_segment(branch_id, label="branch_id")
    except ValueError:
        return [], usage_out

    canon_lines: list[str] = []
    canon_by_uid: dict[str, dict[str, Any]] = {}
    for entry in base_canon_entries[:40]:
        if not isinstance(entry, dict):
            continue
        uid = str(entry.get("uid") or "").strip()
        if not uid:
            continue
        bid = str(entry.get("book_id") or "").strip()
        full_uid = f"{bid}:{uid}" if bid and ":" not in uid else uid
        canon_by_uid[uid] = entry
        canon_by_uid[full_uid] = entry
        title = str(entry.get("comment") or entry.get("title") or uid).strip()
        keys = _normalize_keys(entry.get("keys"))[:6]
        excerpt = re.sub(r"\s+", " ", str(entry.get("content") or "").strip())[:220]
        if not excerpt:
            continue
        canon_lines.append(
            f"- uid={uid} | 标题={title} | 关键词={','.join(keys)} | 设定={excerpt}"
        )

    inject_limit = 20
    if store is not None and hasattr(store, "get_memory_settings"):
        try:
            inject_limit = max(0, int(store.get_memory_settings(session).get("key_facts_inject_limit", 20)))
        except Exception:
            inject_limit = 20
    elif isinstance(session, dict) and session.get("key_facts_inject_limit") is not None:
        try:
            inject_limit = max(0, int(session["key_facts_inject_limit"]))
        except (TypeError, ValueError):
            inject_limit = 20
    if inject_limit <= 0:
        return [], usage_out

    fact_lines: list[str] = []
    for raw_f in recent_facts[-inject_limit:]:
        if isinstance(raw_f, dict):
            txt = str(raw_f.get("text") or "").strip()
            fl = _safe_int(raw_f.get("floor"), 0)
        else:
            txt = str(raw_f or "").strip()
            fl = current_floor
        if txt:
            fact_lines.append(f"- [F{fl}] {txt}")

    if not canon_lines or not fact_lines:
        return [], usage_out

    existing_overlay = load_worldline_overlay(store, safe_sid, safe_branch)
    existing_summary = [
        f"- ({e['mode']}) target={e['target_base_uid'] or '-'} | {e['title']}"
        for e in (existing_overlay.get("entries") or [])[:20]
    ]

    sys_prompt = (
        "你是互动小说世界线一致性审计员。对比【Base Canon 原著设定】与【近期已发生不可逆事实】，"
        "仅在发生**实质性设定冲突或不可逆世界线分歧**时（如重要角色死亡/叛变/结盟反转、核心地点毁灭、关键道具易主或损毁、原著重大事件已被彻底改写）"
        "才输出差异提案。\n"
        "严禁为日常闲聊、短暂情绪波动或完全符合原著的推进生成提案！若无实质分歧，必须返回 {\"diffs\": []}。\n"
        "只输出严格 JSON：{\"diffs\": [{\"mode\": \"override|suppress|append|add\", "
        "\"target_base_uid\": \"原著词条uid或空\", \"category\": \"plot_change|character_change|world_state|relationship\", "
        "\"keys\": [\"触发词1\", \"触发词2\"], \"title\": \"简短标题\", \"content\": \"演化后的新设定正文\", \"reason\": \"冲突依据\"}]}"
    )
    user_parts = [
        f"当前分支：{safe_branch} | 当前楼层：F{max(0, _safe_int(current_floor, 0))}",
        "【Base Canon 原著设定】\n" + "\n".join(canon_lines),
        "【近期已发生不可逆事实】\n" + "\n".join(fact_lines),
    ]
    if existing_summary:
        user_parts.append("【当前已生效的世界线覆盖项（避免重复提议）】\n" + "\n".join(existing_summary))

    try:
        from .llm_api import _make_fast_aux_profile, stream_llm_events

        aux_prof = _make_fast_aux_profile(
            profile,
            max_tokens=max(1024, _safe_int(profile.get("max_tokens"), 1536) or 1536),
            temperature=min(0.2, max(0.0, float(profile.get("temperature", 0.2) or 0.2))),
            timeout=45,
        )
        aux_prof["frequency_penalty"] = 0.0
        aux_prof["presence_penalty"] = 0.0

        chunks: list[str] = []
        for kind, delta in stream_llm_events(
            aux_prof,
            sys_prompt,
            [{"role": "user", "content": "\n\n".join(user_parts)}],
            usage_out=usage_out,
        ):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception:
        return [], usage_out

    parsed_diffs = _parse_llm_diffs_json("".join(chunks))
    if not parsed_diffs:
        return [], usage_out

    candidates: list[dict[str, Any]] = []
    for raw_d in parsed_diffs[:8]:
        mode = str(raw_d.get("mode") or "add").strip().lower()
        if mode not in VALID_OVERLAY_MODES:
            mode = "add"
        target_uid = str(raw_d.get("target_base_uid") or "").strip()
        canon_ref = canon_by_uid.get(target_uid) if target_uid else None

        if mode in ("override", "suppress", "append") and canon_ref is None:
            if mode == "suppress":
                continue
            mode = "add"
            target_uid = ""

        content = str(raw_d.get("content") or "").strip()
        if mode != "suppress" and not content:
            continue

        title = str(raw_d.get("title") or "").strip()
        if not title and canon_ref is not None:
            title = str(canon_ref.get("comment") or canon_ref.get("title") or target_uid).strip()
        if not title and not target_uid:
            continue

        base_title = ""
        base_excerpt = ""
        if canon_ref is not None:
            base_title = str(canon_ref.get("comment") or canon_ref.get("title") or target_uid).strip()
            base_excerpt = re.sub(r"\s+", " ", str(canon_ref.get("content") or "").strip())[:180]

        keys = _normalize_keys(raw_d.get("keys"))
        if not keys and canon_ref is not None:
            keys = _normalize_keys(canon_ref.get("keys"))[:6]

        candidates.append(
            {
                "mode": mode,
                "target_base_uid": target_uid,
                "base_title": base_title,
                "base_excerpt": base_excerpt,
                "category": str(raw_d.get("category") or "plot_change").strip() or "plot_change",
                "keys": keys,
                "title": title,
                "content": content,
                "source_floor": max(0, _safe_int(raw_d.get("source_floor"), current_floor)) or max(0, _safe_int(current_floor, 0)),
                "reason": str(raw_d.get("reason") or "").strip(),
            }
        )

    if not candidates:
        return [], usage_out

    try:
        added = add_pending_diffs(store, safe_sid, safe_branch, candidates)
        return added, usage_out
    except Exception:
        return [], usage_out
