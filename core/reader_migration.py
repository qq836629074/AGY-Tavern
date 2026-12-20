from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import shutil
from typing import Any

from core.reader_db import ReaderDB, now_ms

logger = logging.getLogger(__name__)


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return default if (math.isnan(value) or math.isinf(value)) else int(value)
    try:
        text = str(value).strip()
        if not text:
            return default
        return int(text)
    except (TypeError, ValueError):
        try:
            num = float(str(value).strip())
            return default if (math.isnan(num) or math.isinf(num)) else int(num)
        except (TypeError, ValueError):
            return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
        return default if (math.isnan(num) or math.isinf(num)) else num
    except (TypeError, ValueError):
        return default


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


def _parse_timestamp_ms(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        num = float(value)
        if num <= 0:
            return 0
        # Treat values smaller than 1e11 as seconds, otherwise milliseconds
        return int(num * 1000) if num < 1e11 else int(num)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            num = float(text)
            if num <= 0:
                return 0
            return int(num * 1000) if num < 1e11 else int(num)
        except ValueError:
            pass
        try:
            iso = text.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            return 0
    return 0


def _find_chapter_char_count(novel_dir: Path, chapter_index: int, declared_chars: Any) -> int:
    if isinstance(declared_chars, (int, float)) and declared_chars > 0:
        return int(declared_chars)
    chapters_dir = novel_dir / "chapters"
    for candidate in (
        chapters_dir / f"{chapter_index:04d}.txt",
        chapters_dir / f"ch_{chapter_index:04d}.txt",
    ):
        if candidate.is_file():
            try:
                return len(candidate.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError):
                return 0
    return 0


def migrate_v07_reader_data(
    root: str | Path,
    db: ReaderDB | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    root_path = Path(root)
    if db is None:
        db = ReaderDB(root_path)

    if not force and db.get_meta("migrated_v07_at"):
        return {
            "ok": True,
            "migrated": False,
            "skipped": True,
            "books_migrated": 0,
            "chapters_migrated": 0,
            "archived_files": [],
        }

    data_dir = root_path / "data"
    novels_dir = data_dir / "novels"
    progress_path = data_dir / "reader_progress.json"
    bookshelf_meta_path = data_dir / "reader_bookshelf_meta.json"
    legacy_meta_path = data_dir / "reader_meta.json"

    progress_map = _load_json_dict(progress_path)
    # Merge both legacy reader_meta.json and newer reader_bookshelf_meta.json (newer overrides per field)
    legacy_meta_map = _load_json_dict(legacy_meta_path)
    bookshelf_meta_map = _load_json_dict(bookshelf_meta_path)
    meta_map: dict[str, Any] = {}
    for k, v in legacy_meta_map.items():
        meta_map[k] = dict(v) if isinstance(v, dict) else v
    for k, v in bookshelf_meta_map.items():
        if isinstance(v, dict) and isinstance(meta_map.get(k), dict):
            merged = dict(meta_map[k])
            for fk, fv in v.items():
                if fv is not None and fv != "":
                    merged[fk] = fv
            meta_map[k] = merged
        else:
            meta_map[k] = dict(v) if isinstance(v, dict) else v

    books_migrated = 0
    chapters_migrated = 0
    failed_books: list[dict[str, str]] = []
    warnings: list[str] = []

    if novels_dir.is_dir():
        for entry in sorted(novels_dir.iterdir()):
            if not entry.is_dir():
                continue
            manifest_path = entry / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                if not isinstance(manifest, dict):
                    warnings.append(f"{entry.name}: manifest is not a JSON object")
                    failed_books.append({"novel_id": entry.name, "error": "manifest is not a JSON object"})
                    continue

                novel_id = str(manifest.get("id") or entry.name).strip()
                if not novel_id:
                    continue

                book_id = f"local:{novel_id}"
                raw_title = str(manifest.get("title") or novel_id)
                author = str(manifest.get("author") or "")
                raw_chapters = manifest.get("chapters")
                chapters_list = raw_chapters if isinstance(raw_chapters, list) else []

                meta_entry = meta_map.get(novel_id)
                meta_entry = meta_entry if isinstance(meta_entry, dict) else {}
                custom_title = str(meta_entry.get("custom_title") or "").strip()
                display_title = custom_title or raw_title
                cover_file = str(meta_entry.get("cover_file") or "").strip()
                cover_url = f"/api/novel/reader_cover/{novel_id}" if cover_file else ""

                extra: dict[str, Any] = {}
                if custom_title and custom_title != raw_title:
                    extra["original_title"] = raw_title
                if cover_file:
                    extra["cover_file"] = cover_file

                prog_entry = progress_map.get(novel_id)
                prog_entry = prog_entry if isinstance(prog_entry, dict) else {}
                dur_chapter_index = max(0, _safe_int(prog_entry.get("chapter_index"), 0))
                dur_scroll_ratio = max(0.0, min(1.0, _safe_float(prog_entry.get("scroll_ratio"), 0.0)))
                last_read_at = _parse_timestamp_ms(prog_entry.get("updated_at"))

                chapter_rows: list[dict[str, Any]] = []
                running_offset = 0
                latest_chapter_title = ""
                dur_chapter_title = ""

                for seq, ch in enumerate(chapters_list, start=1):
                    if not isinstance(ch, dict):
                        continue
                    c_idx = _safe_int(ch.get("index"), seq)
                    if c_idx <= 0:
                        c_idx = seq
                    c_title = str(ch.get("title") or f"第{c_idx}章")
                    c_count = _find_chapter_char_count(entry, c_idx, ch.get("chars"))
                    chapter_rows.append(
                        {
                            "chapter_index": c_idx,
                            "title": c_title,
                            "char_offset": running_offset,
                            "char_count": c_count,
                        }
                    )
                    running_offset += c_count
                    latest_chapter_title = c_title
                    if c_idx == dur_chapter_index:
                        dur_chapter_title = c_title

                db.upsert_book(
                    {
                        "book_id": book_id,
                        "origin": "local",
                        "origin_name": "本地导入",
                        "name": display_title,
                        "author": author,
                        "cover_url": cover_url,
                        "local_novel_id": novel_id,
                        "is_offline_pinned": 1,
                        "can_update": 0,
                        "total_chapters": len(chapter_rows),
                        "latest_chapter_title": latest_chapter_title,
                        "dur_chapter_index": dur_chapter_index,
                        "dur_chapter_title": dur_chapter_title,
                        "dur_scroll_ratio": dur_scroll_ratio,
                        "last_read_at": last_read_at,
                        "extra_json": json.dumps(extra, ensure_ascii=False),
                    }
                )
                if chapter_rows:
                    chapters_migrated += db.upsert_chapters(book_id, chapter_rows)
                books_migrated += 1
            except Exception as exc:  # noqa: BLE001
                warn_msg = f"Failed to migrate novel '{entry.name}': {exc}"
                logger.warning(warn_msg)
                warnings.append(warn_msg)
                failed_books.append({"novel_id": entry.name, "error": str(exc)})
                continue

    archived_files: list[str] = []
    if not failed_books:
        db.set_meta("migrated_v07_at", str(now_ms()))

        archive_dir = data_dir / "reader" / "legacy_archive"
        meta_files = [p for p in (bookshelf_meta_path, legacy_meta_path) if p.is_file()]
        if progress_path.is_file() or meta_files:
            archive_dir.mkdir(parents=True, exist_ok=True)

        if progress_path.is_file():
            dest_progress = archive_dir / "reader_progress.migrated.json"
            os.replace(progress_path, dest_progress)
            archived_files.append(str(dest_progress))

        for mpath in meta_files:
            dest_meta = archive_dir / f"{mpath.stem}.migrated.json"
            shutil.copy2(mpath, dest_meta)
            archived_files.append(str(dest_meta))
    else:
        logger.warning(
            "Skipping migrated_v07_at marker due to %d failed book(s); will retry on next startup.",
            len(failed_books),
        )

    return {
        "ok": True,
        "migrated": not failed_books,
        "partial": bool(failed_books) and books_migrated > 0,
        "skipped": False,
        "books_migrated": books_migrated,
        "chapters_migrated": chapters_migrated,
        "failed_books": failed_books,
        "warnings": warnings,
        "archived_files": archived_files,
    }
