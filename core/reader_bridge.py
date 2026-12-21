"""Reader bridge facade unifying local novels (`data/novels/`) and online sources (`reader.db` + `LegadoEngine`)."""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.legado_engine import LegadoEngine
from core.reader_db import ReaderDB, get_reader_db, now_ms

logger = logging.getLogger(__name__)
_BG_PRECACHE_LOCK = threading.Lock()
_BG_PRECACHE_ACTIVE: set[str] = set()


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _slugify(value: str) -> str:
    slug = _SLUG_RE.sub("_", str(value or "").strip()).strip("_")
    return slug or "book"


def _normalize_root(root: str | Path) -> Path:
    return Path(root).resolve()


def _novels_dir(root: Path) -> Path:
    return root / "data" / "novels"


def _detect_chapter_index_base(chapter_rows: list[dict[str, Any]]) -> int:
    """Detect whether chapter rows in reader.db are 0-based (default) or legacy 1-based."""
    indices: list[int] = []
    for row in chapter_rows:
        if not isinstance(row, dict) or row.get("chapter_index") is None:
            continue
        try:
            indices.append(int(row["chapter_index"]))
        except (TypeError, ValueError):
            continue
    if not indices:
        return 0
    return 1 if min(indices) == 1 else 0


def _read_local_chapter_file(novel_dir: Path, chapter_index: int, *, base: int = 0) -> str | None:
    zero_idx = max(0, int(chapter_index) - int(base))
    one_idx = zero_idx + 1
    candidates = [
        novel_dir / "chapters" / f"ch_{one_idx:04d}.txt",
        novel_dir / "chapters" / f"{one_idx:04d}.txt",
        novel_dir / f"ch_{one_idx:04d}.txt",
        novel_dir / f"ch_{one_idx:05d}.txt",
        novel_dir / f"ch_{zero_idx:04d}.txt",
        novel_dir / f"ch_{zero_idx:05d}.txt",
        novel_dir / f"{zero_idx:04d}.txt",
        novel_dir / f"{zero_idx}.txt",
        novel_dir / "chapters" / f"ch_{zero_idx:04d}.txt",
        novel_dir / "chapters" / f"{zero_idx}.txt",
    ]
    for path in candidates:
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    manifest_path = novel_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            chapters = manifest.get("chapters") or []
            if isinstance(chapters, list):
                entry = next(
                    (
                        item
                        for item in chapters
                        if isinstance(item, dict)
                        and (
                            item.get("chapter_index") == zero_idx
                            or item.get("index") == one_idx
                        )
                    ),
                    chapters[zero_idx] if 0 <= zero_idx < len(chapters) else None,
                )
                if isinstance(entry, dict):
                    rel = entry.get("file") or entry.get("path")
                    if rel:
                        for p in (novel_dir / "chapters" / str(rel), novel_dir / str(rel)):
                            if p.is_file():
                                return p.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError, TypeError):
            pass
    return None


def _extract_source(db: ReaderDB, book: dict[str, Any]) -> Any:
    source_id = book.get("source_id") or book.get("book_source_id")
    if not source_id:
        return None
    for method_name in ("get_source", "get_book_source"):
        fn = getattr(db, method_name, None)
        if callable(fn):
            try:
                src = fn(source_id)
                if src is not None:
                    return src
            except Exception:
                continue
    return None


def _get_chapter_list(db: ReaderDB, book_id: str) -> list[dict[str, Any]]:
    chapters = db.list_chapters(book_id) or []
    return list(chapters)


