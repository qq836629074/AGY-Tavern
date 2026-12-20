"""Full local data backup & restore (.zip) with strict zip-slip and secret guards (pure Python stdlib)."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_BACKUP_SINGLE_FILE_BYTES = 32 * 1024 * 1024
MAX_BACKUP_RESTORE_BYTES = 256 * 1024 * 1024
MAX_BACKUP_FILES = 2000
BACKUP_READ_CHUNK_BYTES = 64 * 1024

BACKUP_DIRS: tuple[str, ...] = (
    "sessions",
    "characters",
    "lorebooks",
    "personas",
    "presets",
    "scenarios",
    "avatars",
    "backgrounds",
    "reader",
)

BACKUP_CONFIG_FILES: tuple[str, ...] = (
    "config.json",
    "directives.json",
    "image_sources.json",
    "voice_pack.json",
)

SECRET_CONFIG_FILES: frozenset[str] = frozenset(
    {
        "api_config.json",
        "image_api_config.json",
        "ext_engines.json",
        "webdav_config.json",
    }
)


def export_full_backup_zip(
    store: Any,
    *,
    include_secrets: bool = False,
) -> tuple[str, bytes, dict[str, int]]:
    """Create a portable zip archive of all user sessions, cards, lorebooks, personas, presets, avatars & configs."""
    data_dir = Path(store.data_dir).resolve()
    buf = io.BytesIO()
    counts: dict[str, int] = {d: 0 for d in BACKUP_DIRS}
    counts["configs"] = 0
    total_files = 0

    with store._store_lock():
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for dname in BACKUP_DIRS:
                folder = data_dir / dname
                if not folder.is_dir():
                    continue
                for p in sorted(folder.rglob("*")):
                    if not p.is_file():
                        continue
                    rel = p.relative_to(data_dir).as_posix()
                    if dname == "reader":
                        if (
                            rel.startswith("reader/chapters_cache/")
                            or p.name.endswith("reader.db-wal")
                            or p.name.endswith("reader.db-shm")
                            or p.name.endswith("reader.db-journal")
                        ):
                            continue
                        if p.name == "reader.db":
                            tmp_fd, tmp_snap_path = tempfile.mkstemp(suffix=".sqlite")
                            os.close(tmp_fd)
                            src_conn: sqlite3.Connection | None = None
                            dst_conn: sqlite3.Connection | None = None
                            try:
                                src_conn = sqlite3.connect(str(p))
                                dst_conn = sqlite3.connect(tmp_snap_path)
                                src_conn.backup(dst_conn)
                                dst_conn.close()
                                dst_conn = None
                                src_conn.close()
                                src_conn = None
                                zf.write(tmp_snap_path, f"data/{rel}")
                            finally:
                                if dst_conn is not None:
                                    try:
                                        dst_conn.close()
                                    except Exception:
                                        pass
                                if src_conn is not None:
                                    try:
                                        src_conn.close()
                                    except Exception:
                                        pass
                                try:
                                    if os.path.exists(tmp_snap_path):
                                        os.unlink(tmp_snap_path)
                                except OSError:
                                    pass
                            counts[dname] += 1
                            total_files += 1
                            continue
                    zf.write(p, f"data/{rel}")
                    counts[dname] += 1
                    total_files += 1

            cfg_list = list(BACKUP_CONFIG_FILES) + (sorted(SECRET_CONFIG_FILES) if include_secrets else [])
            for fname in cfg_list:
                p = data_dir / fname
                if p.is_file():
                    zf.write(p, f"data/{fname}")
                    counts["configs"] += 1
                    total_files += 1

            manifest = {
                "format": "agy-tavern-backup-v1",
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "include_secrets": bool(include_secrets),
                "total_files": total_files,
                "counts": counts,
            }
            zf.writestr("backup_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"AGY-Tavern_Backup_{stamp}.zip"
    return fname, buf.getvalue(), counts


def _is_safe_restore_relpath(raw_name: str, *, include_secrets: bool = True) -> str | None:
    """Validate and normalize a zip entry path to a safe relative path under `data/`."""
    norm = str(raw_name or "").replace("\\", "/").lstrip("/")
    if not norm or norm.endswith("/"):
        return None
    if norm == "backup_manifest.json":
        return None
    if norm.startswith("data/"):
        rel = norm[5:]
    else:
        return None
    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") or ":" in p for p in parts):
        return None
    top = parts[0]
    if len(parts) == 1:
        allowed_files = set(BACKUP_CONFIG_FILES) | (set(SECRET_CONFIG_FILES) if include_secrets else set())
        return rel if top in allowed_files else None
    if top in BACKUP_DIRS:
        norm_rel = "/".join(parts)
        if (
            norm_rel.endswith("reader.db-wal")
            or norm_rel.endswith("reader.db-shm")
            or norm_rel.endswith("reader.db-journal")
        ):
            return None
        return norm_rel
    return None


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    return ((info.external_attr >> 16) & 0o170000) == 0o120000


def _has_path_traversal(raw_name: str) -> bool:
    raw = str(raw_name or "").replace("\\", "/")
    if not raw:
        return True
    if raw.startswith("/") or "\x00" in raw:
        return True
    parts = [p for p in raw.split("/") if p]
    return any(p == ".." or ":" in p for p in parts)


def restore_full_backup_zip(
    store: Any,
    zip_bytes: bytes,
    *,
    restore_secrets: bool = True,
) -> dict[str, Any]:
    """Safely restore an AGY-Tavern backup zip into `store.data_dir` without deleting unmentioned files."""
    if not zip_bytes:
        raise ValueError("备份文件为空")
    if len(zip_bytes) > MAX_BACKUP_RESTORE_BYTES:
        raise ValueError("备份包超过 256 MB 安全上限，无法恢复")

    data_dir = Path(store.data_dir).resolve()
    restored_counts: dict[str, int] = {d: 0 for d in BACKUP_DIRS}
    restored_counts["configs"] = 0
    total_restored = 0
    declared_bytes = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("上传的文件不是有效的 ZIP 备份包") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_BACKUP_FILES:
            raise ValueError("备份包内文件数量超过 2000 个安全上限，已中止恢复")

        plan: list[tuple[zipfile.ZipInfo, Path, str]] = []
        for info in infos:
            if _is_zip_symlink(info):
                raise ValueError(f"检测到非法符号链接条目：{info.filename}")
            if _has_path_traversal(info.filename):
                raise ValueError(f"检测到非法路径穿越条目：{info.filename}")
            if info.is_dir():
                continue
            rel = _is_safe_restore_relpath(info.filename, include_secrets=restore_secrets)
            if not rel:
                continue
            target = (data_dir / rel).resolve()
            if data_dir != target and data_dir not in target.parents:
                raise ValueError(f"检测到非法路径穿越条目：{info.filename}")
            if info.file_size > MAX_BACKUP_SINGLE_FILE_BYTES:
                raise ValueError("备份包内单文件体积超过 32 MB 安全上限，已中止恢复")
            declared_bytes += info.file_size
            if declared_bytes > MAX_BACKUP_RESTORE_BYTES:
                raise ValueError("备份包解压后体积超过 256 MB 安全上限")
            bucket = rel.split("/")[0] if "/" in rel else "configs"
            plan.append((info, target, bucket))

        if len(plan) > MAX_BACKUP_FILES:
            raise ValueError("备份包内文件数量超过 2000 个安全上限，已中止恢复")
        if not plan:
            raise ValueError("未在压缩包内发现有效的 AGY-Tavern `data/` 备份内容")

        total_extracted = 0
        has_reader_db = any(
            target.name == "reader.db" and bucket == "reader"
            for _, target, bucket in plan
        )
        with store._store_lock():
            if has_reader_db:
                try:
                    from core.reader_db import close_reader_db

                    close_reader_db()
                except Exception:
                    pass
                for _, target, bucket in plan:
                    if bucket == "reader" and target.name == "reader.db":
                        for suffix in ("-wal", "-shm"):
                            wal_path = target.with_name(f"{target.name}{suffix}")
                            try:
                                if wal_path.exists():
                                    wal_path.unlink()
                            except OSError:
                                pass
            for info, target, bucket in plan:
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{target.name}.bak_tmp")
                entry_bytes = 0
                try:
                    with zf.open(info, "r") as src, tmp.open("wb") as dst:
                        while True:
                            chunk = src.read(BACKUP_READ_CHUNK_BYTES)
                            if not chunk:
                                break
                            entry_bytes += len(chunk)
                            total_extracted += len(chunk)
                            if entry_bytes > MAX_BACKUP_SINGLE_FILE_BYTES:
                                raise ValueError(f"备份包内单文件体积超过 32 MB 安全上限：{info.filename}")
                            if total_extracted > MAX_BACKUP_RESTORE_BYTES:
                                raise ValueError("备份包解压后总体积超过 256 MB 安全上限")
                            dst.write(chunk)
                    os.replace(tmp, target)
                except Exception:
                    try:
                        if tmp.exists():
                            tmp.unlink()
                    except OSError:
                        pass
                    raise
                restored_counts[bucket] = restored_counts.get(bucket, 0) + 1
                total_restored += 1

    return {
        "ok": True,
        "total_restored": total_restored,
        "counts": restored_counts,
    }
