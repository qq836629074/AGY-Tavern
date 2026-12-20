"""Legado 3.0 book source management, exploration, search, preview, and source-switching routes."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any
from urllib.parse import ParseResult

from core.legado_demo_sources import get_demo_book_sources, seed_demo_sources_if_empty
from core.legado_engine import (
    LegadoEngine,
    match_chapter_for_source_switch,
    normalize_book_key,
)
from core.legado_net import AnalyzeUrl, NetworkFetchError, SSRFError, fetch_url
from core.legado_rules import inspect_book_source
from core.reader_db import ReaderDB, get_reader_db, now_ms
from core.reader_migration import migrate_v07_reader_data

_INIT_DONE: set[str] = set()


def _get_db(store: Any) -> ReaderDB:
    """Return the ReaderDB instance and perform idempotent first-time setup."""
    root = getattr(store, "root", None)
    db = get_reader_db(root) if root is not None else get_reader_db(store)
    key = str(root or id(db))
    if key not in _INIT_DONE:
        _INIT_DONE.add(key)
        if root is not None:
            try:
                migrate_v07_reader_data(root, db)
            except Exception:
                pass
        try:
            seed_demo_sources_if_empty(db)
        except Exception:
            pass
    return db


def _send_json(handler: Any, payload: dict[str, Any], status: int = 200) -> bool:
    """Send a JSON response using handler helpers if present, else standard HTTP methods."""
    if hasattr(handler, "_send_json"):
        handler._send_json(payload, status=status)
        return True
    if hasattr(handler, "send_json"):
        handler.send_json(payload, status=status)
        return True
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
    return True


def _send_file_json(handler: Any, payload: Any, filename: str = "legado_sources.json") -> bool:
    """Send a downloadable JSON attachment."""
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    if hasattr(handler, "_send_bytes"):
        handler._send_bytes(
            data,
            "application/json; charset=utf-8",
            status=200,
            extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
        return True
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Disposition", f'attachment; filename="{filename}"')
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
    return True


def _row_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    try:
        return dict(row)
    except Exception:
        return {}


def _parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any, default: float = 12.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _get_query_param(qs: dict[str, list[str]], key: str, default: str = "") -> str:
    vals = qs.get(key)
    if not vals:
        return default
    return vals[0]


def _get_source_row(db: ReaderDB, source_url: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM book_sources WHERE source_url = ? AND deleted_at IS NULL",
        (source_url,),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def _row_to_source_obj(row: dict[str, Any]) -> dict[str, Any]:
    raw_json = row.get("raw_json") or "{}"
    try:
        src = json.loads(raw_json)
    except Exception:
        src = {}
    if not isinstance(src, dict):
        src = {}
    src.setdefault("bookSourceUrl", row.get("source_url", ""))
    src.setdefault("bookSourceName", row.get("source_name", ""))
    src.setdefault("bookSourceGroup", row.get("source_group", ""))
    src.setdefault("bookSourceType", row.get("book_source_type", 0))
    return src


def _serialize_source_row(row: dict[str, Any], include_raw: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {
        "source_url": row.get("source_url", ""),
        "source_name": row.get("source_name", ""),
        "source_group": row.get("source_group", "") or "",
        "book_source_type": int(row.get("book_source_type") or 0),
        "enabled": bool(row.get("enabled", 0)),
        "enabled_explore": bool(row.get("enabled_explore", 0)),
        "health_level": row.get("health_level", "green") or "green",
        "health_note": row.get("health_note", "") or "",
        "custom_order": int(row.get("custom_order") or 0),
        "weight": int(row.get("weight") or 0),
        "updated_at": int(row.get("updated_at") or 0),
    }
    if include_raw:
        item["raw"] = _row_to_source_obj(row)
    return item


def _upsert_source(db: ReaderDB, src: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Inspect and idempotently upsert a single Legado source dict.

    Returns ("imported" | "updated", result_item).
    """
    source_url = str(src.get("bookSourceUrl") or "").strip()
    source_name = str(src.get("bookSourceName") or "").strip()
    source_group = str(src.get("bookSourceGroup") or "").strip()
    book_source_type = _parse_int(src.get("bookSourceType"), 0)
    custom_order = _parse_int(src.get("customOrder"), 0)
    weight = _parse_int(src.get("weight"), 0)
    enabled_explore = 1 if _parse_bool(src.get("enabledExplore"), True) else 0

    report = inspect_book_source(src) or {}
    health_level = str(report.get("level") or "green").lower()
    if health_level not in {"green", "yellow", "red"}:
        health_level = "yellow"
    reasons = report.get("reasons") or []
    health_note = str(report.get("note") or "; ".join(str(r) for r in reasons if r))

    enabled = 1 if _parse_bool(src.get("enabled"), True) else 0
    if health_level == "red":
        enabled = 0

    raw_json = json.dumps(src, ensure_ascii=False)
    ts = now_ms()

    existing = db.execute(
        "SELECT source_url, deleted_at FROM book_sources WHERE source_url = ?",
        (source_url,),
    ).fetchone()
    action = "updated" if existing is not None else "imported"

    db.execute(
        """
        INSERT INTO book_sources (
            source_url, source_name, source_group, book_source_type,
            enabled, enabled_explore, health_level, health_note,
            custom_order, weight, raw_json, updated_at, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        ON CONFLICT(source_url) DO UPDATE SET
            source_name = excluded.source_name,
            source_group = excluded.source_group,
            book_source_type = excluded.book_source_type,
            enabled = excluded.enabled,
            enabled_explore = excluded.enabled_explore,
            health_level = excluded.health_level,
            health_note = excluded.health_note,
            custom_order = excluded.custom_order,
            weight = excluded.weight,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at,
            deleted_at = NULL
        """,
        (
            source_url,
            source_name,
            source_group,
            book_source_type,
            enabled,
            enabled_explore,
            health_level,
            health_note,
            custom_order,
            weight,
            raw_json,
            ts,
        ),
    )

    return action, {
        "source_url": source_url,
        "source_name": source_name,
        "source_group": source_group,
        "health_level": health_level,
        "health_note": health_note,
        "reasons": list(reasons) if isinstance(reasons, list) else [],
        "enabled": bool(enabled),
        "action": action,
    }