def ensure_chapter_window(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    center_index: int,
    *,
    back: int = 5,
    forward: int = 6,
    max_index: int | None = None,
    engine: LegadoEngine | None = None,
) -> dict[str, Any]:
    """Ensure a window of chapter contents around `center_index` is available.

    When `max_index` is provided (for spoiler-free reads), strictly refuses to
    read any chapter with `chapter_index > max_index`.
    """
    root_path = _normalize_root(root)
    book = db.get_book(book_id) or {"book_id": book_id}
    chapter_rows = _get_chapter_list(db, book_id)
    base = _detect_chapter_index_base(chapter_rows)

    row_by_zero_idx: dict[int, dict[str, Any]] = {}
    db_idx_by_zero: dict[int, int] = {}
    for pos, row in enumerate(chapter_rows):
        if isinstance(row, dict):
            try:
                raw_idx = int(row.get("chapter_index", pos + base))
            except (TypeError, ValueError):
                raw_idx = pos + base
            zero_idx = max(0, raw_idx - base)
            row_by_zero_idx[zero_idx] = row
            db_idx_by_zero[zero_idx] = raw_idx

    total = len(row_by_zero_idx) or len(chapter_rows)
    if row_by_zero_idx:
        upper = max(row_by_zero_idx.keys())
    elif total > 0:
        upper = total - 1
    else:
        upper = max(0, int(center_index) + max(0, int(forward)))
    if max_index is not None:
        upper = min(upper, int(max_index))

    center = max(0, int(center_index))
    window_start = max(0, center - max(0, int(back)))
    window_end = min(upper, center + max(0, int(forward))) if upper >= 0 else -1

    local_novel_id = str(book.get("local_novel_id") or "").strip()
    local_dir = _novels_dir(root_path) / local_novel_id if local_novel_id else None

    active_engine = engine
    source_obj: Any = None
    chapters_out: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    if window_end >= window_start:
        for idx in range(window_start, window_end + 1):
            if max_index is not None and idx > int(max_index):
                break
            meta = row_by_zero_idx.get(idx) or {}
            db_idx = db_idx_by_zero.get(idx, idx + base)
            title = str(meta.get("title") or f"第{idx + 1}章")
            content: str | None = None

            # 1) Cache in reader.db (try canonical db_idx first, then 0-based fallback)
            for probe_idx in (db_idx, idx) if db_idx != idx else (db_idx,):
                try:
                    cached = db.get_chapter_content(book_id, probe_idx)
                    if isinstance(cached, dict):
                        content = cached.get("content") or cached.get("text")
                        if cached.get("title"):
                            title = str(cached["title"])
                    elif isinstance(cached, str) and cached:
                        content = cached
                except Exception:
                    content = None
                if content:
                    break

            # 2) Local novel fallback
            if not content and local_dir is not None and local_dir.is_dir():
                content = _read_local_chapter_file(local_dir, idx, base=0)
                if content:
                    try:
                        db.put_chapter_content(book_id, db_idx, content, title=title)
                    except Exception:
                        pass

            # 3) Online source fallback via LegadoEngine
            if not content:
                chapter_url = str(meta.get("url") or meta.get("chapter_url") or "").strip()
                if chapter_url:
                    try:
                        if active_engine is None:
                            active_engine = LegadoEngine(db=db)
                        if source_obj is None:
                            source_obj = _extract_source(db, book)
                        if source_obj is not None:
                            fetched = active_engine.get_chapter_content(
                                source_obj, chapter_url, book_ctx=book
                            )
                            if isinstance(fetched, dict):
                                content = str(fetched.get("content") or fetched.get("text") or "")
                            elif fetched is not None:
                                content = str(fetched)
                            if content:
                                db.put_chapter_content(book_id, db_idx, content, title=title)
                    except Exception as exc:
                        missing.append({"chapter_index": idx, "title": title, "error": str(exc)})
                        continue

            if content:
                chapters_out.append(
                    {
                        "chapter_index": idx,
                        "title": title,
                        "content": content,
                    }
                )
            else:
                missing.append({"chapter_index": idx, "title": title, "error": "not_available"})

    return {
        "book": book,
        "window_start": window_start,
        "window_end": window_end,
        "chapters": chapters_out,
        "missing": missing,
    }


def _persist_local_novel_id(db: ReaderDB, book_id: str, novel_id: str) -> None:
    try:
        with db.transaction() as conn:
            conn.execute(
                "UPDATE books SET local_novel_id = ?, updated_at = ? WHERE book_id = ?",
                (novel_id, now_ms(), book_id),
            )
    except Exception:
        pass


