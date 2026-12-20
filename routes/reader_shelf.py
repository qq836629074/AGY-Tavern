"""Reader shelf routes for AGY-Tavern v0.8.0.

Provides bookshelf CRUD, concurrent update checks, TOC & chapter read/write,
image proxy, bookmarks, reading stats, and TXT export backed by ReaderDB and
the Legado engine.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
import hashlib
import json
import logging
from pathlib import Path
import threading
from typing import Any
from urllib.parse import ParseResult, parse_qs, quote
import uuid

from core.direct_read import _load_novel_chapters
from core.legado_demo_sources import seed_demo_sources_if_empty
from core.legado_engine import LegadoEngine
from core.legado_net import NetworkFetchError, SSRFError, fetch_image_proxy
from core.reader_db import ReaderDB, get_reader_db, now_ms
from core.reader_migration import migrate_v07_reader_data

logger = logging.getLogger(__name__)

_INIT_LOCK = threading.Lock()
_INITIALIZED_ROOTS: set[str] = set()

_BOOK_UPDATE_WHITELIST = (
    "name",
    "author",
    "kind",
    "intro",
    "cover_url",
    "group_name",
    "is_pinned",
    "can_update",
    "is_offline_pinned",
    "toc_rule_id",
)


def _qs_first(qs: dict[str, list[str]], key: str, default: str = "") -> str:
    vals = qs.get(key)
    if not vals:
        return default
    return vals[0]


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_extra_json(book: dict[str, Any]) -> dict[str, Any]:
    raw = book.get("extra_json")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _stable_book_id(origin: str, book_url: str, name: str) -> str:
    seed = f"{origin.strip()}|{book_url.strip() or name.strip()}".encode("utf-8")
    return f"bk_{hashlib.sha1(seed).hexdigest()[:12]}"


def ensure_reader_db(store: Any) -> ReaderDB:
    """Initialize ReaderDB for the store root once per process."""
    root = Path(store.root)
    db = get_reader_db(root)
    key = str(root.resolve())
    if key in _INITIALIZED_ROOTS:
        return db
    with _INIT_LOCK:
        if key in _INITIALIZED_ROOTS:
            return db
        try:
            migrate_v07_reader_data(root, db)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("migrate_v07_reader_data failed for %s: %s", key, exc)
        try:
            seed_demo_sources_if_empty(db)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("seed_demo_sources_if_empty failed for %s: %s", key, exc)
        _INITIALIZED_ROOTS.add(key)
    return db


def _load_source_dict(db: ReaderDB, source_url: str) -> dict[str, Any] | None:
    if not source_url:
        return None
    with db.transaction() as conn:
        row = conn.execute(
            """
            SELECT raw_json FROM book_sources
            WHERE source_url = ? AND deleted_at IS NULL
            LIMIT 1
            """,
            (source_url,),
        ).fetchone()
    if not row or not row[0]:
        return None
    try:
        parsed = json.loads(row[0])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _extract_local_chapter_text(chapter_item: dict[str, Any]) -> str:
    content = chapter_item.get("content")
    if isinstance(content, str) and content:
        return content
    file_path = chapter_item.get("file")
    if isinstance(file_path, (str, Path)) and file_path:
        p = Path(file_path)
        if p.exists() and p.is_file():
            try:
                return p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""
    return ""


def _load_local_chapter_text(
    store: Any,
    db: ReaderDB,
    book: dict[str, Any],
    chapter_index: int,
) -> str:
    book_id = str(book.get("book_id") or "")
    cached = db.get_chapter_content(book_id, chapter_index)
    if cached is not None and cached != "":
        return cached
    if book.get("origin") != "local":
        return cached or ""
    local_novel_id = str(book.get("local_novel_id") or "").strip()
    if not local_novel_id:
        return cached or ""
    try:
        _manifest, chapters = _load_novel_chapters(store, local_novel_id)
    except Exception as exc:
        logger.warning("Failed to load local novel %s: %s", local_novel_id, exc)
        return cached or ""
    if not isinstance(chapters, list) or not (0 <= chapter_index < len(chapters)):
        return cached or ""
    item = chapters[chapter_index]
    if not isinstance(item, dict):
        return cached or ""
    text = _extract_local_chapter_text(item)
    title = str(item.get("title") or f"第{chapter_index + 1}章")
    if text:
        try:
            db.put_chapter_content(book_id, chapter_index, text, title=title, enforce_lru=True)
        except Exception as exc:
            logger.warning("Failed to cache local chapter %s#%s: %s", book_id, chapter_index, exc)
    return text


def _normalize_toc_items(raw_toc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for i, item in enumerate(raw_toc):
        if not isinstance(item, dict):
            continue
        idx = _parse_int(item.get("index"), i)
        normalized.append(
            {
                "chapter_index": idx,
                "title": str(item.get("title") or f"第{idx + 1}章"),
                "chapter_url": str(item.get("url") or item.get("chapter_url") or ""),
                "is_volume": 1 if item.get("is_volume") else 0,
                "update_time": str(item.get("update_time") or ""),
            }
        )
    return normalized


def _format_toc_response(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ch in chapters:
        out.append(
            {
                "chapter_index": _parse_int(ch.get("chapter_index"), 0),
                "title": str(ch.get("title") or ""),
                "is_volume": bool(ch.get("is_volume")),
                "char_count": _parse_int(ch.get("char_count"), 0),
                "update_time": str(ch.get("update_time") or ""),
                "cached": bool(ch.get("cached_path")),
            }
        )
    return out


def _refresh_online_toc(db: ReaderDB, book: dict[str, Any]) -> list[dict[str, Any]]:
    book_id = str(book.get("book_id") or "")
    origin = str(book.get("origin") or "")
    if not book_id or origin == "local":
        return db.list_chapters(book_id)
    source = _load_source_dict(db, origin)
    if not source:
        raise ValueError(f"Book source not found: {origin}")
    extra = _parse_extra_json(book)
    toc_url = str(extra.get("toc_url") or book.get("book_url") or "").strip()
    if not toc_url:
        raise ValueError("Missing toc_url/book_url for online book")

    engine = LegadoEngine(db=db)
    raw_toc = engine.get_toc(source, toc_url)
    normalized = _normalize_toc_items(raw_toc if isinstance(raw_toc, list) else [])
    db.upsert_chapters(book_id, normalized)

    latest_title = ""
    for ch in reversed(normalized):
        if not ch.get("is_volume") and ch.get("title"):
            latest_title = str(ch["title"])
            break
    if not latest_title and normalized:
        latest_title = str(normalized[-1].get("title") or "")

    ts = now_ms()
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE books
            SET total_chapters = ?, latest_chapter_title = ?, updated_at = ?
            WHERE book_id = ? AND deleted_at IS NULL
            """,
            (len(normalized), latest_title, ts, book_id),
        )
    return db.list_chapters(book_id)


