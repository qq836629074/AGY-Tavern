from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterator
import uuid
import zlib

SCHEMA_VERSION = "1"
DEFAULT_MAX_CACHE_BYTES = 200 * 1024 * 1024

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS books (
    book_id TEXT PRIMARY KEY,
    book_url TEXT DEFAULT '',
    origin TEXT DEFAULT 'local',
    origin_name TEXT DEFAULT '',
    name TEXT NOT NULL,
    author TEXT DEFAULT '',
    kind TEXT DEFAULT '',
    intro TEXT DEFAULT '',
    cover_url TEXT DEFAULT '',
    local_novel_id TEXT DEFAULT '',
    group_name TEXT DEFAULT '默认',
    is_pinned INTEGER DEFAULT 0,
    can_update INTEGER DEFAULT 1,
    is_offline_pinned INTEGER DEFAULT 0,
    total_chapters INTEGER DEFAULT 0,
    latest_chapter_title TEXT DEFAULT '',
    unread_count INTEGER DEFAULT 0,
    dur_chapter_index INTEGER DEFAULT 0,
    dur_chapter_title TEXT DEFAULT '',
    dur_char_offset INTEGER DEFAULT 0,
    dur_scroll_ratio REAL DEFAULT 0.0,
    dur_text_fingerprint TEXT DEFAULT '',
    last_read_at INTEGER DEFAULT 0,
    toc_rule_id TEXT DEFAULT '',
    extra_json TEXT DEFAULT '{}',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    book_id TEXT NOT NULL,
    chapter_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    chapter_url TEXT DEFAULT '',
    is_volume INTEGER DEFAULT 0,
    char_offset INTEGER DEFAULT 0,
    char_count INTEGER DEFAULT 0,
    update_time TEXT DEFAULT '',
    cached_path TEXT DEFAULT '',
    cached_bytes INTEGER DEFAULT 0,
    last_accessed_at INTEGER DEFAULT 0,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL,
    PRIMARY KEY (book_id, chapter_index)
);