def _list_cached_chapters_from_db(
    db: ReaderDB,
    book_id: str,
    *,
    min_index: int = 0,
    max_index: int | None = None,
    limit: int | None = None,
    contiguous_from: int | None = None,
) -> list[dict[str, Any]]:
    """Read already-cached chapters from reader.db without making any network requests.

    When `contiguous_from` is specified, strictly collects a contiguous run starting at
    0-based `contiguous_from` and stops immediately at the first missing/uncached gap.
    """
    rows = _get_chapter_list(db, book_id)
    base = _detect_chapter_index_base(rows)
    row_by_zero: dict[int, tuple[int, dict[str, Any]]] = {}
    for pos, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        try:
            raw_idx = int(row.get("chapter_index", pos + base))
        except (TypeError, ValueError):
            raw_idx = pos + base
        zero_idx = max(0, raw_idx - base)
        row_by_zero[zero_idx] = (raw_idx, row)

    def _read_cached_row(zero_idx: int, raw_idx: int, row: dict[str, Any]) -> dict[str, Any] | None:
        if not row.get("cached_path"):
            return None
        title = str(row.get("title") or f"第{zero_idx + 1}章")
        content: str | None = None
        try:
            cached = db.get_chapter_content(book_id, raw_idx)
            if isinstance(cached, dict):
                content = cached.get("content") or cached.get("text")
                if cached.get("title"):
                    title = str(cached["title"])
            elif isinstance(cached, str) and cached:
                content = cached
        except Exception:
            content = None
        if not content:
            return None
        return {"chapter_index": zero_idx, "db_chapter_index": raw_idx, "title": title, "content": content}

    out: list[dict[str, Any]] = []
    if contiguous_from is not None:
        cursor = max(0, int(contiguous_from))
        while True:
            if max_index is not None and cursor > max_index:
                break
            if limit is not None and len(out) >= limit:
                break
            pair = row_by_zero.get(cursor)
            if pair is None:
                break
            raw_idx, row = pair
            item = _read_cached_row(cursor, raw_idx, row)
            if item is None:
                break
            out.append(item)
            cursor += 1
        return out

    for zero_idx in sorted(row_by_zero.keys()):
        if zero_idx < min_index:
            continue
        if max_index is not None and zero_idx > max_index:
            continue
        raw_idx, row = row_by_zero[zero_idx]
        item = _read_cached_row(zero_idx, raw_idx, row)
        if item is not None:
            out.append(item)
            if limit is not None and len(out) >= limit:
                break
    return out


