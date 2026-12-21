"""纯标准库抗限流聚合包 WebDAV 双向同步引擎。

面向坚果云 / Alist / Nextcloud：
- 远端固定拓扑：1 个 `sync_manifest.json` + 4 个按域聚合包
  1. `progress.json`
  2. `shelf_rules.json.gz`
  3. `sources.json.gz`
  4. `ai_chapters.zip`
- 仅使用 Python 3.10+ 标准库，零第三方依赖。
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import sqlite3
import ssl
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any, Iterable

from core.reader_db import ReaderDB, now_ms

MANIFEST_FILE = "sync_manifest.json"
MANIFEST_SCHEMA = 1
TOMBSTONE_TTL_DAYS = 30
TOMBSTONE_TTL_MS = TOMBSTONE_TTL_DAYS * 86_400 * 1000
PROGRESS_CONCURRENT_WINDOW_MS = 60_000
MAX_AI_CHAPTER_BYTES = 512 * 1024
MAX_SYNC_BACKUPS = 5

BUNDLE_FILES: dict[str, str] = {
    "progress": "progress.json",
    "shelf_rules": "shelf_rules.json.gz",
    "sources": "sources.json.gz",
    "ai_chapters": "ai_chapters.zip",
}

ALL_DOMAINS: tuple[str, ...] = ("progress", "shelf_rules", "sources", "ai_chapters")

BOOKS_PROGRESS_COLS: tuple[str, ...] = (
    "book_id",
    "dur_chapter_index",
    "dur_chapter_title",
    "dur_char_offset",
    "dur_scroll_ratio",
    "dur_text_fingerprint",
    "last_read_at",
    "updated_at",
    "deleted_at",
)

BOOKS_META_COLS: tuple[str, ...] = (
    "book_id",
    "book_url",
    "origin",
    "origin_name",
    "name",
    "author",
    "kind",
    "intro",
    "cover_url",
    "local_novel_id",
    "group_name",
    "is_pinned",
    "can_update",
    "is_offline_pinned",
    "total_chapters",
    "latest_chapter_title",
    "unread_count",
    "toc_rule_id",
    "extra_json",
    "created_at",
    "updated_at",
    "deleted_at",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "url": "",
    "username": "",
    "password": "",
    "remote_dir": "AGY-Tavern",
    "allow_http": False,
    "auto_sync_interval_min": 30,
    "last_sync_at": 0,
    "last_revision": 0,
    "last_error": "",
    "device_id": "",
    "last_bundle_hashes": {},
}


class WebDavError(RuntimeError):
    """WebDAV HTTP 或协议错误。"""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = int(status_code)
        self.message = str(message)
        super().__init__(f"WebDAV HTTP {self.status_code}: {self.message}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _validate_webdav_url(url: str, allow_http: bool) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("WebDAV 地址仅支持 http:// 或 https://")
    if scheme == "http" and not allow_http:
        raise ValueError("默认仅允许 HTTPS WebDAV 地址")
    if not parsed.netloc:
        raise ValueError("WebDAV 地址缺少主机名")
    return cleaned if cleaned.endswith("/") else f"{cleaned}/"


class WebDavConfigManager:
    """管理 `<root>/data/webdav_config.json`，支持凭证脱敏与原子写入。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.config_path = self.root / "data" / "webdav_config.json"

    def load_config(self) -> dict[str, Any]:
        cfg = dict(DEFAULT_CONFIG)
        cfg["last_bundle_hashes"] = {}
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
                    if not isinstance(cfg.get("last_bundle_hashes"), dict):
                        cfg["last_bundle_hashes"] = {}
            except Exception:
                pass
        if not cfg.get("device_id"):
            cfg["device_id"] = uuid.uuid4().hex[:12]
        return cfg

    def get_public_config(self) -> dict[str, Any]:
        cfg = self.load_config()
        password = str(cfg.pop("password", "") or "")
        cfg["has_password"] = bool(password)
        return cfg

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self.load_config()
        if not isinstance(patch, dict):
            raise ValueError("配置 patch 必须是 dict")

        allow_http = bool(patch.get("allow_http", cfg.get("allow_http", False)))
        new_url = str(patch.get("url", cfg.get("url", "")) or "")
        if new_url:
            new_url = _validate_webdav_url(new_url, allow_http)

        cfg["allow_http"] = allow_http
        cfg["url"] = new_url

        if "enabled" in patch:
            cfg["enabled"] = bool(patch["enabled"])
        if "username" in patch:
            cfg["username"] = str(patch["username"] or "").strip()
        if "remote_dir" in patch:
            cfg["remote_dir"] = str(patch["remote_dir"] or "AGY-Tavern").strip().strip("/") or "AGY-Tavern"
        if "auto_sync_interval_min" in patch:
            cfg["auto_sync_interval_min"] = max(1, int(patch["auto_sync_interval_min"]))
        if "last_sync_at" in patch:
            cfg["last_sync_at"] = int(patch["last_sync_at"] or 0)
        if "last_revision" in patch:
            cfg["last_revision"] = int(patch["last_revision"] or 0)
        if "last_error" in patch:
            cfg["last_error"] = str(patch["last_error"] or "")
        if "last_bundle_hashes" in patch and isinstance(patch["last_bundle_hashes"], dict):
            cfg["last_bundle_hashes"] = dict(patch["last_bundle_hashes"])

        if patch.get("clear_password"):
            cfg["password"] = ""
        elif "password" in patch and patch["password"] not in (None, ""):
            cfg["password"] = str(patch["password"])

        _atomic_write_json(self.config_path, cfg)
        return self.get_public_config()