CREATE TABLE IF NOT EXISTS book_sources (
    source_url TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_group TEXT DEFAULT '',
    book_source_type INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    enabled_explore INTEGER DEFAULT 1,
    health_level TEXT DEFAULT 'green',
    health_note TEXT DEFAULT '',
    custom_order INTEGER DEFAULT 0,
    weight INTEGER DEFAULT 0,
    raw_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS source_cookies (
    domain TEXT PRIMARY KEY,
    source_url TEXT DEFAULT '',
    cookies_json TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS replace_rules (
    rule_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    pattern TEXT NOT NULL,
    replacement TEXT DEFAULT '',
    is_regex INTEGER DEFAULT 1,
    scope TEXT DEFAULT '',
    scope_title INTEGER DEFAULT 0,
    scope_content INTEGER DEFAULT 1,
    exclude_scope TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1,
    rule_order INTEGER DEFAULT 0,
    raw_json TEXT DEFAULT '{}',
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS txt_toc_rules (
    rule_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rule TEXT NOT NULL,
    example TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1,
    rule_order INTEGER DEFAULT 0,
    serial_number INTEGER DEFAULT 0,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS bookmarks (
    bookmark_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    chapter_index INTEGER NOT NULL,
    chapter_title TEXT DEFAULT '',
    char_offset INTEGER DEFAULT 0,
    text_fingerprint TEXT DEFAULT '',
    quote_text TEXT DEFAULT '',
    note TEXT DEFAULT '',
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS ai_virtual_chapters (
    vchap_id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL,
    after_chapter_index INTEGER NOT NULL,
    anchor_char_offset INTEGER DEFAULT 0,
    anchor_fingerprint TEXT DEFAULT '',
    title TEXT NOT NULL,
    variant_index INTEGER DEFAULT 0,
    content_path TEXT DEFAULT '',
    is_collapsed_if INTEGER DEFAULT 0,
    meta_json TEXT DEFAULT '{}',
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS reading_stats_daily (
    stat_date TEXT NOT NULL,
    book_id TEXT NOT NULL,
    read_seconds INTEGER DEFAULT 0,
    chars_read INTEGER DEFAULT 0,
    chapters_finished INTEGER DEFAULT 0,
    updated_at INTEGER NOT NULL,
    deleted_at INTEGER DEFAULT NULL,
    PRIMARY KEY (stat_date, book_id)
);

CREATE INDEX IF NOT EXISTS idx_chapters_cache_lru
    ON chapters (cached_bytes, last_accessed_at);
CREATE INDEX IF NOT EXISTS idx_books_group_deleted
    ON books (group_name, deleted_at);
CREATE INDEX IF NOT EXISTS idx_bookmarks_book
    ON bookmarks (book_id, chapter_index);
CREATE INDEX IF NOT EXISTS idx_ai_vchap_book
    ON ai_virtual_chapters (book_id, after_chapter_index);
"""

_BOOK_COLUMNS = (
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
    "dur_chapter_index",
    "dur_chapter_title",
    "dur_char_offset",
    "dur_scroll_ratio",
    "dur_text_fingerprint",
    "last_read_at",
    "toc_rule_id",
    "extra_json",
    "created_at",
    "updated_at",
    "deleted_at",
)


def now_ms() -> int:
    return int(time.time() * 1000)


class ReaderDB:
    def __init__(
        self,
        root: str | Path,
        max_cache_bytes: int = DEFAULT_MAX_CACHE_BYTES,
    ) -> None:
        self.root = Path(root)
        self.max_cache_bytes = int(max_cache_bytes)
        self.reader_dir = self.root / "data" / "reader"
        self.db_path = self.reader_dir / "reader.db"
        self.chapters_cache_dir = self.reader_dir / "chapters_cache"
        self.ai_chapters_dir = self.reader_dir / "ai_chapters"

        self.reader_dir.mkdir(parents=True, exist_ok=True)
        self.chapters_cache_dir.mkdir(parents=True, exist_ok=True)
        self.ai_chapters_dir.mkdir(parents=True, exist_ok=True)

        self._db_key = str(self.db_path.resolve())
        self._local = threading.local()
        self._conns_lock = threading.Lock()
        self._all_conns: set[sqlite3.Connection] = set()
        self._write_lock = threading.RLock()

        self._init_schema()

    def now_ms(self) -> int:
        return now_ms()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._get_conn()

    def execute(self, sql: str, params: Any = ()) -> sqlite3.Cursor:
        with self._write_lock:
            return self._get_conn().execute(sql, params)

    def commit(self) -> None:
        conn = self._get_conn()
        if conn.in_transaction:
            conn.commit()

    def _get_conn(self) -> sqlite3.Connection:
        conns: dict[str, sqlite3.Connection] | None = getattr(self._local, "conns", None)
        if conns is None:
            conns = {}
            self._local.conns = conns

        conn = conns.get(self._db_key)
        if conn is not None:
            return conn

        conn = sqlite3.connect(
            str(self.db_path),
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA foreign_keys = ON;")

        conns[self._db_key] = conn
        with self._conns_lock:
            self._all_conns.add(conn)
        return conn

    def _init_schema(self) -> None:
        with self._write_lock:
            conn = self._get_conn()
            conn.executescript(_SCHEMA_SQL)
        with self.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                ("schema_version", SCHEMA_VERSION),
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._get_conn()
            nested = bool(conn.in_transaction)
            if not nested:
                conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                if not nested and conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                if not nested and conn.in_transaction:
                    conn.execute("COMMIT")

    def close_thread_connection(self) -> None:
        conns: dict[str, sqlite3.Connection] | None = getattr(self._local, "conns", None)
        if not conns:
            return
        conn = conns.pop(self._db_key, None)
        if conn is not None:
            with self._conns_lock:
                self._all_conns.discard(conn)
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self) -> None:
        with self._conns_lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        local_conns: dict[str, sqlite3.Connection] | None = getattr(self._local, "conns", None)
        if local_conns:
            local_conns.pop(self._db_key, None)
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Meta
    # ------------------------------------------------------------------

    def get_meta(self, key: str, default: str = "") -> str:
        conn = self._get_conn()
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )

    # ------------------------------------------------------------------
    # Books
    # ------------------------------------------------------------------

    def upsert_book(self, book: dict[str, Any]) -> dict[str, Any]:
        book_id = str(book["book_id"])
        ts = now_ms()
        existing = self.get_book(book_id, include_deleted=True)

        extra_val = book.get("extra_json")
        if extra_val is None:
            extra_json = existing["extra_json"] if existing else "{}"
        elif isinstance(extra_val, str):
            extra_json = extra_val
        else:
            extra_json = json.dumps(extra_val, ensure_ascii=False)

        record: dict[str, Any] = {
            "book_id": book_id,
            "book_url": str(book.get("book_url", existing["book_url"] if existing else "")),
            "origin": str(book.get("origin", existing["origin"] if existing else "local")),
            "origin_name": str(book.get("origin_name", existing["origin_name"] if existing else "")),
            "name": str(book.get("name", existing["name"] if existing else book_id)),
            "author": str(book.get("author", existing["author"] if existing else "")),
            "kind": str(book.get("kind", existing["kind"] if existing else "")),
            "intro": str(book.get("intro", existing["intro"] if existing else "")),
            "cover_url": str(book.get("cover_url", existing["cover_url"] if existing else "")),
            "local_novel_id": str(
                book.get("local_novel_id", existing["local_novel_id"] if existing else "")
            ),
            "group_name": str(book.get("group_name", existing["group_name"] if existing else "默认")),
            "is_pinned": int(book.get("is_pinned", existing["is_pinned"] if existing else 0)),
            "can_update": int(book.get("can_update", existing["can_update"] if existing else 1)),
            "is_offline_pinned": int(
                book.get("is_offline_pinned", existing["is_offline_pinned"] if existing else 0)
            ),
            "total_chapters": int(
                book.get("total_chapters", existing["total_chapters"] if existing else 0)
            ),
            "latest_chapter_title": str(
                book.get(
                    "latest_chapter_title",
                    existing["latest_chapter_title"] if existing else "",
                )
            ),
            "unread_count": int(
                book.get("unread_count", existing["unread_count"] if existing else 0)
            ),
            "dur_chapter_index": int(
                book.get("dur_chapter_index", existing["dur_chapter_index"] if existing else 0)
            ),
            "dur_chapter_title": str(
                book.get("dur_chapter_title", existing["dur_chapter_title"] if existing else "")
            ),
            "dur_char_offset": int(
                book.get("dur_char_offset", existing["dur_char_offset"] if existing else 0)
            ),
            "dur_scroll_ratio": float(
                book.get("dur_scroll_ratio", existing["dur_scroll_ratio"] if existing else 0.0)
            ),
            "dur_text_fingerprint": str(
                book.get(
                    "dur_text_fingerprint",
                    existing["dur_text_fingerprint"] if existing else "",
                )
            ),
            "last_read_at": int(
                book.get("last_read_at", existing["last_read_at"] if existing else 0)
            ),
            "toc_rule_id": str(
                book.get("toc_rule_id", existing["toc_rule_id"] if existing else "")
            ),
            "extra_json": extra_json,
            "created_at": int(
                book.get("created_at", existing["created_at"] if existing else ts)
            ),
            "updated_at": int(book.get("updated_at", ts)),
            "deleted_at": book.get("deleted_at", None),
        }

        cols_sql = ", ".join(_BOOK_COLUMNS)
        placeholders = ", ".join("?" for _ in _BOOK_COLUMNS)
        update_sql = ", ".join(
            f"{col} = excluded.{col}" for col in _BOOK_COLUMNS if col != "book_id"
        )
        values = [record[col] for col in _BOOK_COLUMNS]

        with self.transaction() as conn:
            conn.execute(
                f"""
                INSERT INTO books ({cols_sql}) VALUES ({placeholders})
                ON CONFLICT(book_id) DO UPDATE SET {update_sql}
                """,
                values,
            )
        return record

    def get_book(self, book_id: str, include_deleted: bool = False) -> dict[str, Any] | None:
        conn = self._get_conn()
        if include_deleted:
            row = conn.execute(
                "SELECT * FROM books WHERE book_id = ?",
                (book_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM books WHERE book_id = ? AND deleted_at IS NULL",
                (book_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_books(
        self,
        include_deleted: bool = False,
        group_name: str | None = None,
    ) -> list[dict[str, Any]]:
        conn = self._get_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        if group_name is not None:
            clauses.append("group_name = ?")
            params.append(group_name)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT * FROM books
            {where_sql}
            ORDER BY is_pinned DESC, last_read_at DESC, updated_at DESC
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def soft_delete_book(self, book_id: str) -> bool:
        ts = now_ms()
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE books
                SET deleted_at = ?, updated_at = ?
                WHERE book_id = ? AND deleted_at IS NULL
                """,
                (ts, ts, book_id),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Chapters
    # ------------------------------------------------------------------

    def upsert_chapters(
        self,
        book_id: str,
        chapters: list[dict[str, Any]],
        *,
        prune_excess: bool = False,
    ) -> int:
        if not chapters:
            return 0
        ts = now_ms()
        rows_to_write: list[tuple[Any, ...]] = []
        max_index = -1
        for idx, ch in enumerate(chapters, start=0):
            chapter_index = int(ch.get("chapter_index", ch.get("index", idx)))
            if chapter_index > max_index:
                max_index = chapter_index
            rows_to_write.append(
                (
                    book_id,
                    chapter_index,
                    str(ch.get("title", "")),
                    str(ch.get("chapter_url", "")),
                    int(ch.get("is_volume", 0)),
                    int(ch.get("char_offset", 0)),
                    int(ch.get("char_count", ch.get("chars", 0))),
                    str(ch.get("update_time", "")),
                    str(ch.get("cached_path", "")),
                    int(ch.get("cached_bytes", 0)),
                    int(ch.get("last_accessed_at", 0)),
                    int(ch.get("updated_at", ts)),
                    ch.get("deleted_at", None),
                )
            )
        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO chapters (
                    book_id, chapter_index, title, chapter_url, is_volume,
                    char_offset, char_count, update_time,
                    cached_path, cached_bytes, last_accessed_at,
                    updated_at, deleted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(book_id, chapter_index) DO UPDATE SET
                    title = excluded.title,
                    chapter_url = excluded.chapter_url,
                    is_volume = excluded.is_volume,
                    char_offset = excluded.char_offset,
                    char_count = excluded.char_count,
                    update_time = excluded.update_time,
                    cached_path = CASE
                        WHEN excluded.cached_path != '' THEN excluded.cached_path
                        WHEN excluded.chapter_url != '' AND chapters.chapter_url != '' AND chapters.chapter_url != excluded.chapter_url THEN ''
                        ELSE chapters.cached_path
                    END,
                    cached_bytes = CASE
                        WHEN excluded.cached_bytes > 0 THEN excluded.cached_bytes
                        WHEN excluded.chapter_url != '' AND chapters.chapter_url != '' AND chapters.chapter_url != excluded.chapter_url THEN 0
                        ELSE chapters.cached_bytes
                    END,
                    last_accessed_at = CASE
                        WHEN excluded.last_accessed_at > 0 THEN excluded.last_accessed_at
                        WHEN excluded.chapter_url != '' AND chapters.chapter_url != '' AND chapters.chapter_url != excluded.chapter_url THEN 0
                        ELSE chapters.last_accessed_at
                    END,
                    updated_at = excluded.updated_at,
                    deleted_at = excluded.deleted_at
                """,
                rows_to_write,
            )
            if prune_excess and max_index >= 0:
                conn.execute(
                    "DELETE FROM chapters WHERE book_id = ? AND chapter_index > ?",
                    (book_id, max_index),
                )
        return len(rows_to_write)

    def list_chapters(
        self,
        book_id: str,
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        conn = self._get_conn()
        if include_deleted:
            rows = conn.execute(
                """
                SELECT * FROM chapters
                WHERE book_id = ?
                ORDER BY chapter_index ASC
                """,
                (book_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM chapters
                WHERE book_id = ? AND deleted_at IS NULL
                ORDER BY chapter_index ASC
                """,
                (book_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_chapter(self, book_id: str, chapter_index: int) -> dict[str, Any] | None:
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT * FROM chapters
            WHERE book_id = ? AND chapter_index = ? AND deleted_at IS NULL
            """,
            (book_id, int(chapter_index)),
        ).fetchone()
        return dict(row) if row is not None else None

    # ------------------------------------------------------------------
    # Reading progress
    # ------------------------------------------------------------------

    def save_reading_progress(
        self,
        book_id: str,
        chapter_index: int,
        *,
        scroll_ratio: float = 0.0,
        char_offset: int = 0,
        text_fingerprint: str = "",
        chapter_title: str = "",
    ) -> dict[str, Any] | None:
        ts = now_ms()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM books WHERE book_id = ? AND deleted_at IS NULL",
                (book_id,),
            ).fetchone()
            if row is None:
                return None

            title_to_save = chapter_title or str(row["dur_chapter_title"] or "")
            conn.execute(
                """
                UPDATE books
                SET dur_chapter_index = ?,
                    dur_chapter_title = ?,
                    dur_char_offset = ?,
                    dur_scroll_ratio = ?,
                    dur_text_fingerprint = ?,
                    last_read_at = ?,
                    updated_at = ?
                WHERE book_id = ?
                """,
                (
                    int(chapter_index),
                    title_to_save,
                    int(char_offset),
                    float(scroll_ratio),
                    str(text_fingerprint),
                    ts,
                    ts,
                    book_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM books WHERE book_id = ?",
                (book_id,),
            ).fetchone()
            return dict(updated) if updated is not None else None

    def get_all_progress_dict(self) -> dict[str, dict[str, Any]]:
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT book_id, local_novel_id, dur_chapter_index,
                   dur_scroll_ratio, dur_char_offset, last_read_at, updated_at
            FROM books
            WHERE deleted_at IS NULL
            """
        ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = str(row["local_novel_id"] or row["book_id"])
            result[key] = {
                "chapter_index": int(row["dur_chapter_index"] or 0),
                "scroll_ratio": float(row["dur_scroll_ratio"] or 0.0),
                "char_offset": int(row["dur_char_offset"] or 0),
                "updated_at": int(row["last_read_at"] or row["updated_at"] or 0),
            }
        return result

    # ------------------------------------------------------------------
    # zlib chapter cache & LRU eviction
    # ------------------------------------------------------------------

    def chapter_cache_path(self, book_id: str, chapter_index: int) -> Path:
        digest = hashlib.sha1(book_id.encode("utf-8")).hexdigest()[:16]
        return self.chapters_cache_dir / digest / f"{int(chapter_index)}.z"

    def put_chapter_content(
        self,
        book_id: str,
        chapter_index: int,
        text: str,
        *,
        title: str = "",
        enforce_lru: bool = True,
    ) -> dict[str, Any]:
        c_idx = int(chapter_index)
        raw = text.encode("utf-8")
        compressed = zlib.compress(raw, 6)
        cache_path = self.chapter_cache_path(book_id, c_idx)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.parent / f".{cache_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp_path, "wb") as f:
                f.write(compressed)
                f.flush()
            os.replace(tmp_path, cache_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        ts = now_ms()
        cached_bytes = len(compressed)
        cached_path_str = str(cache_path)
        char_count = len(text)

        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT title FROM chapters WHERE book_id = ? AND chapter_index = ?",
                (book_id, c_idx),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO chapters (
                        book_id, chapter_index, title, char_count,
                        cached_path, cached_bytes, last_accessed_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        book_id,
                        c_idx,
                        title or f"Chapter {c_idx}",
                        char_count,
                        cached_path_str,
                        cached_bytes,
                        ts,
                        ts,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE chapters
                    SET cached_path = ?,
                        cached_bytes = ?,
                        char_count = CASE WHEN char_count = 0 THEN ? ELSE char_count END,
                        title = CASE WHEN ? != '' THEN ? ELSE title END,
                        last_accessed_at = ?,
                        updated_at = ?
                    WHERE book_id = ? AND chapter_index = ?
                    """,
                    (
                        cached_path_str,
                        cached_bytes,
                        char_count,
                        title,
                        title,
                        ts,
                        ts,
                        book_id,
                        c_idx,
                    ),
                )
            total_row = conn.execute(
                "SELECT COALESCE(SUM(cached_bytes), 0) AS total FROM chapters WHERE cached_bytes > 0"
            ).fetchone()
            total_bytes = int(total_row["total"]) if total_row is not None else 0

        if enforce_lru and total_bytes > self.max_cache_bytes:
            self.enforce_cache_lru(int(self.max_cache_bytes * 0.8))

        return {
            "book_id": book_id,
            "chapter_index": c_idx,
            "cached_path": cached_path_str,
            "cached_bytes": cached_bytes,
            "char_count": char_count,
        }

    def enforce_cache_lru(self, target_bytes: int | None = None) -> dict[str, int]:
        if target_bytes is None:
            target_bytes = int(self.max_cache_bytes * 0.8)
        target_bytes = max(0, int(target_bytes))

        evicted = 0
        with self.transaction() as conn:
            total_row = conn.execute(
                "SELECT COALESCE(SUM(cached_bytes), 0) AS total FROM chapters WHERE cached_bytes > 0"
            ).fetchone()
            remaining_bytes = int(total_row["total"]) if total_row is not None else 0
            if remaining_bytes <= target_bytes:
                return {"evicted": 0, "remaining_bytes": remaining_bytes}

            rows = conn.execute(
                """
                SELECT
                    c.book_id,
                    c.chapter_index,
                    c.cached_path,
                    c.cached_bytes,
                    c.last_accessed_at,
                    COALESCE(b.is_offline_pinned, 0) AS is_offline_pinned,
                    COALESCE(b.origin, '') AS origin,
                    COALESCE(b.dur_chapter_index, 0) AS dur_chapter_index
                FROM chapters c
                LEFT JOIN books b ON b.book_id = c.book_id
                WHERE c.cached_bytes > 0
                ORDER BY c.last_accessed_at ASC, c.updated_at ASC
                """
            ).fetchall()

            ts = now_ms()
            for row in rows:
                if remaining_bytes <= target_bytes:
                    break
                if int(row["is_offline_pinned"]) == 1 or str(row["origin"]) == "local":
                    continue
                if abs(int(row["chapter_index"]) - int(row["dur_chapter_index"])) <= 20:
                    continue

                c_path = str(row["cached_path"] or "")
                if c_path:
                    try:
                        Path(c_path).unlink()
                    except FileNotFoundError:
                        pass
                    except OSError:
                        pass

                conn.execute(
                    """
                    UPDATE chapters
                    SET cached_path = '', cached_bytes = 0, updated_at = ?
                    WHERE book_id = ? AND chapter_index = ?
                    """,
                    (ts, row["book_id"], int(row["chapter_index"])),
                )
                remaining_bytes -= int(row["cached_bytes"])
                evicted += 1

        return {"evicted": evicted, "remaining_bytes": max(0, remaining_bytes)}

    def get_chapter_content(self, book_id: str, chapter_index: int) -> str | None:
        c_idx = int(chapter_index)
        conn = self._get_conn()
        row = conn.execute(
            """
            SELECT cached_path FROM chapters
            WHERE book_id = ? AND chapter_index = ? AND deleted_at IS NULL
            """,
            (book_id, c_idx),
        ).fetchone()
        if row is None or not row["cached_path"]:
            return None

        cache_path = Path(str(row["cached_path"]))
        if not cache_path.is_file():
            return None

        try:
            compressed = cache_path.read_bytes()
            text = zlib.decompress(compressed).decode("utf-8")
        except (OSError, zlib.error, UnicodeDecodeError):
            return None

        ts = now_ms()
        with self.transaction() as wconn:
            wconn.execute(
                """
                UPDATE chapters
                SET last_accessed_at = ?
                WHERE book_id = ? AND chapter_index = ?
                """,
                (ts, book_id, c_idx),
            )
        return text

    # ------------------------------------------------------------------
    # Backup
    # ------------------------------------------------------------------

    def backup_to(self, dest_path: str | Path) -> Path:
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest.parent / f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        src_conn = self._get_conn()
        dst_conn = sqlite3.connect(str(tmp_path))
        try:
            src_conn.backup(dst_conn)
            dst_conn.close()
            os.replace(tmp_path, dest)
        except Exception:
            try:
                dst_conn.close()
            except Exception:
                pass
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
        return dest


_DB_INSTANCES_LOCK = threading.Lock()
_DB_INSTANCES: dict[str, ReaderDB] = {}


def get_reader_db(root: str | Path) -> ReaderDB:
    key = str(Path(root).resolve())
    with _DB_INSTANCES_LOCK:
        inst = _DB_INSTANCES.get(key)
        if inst is None:
            inst = ReaderDB(root)
            _DB_INSTANCES[key] = inst
        return inst


def close_reader_db(root: str | Path | None = None) -> None:
    with _DB_INSTANCES_LOCK:
        if root is None:
            instances = list(_DB_INSTANCES.values())
            _DB_INSTANCES.clear()
        else:
            key = str(Path(root).resolve())
            inst = _DB_INSTANCES.pop(key, None)
            instances = [inst] if inst is not None else []
    for inst in instances:
        inst.close_all()
