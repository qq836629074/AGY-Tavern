"""AI bidirectional closed-loop bridge for the reader (transmigrate, continue/IF, lore, spoiler-free lookup)."""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import uuid
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from core.direct_read import create_direct_read_world
from core.reader_bridge import (
    collect_read_chapters_text,
    ensure_chapter_window,
    materialize_cached_chapters_as_novel,
    materialize_window_as_novel,
    start_background_cache_ahead,
)
from core.reader_db import ReaderDB, now_ms

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_CN_NAME_RE = re.compile(r"[\u4e00-\u9fff]{2,4}")
_STOPWORDS = frozenset(
    {
        "自己", "他们", "我们", "你们", "她们", "它们", "什么", "怎么", "为什么",
        "因为", "所以", "但是", "然而", "而且", "如果", "虽然", "已经", "现在",
        "时候", "这个", "那个", "这些", "那些", "没有", "不是", "可以", "应该",
        "知道", "觉得", "看到", "听到", "说道", "问道", "笑道", "点头", "摇头",
        "转身", "突然", "顿时", "瞬间", "微微", "缓缓", "淡淡", "轻轻", "冷冷",
        "心中", "眼中", "脸上", "手中", "身上", "面前", "身后", "里面", "外面",
        "天下", "世间", "江湖", "这里", "那里", "如此", "一般", "一样", "一个",
        "两人", "众人", "大家", "所有", "一切", "事情", "问题", "地方", "世界",
    }
)


def _slugify(value: str) -> str:
    slug = _SLUG_RE.sub("_", str(value or "").strip()).strip("_")
    return slug or "book"


def _resolve_root(store: Any) -> Path:
    for attr in ("root", "base_dir", "data_dir"):
        val = getattr(store, attr, None)
        if val:
            p = Path(val)
            if attr == "data_dir" and p.name == "data":
                return p.parent.resolve()
            return p.resolve()
    return Path.cwd().resolve()


def _sha256_16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def _extract_entities_from_chapters(
    chapters: list[dict[str, Any]],
    *,
    query: str = "",
    limit: int = 30,
) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    chapter_sets: dict[str, set[int]] = {}
    q = query.strip().lower()

    for ch in chapters:
        idx = int(ch.get("chapter_index", 0))
        text = str(ch.get("content") or "")
        for match in _CN_NAME_RE.findall(text):
            if match in _STOPWORDS:
                continue
            if q and q not in match.lower():
                continue
            counts[match] += 1
            if match not in first_seen:
                first_seen[match] = idx
            chapter_sets.setdefault(match, set()).add(idx)

    results: list[dict[str, Any]] = []
    for name, count in counts.most_common(limit):
        results.append(
            {
                "name": name,
                "count": count,
                "first_seen_chapter": first_seen.get(name, 0),
                "chapters": sorted(chapter_sets.get(name, set())),
            }
        )
    return results


def _find_character_avatar(root: Path, name: str) -> str:
    chars_dir = root / "data" / "characters"
    if not chars_dir.is_dir():
        return ""
    for pattern in (f"*{name}*.png", f"*{name}*.jpg", f"*{name}*.webp", f"*{name}*.json"):
        for hit in chars_dir.glob(pattern):
            if hit.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                return str(hit)
            if hit.suffix.lower() == ".json":
                try:
                    data = json.loads(hit.read_text(encoding="utf-8"))
                    avatar = data.get("avatar") or data.get("image") or ""
                    if avatar:
                        return str(avatar)
                except (OSError, ValueError, TypeError):
                    continue
    return ""


def _build_recap(chapters: list[dict[str, Any]], max_chars: int = 800) -> str:
    parts: list[str] = []
    for ch in chapters[-4:]:
        title = str(ch.get("title") or f"第{int(ch.get('chapter_index', 0)) + 1}章")
        content = str(ch.get("content") or "").strip().replace("\n", " ")
        snippet = content[:180].rstrip()
        if snippet:
            parts.append(f"【{title}】{snippet}")
    recap = "\n".join(parts)
    return recap[:max_chars]