class WebDavClient:
    """纯标准库 WebDAV HTTP 客户端，内置 Basic Auth 与请求计数。"""

    def __init__(
        self,
        base_url: str,
        username: str = "",
        password: str = "",
        *,
        allow_http: bool = False,
        timeout: int = 20,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.base_url = _validate_webdav_url(base_url, allow_http)
        if not self.base_url:
            raise ValueError("WebDAV 地址不能为空")
        self.username = str(username or "")
        self._password = str(password or "")
        self.allow_http = bool(allow_http)
        self.timeout = int(timeout)
        self.ssl_context = ssl_context or ssl.create_default_context()
        self.http_requests = 0

    @classmethod
    def from_config(cls, config: dict[str, Any], *, timeout: int = 20) -> "WebDavClient":
        return cls(
            base_url=str(config.get("url") or ""),
            username=str(config.get("username") or ""),
            password=str(config.get("password") or ""),
            allow_http=bool(config.get("allow_http", False)),
            timeout=timeout,
        )

    def _auth_header(self) -> str:
        raw = f"{self.username}:{self._password}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def _target_url(self, rel_path: str = "") -> str:
        cleaned = (rel_path or "").lstrip("/")
        return urllib.parse.urljoin(self.base_url, cleaned) if cleaned else self.base_url

    def _request(
        self,
        method: str,
        rel_path: str = "",
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        allow_404_none: bool = False,
    ) -> tuple[int, bytes]:
        self.http_requests += 1
        req_headers = {"Authorization": self._auth_header()}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(
            url=self._target_url(rel_path),
            data=data,
            headers=req_headers,
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(
                req,
                timeout=self.timeout,
                context=self.ssl_context if self.base_url.startswith("https://") else None,
            ) as resp:
                status = int(getattr(resp, "status", 200))
                body = resp.read()
                return status, body
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            if code == 404 and allow_404_none:
                return 404, b""
            if code == 401:
                raise WebDavError(code, "认证失败，请检查 WebDAV 用户名或应用密码") from exc
            if code == 403:
                raise WebDavError(code, "无权访问该 WebDAV 目录，请检查权限设置") from exc
            if code == 429:
                raise WebDavError(code, "请求过于频繁，已被服务端限流，请稍后重试") from exc
            detail = exc.reason or f"HTTP {code}"
            raise WebDavError(code, str(detail)) from exc
        except urllib.error.URLError as exc:
            raise WebDavError(0, f"网络连接失败: {exc.reason}") from exc

    def propfind(self, rel_path: str = "", depth: str = "0") -> tuple[int, bytes]:
        return self._request(
            "PROPFIND",
            rel_path,
            headers={"Depth": str(depth)},
            allow_404_none=True,
        )

    def mkcol(self, rel_path: str = "") -> int:
        status, _ = self._request("MKCOL", rel_path)
        return status

    def get(self, rel_path: str) -> bytes | None:
        status, body = self._request("GET", rel_path, allow_404_none=True)
        if status == 404:
            return None
        return body

    def put(self, rel_path: str, data: bytes, content_type: str = "application/octet-stream") -> int:
        status, _ = self._request(
            "PUT",
            rel_path,
            data=data,
            headers={"Content-Type": content_type},
        )
        return status

    def delete(self, rel_path: str) -> bool:
        status, _ = self._request("DELETE", rel_path, allow_404_none=True)
        return status != 404

    def test_connection(self) -> dict[str, Any]:
        try:
            status, _ = self.propfind("", depth="0")
            if status == 404:
                mk_status = self.mkcol("")
                return {
                    "ok": 200 <= mk_status < 300,
                    "status": mk_status,
                    "message": "远端目录不存在，已自动创建" if 200 <= mk_status < 300 else f"创建目录返回 HTTP {mk_status}",
                }
            return {
                "ok": 200 <= status < 300,
                "status": status,
                "message": "WebDAV 连接正常",
            }
        except (WebDavError, ValueError) as exc:
            code = exc.status_code if isinstance(exc, WebDavError) else 0
            return {
                "ok": False,
                "status": code,
                "message": str(exc),
            }


def _as_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def merge_record_lww(local_row: dict[str, Any] | None, remote_row: dict[str, Any] | None) -> dict[str, Any]:
    """LWW 合并，且软删除墓碑在 `deleted_at >= other.updated_at` 时胜出防止复活。"""
    if local_row is None and remote_row is None:
        return {}
    if local_row is None:
        return dict(remote_row or {})
    if remote_row is None:
        return dict(local_row)

    local_upd = _as_int(local_row.get("updated_at"), 0)
    remote_upd = _as_int(remote_row.get("updated_at"), 0)
    local_del = local_row.get("deleted_at")
    remote_del = remote_row.get("deleted_at")

    if local_del is not None and _as_int(local_del, 0) >= remote_upd and remote_del is None:
        return dict(local_row)
    if remote_del is not None and _as_int(remote_del, 0) >= local_upd and local_del is None:
        return dict(remote_row)

    if remote_upd > local_upd:
        return dict(remote_row)
    if local_upd > remote_upd:
        return dict(local_row)
    if remote_del is not None and local_del is None:
        return dict(remote_row)
    return dict(local_row)


def merge_progress_record(local_row: dict[str, Any] | None, remote_row: dict[str, Any] | None) -> dict[str, Any]:
    """进度合并：60 秒内双端并发且均未删除时取读得更远者，否则走 LWW。"""
    if local_row is None and remote_row is None:
        return {}
    if local_row is None:
        return dict(remote_row or {})
    if remote_row is None:
        return dict(local_row)

    local_del = local_row.get("deleted_at")
    remote_del = remote_row.get("deleted_at")
    local_upd = _as_int(local_row.get("updated_at"), 0)
    remote_upd = _as_int(remote_row.get("updated_at"), 0)

    if local_del is None and remote_del is None and abs(local_upd - remote_upd) <= PROGRESS_CONCURRENT_WINDOW_MS:
        local_pos = (_as_int(local_row.get("dur_chapter_index"), 0), _as_int(local_row.get("dur_char_offset"), 0))
        remote_pos = (_as_int(remote_row.get("dur_chapter_index"), 0), _as_int(remote_row.get("dur_char_offset"), 0))
        if remote_pos > local_pos:
            return dict(remote_row)
        if local_pos > remote_pos:
            return dict(local_row)

    return merge_record_lww(local_row, remote_row)


def merge_stats_record(local_row: dict[str, Any] | None, remote_row: dict[str, Any] | None) -> dict[str, Any]:
    """每日阅读统计合并：同日同书取各计数最大值。"""
    if local_row is None and remote_row is None:
        return {}
    if local_row is None:
        return dict(remote_row or {})
    if remote_row is None:
        return dict(local_row)

    merged = dict(local_row)
    merged.update(remote_row)
    for col in ("read_seconds", "chars_read", "chapters_finished", "updated_at"):
        if col in local_row or col in remote_row:
            merged[col] = max(_as_int(local_row.get(col), 0), _as_int(remote_row.get(col), 0))
    return merged


def _prune_tombstones(
    rows: list[dict[str, Any]],
    *,
    now_ts_ms: int,
    tombstone_ttl_days: int = TOMBSTONE_TTL_DAYS,
) -> list[dict[str, Any]]:
    cutoff = now_ts_ms - int(tombstone_ttl_days) * 86_400 * 1000
    kept: list[dict[str, Any]] = []
    for row in rows:
        deleted_at = row.get("deleted_at")
        if deleted_at is not None and _as_int(deleted_at, 0) < cutoff:
            continue
        kept.append(row)
    return kept


_ALLOWED_SYNC_TABLES: frozenset[str] = frozenset(
    {
        "books",
        "bookmarks",
        "replace_rules",
        "txt_toc_rules",
        "reading_stats_daily",
        "book_sources",
        "ai_virtual_chapters",
    }
)
_BOOKS_PROGRESS_COL_SET: frozenset[str] = frozenset(BOOKS_PROGRESS_COLS)


def _get_table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    if table not in _ALLOWED_SYNC_TABLES:
        raise ValueError(f"Disallowed sync table: {table!r}")
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(r[1]) for r in rows if len(r) > 1 and r[1]}


def _fetch_table_rows(conn: sqlite3.Connection, table: str, cols: Iterable[str] | None = None) -> list[dict[str, Any]]:
    allowed_cols = _get_table_columns(conn, table)
    if cols:
        safe_cols = [c for c in cols if c in allowed_cols]
        if not safe_cols:
            return []
        col_sql = ", ".join(safe_cols)
    else:
        col_sql = "*"
    cur = conn.execute(f"SELECT {col_sql} FROM {table}")
    names = [d[0] for d in cur.description or []]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _upsert_row(conn: sqlite3.Connection, table: str, row: dict[str, Any], pk_cols: tuple[str, ...]) -> None:
    if not row:
        return
    allowed_cols = _get_table_columns(conn, table)
    safe_pk_cols = tuple(c for c in pk_cols if c in allowed_cols)
    if len(safe_pk_cols) != len(pk_cols):
        raise ValueError(f"Invalid primary key columns for table {table!r}: {pk_cols!r}")
    cols = [c for c in row.keys() if c in allowed_cols]
    if not cols or any(pk not in cols for pk in safe_pk_cols):
        return
    placeholders = ", ".join("?" for _ in cols)
    col_sql = ", ".join(cols)
    update_cols = [c for c in cols if c not in safe_pk_cols]
    if update_cols:
        set_sql = ", ".join(f"{c}=excluded.{c}" for c in update_cols)
        conflict = ", ".join(safe_pk_cols)
        sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders}) ON CONFLICT({conflict}) DO UPDATE SET {set_sql}"
    else:
        sql = f"INSERT OR IGNORE INTO {table} ({col_sql}) VALUES ({placeholders})"
    conn.execute(sql, [row[c] for c in cols])


