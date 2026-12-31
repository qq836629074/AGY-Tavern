"""Reader shelf routes for AGY-Tavern v0.8.0.

Provides bookshelf CRUD, concurrent update checks, TOC & chapter read/write,
image proxy, bookmarks, reading stats, and TXT export backed by ReaderDB and
the Legado engine.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import ParseResult, parse_qs, quote
import uuid

from core.direct_read import _load_novel_chapters
from core.legado_demo_sources import seed_demo_sources_if_empty
from core.legado_engine import (
    LegadoEngine,
    _normalize_chapter_dedup_key,
    finalize_toc_chapters,
    source_toc_is_reverse,
)
from core.legado_net import NetworkFetchError, SSRFError, fetch_image_proxy
from core.legado_replace import list_replace_rules, purify_text
from core.reader_db import ReaderDB, get_reader_db, now_ms
from core.reader_migration import migrate_v07_reader_data

logger = logging.getLogger(__name__)

_INIT_LOCK = threading.Lock()
_INITIALIZED_ROOTS: set[str] = set()

_CHAPTER_INFLIGHT_LOCK = threading.Lock()
_CHAPTER_INFLIGHT: dict[tuple[str, int], dict[str, Any]] = {}
_PREFETCH_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reader-prefetch")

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
        try:
            heal_duplicate_online_tocs(db)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("heal_duplicate_online_tocs failed for %s: %s", key, exc)
        _INITIALIZED_ROOTS.add(key)
    return db


def heal_duplicate_online_tocs(db: ReaderDB) -> int:
    """Auto-repair existing online books whose stored TOC had duplicate leading latest chapters."""
    healed = 0
    with db.transaction() as conn:
        cand_rows = conn.execute(
            """
            SELECT b.book_id, b.dur_chapter_index
            FROM books b
            WHERE b.deleted_at IS NULL AND b.origin != 'local'
              AND EXISTS (
                  SELECT 1 FROM chapters c
                  WHERE c.book_id = b.book_id
                    AND c.deleted_at IS NULL
                    AND c.chapter_url != ''
                  GROUP BY c.chapter_url
                  HAVING COUNT(*) > 1
              )
            """
        ).fetchall()
    for row in cand_rows:
        bid = str(row["book_id"] or "")
        if not bid:
            continue
        cur_idx = _parse_int(row["dur_chapter_index"], 0)
        old_chs = db.list_chapters(bid)
        if not old_chs:
            continue
        cleaned = finalize_toc_chapters(old_chs, reverse=False)
        if not cleaned or len(cleaned) >= len(old_chs):
            continue

        # Remap reading progress: if cur_idx pointed at a removed leading duplicate,
        # reset cleanly to index 0 (true Chapter 1); otherwise keep tracking the same chapter URL.
        new_cur_idx = 0
        if 0 < cur_idx < len(old_chs):
            cur_key = _normalize_chapter_dedup_key(old_chs[cur_idx])
            appears_later = bool(
                cur_key
                and any(_normalize_chapter_dedup_key(c) == cur_key for c in old_chs[cur_idx + 1 :])
            )
            if cur_key and not appears_later:
                for i, c in enumerate(cleaned):
                    if _normalize_chapter_dedup_key(c) == cur_key:
                        new_cur_idx = i
                        break

        reindexed: list[dict[str, Any]] = []
        for i, c in enumerate(cleaned):
            reindexed.append(
                {
                    "chapter_index": i,
                    "title": str(c.get("title") or f"第{i + 1}章"),
                    "chapter_url": str(c.get("chapter_url") or c.get("url") or ""),
                    "is_volume": 1 if c.get("is_volume") else 0,
                    "update_time": str(c.get("update_time") or ""),
                    "cached_path": "",
                    "cached_bytes": 0,
                    "last_accessed_at": 0,
                }
            )
        latest_title = ""
        for c in reversed(reindexed):
            if not c.get("is_volume") and c.get("title"):
                latest_title = str(c["title"])
                break
        if not latest_title and reindexed:
            latest_title = str(reindexed[-1].get("title") or "")
        cur_title = str(reindexed[new_cur_idx].get("title") or "") if 0 <= new_cur_idx < len(reindexed) else ""

        with db.transaction() as conn:
            conn.execute("DELETE FROM chapters WHERE book_id = ?", (bid,))
            db.upsert_chapters(bid, reindexed)
            conn.execute(
                """
                UPDATE books
                SET total_chapters = ?, latest_chapter_title = ?,
                    dur_chapter_index = ?, dur_chapter_title = ?, updated_at = ?
                WHERE book_id = ? AND deleted_at IS NULL
                """,
                (len(reindexed), latest_title, new_cur_idx, cur_title, now_ms(), bid),
            )
        healed += 1
    return healed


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
    content = chapter_item.get("content") or chapter_item.get("text")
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
        root_path = Path(getattr(store, "root", store))
        _manifest, chapters = _load_novel_chapters(root_path, local_novel_id)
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


def _refresh_online_toc(
    db: ReaderDB,
    book: dict[str, Any],
    *,
    max_pages: int = 50,
    timeout: float = 15.0,
    allow_bg_expand: bool = True,
) -> list[dict[str, Any]]:
    book_id = str(book.get("book_id") or "")
    origin = str(book.get("origin") or "")
    if not book_id or origin == "local":
        return db.list_chapters(book_id)
    source = _load_source_dict(db, origin)
    if not source:
        raise ValueError(f"Book source not found: {origin}")
    extra = _parse_extra_json(book)
    book_url = str(book.get("book_url") or "").strip()
    extra_toc_url = str(extra.get("toc_url") or "").strip()
    if not extra_toc_url and not book_url:
        raise ValueError("Missing toc_url/book_url for online book")

    engine = LegadoEngine(db=db)
    book_ctx: dict[str, Any] = {
        "name": str(book.get("name") or ""),
        "author": str(book.get("author") or ""),
        "kind": str(book.get("kind") or ""),
        "intro": str(book.get("intro") or ""),
        "coverUrl": str(book.get("cover_url") or ""),
        "bookUrl": book_url,
        "tocUrl": extra_toc_url or book_url,
        "origin": origin,
        "originName": str(book.get("origin_name") or ""),
    }

    # Resolve real toc_url & book_ctx via ruleBookInfo whenever toc_url is absent,
    # stale from another host, or ruleBookInfo defines tocUrl/kind needed by ruleToc.
    rule_info = source.get("ruleBookInfo") or {}
    if isinstance(rule_info, str):
        try:
            rule_info = json.loads(rule_info)
        except Exception:
            rule_info = {}
    info_has_toc = isinstance(rule_info, dict) and bool(str(rule_info.get("tocUrl") or "").strip())
    stale_toc_host = False
    if extra_toc_url and book_url:
        try:
            from urllib.parse import urlparse as _up
            h_toc = (_up(extra_toc_url.split(",", 1)[0]).netloc or "").lower()
            h_book = (_up(book_url.split(",", 1)[0]).netloc or "").lower()
            h_orig = (_up(origin.split("#", 1)[0]).netloc or "").lower()
            # Detect stale toc_url left over from a previous switched source
            if h_toc and h_book and h_toc != h_book and h_toc != h_orig and not info_has_toc:
                stale_toc_host = True
        except Exception:
            stale_toc_host = False

    toc_url = extra_toc_url if (extra_toc_url and not stale_toc_host) else book_url
    need_info = bool(book_url) and (
        not extra_toc_url
        or stale_toc_host
        or (info_has_toc and toc_url == book_url)
    )
    resolved_kind = str(book.get("kind") or "")
    extra_dirty = stale_toc_host

    def _resolve_via_book_info() -> str:
        nonlocal resolved_kind, extra_dirty
        try:
            info = engine.get_book_info(source, book_url, book_ctx=book_ctx, timeout=timeout)
            if isinstance(info, dict):
                if info.get("kind"):
                    resolved_kind = str(info["kind"])
                    book_ctx["kind"] = resolved_kind
                if info.get("name"):
                    book_ctx["name"] = str(info["name"])
                if info.get("author"):
                    book_ctx["author"] = str(info["author"])
                resolved_toc = str(info.get("tocUrl") or info.get("toc_url") or "").strip()
                if resolved_toc:
                    book_ctx["tocUrl"] = resolved_toc
                    if extra.get("toc_url") != resolved_toc:
                        extra["toc_url"] = resolved_toc
                        extra_dirty = True
                    return resolved_toc
        except Exception as exc:
            logger.warning("get_book_info during TOC resolve failed for %s: %s", book_id, exc)
        return toc_url

    if need_info:
        toc_url = _resolve_via_book_info()

    is_rev_toc = source_toc_is_reverse(source)
    effective_max_pages = max(max_pages, 50) if is_rev_toc else max_pages
    remaining_toc_pages: list[str] = []
    visited_toc_urls: set[str] = set()
    # Never truncate reverse-ordered (`-` prefix) multi-page TOCs: page 1 holds the newest chapters!
    if is_rev_toc or not allow_bg_expand:
        fast_first_pages = effective_max_pages
    else:
        fast_first_pages = 7 if effective_max_pages > 7 else effective_max_pages
    raw_toc = engine.get_toc(
        source,
        toc_url,
        book_ctx=book_ctx,
        max_pages=fast_first_pages,
        timeout=timeout,
        remaining_out=remaining_toc_pages,
        visited_out=visited_toc_urls,
    )
    # Fallback: if cached toc_url returned 0 chapters and we haven't tried get_book_info yet, retry via book_info
    if (not raw_toc) and (not need_info) and book_url:
        retry_toc_url = _resolve_via_book_info()
        if retry_toc_url and retry_toc_url != toc_url:
            toc_url = retry_toc_url
            remaining_toc_pages.clear()
            visited_toc_urls.clear()
            raw_toc = engine.get_toc(
                source,
                toc_url,
                book_ctx=book_ctx,
                max_pages=fast_first_pages,
                timeout=timeout,
                remaining_out=remaining_toc_pages,
                visited_out=visited_toc_urls,
            )

    normalized = _normalize_toc_items(raw_toc if isinstance(raw_toc, list) else [])
    db.upsert_chapters(book_id, normalized, prune_excess=True)

    # Background completion for remaining multi-page TOCs (ascending only) so first chapter opens immediately
    if remaining_toc_pages and allow_bg_expand and effective_max_pages > fast_first_pages:
        _bg_rem_urls = list(remaining_toc_pages)
        _bg_visited = set(visited_toc_urls)
        _bg_seed = list(raw_toc)
        _bg_ctx = dict(book_ctx)
        _bg_budget = max(1, effective_max_pages - fast_first_pages)

        def _complete_remaining_toc() -> None:
            try:
                bg_engine = LegadoEngine(db=db)
                extra_chs = bg_engine.get_toc(
                    source,
                    "",
                    book_ctx=_bg_ctx,
                    max_pages=_bg_budget,
                    timeout=timeout,
                    initial_visited_urls=_bg_visited,
                    initial_pending_urls=_bg_rem_urls,
                    skip_finalize=True,
                )
                if extra_chs:
                    cur_bk = db.get_book(book_id)
                    if not cur_bk or str(cur_bk.get("origin") or "") != origin:
                        return
                    merged_chs = finalize_toc_chapters(_bg_seed + extra_chs, reverse=is_rev_toc, partial=False)
                    full_norm = _normalize_toc_items(merged_chs)
                    if full_norm:
                        db.upsert_chapters(book_id, full_norm, prune_excess=True)
                        bg_latest = ""
                        for c_item in reversed(full_norm):
                            if not c_item.get("is_volume") and c_item.get("title"):
                                bg_latest = str(c_item["title"])
                                break
                        with db.transaction() as conn:
                            conn.execute(
                                "UPDATE books SET total_chapters = ?, latest_chapter_title = ?, updated_at = ? WHERE book_id = ? AND deleted_at IS NULL",
                                (len(full_norm), bg_latest or (str(full_norm[-1].get("title") or "") if full_norm else ""), now_ms(), book_id),
                            )
            except Exception:
                pass

        threading.Thread(target=_complete_remaining_toc, name=f"toc-bg-{book_id[:10]}", daemon=True).start()

    latest_title = ""
    for ch in reversed(normalized):
        if not ch.get("is_volume") and ch.get("title"):
            latest_title = str(ch["title"])
            break
    if not latest_title and normalized:
        latest_title = str(normalized[-1].get("title") or "")

    ts = now_ms()
    with db.transaction() as conn:
        if extra_dirty or (resolved_kind and resolved_kind != str(book.get("kind") or "")):
            conn.execute(
                """
                UPDATE books
                SET total_chapters = ?, latest_chapter_title = ?, kind = ?, extra_json = ?, updated_at = ?
                WHERE book_id = ? AND deleted_at IS NULL
                """,
                (
                    len(normalized),
                    latest_title,
                    resolved_kind or str(book.get("kind") or ""),
                    json.dumps(extra, ensure_ascii=False) if extra else "{}",
                    ts,
                    book_id,
                ),
            )
        else:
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
    include_temp = _qs_first(qs, "include_temp").strip().lower() in ("1", "true", "yes")

    all_books = db.list_books(include_deleted=False)
    if not include_temp:
        all_books = [b for b in all_books if not _parse_extra_json(b).get("temp_online")]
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


def _count_cached_chapters(db: ReaderDB, book_id: str) -> int:
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM chapters WHERE book_id = ? AND cached_path IS NOT NULL AND cached_path != ''",
            (book_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def _cover_storage_dir(handler: Any) -> Path:
    root = Path(getattr(handler.store, "root", Path.cwd()))
    d = root / "data" / "reader" / "covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_cover_stem(book_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(book_id or "").strip())[:80] or "book"


def _detect_image_ext_and_mime(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a"):
        return ".gif", "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    return ".png", "image/png"


def _handle_get_book_cover(handler: Any, db: ReaderDB, qs: dict[str, list[str]]) -> bool:
    book_id = _qs_first(qs, "book_id").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    cover_dir = _cover_storage_dir(handler)
    stem = _safe_cover_stem(book_id)
    for ext, mime in ((".webp", "image/webp"), (".png", "image/png"), (".jpg", "image/jpeg"), (".gif", "image/gif")):
        p = cover_dir / f"{stem}{ext}"
        if p.exists() and p.is_file():
            handler._send_bytes(p.read_bytes(), mime, status=200, extra_headers={"Cache-Control": "no-cache"})
            return True
    handler._send_json({"ok": False, "error": "cover not found"}, status=404)
    return True


def _handle_post_book_cover(handler: Any, db: ReaderDB, body: dict[str, Any]) -> bool:
    book_id = str(body.get("book_id") or "").strip()
    if not book_id:
        handler._send_json({"ok": False, "error": "book_id is required"}, status=400)
        return True
    book = db.get_book(book_id)
    if not book:
        handler._send_json({"ok": False, "error": "book not found"}, status=404)
        return True

    cover_dir = _cover_storage_dir(handler)
    stem = _safe_cover_stem(book_id)
    try:
        extra = json.loads(str(book.get("extra_json") or "{}"))
        if not isinstance(extra, dict):
            extra = {}
    except Exception:
        extra = {}

    if bool(body.get("clear", False)):
        for ext in (".webp", ".png", ".jpg", ".gif"):
            p = cover_dir / f"{stem}{ext}"
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        restored = str(extra.pop("orig_cover_url", "") or "")
        extra.pop("custom_cover", None)
        ts = now_ms()
        with db.transaction() as conn:
            conn.execute(
                "UPDATE books SET cover_url = ?, extra_json = ?, updated_at = ? WHERE book_id = ? AND deleted_at IS NULL",
                (restored, json.dumps(extra, ensure_ascii=False), ts, book_id),
            )
        handler._send_json({"ok": True, "cover_url": restored, "book": db.get_book(book_id)})
        return True

    img_url = str(body.get("image_url") or "").strip()
    raw_bytes = b""
    if img_url:
        fb_url = str(body.get("fallback_url") or "").strip()
        try:
            from core.image_sources import fetch_remote_image_for_proxy

            raw_bytes, _ = fetch_remote_image_for_proxy(img_url, fallback_url=fb_url)
        except Exception:
            try:
                raw_bytes, _ = fetch_image_proxy(img_url, source_url=str(book.get("origin") or ""), db=db)
            except Exception as exc:
                if fb_url and fb_url != img_url:
                    raw_bytes, _ = fetch_image_proxy(fb_url, source_url=str(book.get("origin") or ""), db=db)
                else:
                    handler._send_json({"ok": False, "error": f"拉取封面图片失败：{exc}"}, status=502)
                    return True
    else:
        raw_b64 = str(body.get("data_base64") or "").strip()
        if raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[-1]
        if not raw_b64:
            handler._send_json({"ok": False, "error": "缺少封面图片数据"}, status=400)
            return True
        try:
            raw_bytes = base64.b64decode(raw_b64)
        except Exception:
            handler._send_json({"ok": False, "error": "封面图片编码无效"}, status=400)
            return True

    if not raw_bytes or len(raw_bytes) > 6 * 1024 * 1024:
        handler._send_json({"ok": False, "error": "封面图片为空或超过 6MB 限制"}, status=400)
        return True

    for ext in (".webp", ".png", ".jpg", ".gif"):
        p = cover_dir / f"{stem}{ext}"
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    ext, _ = _detect_image_ext_and_mime(raw_bytes)
    target_path = cover_dir / f"{stem}{ext}"
    target_path.write_bytes(raw_bytes)

    cur_cover = str(book.get("cover_url") or "")
    if "orig_cover_url" not in extra and not cur_cover.startswith("/api/reader/book/cover"):
        extra["orig_cover_url"] = cur_cover
    extra["custom_cover"] = True
    ts = now_ms()
    new_cover_url = f"/api/reader/book/cover?book_id={quote(book_id)}&t={ts}"
    with db.transaction() as conn:
        conn.execute(
            "UPDATE books SET cover_url = ?, extra_json = ?, updated_at = ? WHERE book_id = ? AND deleted_at IS NULL",
            (new_cover_url, json.dumps(extra, ensure_ascii=False), ts, book_id),
        )
    handler._send_json({"ok": True, "cover_url": new_cover_url, "book": db.get_book(book_id)})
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
        "cached_chapters": _count_cached_chapters(db, book_id),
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


def _fetch_online_chapter_coalesced(
    db: ReaderDB,
    book: dict[str, Any],
    source: dict[str, Any],
    idx: int,
    title: str,
    chapter_url: str,
    *,
    force_refresh: bool = False,
) -> tuple[str, list[str], bool]:
    """Fetch an online chapter with in-flight deduplication so prefetch & user reads share one request."""
    book_id = str(book.get("book_id") or "")
    key = (book_id, int(idx))
    wait_slot: dict[str, Any] | None = None
    own_slot: dict[str, Any] | None = None

    with _CHAPTER_INFLIGHT_LOCK:
        existing_slot = _CHAPTER_INFLIGHT.get(key)
        if existing_slot is not None and not force_refresh:
            wait_slot = existing_slot
        else:
            own_slot = {"event": threading.Event(), "text": "", "images": [], "error": None}
            _CHAPTER_INFLIGHT[key] = own_slot

    if wait_slot is not None:
        wait_slot["event"].wait(timeout=15.0)
        if wait_slot.get("error") is not None:
            raise wait_slot["error"]
        text = str(wait_slot.get("text") or "")
        imgs = list(wait_slot.get("images") or [])
        if text:
            return text, imgs, True
        # Fall back to DB check if completed silently
        cached_txt = db.get_chapter_content(book_id, idx)
        return str(cached_txt or ""), imgs, bool(cached_txt)

    assert own_slot is not None
    try:
        engine = LegadoEngine(db=db)
        result = engine.get_chapter_content(
            source,
            chapter_url,
            book_ctx=book,
            chapter_title=title,
            timeout=8.0,
            total_timeout=14.0,
        )
        text = str(result.get("content") or "")
        raw_imgs = result.get("images")
        images = [str(u) for u in raw_imgs if u] if isinstance(raw_imgs, list) else []
        if text:
            db.put_chapter_content(book_id, idx, text, title=title, enforce_lru=True)
        own_slot["text"] = text
        own_slot["images"] = images
        return text, images, bool(text)
    except Exception as exc:
        own_slot["error"] = exc
        raise
    finally:
        own_slot["event"].set()
        with _CHAPTER_INFLIGHT_LOCK:
            if _CHAPTER_INFLIGHT.get(key) is own_slot:
                _CHAPTER_INFLIGHT.pop(key, None)


def _schedule_backend_prefetch(
    db: ReaderDB,
    book: dict[str, Any],
    chapters: list[dict[str, Any]],
    cur_idx: int,
    lookahead: int = 3,
) -> None:
    origin = str(book.get("origin") or "local")
    if origin == "local" or not chapters:
        return
    book_id = str(book.get("book_id") or "")
    source = _load_source_dict(db, origin)
    if not source:
        return
    targets: list[tuple[int, str, str]] = []
    if len(chapters) > cur_idx + 1:
        total = len(chapters)
        cand_rows = chapters[cur_idx + 1 : min(total, cur_idx + 1 + max(1, lookahead))]
    else:
        with db.transaction() as conn:
            rows = conn.execute(
                "SELECT chapter_index, title, chapter_url, is_volume, cached_path FROM chapters WHERE book_id = ? AND chapter_index > ? ORDER BY chapter_index ASC LIMIT ?",
                (book_id, cur_idx, max(1, lookahead)),
            ).fetchall()
        cand_rows = [
            {
                "chapter_index": _parse_int(r[0], 0),
                "title": str(r[1] or ""),
                "chapter_url": str(r[2] or ""),
                "is_volume": bool(r[3]),
                "cached_path": str(r[4] or ""),
            }
            for r in rows
        ]
    for ch in cand_rows:
        next_i = _parse_int(ch.get("chapter_index"), -1)
        if next_i < 0:
            continue
        ch_url = str(ch.get("chapter_url") or "").strip()
        if not ch_url or ch.get("is_volume"):
            continue
        if ch.get("cached_path") or db.get_chapter_content(book_id, next_i):
            continue
        with _CHAPTER_INFLIGHT_LOCK:
            if (book_id, next_i) in _CHAPTER_INFLIGHT:
                continue
        targets.append((next_i, str(ch.get("title") or f"第{next_i + 1}章"), ch_url))

    def _job(t_idx: int, t_title: str, t_url: str) -> None:
        try:
            _fetch_online_chapter_coalesced(db, book, source, t_idx, t_title, t_url, force_refresh=False)
        except Exception:
            pass

    for t_idx, t_title, t_url in targets:
        try:
            _PREFETCH_POOL.submit(_job, t_idx, t_title, t_url)
        except Exception:
            break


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

    if not include_toc and not refresh:
        # Fast path: query only chapter count and requested row instead of scanning thousands of TOC rows
        with db.transaction() as conn:
            cnt_row = conn.execute("SELECT COUNT(*) FROM chapters WHERE book_id = ?", (book_id,)).fetchone()
            total_fast = int(cnt_row[0]) if cnt_row else 0
        if total_fast > 0:
            idx = max(0, min(req_index, total_fast - 1))
            with db.transaction() as conn:
                r = conn.execute(
                    "SELECT chapter_index, title, chapter_url, is_volume, cached_path FROM chapters WHERE book_id = ? AND chapter_index = ? LIMIT 1",
                    (book_id, idx),
                ).fetchone()
            if r is not None:
                chapters = [
                    {
                        "chapter_index": _parse_int(r[0], idx),
                        "title": str(r[1] or ""),
                        "chapter_url": str(r[2] or ""),
                        "is_volume": bool(r[3]),
                        "cached_path": str(r[4] or ""),
                    }
                ]
                total = total_fast
                ch = chapters[0]
            else:
                chapters = db.list_chapters(book_id)
                total = len(chapters)
                idx = max(0, min(req_index, total - 1)) if total > 0 else 0
                ch = chapters[idx] if total > 0 else None
        else:
            chapters = []
            total = 0
            idx = 0
            ch = None
    else:
        chapters = db.list_chapters(book_id)
        total = len(chapters)
        idx = max(0, min(req_index, total - 1)) if total > 0 else 0
        ch = chapters[idx] if total > 0 else None

    if total == 0 and book.get("origin") != "local":
        try:
            chapters = _refresh_online_toc(db, book)
            total = len(chapters)
            idx = max(0, min(req_index, total - 1)) if total > 0 else 0
            ch = chapters[idx] if total > 0 else None
        except (ValueError, SSRFError, NetworkFetchError) as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=502)
            return True
        except Exception as exc:
            logger.warning("Failed to auto-fetch toc for %s: %s", book_id, exc)
            handler._send_json({"ok": False, "error": "failed to fetch toc"}, status=502)
            return True

    if total == 0 or ch is None:
        handler._send_json({"ok": False, "error": "no chapters available"}, status=404)
        return True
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
                text, images, cached = _fetch_online_chapter_coalesced(
                    db,
                    book,
                    source,
                    idx,
                    title,
                    chapter_url,
                    force_refresh=refresh,
                )
            except (SSRFError, NetworkFetchError) as exc:
                handler._send_json({"ok": False, "error": str(exc)}, status=502)
                return True
            except Exception as exc:
                logger.warning("Failed to fetch chapter %s#%s: %s", book_id, idx, exc)
                handler._send_json({"ok": False, "error": "failed to fetch chapter"}, status=502)
                return True

    if origin != "local" and _qs_first(qs, "prefetch", "0") in ("1", "true", "yes"):
        _schedule_backend_prefetch(db, book, chapters, idx, lookahead=3)

    raw_mode = _qs_first(qs, "raw", "0") in ("1", "true", "yes")
    purified_applied = False
    if text and not raw_mode:
        try:
            rules = list_replace_rules(db, enabled_only=True)
            if rules:
                purify_res = purify_text(
                    text,
                    rules,
                    book_name=str(book.get("name") or ""),
                    source_url=origin if origin != "local" else "",
                    is_title=False,
                    strip_duplicate_title=title,
                )
                new_text = purify_res.get("text", text) if isinstance(purify_res, dict) else str(purify_res)
                if new_text != text:
                    purified_applied = True
                text = new_text
        except Exception as exc:
            logger.warning("Failed to apply replace_rules to chapter %s#%s: %s", book_id, idx, exc)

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
        "purified": purified_applied,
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
    if path == "/api/reader/book/cover":
        return _handle_get_book_cover(handler, db, qs)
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
    existing = db.get_book(book_id, include_deleted=False)
    extra: dict[str, Any] = _parse_extra_json(existing) if existing else {}
    if toc_url:
        extra["toc_url"] = toc_url
    want_temp = bool(body.get("temp_online"))
    if want_temp:
        # Never downgrade a book that is already on the user's real bookshelf.
        if not existing or extra.get("temp_online"):
            extra["temp_online"] = True
    else:
        extra.pop("temp_online", None)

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
    toc_error = ""
    fast_start = bool(body.get("fast_start"))
    if bool(body.get("fetch_toc")) and origin != "local":
        try:
            chapters = _refresh_online_toc(
                db,
                saved,
                max_pages=50,
                timeout=10.0 if fast_start else 15.0,
                allow_bg_expand=True,
            )
            toc_count = len(chapters)
            refreshed = db.get_book(book_id)
            if refreshed:
                saved = refreshed
        except Exception as exc:
            toc_error = str(exc)[:180]
            logger.warning("fetch_toc on add failed for %s: %s", book_id, exc)
    is_temp_final = bool(_parse_extra_json(saved).get("temp_online"))
    handler._send_json(
        {
            "ok": True,
            "book": saved,
            "toc_count": toc_count,
            "toc_error": toc_error,
            "temp_online": is_temp_final,
        }
    )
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
    if bool(body.get("promote_to_shelf")):
        extra = _parse_extra_json(book)
        if extra.pop("temp_online", None) is not None:
            updates["extra_json"] = json.dumps(extra, ensure_ascii=False) if extra else "{}"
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
            if b.get("origin") != "local"
            and _parse_int(b.get("can_update"), 1) == 1
            and not _parse_extra_json(b).get("temp_online")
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
    count = max(1, min(_parse_int(body.get("count"), 20), 50))
    force = bool(body.get("force", False))
    status_only = bool(body.get("status_only", False))

    chapters = db.list_chapters(book_id)
    if not chapters:
        try:
            chapters = _refresh_online_toc(db, book)
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=502)
            return True

    total_chapters = len(chapters)
    if status_only:
        handler._send_json(
            {
                "ok": True,
                "cached": 0,
                "skipped": 0,
                "failed": 0,
                "total_chapters": total_chapters,
                "cached_total": _count_cached_chapters(db, book_id),
                "next_index": start_index,
                "has_more": start_index < total_chapters,
            }
        )
        return True

    batch = chapters[start_index : start_index + count]
    cached = 0
    skipped = 0
    failed = 0
    to_fetch: list[tuple[int, str, str]] = []
    for ch in batch:
        idx = _parse_int(ch.get("chapter_index"), 0)
        if not force and ch.get("cached_path"):
            skipped += 1
            continue
        url = str(ch.get("chapter_url") or "").strip()
        if not url or ch.get("is_volume"):
            skipped += 1
            continue
        to_fetch.append((idx, str(ch.get("title") or ""), url))

    def _fetch_one(item: tuple[int, str, str]) -> bool:
        t_idx, t_title, t_url = item
        try:
            text, _, _ = _fetch_online_chapter_coalesced(
                db, book, source, t_idx, t_title, t_url, force_refresh=force
            )
            return bool(text)
        except Exception as exc:
            logger.warning("cache_batch failed for %s#%s: %s", book_id, t_idx, exc)
            return False

    if to_fetch:
        workers = min(6, len(to_fetch))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="reader-batch") as pool:
            futs = [pool.submit(_fetch_one, it) for it in to_fetch]
            for fut in as_completed(futs):
                try:
                    if fut.result():
                        cached += 1
                    else:
                        failed += 1
                except Exception:
                    failed += 1

    next_index = start_index + len(batch)
    handler._send_json(
        {
            "ok": True,
            "cached": cached,
            "skipped": skipped,
            "failed": failed,
            "total_chapters": total_chapters,
            "cached_total": _count_cached_chapters(db, book_id),
            "next_index": next_index,
            "has_more": next_index < total_chapters,
        }
    )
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

    if path == "/api/reader/book/cover":
        return _handle_post_book_cover(handler, db, body)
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