def _write_bridge_manifest(
    novel_dir: Path,
    novel_id: str,
    book: dict[str, Any],
    book_id: str,
    chapters_by_idx: dict[int, dict[str, Any]],
    *,
    total_book_chapters: int = 0,
    window_start: int = 0,
    window_end: int = 0,
    existing_created_at: str = "",
) -> dict[str, Any]:
    novel_dir.mkdir(parents=True, exist_ok=True)
    ch_dir = novel_dir / "chapters"
    ch_dir.mkdir(parents=True, exist_ok=True)

    manifest_chapters: list[dict[str, Any]] = []
    total_chars = 0
    ordered_indices = sorted(chapters_by_idx.keys())
    for idx in ordered_indices:
        ch = chapters_by_idx[idx]
        one_based_idx = idx + 1
        title = str(ch.get("title") or f"第{one_based_idx}章")
        content = str(ch.get("content") or "")
        filename = f"ch_{one_based_idx:04d}.txt"
        ch_path = ch_dir / filename
        if content or not ch_path.is_file():
            ch_path.write_text(content, encoding="utf-8")
        elif ch_path.is_file():
            try:
                content = ch_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
        ch_chars = len(content)
        total_chars += ch_chars
        preview = re.sub(r"\s+", " ", content[:120]).strip()
        manifest_chapters.append(
            {
                "index": one_based_idx,
                "chapter_index": idx,
                "title": title,
                "file": filename,
                "chars": ch_chars,
                "char_count": ch_chars,
                "est_tokens": int(ch_chars * 0.72),
                "preview": preview,
            }
        )

    iso_now = _now_iso()
    title_str = str(book.get("title") or book.get("name") or novel_id)
    eff_total_book = max(
        int(total_book_chapters or 0),
        int(book.get("total_chapters") or 0),
        len(manifest_chapters),
    )
    if ordered_indices:
        window_start = min(window_start, ordered_indices[0]) if window_start > 0 else ordered_indices[0]
        window_end = max(window_end, ordered_indices[-1])
    manifest = {
        "id": novel_id,
        "novel_id": novel_id,
        "book_id": book_id,
        "title": title_str,
        "author": str(book.get("author") or ""),
        "filename": f"{title_str}.txt",
        "source_format": "online_bridge",
        "hidden_in_shelf": True,
        "encoding": "utf-8",
        "chapter_count": len(manifest_chapters),
        "total_book_chapters": eff_total_book,
        "total_chars": total_chars,
        "est_tokens": int(total_chars * 0.72),
        "window_start": window_start,
        "window_end": window_end,
        "chapters": manifest_chapters,
        "created_at": existing_created_at or iso_now,
        "updated_at": iso_now,
    }
    (novel_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def materialize_window_as_novel(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    center_index: int,
    *,
    back: int = 5,
    forward: int = 30,
    include_all_cached: bool = False,
) -> dict[str, Any]:
    """Materialize a reading window into `data/novels/` so `direct_read.py` can load it."""
    root_path = _normalize_root(root)
    book = db.get_book(book_id) or {"book_id": book_id}
    existing_local_id = str(book.get("local_novel_id") or "").strip()
    if existing_local_id and not existing_local_id.startswith("rdr_"):
        existing_dir = _novels_dir(root_path) / existing_local_id
        manifest_path = existing_dir / "manifest.json"
        if manifest_path.is_file():
            chapter_count = 0
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                chapter_count = len(manifest.get("chapters") or [])
            except (OSError, ValueError, TypeError):
                pass
            return {
                "novel_id": existing_local_id,
                "novel_dir": str(existing_dir),
                "chapter_count": chapter_count,
                "total_book_chapters": chapter_count,
                "window_start": max(0, int(center_index) - max(0, int(back))),
                "window_end": max(0, int(center_index) + max(0, int(forward))),
            }

    window = ensure_chapter_window(
        root_path,
        db,
        book_id,
        center_index,
        back=back,
        forward=forward,
    )
    novel_id = f"rdr_{_slugify(book_id)}"
    novel_dir = _novels_dir(root_path) / novel_id

    chapters_by_idx: dict[int, dict[str, Any]] = {}
    if include_all_cached:
        for ch in _list_cached_chapters_from_db(db, book_id):
            chapters_by_idx[int(ch["chapter_index"])] = ch
    for ch in window["chapters"]:
        chapters_by_idx[int(ch["chapter_index"])] = ch

    all_rows = _get_chapter_list(db, book_id)
    total_book_chapters = max(len(all_rows), int(book.get("total_chapters") or 0), len(chapters_by_idx))

    manifest = _write_bridge_manifest(
        novel_dir,
        novel_id,
        book,
        book_id,
        chapters_by_idx,
        total_book_chapters=total_book_chapters,
        window_start=window["window_start"],
        window_end=window["window_end"],
    )

    _persist_local_novel_id(db, book_id, novel_id)
    return {
        "novel_id": novel_id,
        "novel_dir": str(novel_dir),
        "chapter_count": len(manifest["chapters"]),
        "total_book_chapters": manifest["total_book_chapters"],
        "window_start": manifest["window_start"],
        "window_end": manifest["window_end"],
    }


def materialize_cached_chapters_as_novel(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    center_index: int = 0,
    *,
    ensure_center_window: bool = False,
    back: int = 5,
    forward: int = 30,
) -> dict[str, Any]:
    """Materialize all cached chapters in reader.db (zero-network by default) into `data/novels/rdr_*`."""
    root_path = _normalize_root(root)
    book = db.get_book(book_id) or {"book_id": book_id}
    existing_local_id = str(book.get("local_novel_id") or "").strip()
    if existing_local_id and not existing_local_id.startswith("rdr_"):
        existing_dir = _novels_dir(root_path) / existing_local_id
        manifest_path = existing_dir / "manifest.json"
        if manifest_path.is_file():
            chapter_count = 0
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                chapter_count = len(manifest.get("chapters") or [])
            except (OSError, ValueError, TypeError):
                pass
            return {
                "novel_id": existing_local_id,
                "novel_dir": str(existing_dir),
                "chapter_count": chapter_count,
                "total_book_chapters": chapter_count,
                "window_start": 0,
                "window_end": max(0, chapter_count - 1),
            }

    chapters_by_idx: dict[int, dict[str, Any]] = {}
    for ch in _list_cached_chapters_from_db(db, book_id):
        chapters_by_idx[int(ch["chapter_index"])] = ch

    if ensure_center_window and (int(center_index) not in chapters_by_idx or not chapters_by_idx):
        window = ensure_chapter_window(
            root_path,
            db,
            book_id,
            center_index,
            back=back,
            forward=forward,
        )
        for ch in window["chapters"]:
            chapters_by_idx[int(ch["chapter_index"])] = ch

    novel_id = f"rdr_{_slugify(book_id)}"
    novel_dir = _novels_dir(root_path) / novel_id
    all_rows = _get_chapter_list(db, book_id)
    total_book_chapters = max(len(all_rows), int(book.get("total_chapters") or 0), len(chapters_by_idx))
    manifest = _write_bridge_manifest(
        novel_dir,
        novel_id,
        book,
        book_id,
        chapters_by_idx,
        total_book_chapters=total_book_chapters,
    )
    _persist_local_novel_id(db, book_id, novel_id)
    return {
        "novel_id": novel_id,
        "novel_dir": str(novel_dir),
        "chapter_count": len(manifest["chapters"]),
        "total_book_chapters": manifest["total_book_chapters"],
        "window_start": manifest["window_start"],
        "window_end": manifest["window_end"],
    }


def extend_online_bridge_novel(
    root: str | Path,
    db: ReaderDB,
    novel_id: str,
    *,
    after_one_based_index: int = 0,
    batch_chapters: int = 35,
    fetch_online: bool = True,
    engine: LegadoEngine | None = None,
) -> dict[str, Any]:
    """Append subsequent cached (or lazily fetched) chapters from reader.db into `data/novels/rdr_*`."""
    root_path = _normalize_root(root)
    novel_dir = _novels_dir(root_path) / novel_id
    manifest_path = novel_dir / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "added_chapters": 0, "ready_chapters": 0, "total_book_chapters": 0, "source": "none", "warning": "bridge manifest not found"}

    try:
        old_manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"ok": False, "added_chapters": 0, "ready_chapters": 0, "total_book_chapters": 0, "source": "none", "warning": f"bridge manifest corrupted: {exc}"}

    if not isinstance(old_manifest, dict):
        return {"ok": False, "added_chapters": 0, "ready_chapters": 0, "total_book_chapters": 0, "source": "none", "warning": "invalid bridge manifest"}

    book_id = str(old_manifest.get("book_id") or "").strip()
    if not book_id:
        try:
            for bk in db.list_books() or []:
                if isinstance(bk, dict) and str(bk.get("local_novel_id") or "").strip() == novel_id:
                    book_id = str(bk.get("book_id") or "").strip()
                    break
        except Exception:
            book_id = ""
    if not book_id:
        return {"ok": False, "added_chapters": 0, "ready_chapters": len(old_manifest.get("chapters") or []), "total_book_chapters": len(old_manifest.get("chapters") or []), "source": "none", "warning": "not an online bridge novel"}

    book = db.get_book(book_id) or {"book_id": book_id, "title": old_manifest.get("title") or novel_id}
    all_rows = _get_chapter_list(db, book_id)
    base = _detect_chapter_index_base(all_rows)
    row_by_zero: dict[int, tuple[int, dict[str, Any]]] = {}
    for pos, row in enumerate(all_rows):
        if isinstance(row, dict):
            try:
                raw_idx = int(row.get("chapter_index", pos + base))
            except (TypeError, ValueError):
                raw_idx = pos + base
            zero_idx = max(0, raw_idx - base)
            row_by_zero[zero_idx] = (raw_idx, row)

    existing_by_idx: dict[int, dict[str, Any]] = {}
    ch_dir = novel_dir / "chapters"
    for item in old_manifest.get("chapters") or []:
        if not isinstance(item, dict):
            continue
        raw_cidx = item.get("chapter_index")
        raw_one = item.get("index")
        cidx: int | None = None
        if raw_one is not None:
            try:
                cidx = max(0, int(raw_one) - 1)
            except (TypeError, ValueError):
                cidx = None
        if cidx is None and raw_cidx is not None:
            try:
                cidx = max(0, int(raw_cidx))
            except (TypeError, ValueError):
                continue
        if cidx is None:
            continue
        rel = str(item.get("file") or f"ch_{cidx + 1:04d}.txt")
        content = ""
        for p in (ch_dir / rel, novel_dir / rel):
            if p.is_file():
                try:
                    content = p.read_text(encoding="utf-8", errors="replace")
                    break
                except OSError:
                    pass
        existing_by_idx[cidx] = {
            "chapter_index": cidx,
            "title": str(item.get("title") or f"第{cidx + 1}章"),
            "content": content,
        }

    # `after_one_based_index` is 1-based max sliced chapter; next canonical 0-based index equals `after_one_based_index`.
    min_zero_based = max(0, int(after_one_based_index))
    eff_batch = max(1, int(batch_chapters or 35))

    # Strictly collect a contiguous run from `min_zero_based` so sparse later cached chapters
    # (e.g. ch 254 cached while ch 43..253 are missing) never create giant gap acts like "第42-254章".
    cached_next = _list_cached_chapters_from_db(
        db, book_id, contiguous_from=min_zero_based, limit=eff_batch
    )
    added = 0
    source_used = "none"
    warning_msg = ""
    next_expected = min_zero_based

    for ch in cached_next:
        cidx = int(ch["chapter_index"])
        if cidx != next_expected:
            break
        if cidx not in existing_by_idx:
            existing_by_idx[cidx] = ch
            added += 1
        next_expected = cidx + 1
    if added > 0:
        source_used = "online_cache"

    # If the contiguous run stopped early (or started at a gap) and online fetch is permitted,
    # fetch a small contiguous batch starting right at `next_expected` to bridge the gap.
    if added == 0 and fetch_online and row_by_zero:
        fetch_candidates: list[int] = []
        cursor = next_expected
        fetch_cap = min(eff_batch, 12)
        while len(fetch_candidates) < fetch_cap and cursor in row_by_zero:
            if cursor not in existing_by_idx:
                fetch_candidates.append(cursor)
            cursor += 1
        if fetch_candidates:
            active_engine = engine
            source_obj = None
            fetch_errors: list[str] = []
            for zidx in fetch_candidates:
                db_idx, meta = row_by_zero[zidx]
                title = str(meta.get("title") or f"第{zidx + 1}章")
                chapter_url = str(meta.get("url") or meta.get("chapter_url") or "").strip()
                if not chapter_url:
                    break
                try:
                    if active_engine is None:
                        active_engine = LegadoEngine(db=db)
                    if source_obj is None:
                        source_obj = _extract_source(db, book)
                    if source_obj is None:
                        warning_msg = f"第 {zidx + 1} 章尚未离线缓存且未找到对应书源配置，请先在阅读器缓存后续章节或切换书源"
                        break
                    fetched = active_engine.get_chapter_content(source_obj, chapter_url, book_ctx=book)
                    text = ""
                    if isinstance(fetched, dict):
                        text = str(fetched.get("content") or fetched.get("text") or "")
                    elif fetched is not None:
                        text = str(fetched)
                    if text:
                        try:
                            db.put_chapter_content(book_id, db_idx, text, title=title)
                        except Exception:
                            pass
                        existing_by_idx[zidx] = {
                            "chapter_index": zidx,
                            "title": title,
                            "content": text,
                        }
                        added += 1
                    else:
                        warning_msg = f"第 {zidx + 1} 章正文拉取为空，已停止在连续章节边界"
                        break
                except Exception as exc:
                    fetch_errors.append(str(exc))
                    break
            if added > 0:
                source_used = "online_fetch"
            elif fetch_errors and not warning_msg:
                warning_msg = f"第 {next_expected + 1} 章书源拉取失败（{fetch_errors[0]}），建议先在阅读器离线缓存后续章节或使用 AI 自由续幕"

    total_book_chapters = max(
        len(all_rows),
        int(book.get("total_chapters") or 0),
        int(old_manifest.get("total_book_chapters") or 0),
        len(existing_by_idx),
    )

    if added > 0:
        manifest = _write_bridge_manifest(
            novel_dir,
            novel_id,
            book,
            book_id,
            existing_by_idx,
            total_book_chapters=total_book_chapters,
            existing_created_at=str(old_manifest.get("created_at") or ""),
        )
        ready_count = len(manifest["chapters"])
    else:
        ready_count = len(existing_by_idx)

    return {
        "ok": True,
        "book_id": book_id,
        "added_chapters": added,
        "ready_chapters": ready_count,
        "total_book_chapters": total_book_chapters,
        "source": source_used,
        "warning": warning_msg,
    }