def _export_progress_bundle(conn: sqlite3.Connection, ts_ms: int, tombstone_ttl_days: int) -> bytes:
    rows = _fetch_table_rows(conn, "books", BOOKS_PROGRESS_COLS)
    rows = _prune_tombstones(rows, now_ts_ms=ts_ms, tombstone_ttl_days=tombstone_ttl_days)
    return json.dumps({"schema": 1, "books": rows}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _export_shelf_rules_bundle(conn: sqlite3.Connection, ts_ms: int, tombstone_ttl_days: int) -> bytes:
    payload = {
        "schema": 1,
        "books_meta": _prune_tombstones(
            _fetch_table_rows(conn, "books", BOOKS_META_COLS),
            now_ts_ms=ts_ms,
            tombstone_ttl_days=tombstone_ttl_days,
        ),
        "bookmarks": _prune_tombstones(
            _fetch_table_rows(conn, "bookmarks"),
            now_ts_ms=ts_ms,
            tombstone_ttl_days=tombstone_ttl_days,
        ),
        "replace_rules": _prune_tombstones(
            _fetch_table_rows(conn, "replace_rules"),
            now_ts_ms=ts_ms,
            tombstone_ttl_days=tombstone_ttl_days,
        ),
        "txt_toc_rules": _prune_tombstones(
            _fetch_table_rows(conn, "txt_toc_rules"),
            now_ts_ms=ts_ms,
            tombstone_ttl_days=tombstone_ttl_days,
        ),
        "reading_stats_daily": _prune_tombstones(
            _fetch_table_rows(conn, "reading_stats_daily"),
            now_ts_ms=ts_ms,
            tombstone_ttl_days=tombstone_ttl_days,
        ),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw)


def _export_sources_bundle(conn: sqlite3.Connection, ts_ms: int, tombstone_ttl_days: int) -> bytes:
    rows = _prune_tombstones(
        _fetch_table_rows(conn, "book_sources"),
        now_ts_ms=ts_ms,
        tombstone_ttl_days=tombstone_ttl_days,
    )
    raw = json.dumps({"schema": 1, "book_sources": rows}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw)


def _export_ai_chapters_bundle(conn: sqlite3.Connection, root: Path, ts_ms: int, tombstone_ttl_days: int) -> bytes:
    rows = _prune_tombstones(
        _fetch_table_rows(conn, "ai_virtual_chapters"),
        now_ts_ms=ts_ms,
        tombstone_ttl_days=tombstone_ttl_days,
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.json", json.dumps({"schema": 1, "ai_virtual_chapters": rows}, ensure_ascii=False))
        for row in rows:
            if row.get("deleted_at") is not None:
                continue
            vchap_id = str(row.get("vchap_id") or "").strip()
            content_path = str(row.get("content_path") or "").strip()
            if not vchap_id or not content_path:
                continue
            p = Path(content_path)
            if not p.is_absolute():
                p = root / content_path
            if p.exists() and p.is_file() and p.stat().st_size < MAX_AI_CHAPTER_BYTES:
                zf.writestr(f"chapters/{vchap_id}.txt", p.read_bytes())
    return buf.getvalue()


def export_bundles(
    conn: sqlite3.Connection,
    root: Path,
    *,
    domains: Iterable[str] = ALL_DOMAINS,
    ts_ms: int | None = None,
    tombstone_ttl_days: int = TOMBSTONE_TTL_DAYS,
) -> dict[str, bytes]:
    ts = ts_ms if ts_ms is not None else now_ms()
    out: dict[str, bytes] = {}
    for domain in domains:
        if domain == "progress":
            out[domain] = _export_progress_bundle(conn, ts, tombstone_ttl_days)
        elif domain == "shelf_rules":
            out[domain] = _export_shelf_rules_bundle(conn, ts, tombstone_ttl_days)
        elif domain == "sources":
            out[domain] = _export_sources_bundle(conn, ts, tombstone_ttl_days)
        elif domain == "ai_chapters":
            out[domain] = _export_ai_chapters_bundle(conn, root, ts, tombstone_ttl_days)
    return out


def _create_sync_backup(root: Path, db: ReaderDB, ts_ms: int) -> str:
    backup_dir = root / "data" / "reader" / "sync_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"pre_sync_{ts_ms}.db"
    db.backup_to(backup_path)
    backups = sorted(backup_dir.glob("pre_sync_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[MAX_SYNC_BACKUPS:]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(backup_path)


def _merge_progress_into_db(conn: sqlite3.Connection, raw: bytes) -> int:
    data = json.loads(raw.decode("utf-8"))
    remote_rows = data.get("books") or []
    local_map = {str(r["book_id"]): r for r in _fetch_table_rows(conn, "books", BOOKS_PROGRESS_COLS)}
    merged_count = 0
    for rrow in remote_rows:
        bid = str(rrow.get("book_id") or "")
        if not bid:
            continue
        merged = merge_progress_record(local_map.get(bid), rrow)
        if merged and merged != local_map.get(bid):
            if bid in local_map:
                set_cols = [c for c in merged.keys() if c != "book_id" and c in _BOOKS_PROGRESS_COL_SET]
                if set_cols:
                    set_sql = ", ".join(f"{c} = ?" for c in set_cols)
                    conn.execute(
                        f"UPDATE books SET {set_sql} WHERE book_id = ?",
                        [merged[c] for c in set_cols] + [bid],
                    )
            else:
                insert_row = dict(merged)
                insert_row.setdefault("name", "")
                insert_row.setdefault("created_at", int(insert_row.get("updated_at") or now_ms()))
                _upsert_row(conn, "books", insert_row, ("book_id",))
            merged_count += 1
    return merged_count


def _merge_table_lww(conn: sqlite3.Connection, table: str, remote_rows: list[dict[str, Any]], pk_cols: tuple[str, ...]) -> int:
    local_rows = _fetch_table_rows(conn, table)
    local_map = {tuple(str(r.get(c, "")) for c in pk_cols): r for r in local_rows}
    merged_count = 0
    for rrow in remote_rows:
        key = tuple(str(rrow.get(c, "")) for c in pk_cols)
        if not all(key):
            continue
        merged = merge_record_lww(local_map.get(key), rrow)
        if merged and merged != local_map.get(key):
            _upsert_row(conn, table, merged, pk_cols)
            merged_count += 1
    return merged_count


def _merge_shelf_rules_into_db(conn: sqlite3.Connection, gz_raw: bytes) -> int:
    data = json.loads(gzip.decompress(gz_raw).decode("utf-8"))
    total = 0
    total += _merge_table_lww(conn, "books", data.get("books_meta") or [], ("book_id",))
    total += _merge_table_lww(conn, "bookmarks", data.get("bookmarks") or [], ("bookmark_id",))
    total += _merge_table_lww(conn, "replace_rules", data.get("replace_rules") or [], ("rule_id",))
    total += _merge_table_lww(conn, "txt_toc_rules", data.get("txt_toc_rules") or [], ("rule_id",))

    local_stats = {
        (str(r.get("stat_date", "")), str(r.get("book_id", ""))): r
        for r in _fetch_table_rows(conn, "reading_stats_daily")
    }
    for rrow in data.get("reading_stats_daily") or []:
        key = (str(rrow.get("stat_date", "")), str(rrow.get("book_id", "")))
        if not all(key):
            continue
        merged = merge_stats_record(local_stats.get(key), rrow)
        if merged and merged != local_stats.get(key):
            _upsert_row(conn, "reading_stats_daily", merged, ("stat_date", "book_id"))
            total += 1
    return total


def _merge_sources_into_db(conn: sqlite3.Connection, gz_raw: bytes) -> int:
    data = json.loads(gzip.decompress(gz_raw).decode("utf-8"))
    return _merge_table_lww(conn, "book_sources", data.get("book_sources") or [], ("source_url",))


def _merge_ai_chapters_into_db(conn: sqlite3.Connection, root: Path, zip_raw: bytes) -> int:
    merged_count = 0
    with zipfile.ZipFile(io.BytesIO(zip_raw), mode="r") as zf:
        if "index.json" not in zf.namelist():
            return 0
        data = json.loads(zf.read("index.json").decode("utf-8"))
        remote_rows = data.get("ai_virtual_chapters") or []
        local_map = {str(r.get("vchap_id", "")): r for r in _fetch_table_rows(conn, "ai_virtual_chapters")}
        for rrow in remote_rows:
            vid = str(rrow.get("vchap_id") or "")
            if not vid:
                continue
            merged = merge_record_lww(local_map.get(vid), rrow)
            if merged and merged != local_map.get(vid):
                _upsert_row(conn, "ai_virtual_chapters", merged, ("vchap_id",))
                merged_count += 1
                arc_name = f"chapters/{vid}.txt"
                content_path = str(merged.get("content_path") or "").strip()
                if arc_name in zf.namelist() and content_path and merged.get("deleted_at") is None:
                    root_resolved = root.resolve()
                    dest = (Path(content_path) if Path(content_path).is_absolute() else (root_resolved / content_path)).resolve()
                    if not dest.is_relative_to(root_resolved):
                        continue
                    chapter_bytes = zf.read(arc_name)
                    if len(chapter_bytes) > MAX_AI_CHAPTER_BYTES:
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(chapter_bytes)
    return merged_count


def sync_with_webdav(
    root: str | Path,
    db: ReaderDB,
    *,
    client: Any = None,
    domains: Iterable[str] | None = None,
    dry_run: bool = False,
    tombstone_ttl_days: int = TOMBSTONE_TTL_DAYS,
) -> dict[str, Any]:
    """执行抗限流聚合包双向同步。支持注入 mock `client` 供离线测试。"""
    root_path = Path(root)
    cfg_mgr = WebDavConfigManager(root_path)
    cfg = cfg_mgr.load_config()
    if client is None:
        client = WebDavClient.from_config(cfg)

    start_reqs = int(getattr(client, "http_requests", 0))
    ts = now_ms()
    target_domains = tuple(d for d in (domains or ALL_DOMAINS) if d in ALL_DOMAINS)
    backup_path = _create_sync_backup(root_path, db, ts) if not dry_run else ""

    with db.transaction() as conn:
        local_bundles = export_bundles(
            conn,
            root_path,
            domains=target_domains,
            ts_ms=ts,
            tombstone_ttl_days=tombstone_ttl_days,
        )

    local_hashes = {d: _sha256_bytes(b) for d, b in local_bundles.items()}
    last_hashes: dict[str, str] = dict(cfg.get("last_bundle_hashes") or {})

    manifest_raw = client.get(MANIFEST_FILE)
    if manifest_raw:
        remote_manifest = json.loads(manifest_raw.decode("utf-8"))
        remote_revision = _as_int(remote_manifest.get("revision"), 0)
        remote_bundles_meta: dict[str, dict[str, Any]] = dict(remote_manifest.get("bundles") or {})
    else:
        remote_manifest = {}
        remote_revision = 0
        remote_bundles_meta = {}

    downloaded_bundles: list[str] = []
    uploaded_bundles: list[str] = []
    merged_counts: dict[str, int] = {d: 0 for d in target_domains}
    downloaded_data: dict[str, bytes] = {}

    for domain in target_domains:
        rmeta = remote_bundles_meta.get(domain) or {}
        rhash = str(rmeta.get("sha256") or "")
        if rhash and rhash != local_hashes.get(domain) and rhash != last_hashes.get(domain):
            blob = client.get(str(rmeta.get("file") or BUNDLE_FILES[domain]))
            if blob is not None:
                downloaded_data[domain] = blob
                downloaded_bundles.append(domain)

    if downloaded_data and not dry_run:
        merge_order = ("shelf_rules", "progress", "sources", "ai_chapters")
        ordered_domains = [d for d in merge_order if d in downloaded_data] + [
            d for d in downloaded_data if d not in merge_order
        ]
        with db.transaction() as conn:
            for domain in ordered_domains:
                blob = downloaded_data[domain]
                if domain == "progress":
                    merged_counts[domain] = _merge_progress_into_db(conn, blob)
                elif domain == "shelf_rules":
                    merged_counts[domain] = _merge_shelf_rules_into_db(conn, blob)
                elif domain == "sources":
                    merged_counts[domain] = _merge_sources_into_db(conn, blob)
                elif domain == "ai_chapters":
                    merged_counts[domain] = _merge_ai_chapters_into_db(conn, root_path, blob)

        with db.transaction() as conn:
            refreshed = export_bundles(
                conn,
                root_path,
                domains=tuple(downloaded_data.keys()),
                ts_ms=ts,
                tombstone_ttl_days=tombstone_ttl_days,
            )
        for domain, blob in refreshed.items():
            local_bundles[domain] = blob
            local_hashes[domain] = _sha256_bytes(blob)

    new_bundles_meta = dict(remote_bundles_meta)
    for domain in target_domains:
        blob = local_bundles[domain]
        lhash = local_hashes[domain]
        rhash = str((remote_bundles_meta.get(domain) or {}).get("sha256") or "")
        if lhash != rhash:
            if not dry_run:
                content_type = "application/json" if domain == "progress" else "application/octet-stream"
                client.put(BUNDLE_FILES[domain], blob, content_type=content_type)
            uploaded_bundles.append(domain)
            new_bundles_meta[domain] = {
                "file": BUNDLE_FILES[domain],
                "sha256": lhash,
                "size": len(blob),
            }

    local_revision = _as_int(cfg.get("last_revision"), 0)
    new_revision = max(local_revision, remote_revision) + (1 if uploaded_bundles or not manifest_raw else 0)

    if (uploaded_bundles or not manifest_raw) and not dry_run:
        new_manifest = {
            "schema": MANIFEST_SCHEMA,
            "revision": new_revision,
            "updated_at": ts,
            "device_id": str(cfg.get("device_id") or ""),
            "bundles": new_bundles_meta,
        }
        client.put(
            MANIFEST_FILE,
            json.dumps(new_manifest, ensure_ascii=False, indent=2).encode("utf-8"),
            content_type="application/json",
        )

    if not dry_run:
        merged_hashes = dict(last_hashes)
        merged_hashes.update(local_hashes)
        cfg_mgr.save_config(
            {
                "last_sync_at": ts,
                "last_revision": new_revision,
                "last_error": "",
                "last_bundle_hashes": merged_hashes,
            }
        )

    total_reqs = int(getattr(client, "http_requests", 0)) - start_reqs
    return {
        "ok": True,
        "revision": new_revision,
        "http_requests": total_reqs,
        "downloaded_bundles": downloaded_bundles,
        "uploaded_bundles": uploaded_bundles,
        "merged_counts": merged_counts,
        "backup_path": backup_path,
    }