def transmigrate_from_chapter(
    store: Any,
    db: ReaderDB,
    book_id: str,
    chapter_index: int,
    *,
    protagonist_name: str = "",
    player_role: str = "",
    mode: str = "fast",
    cache_strategy: str = "fast",
    butterfly_wish: str = "",
    llm_call: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """One-click transmigration from a reading chapter into an interactive world.

    Strictly preserves Prefix Cache: `butterfly_wish` is NEVER injected into
    any static `system_prompt`; it is emitted in `dynamic_injection`.
    """
    root = _resolve_root(store)
    eff_strategy = str(cache_strategy or "fast").strip().lower()
    if eff_strategy not in {"fast", "full", "all_cached"}:
        eff_strategy = "fast"

    if eff_strategy == "all_cached":
        mat = materialize_cached_chapters_as_novel(
            root, db, book_id, center_index=chapter_index, ensure_center_window=False
        )
    elif eff_strategy == "full":
        mat = materialize_cached_chapters_as_novel(
            root, db, book_id, center_index=chapter_index, ensure_center_window=True, back=5, forward=30
        )
    else:
        mat = materialize_window_as_novel(
            root, db, book_id, chapter_index, back=5, forward=30, include_all_cached=True
        )
        # Kick off low-concurrency background cache-ahead for subsequent online chapters
        try:
            start_background_cache_ahead(root, book_id, int(chapter_index) + 31, count=30)
        except Exception:
            pass
    novel_id = mat["novel_id"]

    chapters = collect_read_chapters_text(
        root, db, book_id, chapter_index, max_chapters=4
    )
    entities = _extract_entities_from_chapters(chapters, limit=12)
    for ent in entities:
        avatar = _find_character_avatar(root, ent["name"])
        if avatar:
            ent["avatar"] = avatar

    recap = _build_recap(chapters)
    effective_mode = mode if mode in {"fast", "distill"} else "fast"
    if effective_mode == "distill" and callable(llm_call):
        try:
            prompt = (
                "请根据以下已读章节内容，简明提炼前情提要与主要人物关系（禁止剧透后续）：\n\n"
                + recap
            )
            distilled = llm_call(prompt)
            if isinstance(distilled, str) and distilled.strip():
                recap = distilled.strip()
        except Exception:
            pass

    wish = str(butterfly_wish or "").strip()
    dynamic_injection: dict[str, Any] = {
        "divergence_mode": bool(wish),
        "butterfly_notes": [wish] if wish else [],
        "key_facts": [f"穿书起始章节：第{chapter_index + 1}章"]
        + ([f"主角：{protagonist_name}"] if protagonist_name else []),
        "guided_instruction": (
            f"用户希望在当前幕改写意难平：{wish}。请从第{chapter_index + 1}章节点自然展开分叉。"
            if wish
            else f"从第{chapter_index + 1}章节点无缝承接原著氛围与人物状态。"
        ),
    }

    scenario_id = f"scn_{_slugify(book_id)}_{chapter_index}"
    session_id = f"ses_{_slugify(book_id)}_{chapter_index}_{uuid.uuid4().hex[:8]}"
    scenario_payload = {
        "scenario_id": scenario_id,
        "book_id": book_id,
        "novel_id": novel_id,
        "start_chapter": chapter_index,
        "protagonist": protagonist_name,
        "recap": recap,
        "entities": entities,
    }
    session_patch = {
        "session_id": session_id,
        "dynamic_injection": dynamic_injection,
    }

    start_act = ""
    direct_read_created = False
    direct_read_error = ""
    try:
        sig = inspect.signature(create_direct_read_world)
        kwargs: dict[str, Any] = {}
        one_based_start = max(1, int(chapter_index) + 1)
        candidate_args = {
            "start_chapter": one_based_start,
            "protagonist": protagonist_name,
            "protagonist_name": protagonist_name,
            "player_role": player_role,
            "recap": recap,
            "extra_note": wish,
            "auto_start": False,
            "dynamic_injection": dynamic_injection,
        }
        for k, v in candidate_args.items():
            if k in sig.parameters:
                kwargs[k] = v
        created = create_direct_read_world(store, novel_id, **kwargs)
        if isinstance(created, dict):
            scenario_id = str(created.get("scenario_id") or scenario_id)
            session_id = str(created.get("session_id") or session_id)
            start_act = str(created.get("start_act") or "")
            direct_read_created = bool(created.get("scenario_id"))
    except Exception as exc:
        direct_read_error = str(exc)

    out_payload: dict[str, Any] = {
        "ok": True,
        "book_id": book_id,
        "novel_id": novel_id,
        "chapter_index": chapter_index,
        "mode": effective_mode,
        "dynamic_injection": dynamic_injection,
        "entities": entities,
        "scenario_id": scenario_id,
        "session_id": session_id,
        "start_act": start_act,
        "direct_read_created": direct_read_created,
        "scenario_payload": scenario_payload,
        "session_patch": session_patch,
    }
    if direct_read_error:
        out_payload["direct_read_error"] = direct_read_error
    return out_payload


def build_continue_prompt_parts(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    after_chapter_index: int,
    *,
    direction: str = "",
    style_chars: int = 3500,
) -> dict[str, Any]:
    """Build Prefix-Cache-friendly prompt parts for AI continuation / IF chapters.

    `system_prompt` is locked strictly to `(book_id, title, author, style_sample_hash, style_sample)`.
    No timestamps, random IDs, or dynamic `direction` are ever placed in `system_prompt`.
    """
    book = db.get_book(book_id) or {"book_id": book_id}
    title = str(book.get("title") or book.get("name") or book_id)
    author = str(book.get("author") or "未知")

    chapters = collect_read_chapters_text(
        root, db, book_id, after_chapter_index, max_chapters=20
    )
    target_chars = max(500, min(int(style_chars), 4000))
    combined = "\n\n".join(str(ch.get("content") or "") for ch in chapters if ch.get("content"))
    style_sample = combined[-target_chars:] if len(combined) > target_chars else combined
    style_sample_hash = _sha256_16(style_sample)

    system_prompt = (
        f"你是一位擅长模仿原作者文风的网文续写助手。\n"
        f"作品ID：{book_id}\n"
        f"书名：《{title}》\n"
        f"作者：{author}\n"
        f"文风样张指纹：{style_sample_hash}\n\n"
        f"【原著文风样张】\n{style_sample}\n\n"
        f"要求：严格保持原著的叙事节奏、人物口吻与用词习惯进行续写。"
    )

    last_chapter = chapters[-1] if chapters else {"chapter_index": after_chapter_index, "title": "", "content": ""}
    last_text = str(last_chapter.get("content") or "")
    tail_excerpt = last_text[-600:] if len(last_text) > 600 else last_text
    anchor_fingerprint = _sha256_16(tail_excerpt)
    recap = _build_recap(chapters, max_chars=800)

    user_lines = [
        f"请从第{after_chapter_index + 1}章之后继续创作下一章内容。",
    ]
    if recap:
        user_lines.append(f"\n【近期前情】\n{recap}")
    if tail_excerpt:
        user_lines.append(f"\n【上一章结尾】\n{tail_excerpt}")
    clean_direction = str(direction or "").strip()
    if clean_direction:
        user_lines.append(f"\n【本次分支方向】\n{clean_direction}")
    user_prompt = "\n".join(user_lines)

    return {
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "style_sample_hash": style_sample_hash,
        "after_chapter_index": int(after_chapter_index),
        "anchor_fingerprint": anchor_fingerprint,
    }


def save_virtual_chapter(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    after_chapter_index: int,
    *,
    title: str,
    content: str,
    direction: str = "",
    style_sample_hash: str = "",
    anchor_char_offset: int = 0,
    anchor_fingerprint: str = "",
) -> dict[str, Any]:
    """Compress and persist an AI-generated virtual chapter into `ai_virtual_chapters`."""
    root_path = Path(root).resolve()
    book_hash = _sha256_16(book_id)
    vchap_id = f"vch_{uuid.uuid4().hex[:16]}"
    rel_dir = Path("data") / "reader" / "ai_chapters" / book_hash
    full_dir = root_path / rel_dir
    full_dir.mkdir(parents=True, exist_ok=True)

    rel_path = rel_dir / f"{vchap_id}.z"
    full_path = root_path / rel_path
    compressed = zlib.compress(str(content or "").encode("utf-8"))
    full_path.write_bytes(compressed)

    now = now_ms()
    meta = {
        "direction": str(direction or ""),
        "style_sample_hash": str(style_sample_hash or ""),
        "char_count": len(content or ""),
    }
    meta_json = json.dumps(meta, ensure_ascii=False)

    with db.transaction() as conn:
        row = conn.execute(
            """
            SELECT COALESCE(MAX(variant_index), 0) + 1 AS next_var
            FROM ai_virtual_chapters
            WHERE book_id = ? AND after_chapter_index = ? AND deleted_at IS NULL
            """,
            (book_id, int(after_chapter_index)),
        ).fetchone()
        variant_index = int(row["next_var"] if isinstance(row, dict) else (row[0] if row else 1))
        conn.execute(
            """
            INSERT INTO ai_virtual_chapters (
                vchap_id, book_id, after_chapter_index, anchor_char_offset,
                anchor_fingerprint, title, variant_index, content_path,
                is_collapsed_if, meta_json, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, NULL)
            """,
            (
                vchap_id,
                book_id,
                int(after_chapter_index),
                int(anchor_char_offset),
                str(anchor_fingerprint or ""),
                str(title or f"AI续写 · 分支{variant_index}"),
                variant_index,
                rel_path.as_posix(),
                meta_json,
                now,
            ),
        )

    return {
        "vchap_id": vchap_id,
        "book_id": book_id,
        "after_chapter_index": int(after_chapter_index),
        "anchor_char_offset": int(anchor_char_offset),
        "anchor_fingerprint": str(anchor_fingerprint or ""),
        "title": str(title or f"AI续写 · 分支{variant_index}"),
        "variant_index": variant_index,
        "content_path": rel_path.as_posix(),
        "is_collapsed_if": 0,
        "meta_json": meta_json,
        "updated_at": now,
        "deleted_at": None,
    }


def list_virtual_chapters(
    db: ReaderDB,
    book_id: str,
    *,
    after_chapter_index: int | None = None,
) -> list[dict[str, Any]]:
    """List non-deleted virtual chapters for a book."""
    sql = """
        SELECT vchap_id, book_id, after_chapter_index, anchor_char_offset,
               anchor_fingerprint, title, variant_index, content_path,
               is_collapsed_if, meta_json, updated_at, deleted_at
        FROM ai_virtual_chapters
        WHERE book_id = ? AND deleted_at IS NULL
    """
    params: list[Any] = [book_id]
    if after_chapter_index is not None:
        sql += " AND after_chapter_index = ?"
        params.append(int(after_chapter_index))
    sql += " ORDER BY after_chapter_index ASC, variant_index ASC"

    with db.transaction() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        if isinstance(r, dict):
            result.append(dict(r))
        else:
            result.append(
                {
                    "vchap_id": r[0],
                    "book_id": r[1],
                    "after_chapter_index": r[2],
                    "anchor_char_offset": r[3],
                    "anchor_fingerprint": r[4],
                    "title": r[5],
                    "variant_index": r[6],
                    "content_path": r[7],
                    "is_collapsed_if": r[8],
                    "meta_json": r[9],
                    "updated_at": r[10],
                    "deleted_at": r[11],
                }
            )
    return result


def get_virtual_chapter_content(
    root: str | Path,
    db: ReaderDB,
    vchap_id: str,
) -> dict[str, Any] | None:
    """Load and decompress a virtual chapter's content."""
    root_path = Path(root).resolve()
    with db.transaction() as conn:
        row = conn.execute(
            """
            SELECT vchap_id, book_id, after_chapter_index, title, variant_index,
                   content_path, is_collapsed_if, meta_json, updated_at
            FROM ai_virtual_chapters
            WHERE vchap_id = ? AND deleted_at IS NULL
            """,
            (vchap_id,),
        ).fetchone()
    if not row:
        return None

    if isinstance(row, dict):
        rec = dict(row)
    else:
        rec = {
            "vchap_id": row[0],
            "book_id": row[1],
            "after_chapter_index": row[2],
            "title": row[3],
            "variant_index": row[4],
            "content_path": row[5],
            "is_collapsed_if": row[6],
            "meta_json": row[7],
            "updated_at": row[8],
        }

    file_path = root_path / str(rec["content_path"])
    if not file_path.is_file():
        return None
    raw = file_path.read_bytes()
    rec["content"] = zlib.decompress(raw).decode("utf-8", errors="replace")
    return rec


def collapse_virtual_chapters_if_official_updated(
    db: ReaderDB,
    book_id: str,
    new_total_chapters: int,
) -> int:
    """Collapse virtual chapters into IF parallel lines when official chapters catch up."""
    cutoff = int(new_total_chapters) - 1
    with db.transaction() as conn:
        cur = conn.execute(
            """
            UPDATE ai_virtual_chapters
            SET is_collapsed_if = 1, updated_at = ?
            WHERE book_id = ?
              AND after_chapter_index < ?
              AND is_collapsed_if = 0
              AND deleted_at IS NULL
            """,
            (now_ms(), book_id, cutoff),
        )
        return int(cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0)


def soft_delete_virtual_chapter(db: ReaderDB, vchap_id: str) -> bool:
    """Soft-delete a virtual chapter."""
    with db.transaction() as conn:
        cur = conn.execute(
            """
            UPDATE ai_virtual_chapters
            SET deleted_at = ?, updated_at = ?
            WHERE vchap_id = ? AND deleted_at IS NULL
            """,
            (now_ms(), now_ms(), vchap_id),
        )
        return int(cur.rowcount or 0) > 0


def extract_local_entities_l0(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    up_to_index: int,
    *,
    query: str = "",
) -> list[dict[str, Any]]:
    """0-Token local entity extraction strictly capped at `chapter_index <= up_to_index`."""
    chapters = collect_read_chapters_text(
        root, db, book_id, up_to_index, max_chapters=50
    )
    return _extract_entities_from_chapters(chapters, query=query, limit=40)


def build_lore_entry_from_reading(
    book_name: str,
    entry_name: str,
    summary: str,
    *,
    keys: list[str] | None = None,
    chapter_index: int = 0,
) -> dict[str, Any]:
    """Build a standard tavern lorebook entry with `constant: False` enforced."""
    clean_keys = [str(k).strip() for k in (keys or [entry_name]) if str(k).strip()]
    if entry_name and entry_name not in clean_keys:
        clean_keys.insert(0, entry_name)
    return {
        "comment": str(entry_name).strip(),
        "keys": clean_keys,
        "content": str(summary).strip(),
        "constant": False,
        "source_book": str(book_name).strip(),
        "source_chapter": int(chapter_index),
        "updated_at": now_ms(),
    }


def save_reading_lore_entry(
    store: Any,
    book_id: str,
    book_name: str,
    entry: dict[str, Any],
) -> dict[str, Any]:
    """Idempotently save/merge a lore entry into `data/lorebooks/reader_<slug>.json`.

    Hard-enforces `entry["constant"] = False` to protect Prefix Cache.
    """
    sanitized = dict(entry)
    sanitized["constant"] = False
    if "source_book" not in sanitized:
        sanitized["source_book"] = str(book_name)
    if "updated_at" not in sanitized:
        sanitized["updated_at"] = now_ms()

    root = _resolve_root(store)
    lore_dir = root / "data" / "lorebooks"
    lore_dir.mkdir(parents=True, exist_ok=True)
    lore_path = lore_dir / f"reader_{_slugify(book_id)}.json"

    if lore_path.is_file():
        try:
            payload = json.loads(lore_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
    else:
        payload = {}

    if not isinstance(payload, dict):
        payload = {}

    payload.setdefault("name", f"阅读攒书 · {book_name}")
    payload.setdefault("book_id", book_id)
    entries = payload.get("entries")
    if not isinstance(entries, list):
        entries = []

    target_comment = str(sanitized.get("comment") or "").strip()
    merged = False
    for i, existing in enumerate(entries):
        if isinstance(existing, dict) and str(existing.get("comment") or "").strip() == target_comment:
            existing_keys = list(existing.get("keys") or [])
            for k in sanitized.get("keys") or []:
                if k not in existing_keys:
                    existing_keys.append(k)
            updated = dict(existing)
            updated.update(sanitized)
            updated["keys"] = existing_keys
            updated["constant"] = False
            entries[i] = updated
            sanitized = updated
            merged = True
            break

    if not merged:
        entries.append(sanitized)

    payload["entries"] = entries
    lore_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "path": str(lore_path),
        "merged": merged,
        "entry": sanitized,
        "entry_count": len(entries),
    }


def spoiler_free_entity_lookup(
    root: str | Path,
    db: ReaderDB,
    book_id: str,
    entity_name: str,
    current_chapter_index: int,
    *,
    llm_call: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Zero-spoiler entity lookup strictly capped at `chapter_index <= current_chapter_index`."""
    upper = int(current_chapter_index)
    target = str(entity_name or "").strip()
    chapters = collect_read_chapters_text(
        root, db, book_id, upper, max_chapters=max(1, upper + 1)
    )

    mentions_count = 0
    first_seen_chapter: int | None = None
    excerpts: list[dict[str, Any]] = []

    if target:
        for ch in chapters:
            idx = int(ch.get("chapter_index", 0))
            if idx > upper:
                continue
            text = str(ch.get("content") or "")
            count = text.count(target)
            if count <= 0:
                continue
            mentions_count += count
            if first_seen_chapter is None:
                first_seen_chapter = idx
            if len(excerpts) < 8:
                pos = text.find(target)
                start = max(0, pos - 40)
                end = min(len(text), pos + len(target) + 60)
                excerpts.append(
                    {
                        "chapter_index": idx,
                        "title": str(ch.get("title") or f"第{idx + 1}章"),
                        "excerpt": text[start:end].replace("\n", " "),
                    }
                )

    summary = ""
    if callable(llm_call) and excerpts:
        try:
            prompt = (
                f"仅根据以下截至第{upper + 1}章的原文摘录，总结「{target}」的已知信息（严禁剧透）：\n"
                + "\n".join(f"- [{e['title']}] {e['excerpt']}" for e in excerpts)
            )
            res = llm_call(prompt)
            if isinstance(res, str):
                summary = res.strip()
        except Exception:
            summary = ""
    elif excerpts:
        summary = f"「{target}」首次出现于第{(first_seen_chapter or 0) + 1}章，截至当前已提及 {mentions_count} 次。"

    return {
        "ok": True,
        "entity": target,
        "max_chapter_scanned": upper,
        "spoiler_free": True,
        "mentions_count": mentions_count,
        "first_seen_chapter": first_seen_chapter,
        "excerpts": excerpts,
        "summary": summary,
    }