def _collect_source_urls(body: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    single = body.get("source_url")
    if isinstance(single, str) and single.strip():
        urls.append(single.strip())
    multi = body.get("source_urls")
    if isinstance(multi, list):
        for item in multi:
            if isinstance(item, str) and item.strip():
                urls.append(item.strip())
    elif isinstance(multi, str) and multi.strip():
        for part in multi.split(","):
            if part.strip():
                urls.append(part.strip())
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _aggregate_search_results(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in items:
        name = str(item.get("name") or item.get("book_name") or "").strip()
        author = str(item.get("author") or "").strip()
        key = normalize_book_key(name, author)
        if not key:
            key = f"{name}::{author}".lower()
        entry = grouped.get(key)
        src_entry = {
            "source_url": item.get("source_url") or item.get("origin") or "",
            "source_name": item.get("source_name") or item.get("originName") or "",
            "book_url": item.get("book_url") or item.get("bookUrl") or "",
            "latest_chapter": item.get("latest_chapter") or item.get("latestChapter") or "",
            "word_count": item.get("word_count") or item.get("wordCount") or "",
            "cover_url": item.get("cover_url") or item.get("coverUrl") or "",
        }
        if entry is None:
            grouped[key] = {
                "book_key": key,
                "name": name,
                "author": author,
                "intro": item.get("intro") or "",
                "cover_url": src_entry["cover_url"],
                "kind": item.get("kind") or "",
                "latest_chapter": src_entry["latest_chapter"],
                "word_count": src_entry["word_count"],
                "source_count": 1,
                "sources": [src_entry],
            }
        else:
            if not entry.get("cover_url") and src_entry["cover_url"]:
                entry["cover_url"] = src_entry["cover_url"]
            if not entry.get("intro") and item.get("intro"):
                entry["intro"] = item.get("intro")
            entry["sources"].append(src_entry)
            entry["source_count"] = len(entry["sources"])
    return list(grouped.values())


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    """Handle GET requests under /api/legado/*."""
    if not path.startswith("/api/legado/"):
        return False

    store = getattr(handler, "store", None)
    qs = urllib.parse.parse_qs(parsed.query or "")

    if path == "/api/legado/sources":
        db = _get_db(store)
        group_filter = _get_query_param(qs, "group").strip()
        health_filter = _get_query_param(qs, "health").strip().lower()
        enabled_only = _parse_bool(_get_query_param(qs, "enabled_only", "0"), False)
        q = _get_query_param(qs, "q").strip().lower()
        include_raw = _parse_bool(_get_query_param(qs, "include_raw", "0"), False)

        rows = db.execute(
            """
            SELECT * FROM book_sources
            WHERE deleted_at IS NULL
            ORDER BY custom_order ASC, weight DESC, source_name ASC
            """
        ).fetchall()

        groups_set: set[str] = set()
        health_counts = {"green": 0, "yellow": 0, "red": 0}
        sources: list[dict[str, Any]] = []

        for r in rows:
            row = _row_to_dict(r)
            grp = str(row.get("source_group") or "").strip()
            if grp:
                groups_set.add(grp)
            hl = str(row.get("health_level") or "green").lower()
            if hl in health_counts:
                health_counts[hl] += 1

            if group_filter and grp != group_filter:
                continue
            if health_filter and hl != health_filter:
                continue
            if enabled_only and not row.get("enabled"):
                continue
            if q:
                hay = f"{row.get('source_name', '')} {row.get('source_url', '')} {grp}".lower()
                if q not in hay:
                    continue
            sources.append(_serialize_source_row(row, include_raw=include_raw))

        return _send_json(
            handler,
            {
                "ok": True,
                "sources": sources,
                "groups": sorted(groups_set),
                "health_counts": health_counts,
                "total": len(sources),
            },
        )

    if path == "/api/legado/sources/export":
        db = _get_db(store)
        source_urls_param = _get_query_param(qs, "source_urls").strip()
        enabled_only = _parse_bool(_get_query_param(qs, "enabled_only", "0"), False)
        fmt = _get_query_param(qs, "format", "file").strip().lower()

        rows = db.execute(
            """
            SELECT * FROM book_sources
            WHERE deleted_at IS NULL
            ORDER BY custom_order ASC, weight DESC, source_name ASC
            """
        ).fetchall()

        wanted = {u.strip() for u in source_urls_param.split(",") if u.strip()} if source_urls_param else set()
        exported: list[dict[str, Any]] = []
        for r in rows:
            row = _row_to_dict(r)
            if wanted and row.get("source_url") not in wanted:
                continue
            if enabled_only and not row.get("enabled"):
                continue
            exported.append(_row_to_source_obj(row))

        if fmt == "json":
            return _send_json(handler, {"ok": True, "sources": exported, "total": len(exported)})
        return _send_file_json(handler, exported, filename="legado_sources.json")

    if path == "/api/legado/explore/categories":
        source_url = _get_query_param(qs, "source_url").strip()
        if not source_url:
            return _send_json(handler, {"ok": False, "error": "missing source_url"}, status=400)
        db = _get_db(store)
        row = _get_source_row(db, source_url)
        if row is None:
            return _send_json(handler, {"ok": False, "error": "source not found"}, status=404)
        src = _row_to_source_obj(row)
        engine = LegadoEngine(db=db)
        try:
            categories = engine.parse_explore_categories(src)
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)
        return _send_json(
            handler,
            {
                "ok": True,
                "source_url": source_url,
                "source_name": row.get("source_name", ""),
                "categories": categories,
            },
        )

    if path == "/api/legado/explore/books":
        source_url = _get_query_param(qs, "source_url").strip()
        explore_url = _get_query_param(qs, "explore_url").strip()
        page = max(1, _parse_int(_get_query_param(qs, "page", "1"), 1))
        if not source_url or not explore_url:
            return _send_json(
                handler,
                {"ok": False, "error": "missing source_url or explore_url"},
                status=400,
            )
        db = _get_db(store)
        row = _get_source_row(db, source_url)
        if row is None:
            return _send_json(handler, {"ok": False, "error": "source not found"}, status=404)
        src = _row_to_source_obj(row)
        engine = LegadoEngine(db=db)
        try:
            books = engine.fetch_explore(src, explore_url, page=page)
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)
        return _send_json(
            handler,
            {
                "ok": True,
                "source_url": source_url,
                "explore_url": explore_url,
                "page": page,
                "books": books,
                "total": len(books),
            },
        )

    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    """Handle POST requests under /api/legado/*."""
    if not path.startswith("/api/legado/"):
        return False

    store = getattr(handler, "store", None)
    body = body if isinstance(body, dict) else {}

    if path == "/api/legado/sources/import":
        db = _get_db(store)
        raw_sources: list[Any] = []

        if "sources" in body and body["sources"] is not None:
            val = body["sources"]
            if isinstance(val, dict):
                raw_sources = [val]
            elif isinstance(val, list):
                raw_sources = list(val)
            else:
                return _send_json(handler, {"ok": False, "error": "invalid sources field"}, status=400)
        elif body.get("raw_text"):
            try:
                parsed_json = json.loads(str(body["raw_text"]))
            except json.JSONDecodeError as exc:
                return _send_json(handler, {"ok": False, "error": f"invalid JSON: {exc}"}, status=400)
            raw_sources = [parsed_json] if isinstance(parsed_json, dict) else (parsed_json if isinstance(parsed_json, list) else [])
        elif body.get("url"):
            url = str(body["url"]).strip()
            try:
                resp = fetch_url(AnalyzeUrl(url))
                text = resp.text if hasattr(resp, "text") else str(resp)
                parsed_json = json.loads(text)
            except SSRFError as exc:
                return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
            except NetworkFetchError as exc:
                return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
            except json.JSONDecodeError as exc:
                return _send_json(handler, {"ok": False, "error": f"invalid remote JSON: {exc}"}, status=400)
            raw_sources = [parsed_json] if isinstance(parsed_json, dict) else (parsed_json if isinstance(parsed_json, list) else [])
        else:
            return _send_json(
                handler,
                {"ok": False, "error": "provide sources, raw_text, or url"},
                status=400,
            )

        imported = 0
        updated = 0
        skipped = 0
        counts = {"green": 0, "yellow": 0, "red": 0}
        items: list[dict[str, Any]] = []

        for entry in raw_sources:
            if not isinstance(entry, dict):
                skipped += 1
                continue
            s_url = str(entry.get("bookSourceUrl") or "").strip()
            s_name = str(entry.get("bookSourceName") or "").strip()
            if not s_url or not s_name:
                skipped += 1
                continue
            action, result = _upsert_source(db, entry)
            if action == "imported":
                imported += 1
            else:
                updated += 1
            hl = result["health_level"]
            if hl in counts:
                counts[hl] += 1
            items.append(result)

        try:
            db.commit()
        except Exception:
            pass

        return _send_json(
            handler,
            {
                "ok": True,
                "imported": imported,
                "updated": updated,
                "skipped": skipped,
                "counts": counts,
                "items": items,
            },
        )

    if path == "/api/legado/sources/update":
        db = _get_db(store)
        urls = _collect_source_urls(body)
        if not urls:
            return _send_json(handler, {"ok": False, "error": "missing source_url or source_urls"}, status=400)

        updated_count = 0
        ts = now_ms()
        results: list[dict[str, Any]] = []

        for source_url in urls:
            row = _get_source_row(db, source_url)
            if row is None:
                continue
            sets: list[str] = ["updated_at = ?"]
            params: list[Any] = [ts]

            if "enabled" in body:
                sets.append("enabled = ?")
                params.append(1 if _parse_bool(body["enabled"]) else 0)
            if "enabled_explore" in body:
                sets.append("enabled_explore = ?")
                params.append(1 if _parse_bool(body["enabled_explore"]) else 0)
            if "source_group" in body:
                sets.append("source_group = ?")
                params.append(str(body["source_group"] or "").strip())
            if "custom_order" in body:
                sets.append("custom_order = ?")
                params.append(_parse_int(body["custom_order"], 0))
            if "weight" in body:
                sets.append("weight = ?")
                params.append(_parse_int(body["weight"], 0))

            if "raw" in body and isinstance(body["raw"], dict):
                raw_obj = dict(body["raw"])
                raw_obj.setdefault("bookSourceUrl", source_url)
                if raw_obj.get("bookSourceName"):
                    sets.append("source_name = ?")
                    params.append(str(raw_obj["bookSourceName"]).strip())
                report = inspect_book_source(raw_obj) or {}
                hl = str(report.get("level") or "green").lower()
                if hl not in {"green", "yellow", "red"}:
                    hl = "yellow"
                sets.append("health_level = ?")
                params.append(hl)
                sets.append("health_note = ?")
                params.append(str(report.get("note") or ""))
                sets.append("raw_json = ?")
                params.append(json.dumps(raw_obj, ensure_ascii=False))
                if hl == "red" and "enabled" not in body:
                    sets.append("enabled = ?")
                    params.append(0)

            params.append(source_url)
            db.execute(
                f"UPDATE book_sources SET {', '.join(sets)} WHERE source_url = ?",
                tuple(params),
            )
            updated_count += 1
            refreshed = _get_source_row(db, source_url)
            if refreshed is not None:
                results.append(_serialize_source_row(refreshed))

        try:
            db.commit()
        except Exception:
            pass

        return _send_json(
            handler,
            {"ok": True, "updated": updated_count, "sources": results},
        )

    if path == "/api/legado/sources/delete":
        db = _get_db(store)
        urls = _collect_source_urls(body)
        if not urls:
            return _send_json(handler, {"ok": False, "error": "missing source_url or source_urls"}, status=400)

        ts = now_ms()
        deleted_count = 0
        for source_url in urls:
            cur = db.execute(
                "UPDATE book_sources SET deleted_at = ?, updated_at = ? WHERE source_url = ? AND deleted_at IS NULL",
                (ts, ts, source_url),
            )
            deleted_count += getattr(cur, "rowcount", 0) or 0

        try:
            db.commit()
        except Exception:
            pass

        return _send_json(handler, {"ok": True, "deleted": deleted_count, "source_urls": urls})

    if path == "/api/legado/sources/seed_demo":
        db = _get_db(store)
        force = _parse_bool(body.get("force"), False)
        imported = 0
        updated = 0
        items: list[dict[str, Any]] = []

        if force:
            demos = get_demo_book_sources() or []
            for src in demos:
                if isinstance(src, dict) and src.get("bookSourceUrl") and src.get("bookSourceName"):
                    action, res = _upsert_source(db, src)
                    if action == "imported":
                        imported += 1
                    else:
                        updated += 1
                    items.append(res)
            try:
                db.commit()
            except Exception:
                pass
        else:
            seeded = seed_demo_sources_if_empty(db)
            imported = int(seeded) if isinstance(seeded, int) else 0

        return _send_json(
            handler,
            {
                "ok": True,
                "force": force,
                "imported": imported,
                "updated": updated,
                "items": items,
            },
        )

    if path == "/api/legado/search":
        keyword = str(body.get("keyword") or "").strip()
        if not keyword:
            return _send_json(handler, {"ok": False, "error": "missing keyword"}, status=400)
        page = max(1, _parse_int(body.get("page"), 1))
        max_workers = max(1, min(16, _parse_int(body.get("max_workers"), 6)))
        timeout_sec = max(1.0, min(60.0, _parse_float(body.get("timeout_sec"), 12.0)))
        aggregate = _parse_bool(body.get("aggregate"), True)

        db = _get_db(store)
        urls = _collect_source_urls(body)
        target_rows: list[dict[str, Any]] = []
        if urls:
            for u in urls:
                r = _get_source_row(db, u)
                if r is not None:
                    target_rows.append(r)
        else:
            rows = db.execute(
                """
                SELECT * FROM book_sources
                WHERE deleted_at IS NULL AND enabled = 1
                ORDER BY custom_order ASC, weight DESC, source_name ASC
                """
            ).fetchall()
            target_rows = [_row_to_dict(r) for r in rows]

        sources_objs = [_row_to_source_obj(r) for r in target_rows]
        engine = LegadoEngine(db=db)

        try:
            if len(sources_objs) == 1:
                raw_results = engine.search_books(sources_objs[0], keyword, page=page)
            elif sources_objs:
                raw_results = engine.search_multi_sources(
                    sources_objs,
                    keyword,
                    max_workers=max_workers,
                    timeout_sec=timeout_sec,
                )
            else:
                raw_results = []
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)

        results_list = raw_results if isinstance(raw_results, list) else []
        books = _aggregate_search_results(results_list) if aggregate else results_list
        used_sources = [
            {
                "source_url": r.get("source_url", ""),
                "source_name": r.get("source_name", ""),
            }
            for r in target_rows
        ]
        return _send_json(
            handler,
            {
                "ok": True,
                "keyword": keyword,
                "page": page,
                "aggregate": aggregate,
                "books": books,
                "sources": used_sources,
                "total": len(books),
            },
        )

    if path == "/api/legado/book_info":
        source_url = str(body.get("source_url") or "").strip()
        book_url = str(body.get("book_url") or "").strip()
        fetch_toc = _parse_bool(body.get("fetch_toc"), True)
        if not source_url or not book_url:
            return _send_json(
                handler,
                {"ok": False, "error": "missing source_url or book_url"},
                status=400,
            )

        db = _get_db(store)
        row = _get_source_row(db, source_url)
        if row is None:
            return _send_json(handler, {"ok": False, "error": "source not found"}, status=404)
        src = _row_to_source_obj(row)
        engine = LegadoEngine(db=db)
        try:
            info = engine.get_book_info(src, book_url)
            chapters: list[dict[str, Any]] = []
            if fetch_toc:
                toc_url = str((info or {}).get("toc_url") or (info or {}).get("tocUrl") or book_url)
                chapters = engine.get_toc(src, toc_url, max_pages=50)
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)

        return _send_json(
            handler,
            {
                "ok": True,
                "source_url": source_url,
                "book_url": book_url,
                "book_info": info,
                "chapters": chapters,
                "chapter_count": len(chapters),
            },
        )

    if path == "/api/legado/switch_source":
        book_id = str(body.get("book_id") or "").strip()
        target_source_url = str(body.get("target_source_url") or "").strip()
        target_book_url = str(body.get("target_book_url") or "").strip()
        target_toc_url = str(body.get("target_toc_url") or target_book_url).strip()

        if not book_id or not target_source_url or not target_book_url:
            return _send_json(
                handler,
                {"ok": False, "error": "missing book_id, target_source_url, or target_book_url"},
                status=400,
            )

        db = _get_db(store)
        book = db.get_book(book_id)
        if book is None:
            return _send_json(handler, {"ok": False, "error": "book not found"}, status=404)

        src_row = _get_source_row(db, target_source_url)
        if src_row is None:
            return _send_json(handler, {"ok": False, "error": "target source not found"}, status=404)
        src = _row_to_source_obj(src_row)

        engine = LegadoEngine(db=db)
        try:
            target_chapters = engine.get_toc(src, target_toc_url, max_pages=50)
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)

        current_index = _parse_int(book.get("dur_chapter_index"), 0)
        current_title = str(book.get("dur_chapter_title") or "")
        current_total = _parse_int(book.get("total_chapters"), 0)

        matched_index = match_chapter_for_source_switch(
            current_title,
            current_index,
            current_total,
            target_chapters,
        )
        matched_title = ""
        if 0 <= matched_index < len(target_chapters):
            ch = target_chapters[matched_index]
            matched_title = str(ch.get("title") or ch.get("name") or "")

        extra: dict[str, Any] = {}
        try:
            raw_extra = book.get("extra_json")
            if isinstance(raw_extra, str) and raw_extra.strip():
                extra = json.loads(raw_extra)
            elif isinstance(raw_extra, dict):
                extra = dict(raw_extra)
        except Exception:
            extra = {}
        extra["toc_url"] = target_toc_url

        updated_book = db.upsert_book(
            {
                **book,
                "book_id": book_id,
                "origin": target_source_url,
                "origin_name": str(src.get("bookSourceName") or src_row.get("source_name") or ""),
                "book_url": target_book_url,
                "total_chapters": len(target_chapters),
                "latest_chapter_title": str(target_chapters[-1].get("title") or "") if target_chapters else "",
                "dur_chapter_index": matched_index,
                "dur_chapter_title": matched_title,
                "extra_json": json.dumps(extra, ensure_ascii=False),
            }
        )

        # Replace chapters rows for this book
        with db.transaction() as conn:
            conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
        normalized_chapters = [
            {
                "chapter_index": idx,
                "title": str(ch.get("title") or ch.get("name") or f"Chapter {idx + 1}"),
                "chapter_url": str(ch.get("url") or ch.get("chapter_url") or ""),
                "is_volume": 1 if ch.get("is_volume") else 0,
                "update_time": str(ch.get("update_time") or ""),
            }
            for idx, ch in enumerate(target_chapters)
        ]
        db.upsert_chapters(book_id, normalized_chapters)

        return _send_json(
            handler,
            {
                "ok": True,
                "book_id": book_id,
                "target_source_url": target_source_url,
                "target_book_url": target_book_url,
                "matched_index": matched_index,
                "matched_title": matched_title,
                "total_chapters": len(target_chapters),
                "book": updated_book,
                "chapters": target_chapters,
            },
        )

    return False