def _count_bookmarks(db: ReaderDB, book_id: str) -> int:
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE book_id = ? AND deleted_at IS NULL",
            (book_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def _handle_get_shelf(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    group_filter = _qs_first(qs, "group").strip()
    q = _qs_first(qs, "q").strip().lower()
    sort_by = _qs_first(qs, "sort", "last_read").strip().lower()

    all_books = db.list_books(include_deleted=False)
    group_counts: dict[str, int] = {"默认": 0}
    for b in all_books:
        g = str(b.get("group_name") or "默认").strip() or "默认"
        group_counts[g] = group_counts.get(g, 0) + 1

    books = all_books
    if group_filter:
        books = [
            b for b in books
            if (str(b.get("group_name") or "默认").strip() or "默认") == group_filter
        ]
    if q:
        books = [
            b for b in books
            if q in str(b.get("name") or "").lower()
            or q in str(b.get("author") or "").lower()
        ]

    if sort_by == "updated":
        books.sort(
            key=lambda b: (
                1 if b.get("is_pinned") else 0,
                _parse_int(b.get("updated_at"), 0),
                _parse_int(b.get("last_read_at"), 0),
            ),
            reverse=True,
        )
    elif sort_by == "name":
        books.sort(
            key=lambda b: (
                0 if b.get("is_pinned") else 1,
                str(b.get("name") or "").lower(),
            )
        )
    else:
        books.sort(
            key=lambda b: (
                1 if b.get("is_pinned") else 0,
                _parse_int(b.get("last_read_at"), 0),
                _parse_int(b.get("updated_at"), 0),
            ),
            reverse=True,
        )

    groups = [{"name": name, "count": count} for name, count in group_counts.items()]
    handler._send_json({"ok": True, "books": books, "groups": groups, "total": len(books)})
    return True


def _handle_get_book(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True
    payload: dict[str, Any] = {
        "ok": True,
        "book": book,
        "bookmark_count": _count_bookmarks(db, book_id),
    }
    if _qs_first(qs, "include_toc") == "1":
        payload["toc"] = _format_toc_response(db.list_chapters(book_id))
    handler._send_json(payload)
    return True


def _handle_get_toc(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    refresh = _qs_first(qs, "refresh") == "1"
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True

    chapters = db.list_chapters(book_id)
    if book.get("origin") != "local" and (refresh or not chapters):
        try:
            chapters = _refresh_online_toc(db, book)
        except (ValueError, SSRFError, NetworkFetchError) as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=502)
            return True
        except Exception as exc:
            logger.warning("Failed to refresh toc for %s: %s", book_id, exc)
            handler._send_json({"ok": False, "error": "failed to fetch toc"}, status=502)
            return True

    handler._send_json(
        {
            "ok": True,
            "book_id": book_id,
            "total_chapters": len(chapters),
            "chapters": _format_toc_response(chapters),
        }
    )
    return True


def _handle_get_chapter(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    req_index = _parse_int(_qs_first(qs, "index", "0"), 0)
    refresh = _qs_first(qs, "refresh") == "1"
    include_toc = _qs_first(qs, "include_toc") == "1"
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True

    chapters = db.list_chapters(book_id)
    if not chapters and book.get("origin") != "local":
        try:
            chapters = _refresh_online_toc(db, book)
        except (ValueError, SSRFError, NetworkFetchError) as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=502)
            return True
        except Exception as exc:
            logger.warning("Failed to auto-fetch toc for %s: %s", book_id, exc)
            handler._send_json({"ok": False, "error": "failed to fetch toc"}, status=502)
            return True

    total = len(chapters)
    if total == 0:
        handler._send_json({"ok": False, "error": "no chapters available"}, status=404)
        return True

    idx = max(0, min(req_index, total - 1))
    ch = chapters[idx]
    title = str(ch.get("title") or f"第{idx + 1}章")
    is_volume = bool(ch.get("is_volume"))
    origin = str(book.get("origin") or "local")
    images: list[str] = []
    cached = False
    text = ""

    if origin == "local":
        text = _load_local_chapter_text(handler.store, db, book, idx)
        cached = bool(text)
    else:
        if not refresh:
            existing = db.get_chapter_content(book_id, idx)
            if existing is not None and existing != "":
                text = existing
                cached = True
        if not cached or refresh:
            source = _load_source_dict(db, origin)
            chapter_url = str(ch.get("chapter_url") or "").strip()
            if not source or not chapter_url:
                handler._send_json(
                    {"ok": False, "error": "source or chapter_url missing"},
                    status=404 if not chapter_url else 502,
                )
                return True
            try:
                engine = LegadoEngine(db=db)
                result = engine.get_chapter_content(source, chapter_url, book_ctx=book)
                text = str(result.get("content") or "")
                raw_imgs = result.get("images")
                if isinstance(raw_imgs, list):
                    images = [str(u) for u in raw_imgs if u]
                if text:
                    db.put_chapter_content(book_id, idx, text, title=title, enforce_lru=True)
                    cached = True
            except (SSRFError, NetworkFetchError) as exc:
                handler._send_json({"ok": False, "error": str(exc)}, status=502)
                return True
            except Exception as exc:
                logger.warning("Failed to fetch chapter %s#%s: %s", book_id, idx, exc)
                handler._send_json({"ok": False, "error": "failed to fetch chapter"}, status=502)
                return True

    payload: dict[str, Any] = {
        "ok": True,
        "book_id": book_id,
        "book_name": str(book.get("name") or ""),
        "origin": origin,
        "total_chapters": total,
        "index": idx,
        "title": title,
        "content": text,
        "images": images,
        "is_volume": is_volume,
        "cached": cached,
        "prev_index": idx - 1 if idx > 0 else None,
        "next_index": idx + 1 if idx + 1 < total else None,
    }
    if include_toc:
        payload["toc"] = _format_toc_response(chapters)
    handler._send_json(payload)
    return True


def _handle_get_image_proxy(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    url = _qs_first(qs, "url").strip()
    referer = _qs_first(qs, "referer").strip()
    source_url = _qs_first(qs, "source_url").strip()
    if not url:
        handler._send_json({"ok": False, "error": "url is required"}, status=400)
        return True
    try:
        data, content_type = fetch_image_proxy(
            url,
            referer=referer,
            source_url=source_url,
            db=db,
        )
    except SSRFError as exc:
        handler._send_json({"ok": False, "error": str(exc)}, status=403)
        return True
    except ValueError as exc:
        handler._send_json({"ok": False, "error": str(exc)}, status=400)
        return True
    except NetworkFetchError as exc:
        handler._send_json({"ok": False, "error": str(exc)}, status=502)
        return True
    handler._send_bytes(
        data,
        content_type or "application/octet-stream",
        status=200,
        extra_headers={"Cache-Control": "public, max-age=3600"},
    )
    return True


def _handle_get_bookmarks(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    with db.transaction() as conn:
        if book_id:
            rows = conn.execute(
                """
                SELECT bookmark_id, book_id, chapter_index, chapter_title,
                       char_offset, text_fingerprint, quote_text, note, updated_at
                FROM bookmarks
                WHERE book_id = ? AND deleted_at IS NULL
                ORDER BY updated_at DESC
                LIMIT 500
                """,
                (book_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT bookmark_id, book_id, chapter_index, chapter_title,
                       char_offset, text_fingerprint, quote_text, note, updated_at
                FROM bookmarks
                WHERE deleted_at IS NULL
                ORDER BY updated_at DESC
                LIMIT 500
                """
            ).fetchall()
    bookmarks = [
        {
            "bookmark_id": r[0],
            "book_id": r[1],
            "chapter_index": r[2],
            "chapter_title": r[3],
            "char_offset": r[4],
            "text_fingerprint": r[5],
            "quote_text": r[6],
            "note": r[7],
            "updated_at": r[8],
        }
        for r in rows
    ]
    handler._send_json({"ok": True, "bookmarks": bookmarks})
    return True


def _handle_get_stats(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    days = max(1, min(_parse_int(_qs_first(qs, "days", "30"), 30), 365))
    start_date = (date.today() - timedelta(days=days - 1)).isoformat()
    with db.transaction() as conn:
        rows = conn.execute(
            """
            SELECT stat_date,
                   SUM(read_seconds) AS read_seconds,
                   SUM(chars_read) AS chars_read,
                   SUM(chapters_finished) AS chapters_finished
            FROM reading_stats_daily
            WHERE deleted_at IS NULL AND stat_date >= ?
            GROUP BY stat_date
            ORDER BY stat_date ASC
            """,
            (start_date,),
        ).fetchall()
    daily: list[dict[str, Any]] = []
    total_seconds = 0
    total_chars = 0
    total_chapters = 0
    for r in rows:
        sec = int(r[1] or 0)
        ch = int(r[2] or 0)
        fin = int(r[3] or 0)
        total_seconds += sec
        total_chars += ch
        total_chapters += fin
        daily.append(
            {
                "stat_date": r[0],
                "read_seconds": sec,
                "chars_read": ch,
                "chapters_finished": fin,
            }
        )
    handler._send_json(
        {
            "ok": True,
            "days": days,
            "summary": {
                "total_seconds": total_seconds,
                "total_chars": total_chars,
                "total_chapters": total_chapters,
            },
            "daily": daily,
        }
    )
    return True


def _handle_get_export_txt(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True
    chapters = db.list_chapters(book_id)
    name = str(book.get("name") or book_id)
    author = str(book.get("author") or "")
    lines = [name]
    if author:
        lines.append(f"作者：{author}")
    lines.append("")

    for ch in chapters:
        idx = _parse_int(ch.get("chapter_index"), 0)
        title = str(ch.get("title") or f"第{idx + 1}章")
        if book.get("origin") == "local":
            text = _load_local_chapter_text(handler.store, db, book, idx)
        else:
            text = db.get_chapter_content(book_id, idx) or ""
        if not text:
            continue
        lines.append(title)
        lines.append("")
        lines.append(text.strip())
        lines.append("\n")

    payload = "\n".join(lines).encode("utf-8")
    filename = f"{name}.txt"
    encoded_name = quote(filename)
    handler._send_bytes(
        payload,
        "text/plain; charset=utf-8",
        status=200,
        extra_headers={
            "Content-Disposition": f"attachment; filename=\"book.txt\"; filename*=UTF-8''{encoded_name}"
        },
    )
    return True


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    if not path.startswith("/api/reader/"):
        return False
    db = ensure_reader_db(handler.store)
    qs = parse_qs(parsed.query, keep_blank_values=False)

    if path == "/api/reader/shelf":
        return _handle_get_shelf(handler, db, qs)
    if path == "/api/reader/book":
        return _handle_get_book(handler, db, qs)
    if path == "/api/reader/toc":
        return _handle_get_toc(handler, db, qs)
    if path == "/api/reader/chapter":
        return _handle_get_chapter(handler, db, qs)
    if path == "/api/reader/image_proxy":
        return _handle_get_image_proxy(handler, db, qs)
    if path == "/api/reader/bookmarks":
        return _handle_get_bookmarks(handler, db, qs)
    if path == "/api/reader/stats":
        return _handle_get_stats(handler, db, qs)
    if path == "/api/reader/export_txt":
        return _handle_get_export_txt(handler, db, qs)
    return False


def _handle_post_shelf_add(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    name = str(body.get("name") or "").strip()
    if not name:
        handler._send_json({"ok": False, "error": "name is required"}, status=400)
        return True
    origin = str(body.get("origin") or "local").strip() or "local"
    book_url = str(body.get("book_url") or "").strip()
    book_id = str(body.get("book_id") or "").strip() or _stable_book_id(origin, book_url, name)
    toc_url = str(body.get("toc_url") or "").strip()
    extra: dict[str, Any] = {}
    if toc_url:
        extra["toc_url"] = toc_url

    record: dict[str, Any] = {
        "book_id": book_id,
        "book_url": book_url,
        "origin": origin,
        "origin_name": str(body.get("origin_name") or ("本地" if origin == "local" else origin)),
        "name": name,
        "author": str(body.get("author") or ""),
        "kind": str(body.get("kind") or ""),
        "intro": str(body.get("intro") or ""),
        "cover_url": str(body.get("cover_url") or ""),
        "local_novel_id": str(body.get("local_novel_id") or ""),
        "group_name": str(body.get("group_name") or "默认").strip() or "默认",
        "extra_json": json.dumps(extra, ensure_ascii=False) if extra else "{}",
    }
    saved = db.upsert_book(record)
    toc_count = 0
    if bool(body.get("fetch_toc")) and origin != "local":
        try:
            chapters = _refresh_online_toc(db, saved)
            toc_count = len(chapters)
            refreshed = db.get_book(book_id)
            if refreshed:
                saved = refreshed
        except Exception as exc:
            logger.warning("fetch_toc on add failed for %s: %s", book_id, exc)
    handler._send_json({"ok": True, "book": saved, "toc_count": toc_count})
    return True


def _handle_post_shelf_update(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True
    updates: dict[str, Any] = {}
    for field in _BOOK_UPDATE_WHITELIST:
        if field in body:
            updates[field] = body[field]
    if updates:
        set_clauses = [f"{k} = ?" for k in updates]
        values = list(updates.values())
        set_clauses.append("updated_at = ?")
        values.append(now_ms())
        values.append(book_id)
        with db.transaction() as conn:
            conn.execute(
                f"UPDATE books SET {', '.join(set_clauses)} WHERE book_id = ? AND deleted_at IS NULL",
                tuple(values),
            )
    updated = db.get_book(book_id)
    handler._send_json({"ok": True, "book": updated})
    return True


def _handle_post_shelf_delete(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    ids: list[str] = []
    if isinstance(body.get("book_ids"), list):
        ids.extend(str(x).strip() for x in body["book_ids"] if str(x).strip())
    single = str(body.get("book_id") or "").strip()
    if single and single not in ids:
        ids.append(single)
    if not ids:
        handler._send_json({"ok": False, "error": "book_id or book_ids is required"}, status=400)
        return True
    deleted = 0
    for bid in ids:
        if db.soft_delete_book(bid):
            deleted += 1
    handler._send_json({"ok": True, "deleted": deleted})
    return True


def _check_single_book_update(db: ReaderDB, book: dict[str, Any]) -> dict[str, Any] | None:
    book_id = str(book.get("book_id") or "")
    old_total = _parse_int(book.get("total_chapters"), 0)
    chapters = _refresh_online_toc(db, book)
    new_total = len(chapters)
    if new_total > old_total:
        diff = new_total - old_total
        latest_title = ""
        for ch in reversed(chapters):
            if not ch.get("is_volume") and ch.get("title"):
                latest_title = str(ch["title"])
                break
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE books
                SET unread_count = COALESCE(unread_count, 0) + ?,
                    latest_chapter_title = ?,
                    total_chapters = ?,
                    updated_at = ?
                WHERE book_id = ? AND deleted_at IS NULL
                """,
                (diff, latest_title, new_total, now_ms(), book_id),
            )
        return {
            "book_id": book_id,
            "name": str(book.get("name") or ""),
            "added": diff,
            "total_chapters": new_total,
            "latest_chapter_title": latest_title,
        }
    return None


def _handle_post_shelf_check_updates(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    raw_ids = body.get("book_ids")
    max_workers = max(1, min(_parse_int(body.get("max_workers"), 4), 6))
    all_books = db.list_books(include_deleted=False)
    if isinstance(raw_ids, list) and raw_ids:
        target_set = {str(x).strip() for x in raw_ids if str(x).strip()}
        targets = [b for b in all_books if str(b.get("book_id") or "") in target_set and b.get("origin") != "local"]
    else:
        targets = [
            b for b in all_books
            if b.get("origin") != "local" and _parse_int(b.get("can_update"), 1) == 1
        ]

    updated_books: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    if targets:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_check_single_book_update, db, b): b for b in targets}
            for fut in as_completed(futures):
                b = futures[fut]
                bid = str(b.get("book_id") or "")
                try:
                    res = fut.result()
                    if res:
                        updated_books.append(res)
                except Exception as exc:
                    errors.append({"book_id": bid, "error": str(exc)})

    handler._send_json(
        {
            "ok": True,
            "checked": len(targets),
            "updated_books": updated_books,
            "errors": errors,
        }
    )
    return True


def _handle_post_progress(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    chapter_index = _parse_int(body.get("chapter_index"), 0)
    char_offset = _parse_int(body.get("char_offset"), 0)
    scroll_ratio = _parse_float(body.get("scroll_ratio"), 0.0)
    text_fingerprint = str(body.get("text_fingerprint") or "")
    chapter_title = str(body.get("chapter_title") or "")

    updated = db.save_reading_progress(
        book_id,
        chapter_index,
        scroll_ratio=scroll_ratio,
        char_offset=char_offset,
        text_fingerprint=text_fingerprint,
        chapter_title=chapter_title,
    )
    if not updated:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True

    total = _parse_int(updated.get("total_chapters"), 0)
    if total > 0 and chapter_index >= total - 1:
        with db.transaction() as conn:
            conn.execute(
                "UPDATE books SET unread_count = 0, updated_at = ? WHERE book_id = ? AND deleted_at IS NULL",
                (now_ms(), book_id),
            )
        updated = db.get_book(book_id) or updated

    handler._send_json({"ok": True, "book": updated})
    return True


def _handle_post_chapter_cache_batch(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True
    origin = str(book.get("origin") or "local")
    if origin == "local":
        handler._send_json({"ok": True, "cached": 0, "skipped": 0, "failed": 0})
        return True
    source = _load_source_dict(db, origin)
    if not source:
        handler._send_json({"ok": False, "error": f"book source not found: {origin}"}, status=404)
        return True

    start_index = max(0, _parse_int(body.get("start_index"), 0))
    count = max(1, min(_parse_int(body.get("count"), 10), 50))
    force = bool(body.get("force", False))

    chapters = db.list_chapters(book_id)
    if not chapters:
        try:
            chapters = _refresh_online_toc(db, book)
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=502)
            return True

    engine = LegadoEngine(db=db)
    cached = 0
    skipped = 0
    failed = 0
    for ch in chapters[start_index : start_index + count]:
        idx = _parse_int(ch.get("chapter_index"), 0)
        if not force and ch.get("cached_path"):
            skipped += 1
            continue
        url = str(ch.get("chapter_url") or "").strip()
        if not url:
            skipped += 1
            continue
        try:
            res = engine.get_chapter_content(source, url, book_ctx=book)
            text = str(res.get("content") or "")
            if text:
                db.put_chapter_content(book_id, idx, text, title=str(ch.get("title") or ""), enforce_lru=True)
                cached += 1
            else:
                failed += 1
        except Exception as exc:
            logger.warning("cache_batch failed for %s#%s: %s", book_id, idx, exc)
            failed += 1

    handler._send_json({"ok": True, "cached": cached, "skipped": skipped, "failed": failed})
    return True


def _handle_post_bookmarks_add(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    bookmark_id = f"bm_{uuid.uuid4().hex[:12]}"
    ts = now_ms()
    row = {
        "bookmark_id": bookmark_id,
        "book_id": book_id,
        "chapter_index": _parse_int(body.get("chapter_index"), 0),
        "chapter_title": str(body.get("chapter_title") or ""),
        "char_offset": _parse_int(body.get("char_offset"), 0),
        "text_fingerprint": str(body.get("text_fingerprint") or ""),
        "quote_text": str(body.get("quote_text") or ""),
        "note": str(body.get("note") or ""),
        "updated_at": ts,
    }
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO bookmarks (
                bookmark_id, book_id, chapter_index, chapter_title,
                char_offset, text_fingerprint, quote_text, note, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                row["bookmark_id"],
                row["book_id"],
                row["chapter_index"],
                row["chapter_title"],
                row["char_offset"],
                row["text_fingerprint"],
                row["quote_text"],
                row["note"],
                row["updated_at"],
            ),
        )
    handler._send_json({"ok": True, "bookmark": row})
    return True


def _handle_post_bookmarks_delete(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    bookmark_id = str(body.get("bookmark_id") or "").strip()
    if not bookmark_id:
        handler._send_json({"ok": False, "error": "bookmark_id is required"}, status=400)
        return True
    ts = now_ms()
    with db.transaction() as conn:
        cur = conn.execute(
            """
            UPDATE bookmarks
            SET deleted_at = ?, updated_at = ?
            WHERE bookmark_id = ? AND deleted_at IS NULL
            """,
            (ts, ts, bookmark_id),
        )
        deleted = cur.rowcount > 0
    handler._send_json({"ok": True, "deleted": deleted})
    return True


def _handle_post_stats_record(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    read_seconds = max(0, _parse_int(body.get("read_seconds"), 0))
    chars_read = max(0, _parse_int(body.get("chars_read"), 0))
    chapters_finished = max(0, _parse_int(body.get("chapters_finished"), 0))
    stat_date = str(body.get("stat_date") or "").strip() or date.today().isoformat()
    ts = now_ms()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO reading_stats_daily (
                stat_date, book_id, read_seconds, chars_read, chapters_finished, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(stat_date, book_id) DO UPDATE SET
                read_seconds = reading_stats_daily.read_seconds + excluded.read_seconds,
                chars_read = reading_stats_daily.chars_read + excluded.chars_read,
                chapters_finished = reading_stats_daily.chapters_finished + excluded.chapters_finished,
                updated_at = excluded.updated_at,
                deleted_at = NULL
            """,
            (stat_date, book_id, read_seconds, chars_read, chapters_finished, ts),
        )
    handler._send_json({"ok": True})
    return True


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    if not path.startswith("/api/reader/"):
        return False
    db = ensure_reader_db(handler.store)

    if path == "/api/reader/shelf/add":
        return _handle_post_shelf_add(handler, db, body)
    if path == "/api/reader/shelf/update":
        return _handle_post_shelf_update(handler, db, body)
    if path == "/api/reader/shelf/delete":
        return _handle_post_shelf_delete(handler, db, body)
    if path == "/api/reader/shelf/check_updates":
        return _handle_post_shelf_check_updates(handler, db, body)
    if path == "/api/reader/progress":
        return _handle_post_progress(handler, db, body)
    if path == "/api/reader/chapter/cache_batch":
        return _handle_post_chapter_cache_batch(handler, db, body)
    if path == "/api/reader/bookmarks/add":
        return _handle_post_bookmarks_add(handler, db, body)
    if path == "/api/reader/bookmarks/delete":
        return _handle_post_bookmarks_delete(handler, db, body)
    if path == "/api/reader/stats/record":
        return _handle_post_stats_record(handler, db, body)
    return False
