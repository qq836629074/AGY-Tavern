"""Reader bridge facade unifying local novels (`data/novels/`) and online sources (`reader.db` + `LegadoEngine`)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.legado_engine import LegadoEngine
from core.reader_db import ReaderDB, now_ms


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


def _read_local_chapter_file(novel_dir: Path, chapter_index: int) -> str | None:
    candidates = [
        novel_dir / f"ch_{chapter_index:04d}.txt",
        novel_dir / f"ch_{chapter_index:05d}.txt",
        novel_dir / f"{chapter_index:04d}.txt",
        novel_dir / f"{chapter_index}.txt",
        novel_dir / "chapters" / f"ch_{chapter_index:04d}.txt",
        novel_dir / "chapters" / f"{chapter_index}.txt",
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
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            chapters = manifest.get("chapters") or []
            if isinstance(chapters, list):
                entry = next(
                    (
                        item
                        for item in chapters
                        if isinstance(item, dict)
                        and (
                            item.get("chapter_index") == chapter_index
                            or item.get("index") == chapter_index + 1
                        )
                    ),
                    chapters[chapter_index] if 0 <= chapter_index < len(chapters) else None,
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

    total = len(chapter_rows)
    if total > 0:
        upper = total - 1
    else:
        upper = max(0, int(center_index) + max(0, int(forward)))
    if max_index is not None:
        upper = min(upper, int(max_index))

    center = max(0, int(center_index))
    window_start = max(0, center - max(0, int(back)))
    window_end = min(upper, center + max(0, int(forward))) if upper >= 0 else -1

    row_by_index: dict[int, dict[str, Any]] = {}
    for pos, row in enumerate(chapter_rows):
        if isinstance(row, dict):
            idx = int(row.get("chapter_index", pos))
            row_by_index[idx] = row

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
            meta = row_by_index.get(idx) or {}
            title = str(meta.get("title") or f"第{idx + 1}章")
            content: str | None = None

            # 1) Cache in reader.db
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

            # 2) Local novel fallback
            if not content and local_dir is not None and local_dir.is_dir():
                content = _read_local_chapter_file(local_dir, idx)
                if content:
                    try:
                        db.put_chapter_content(book_id, idx, content, title=title)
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
                                db.put_chapter_content(book_id, idx, content, title=title)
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


def materialize_window_as_novel(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    center_index: int,
    *,
    back: int = 5,
    forward: int = 10,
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
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                chapter_count = len(manifest.get("chapters") or [])
            except (OSError, ValueError, TypeError):
                pass
            return {
                "novel_id": existing_local_id,
                "novel_dir": str(existing_dir),
                "chapter_count": chapter_count,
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
    novel_dir.mkdir(parents=True, exist_ok=True)
    ch_dir = novel_dir / "chapters"
    ch_dir.mkdir(parents=True, exist_ok=True)

    manifest_chapters: list[dict[str, Any]] = []
    total_chars = 0
    for ch in window["chapters"]:
        idx = int(ch["chapter_index"])
        one_based_idx = idx + 1
        title = str(ch["title"] or f"第{one_based_idx}章")
        content = str(ch["content"] or "")
        filename = f"ch_{one_based_idx:04d}.txt"
        (ch_dir / filename).write_text(content, encoding="utf-8")
        # Also keep legacy root-level ch_XXXX.txt filename compatibility if read directly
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
        "total_chars": total_chars,
        "est_tokens": int(total_chars * 0.72),
        "window_start": window["window_start"],
        "window_end": window["window_end"],
        "chapters": manifest_chapters,
        "created_at": iso_now,
        "updated_at": iso_now,
    }
    (novel_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    _persist_local_novel_id(db, book_id, novel_id)
    return {
        "novel_id": novel_id,
        "novel_dir": str(novel_dir),
        "chapter_count": len(manifest_chapters),
        "window_start": window["window_start"],
        "window_end": window["window_end"],
    }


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