def start_background_cache_ahead(
    root: str | Path,
    book_id: str,
    start_index: int,
    *,
    count: int = 30,
) -> bool:
    """Low-concurrency daemon thread that prefetches subsequent online chapters into reader.db."""
    root_path = _normalize_root(root)
    try:
        db_check = get_reader_db(root_path)
        bk_check = db_check.get_book(book_id)
        if not isinstance(bk_check, dict) or str(bk_check.get("origin") or "") == "local":
            return False
        if _extract_source(db_check, bk_check) is None:
            return False
        rows_check = _get_chapter_list(db_check, book_id)
        has_uncached = any(
            isinstance(r, dict)
            and int(r.get("chapter_index", pos)) >= max(0, int(start_index))
            and not r.get("cached_path")
            and str(r.get("url") or r.get("chapter_url") or "").strip()
            for pos, r in enumerate(rows_check)
        )
        if not has_uncached:
            return False
    except Exception:
        return False

    key = f"{root_path}::{book_id}"
    with _BG_PRECACHE_LOCK:
        if key in _BG_PRECACHE_ACTIVE:
            return False
        _BG_PRECACHE_ACTIVE.add(key)

    def _worker() -> None:
        try:
            db = get_reader_db(root_path)
            book = db.get_book(book_id)
            if not isinstance(book, dict) or str(book.get("origin") or "") == "local":
                return
            source_obj = _extract_source(db, book)
            if source_obj is None:
                return
            rows = _get_chapter_list(db, book_id)
            engine = LegadoEngine(db=db)
            fetched_n = 0
            errors_n = 0
            for pos, row in enumerate(rows):
                if fetched_n >= max(1, int(count)):
                    break
                if not isinstance(row, dict):
                    continue
                try:
                    idx = int(row.get("chapter_index", pos))
                except (TypeError, ValueError):
                    idx = pos
                if idx < max(0, int(start_index)):
                    continue
                if row.get("cached_path"):
                    continue
                url = str(row.get("url") or row.get("chapter_url") or "").strip()
                if not url:
                    continue
                title = str(row.get("title") or f"第{idx + 1}章")
                try:
                    res = engine.get_chapter_content(source_obj, url, book_ctx=book)
                    text = (
                        str(res.get("content") or res.get("text") or "")
                        if isinstance(res, dict)
                        else str(res or "")
                    )
                    if text:
                        db.put_chapter_content(book_id, idx, text, title=title)
                        fetched_n += 1
                except Exception:
                    errors_n += 1
                    if errors_n >= 3:
                        break
        except Exception as exc:  # noqa: BLE001
            logger.debug("Background cache-ahead stopped for %s: %s", book_id, exc)
        finally:
            with _BG_PRECACHE_LOCK:
                _BG_PRECACHE_ACTIVE.discard(key)

    th = threading.Thread(target=_worker, name=f"reader-precache-{_slugify(book_id)[:18]}", daemon=True)
    th.start()
    return True


def collect_read_chapters_text(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    up_to_index: int,
    *,
    max_chapters: int = 20,
) -> list[dict[str, Any]]:
    """Collect up to `max_chapters` most recent cached/local chapters strictly <= `up_to_index`."""
    upper = int(up_to_index)
    if upper < 0 or max_chapters <= 0:
        return []

    root_path = _normalize_root(root)
    book = db.get_book(book_id) or {"book_id": book_id}
    local_novel_id = str(book.get("local_novel_id") or "").strip()
    local_dir = _novels_dir(root_path) / local_novel_id if local_novel_id else None

    chapter_rows = _get_chapter_list(db, book_id)
    row_by_index: dict[int, dict[str, Any]] = {}
    for pos, row in enumerate(chapter_rows):
        if isinstance(row, dict):
            idx = int(row.get("chapter_index", pos))
            if 0 <= idx <= upper:
                row_by_index[idx] = row

    candidate_indices = (
        sorted(row_by_index.keys(), reverse=True)
        if row_by_index
        else list(range(upper, -1, -1))
    )

    collected: list[dict[str, Any]] = []
    for idx in candidate_indices:
        if idx < 0 or idx > upper:
            continue
        meta = row_by_index.get(idx) or {}
        title = str(meta.get("title") or f"第{idx + 1}章")
        content: str | None = None

        try:
            cached = db.get_chapter_content(book_id, idx)
            if isinstance(cached, dict):
                content = cached.get("content") or cached.get("text")
                if cached.get("title"):
                    title = str(cached["title"])
            elif isinstance(cached, str) and cached:
                content = cached
        except Exception:
            content = None

        if not content and local_dir is not None and local_dir.is_dir():
            content = _read_local_chapter_file(local_dir, idx)

        if content:
            collected.append(
                {
                    "chapter_index": idx,
                    "title": title,
                    "content": content,
                }
            )
            if len(collected) >= max_chapters:
                break

    collected.sort(key=lambda item: int(item["chapter_index"]))
    return collected
