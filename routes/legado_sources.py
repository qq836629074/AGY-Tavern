"""Legado 3.0 book source management, exploration, search, preview, and source-switching routes."""

from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
from typing import Any
from urllib.parse import ParseResult

from core.legado_demo_sources import get_demo_book_sources, seed_demo_sources_if_empty
from core.legado_engine import (
    LegadoEngine,
    clean_author_display,
    finalize_toc_chapters,
    match_chapter_for_source_switch,
    normalize_book_key,
    source_toc_is_reverse,
)
from core.legado_net import AnalyzeUrl, NetworkFetchError, SSRFError, SourceCookieJar, _is_android_env, fetch_url
from core.legado_rules import inspect_book_source
from core.reader_db import ReaderDB, get_reader_db, now_ms
from core.reader_migration import migrate_v07_reader_data

logger = logging.getLogger(__name__)

_INIT_DONE: set[str] = set()
MAX_IMPORT_SOURCES = 20000
MAX_IMPORT_TEXT_BYTES = 64 * 1024 * 1024


def _strip_bom(text: str) -> str:
    return text.lstrip("\ufeff") if text else ""


IMPORT_FETCH_TIMEOUT_SEC = 30.0


def _unwrap_legado_deeplink(url: str) -> str:
    """Strip legado:// / yuedu:// import deep-link shells and return the real http(s) URL.

    e.g. legado://import/bookSource?src=https%3A%2F%2Fx.com%2Fa.json -> https://x.com/a.json
    """
    s = str(url or "").strip().strip('"').strip("'")
    for _ in range(3):
        low = s.lower()
        if not (low.startswith("legado://") or low.startswith("yuedu://")):
            break
        try:
            parsed_dl = urllib.parse.urlsplit(s)
            qs = urllib.parse.parse_qs(parsed_dl.query, keep_blank_values=False)
        except Exception:
            break
        src_vals = qs.get("src") or qs.get("url") or []
        if not src_vals:
            m = re.search(r"[?&](?:src|url)=([^&#]+)", s, flags=re.I)
            src_vals = [urllib.parse.unquote(m.group(1))] if m else []
        if not src_vals:
            break
        s = str(src_vals[0]).strip()
    if "%3a%2f%2f" in s.lower()[:16]:
        s = urllib.parse.unquote(s)
    return s


def _get_db(store: Any) -> ReaderDB:
    """Return the ReaderDB instance and perform idempotent first-time setup."""
    root = getattr(store, "root", None)
    db = get_reader_db(root) if root is not None else get_reader_db(store)
    key = str(root or id(db))
    if key not in _INIT_DONE:
        migration_clean = True
        if root is not None:
            try:
                mig_res = migrate_v07_reader_data(root, db)
                if isinstance(mig_res, dict) and mig_res.get("failed_books"):
                    migration_clean = False
                    logger.warning(
                        "Reader v0.7 migration completed with %d failed book(s); will allow retry.",
                        len(mig_res["failed_books"]),
                    )
            except Exception as exc:  # noqa: BLE001
                migration_clean = False
                logger.warning("Reader v0.7 migration failed (will retry later): %s", exc)
        try:
            seed_demo_sources_if_empty(db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to seed demo book sources: %s", exc)
        if migration_clean:
            _INIT_DONE.add(key)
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


def _clean_source_base_url(raw_url: str) -> str:
    """Strip Legado comment suffixes (`#...`) and normalize schemeless domain names to https://."""
    s = str(raw_url or "").strip()
    if not s:
        return ""
    s = s.split("#", 1)[0].strip()
    if not s:
        return ""
    if re.match(r"^https?://", s, flags=re.I):
        return s
    # Bare domain like `novel.html5.qq.com` or `www.example.com/`
    host_part = s.split("/", 1)[0]
    if "." in host_part and " " not in host_part and re.match(r"^[A-Za-z0-9._:-]+$", host_part):
        return "https://" + s
    return ""


def _extract_origin_from_rule_url(raw_rule: Any) -> str:
    text = str(raw_rule or "").strip()
    if not text:
        return ""
    m = re.search(r"https?://[A-Za-z0-9._:-]+", text, flags=re.I)
    return m.group(0) if m else ""


def resolve_source_login_url(source_obj: dict[str, Any] | None, fallback_source_url: str = "") -> tuple[str, bool]:
    """Resolve the best interactive login URL for a book source.

    Returns (url, is_explicit_login_url):
    - Uses `loginUrl` when it is a real HTTP(S) URL, JSON `{"url": "..."}`, or relative path `/login...`.
    - Ignores placeholder JSON (`{"url": "null"}`) and JS login scripts (`function ...` / `var ...`).
    - Falls back to cleaned `bookSourceUrl`, or origin extracted from `searchUrl`/`exploreUrl`.
    """
    src = source_obj if isinstance(source_obj, dict) else {}
    base_url = _clean_source_base_url(str(src.get("bookSourceUrl") or fallback_source_url or ""))
    if not base_url:
        base_url = _extract_origin_from_rule_url(src.get("searchUrl")) or _extract_origin_from_rule_url(src.get("exploreUrl"))

    raw_login = str(src.get("loginUrl") or "").strip()
    if raw_login:
        cand = raw_login
        if cand.startswith("{") and cand.endswith("}"):
            try:
                obj = json.loads(cand)
                if isinstance(obj, dict):
                    cand = str(obj.get("url") or "").strip()
            except Exception:
                cand = ""
        low = cand.lower()
        # Reject null placeholders, multi-line JS snippets, and non-URL code
        looks_like_js = (
            "\n" in cand
            or "\r" in cand
            or ";" in cand.split("?", 1)[0]
            or any(tok in low for tok in ("function ", "var ", "let ", "const ", "java.", "source."))
        )
        if cand and low not in ("null", "none", "undefined", "about:blank") and not looks_like_js:
            if re.match(r"^https?://", cand, flags=re.I):
                return (cand, True)
            if cand.startswith("/") and base_url:
                return (urllib.parse.urljoin(base_url, cand), True)
    return (base_url, False)


def _extract_source_user_agent(source_obj: dict[str, Any] | None) -> str:
    if not isinstance(source_obj, dict):
        return ""
    h = source_obj.get("header")
    if isinstance(h, dict):
        for k, v in h.items():
            if str(k).lower() == "user-agent" and str(v or "").strip():
                return str(v).strip()
        return ""
    hs = str(h or "").strip()
    if not hs or hs.startswith(("@js:", "<js>")):
        return ""
    if hs.startswith("{"):
        try:
            obj = json.loads(hs)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if str(k).lower() == "user-agent" and str(v or "").strip():
                        return str(v).strip()
        except Exception:
            return ""
        return ""
    return hs if "Mozilla/" in hs else ""


def _serialize_source_row(row: dict[str, Any], include_raw: bool = False) -> dict[str, Any]:
    raw_obj = _row_to_source_obj(row)
    login_url, has_explicit_login = resolve_source_login_url(raw_obj, str(row.get("source_url") or ""))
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
        "login_url": login_url,
        "has_login_url": bool(has_explicit_login),
    }
    if include_raw:
        item["raw"] = raw_obj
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


def _norm_exact_title(text: Any) -> str:
    s = str(text or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"[\s\u3000《》<>「」『』【】\[\]()（）:：·\-—_]+", "", s)
    return s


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


def _normalize_source_entry(s: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
    su = str(s.get("source_url") or s.get("sourceUrl") or s.get("origin") or fallback.get("source_url") or fallback.get("sourceUrl") or "").strip()
    bu = str(s.get("book_url") or s.get("bookUrl") or fallback.get("book_url") or fallback.get("bookUrl") or "").strip()
    w = s.get("source_weight")
    if w is None:
        w = fallback.get("source_weight", 0)
    return {
        "source_url": su,
        "source_name": s.get("source_name") or s.get("sourceName") or s.get("originName") or fallback.get("source_name") or fallback.get("sourceName") or "",
        "book_url": bu,
        "latest_chapter": s.get("latest_chapter") or s.get("lastChapter") or s.get("latestChapter") or "",
        "word_count": s.get("word_count") or s.get("wordCount") or fallback.get("word_count") or fallback.get("wordCount") or "",
        "cover_url": s.get("cover_url") or s.get("coverUrl") or fallback.get("cover_url") or fallback.get("coverUrl") or "",
        "source_weight": _parse_int(w, 0),
        "source_host": SourceCookieJar._extract_domain(bu) or SourceCookieJar._extract_domain(su),
    }


def _flatten_search_results(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("book_name") or "").strip()
        raw_author = str(item.get("author") or "").strip()
        author = clean_author_display(raw_author) or raw_author
        raw_sub = item.get("sources") if isinstance(item.get("sources"), list) and item.get("sources") else [item]
        for s in raw_sub:
            if not isinstance(s, dict):
                continue
            se = _normalize_source_entry(s, item)
            if not se["book_url"]:
                continue
            out.append({
                "name": name,
                "author": author,
                "intro": item.get("intro") or "",
                "kind": item.get("kind") or "",
                "source_url": se["source_url"],
                "source_name": se["source_name"],
                "book_url": se["book_url"],
                "latest_chapter": se["latest_chapter"],
                "word_count": se["word_count"],
                "cover_url": se["cover_url"],
                "source_weight": se["source_weight"],
                "source_host": se["source_host"],
            })
    return out


def _search_relevance_score(name: str, author: str, keyword: str, source_count: int = 1, has_cover: bool = False, has_latest: bool = False) -> tuple[int, int, int, int]:
    kw_key = _norm_exact_title(keyword)
    name_key = _norm_exact_title(name)
    author_key = _norm_exact_title(author)
    score = 0
    if kw_key:
        if name_key == kw_key:
            score += 10000
        elif name_key.startswith(kw_key):
            score += 6500 - min(500, len(name_key) * 6)
        elif kw_key in name_key:
            score += 4500 - min(800, (len(name_key) - len(kw_key)) * 12)
        elif name_key and name_key in kw_key and len(name_key) >= 2:
            score += 2200
        if author_key == kw_key:
            score += 3600
        elif kw_key in author_key:
            score += 2000
        if score == 0:
            # Character overlap fallback for partial matches; unrelated spam stays near 0
            kw_chars = set(kw_key)
            if kw_chars:
                hit_n = sum(1 for c in kw_chars if c in name_key)
                hit_a = sum(1 for c in kw_chars if c in author_key)
                ratio = max(hit_n, hit_a) / float(len(kw_chars))
                if ratio >= 0.5:
                    score += int(ratio * 900)
    # Relevant books get boosted by multi-source agreement; unrelated books stay at bottom
    src_bonus = min(max(1, int(source_count)), 25) * (80 if score > 0 else 5)
    meta_bonus = (20 if has_cover else 0) + (20 if has_latest else 0)
    return (score + src_bonus + meta_bonus, score, int(source_count), -len(name_key or name))


def _aggregate_search_results(items: list[dict[str, Any]], keyword: str = "") -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("book_name") or "").strip()
        raw_author = str(item.get("author") or "").strip()
        author = clean_author_display(raw_author) or raw_author
        key = normalize_book_key(name, author)
        if not key:
            key = f"{name}::{author}".lower()
        raw_sub = item.get("sources") if isinstance(item.get("sources"), list) and item.get("sources") else [item]
        src_entries = [
            se for se in (_normalize_source_entry(s, item) for s in raw_sub if isinstance(s, dict))
            if se.get("book_url")
        ]
        if not src_entries:
            continue
        first_src = src_entries[0]
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = {
                "book_key": key,
                "name": name,
                "author": author,
                "intro": item.get("intro") or "",
                "cover_url": first_src["cover_url"],
                "kind": item.get("kind") or "",
                "latest_chapter": first_src["latest_chapter"],
                "word_count": first_src["word_count"],
                "source_count": len(src_entries),
                "sources": src_entries,
            }
        else:
            if not entry.get("cover_url") and first_src["cover_url"]:
                entry["cover_url"] = first_src["cover_url"]
            if not entry.get("intro") and item.get("intro"):
                entry["intro"] = item.get("intro")
            existing_pairs = {(x.get("source_url"), x.get("book_url")) for x in entry["sources"]}
            for se in src_entries:
                pair = (se.get("source_url"), se.get("book_url"))
                if pair not in existing_pairs:
                    entry["sources"].append(se)
                    existing_pairs.add(pair)
            entry["source_count"] = len(entry["sources"])
    out = list(grouped.values())
    for e in out:
        e["sources"].sort(
            key=lambda s: (
                int(s.get("source_weight") or 0),
                1 if str(s.get("latest_chapter") or "").strip() else 0,
            ),
            reverse=True,
        )
    if keyword:
        out.sort(
            key=lambda e: _search_relevance_score(
                str(e.get("name") or ""),
                str(e.get("author") or ""),
                keyword,
                int(e.get("source_count") or 1),
                bool(e.get("cover_url")),
                bool(e.get("latest_chapter")),
            ),
            reverse=True,
        )
    return out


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

    if path == "/api/legado/sources/cookie":
        source_url = _get_query_param(qs, "source_url").strip()
        if not source_url:
            return _send_json(handler, {"ok": False, "error": "missing source_url"}, status=400)
        db = _get_db(store)
        row = _get_source_row(db, source_url)
        src_obj = _row_to_source_obj(row) if row is not None else {}
        login_url, has_explicit_login = resolve_source_login_url(src_obj, source_url)
        user_agent = _extract_source_user_agent(src_obj)
        jar = SourceCookieJar(db=db, source_url=source_url)
        cookie_str = jar.get_cookie_header(source_url, source_url=source_url)
        if not cookie_str and login_url:
            cookie_str = jar.get_cookie_header(login_url, source_url=source_url)
        if not cookie_str:
            exported = jar.export_dict()
            for k, v in exported.items():
                if k.startswith(f"{source_url}|") and v:
                    cookie_str = "; ".join(f"{ck}={cv}" for ck, cv in v.items())
                    break
        return _send_json(
            handler,
            {
                "ok": True,
                "source_url": source_url,
                "source_name": str((row or {}).get("source_name") or src_obj.get("bookSourceName") or ""),
                "login_url": login_url,
                "has_explicit_login_url": bool(has_explicit_login),
                "user_agent": user_agent,
                "cookie": cookie_str,
                "has_cookie": bool(cookie_str),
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
        elif body.get("raw_text") or body.get("raw_json"):
            raw_val = body.get("raw_text") if body.get("raw_text") is not None and str(body.get("raw_text")).strip() != "" else body.get("raw_json")
            if isinstance(raw_val, (dict, list)):
                parsed_json = raw_val
            else:
                raw_str = _strip_bom(str(raw_val))
                if len(raw_str.encode("utf-8", errors="ignore")) > MAX_IMPORT_TEXT_BYTES:
                    return _send_json(
                        handler,
                        {"ok": False, "error": f"书源文本过大，单次最多支持 {MAX_IMPORT_TEXT_BYTES // (1024 * 1024)} MB"},
                        status=400,
                    )
                try:
                    parsed_json = json.loads(raw_str)
                except json.JSONDecodeError as exc:
                    return _send_json(handler, {"ok": False, "error": f"invalid JSON: {exc}"}, status=400)
            raw_sources = [parsed_json] if isinstance(parsed_json, dict) else (parsed_json if isinstance(parsed_json, list) else [])
        elif body.get("url"):
            url = _unwrap_legado_deeplink(str(body["url"]))
            if not re.match(r"^https?://", url, flags=re.I):
                return _send_json(handler, {"ok": False, "error": f"无法识别的书源链接：{url[:120]}"}, status=400)
            try:
                resp = fetch_url(
                    AnalyzeUrl(url),
                    timeout=IMPORT_FETCH_TIMEOUT_SEC,
                    max_bytes=MAX_IMPORT_TEXT_BYTES,
                    max_decompressed_bytes=MAX_IMPORT_TEXT_BYTES,
                )
                text = _strip_bom(resp.text if hasattr(resp, "text") else str(resp))
                if len(text.encode("utf-8", errors="ignore")) > MAX_IMPORT_TEXT_BYTES:
                    return _send_json(
                        handler,
                        {"ok": False, "error": f"远程书源体积过大，单次最多支持 {MAX_IMPORT_TEXT_BYTES // (1024 * 1024)} MB"},
                        status=400,
                    )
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
                {"ok": False, "error": "provide sources, raw_text, raw_json, or url"},
                status=400,
            )

        if len(raw_sources) > MAX_IMPORT_SOURCES:
            return _send_json(
                handler,
                {
                    "ok": False,
                    "error": f"单次导入书源条数超出上限（{len(raw_sources)} > {MAX_IMPORT_SOURCES}），请分批导入",
                },
                status=400,
            )

        imported = 0
        updated = 0
        skipped = 0
        counts = {"green": 0, "yellow": 0, "red": 0}
        items: list[dict[str, Any]] = []

        with db.transaction():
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
        delete_all = _parse_bool(body.get("all"), False)
        urls = _collect_source_urls(body)
        if not delete_all and not urls:
            return _send_json(handler, {"ok": False, "error": "missing source_url or source_urls"}, status=400)

        ts = now_ms()
        deleted_count = 0
        if delete_all:
            cur = db.execute(
                "UPDATE book_sources SET deleted_at = ?, updated_at = ? WHERE deleted_at IS NULL",
                (ts, ts),
            )
            deleted_count = getattr(cur, "rowcount", 0) or 0
        else:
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

        return _send_json(handler, {"ok": True, "deleted": deleted_count, "source_urls": urls, "all": delete_all})

    if path == "/api/legado/sources/batch":
        db = _get_db(store)
        action = str(body.get("action") or "").strip().lower()
        if action not in {"delete", "enable", "disable", "set_group"}:
            return _send_json(handler, {"ok": False, "error": f"invalid action: {action}"}, status=400)
        scope = str(body.get("scope") or "").strip().lower()
        urls = _collect_source_urls(body)
        ts = now_ms()

        where_parts = ["deleted_at IS NULL"]
        params: list[Any] = []
        if urls:
            placeholders = ",".join("?" for _ in urls)
            where_parts.append(f"source_url IN ({placeholders})")
            params.extend(urls)
        elif scope == "all":
            pass
        elif scope == "disabled":
            where_parts.append("enabled = 0")
        elif scope == "enabled":
            where_parts.append("enabled = 1")
        elif scope in {"red", "yellow", "green"}:
            where_parts.append("health_level = ?")
            params.append(scope)
        elif scope == "group":
            grp = str(body.get("group") or "").strip()
            if not grp:
                return _send_json(handler, {"ok": False, "error": "missing group for scope=group"}, status=400)
            where_parts.append("source_group LIKE ?")
            params.append(f"%{grp}%")
        elif scope == "filter":
            hl = str(body.get("health") or "").strip().lower()
            if hl in {"green", "yellow", "red"}:
                where_parts.append("health_level = ?")
                params.append(hl)
            if "enabled_filter" in body and body["enabled_filter"] not in ("", None):
                where_parts.append("enabled = ?")
                params.append(1 if _parse_bool(body["enabled_filter"]) else 0)
            grp = str(body.get("group") or "").strip()
            if grp:
                where_parts.append("source_group LIKE ?")
                params.append(f"%{grp}%")
            q = str(body.get("q") or "").strip()
            if q:
                where_parts.append("(source_name LIKE ? OR source_url LIKE ? OR source_group LIKE ?)")
                like_q = f"%{q}%"
                params.extend([like_q, like_q, like_q])
        else:
            return _send_json(handler, {"ok": False, "error": "missing source_urls or valid scope"}, status=400)

        where_sql = " AND ".join(where_parts)
        if action == "delete":
            cur = db.execute(f"UPDATE book_sources SET deleted_at = ?, updated_at = ? WHERE {where_sql}", tuple([ts, ts] + params))
        elif action == "enable":
            cur = db.execute(f"UPDATE book_sources SET enabled = 1, updated_at = ? WHERE {where_sql}", tuple([ts] + params))
        elif action == "disable":
            cur = db.execute(f"UPDATE book_sources SET enabled = 0, updated_at = ? WHERE {where_sql}", tuple([ts] + params))
        else:
            new_group = str(body.get("new_group") or "").strip()
            cur = db.execute(f"UPDATE book_sources SET source_group = ?, updated_at = ? WHERE {where_sql}", tuple([new_group, ts] + params))
        affected = getattr(cur, "rowcount", 0) or 0
        try:
            db.commit()
        except Exception:
            pass
        rem = db.execute("SELECT COUNT(*) AS cnt FROM book_sources WHERE deleted_at IS NULL").fetchone()
        return _send_json(
            handler,
            {"ok": True, "action": action, "affected": affected, "remaining": int(rem["cnt"] if rem else 0)},
        )

    if path == "/api/legado/sources/check_alive":
        db = _get_db(store)
        keyword = str(body.get("keyword") or "斗破苍穹").strip() or "斗破苍穹"
        limit = max(1, min(500, _parse_int(body.get("limit"), 60)))
        offset = max(0, _parse_int(body.get("offset"), 0))
        max_workers = max(1, min(24, _parse_int(body.get("max_workers"), 18)))
        timeout_sec = max(3.0, min(30.0, _parse_float(body.get("timeout_sec"), 12.0)))
        per_source_timeout = max(2.0, min(10.0, _parse_float(body.get("per_source_timeout"), 4.5)))
        disable_dead = _parse_bool(body.get("disable_dead"), False)
        delete_dead = _parse_bool(body.get("delete_dead"), False)
        urls = _collect_source_urls(body)

        if urls:
            target_rows = [r for u in urls if (r := _get_source_row(db, u)) is not None]
        else:
            rows = db.execute(
                """
                SELECT * FROM book_sources
                WHERE deleted_at IS NULL AND enabled = 1
                ORDER BY weight DESC,
                         CASE health_level WHEN 'green' THEN 0 WHEN 'yellow' THEN 1 ELSE 2 END ASC,
                         custom_order ASC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
            target_rows = [_row_to_dict(r) for r in rows]

        sources_objs = [_row_to_source_obj(r) for r in target_rows]
        cookie_snapshot = SourceCookieJar.from_db_snapshot(db)
        engine = LegadoEngine(db=db, cookie_jar=cookie_snapshot)
        stats: dict[str, Any] = {}
        engine.search_multi_sources(
            sources_objs,
            keyword,
            max_workers=max_workers,
            timeout_sec=timeout_sec,
            per_source_timeout=per_source_timeout,
            max_results=0,
            stats_out=stats,
        )
        hit_urls = list(dict.fromkeys(stats.get("hit_sources") or []))
        hit_set = set(hit_urls)
        failed_raw = list(dict.fromkeys(stats.get("failed_sources") or []))
        timed_out_raw = list(dict.fromkeys(stats.get("timed_out_sources") or []))
        timed_out_set = set(timed_out_raw)
        checked_all_urls = [str(r.get("source_url") or "") for r in target_rows if r.get("source_url")]
        # Only sources that actually completed and failed/returned empty are confirmed dead.
        # Sources not polled or cut off by overall timeout stay untouched (marked as skipped).
        dead_urls = [u for u in failed_raw if u and u not in hit_set and u not in timed_out_set]
        dead_set = set(dead_urls)
        skipped_urls = [u for u in checked_all_urls if u not in hit_set and u not in dead_set]
        ts = now_ms()
        with db.transaction() as conn:
            for u in hit_urls:
                conn.execute(
                    "UPDATE book_sources SET weight = MIN(200, MAX(weight, 100) + 15), enabled = 1, updated_at = ? WHERE source_url = ?",
                    (ts, u),
                )
            if delete_dead and dead_urls:
                for u in dead_urls:
                    conn.execute(
                        "UPDATE book_sources SET deleted_at = ?, updated_at = ? WHERE source_url = ? AND deleted_at IS NULL",
                        (ts, ts, u),
                    )
            elif disable_dead and dead_urls:
                for u in dead_urls:
                    conn.execute(
                        "UPDATE book_sources SET enabled = 0, updated_at = ? WHERE source_url = ?",
                        (ts, u),
                    )
        return _send_json(
            handler,
            {
                "ok": True,
                "keyword": keyword,
                "tested": len(hit_urls) + len(dead_urls),
                "submitted": len(target_rows),
                "alive_count": len(hit_urls),
                "dead_count": len(dead_urls),
                "skipped_count": len(skipped_urls),
                "skipped_urls": skipped_urls,
                "timed_out": bool(stats.get("timed_out")),
                "alive_urls": hit_urls,
                "disabled_dead": len(dead_urls) if (disable_dead and not delete_dead) else 0,
                "deleted_dead": len(dead_urls) if delete_dead else 0,
                "next_offset": offset + len(target_rows),
            },
        )

    if path == "/api/legado/sources/cookie":
        if hasattr(handler, "_is_loopback_client") and not handler._is_loopback_client():
            return _send_json(handler, {"ok": False, "error": "Forbidden: loopback only"}, status=403)
        source_url = str(body.get("source_url") or "").strip()
        if not source_url:
            return _send_json(handler, {"ok": False, "error": "missing source_url"}, status=400)
        target_url = str(body.get("target_url") or source_url).strip() or source_url
        cookie_str = str(body.get("cookie") or "").strip()
        db = _get_db(store)
        row = _get_source_row(db, source_url)
        src_obj = _row_to_source_obj(row) if row is not None else {}
        login_url, _ = resolve_source_login_url(src_obj, source_url)
        jar = SourceCookieJar(db=db, source_url=source_url)
        if cookie_str:
            save_targets: list[str] = []
            for cand_u in (target_url, source_url, login_url):
                dom = SourceCookieJar._extract_domain(cand_u)
                if dom and cand_u not in save_targets:
                    save_targets.append(cand_u)
            for tu in save_targets:
                jar.set_cookie_string(tu, cookie_str, source_url=source_url)
        else:
            jar.remove_cookie(target_url, source_url=source_url)
        saved = jar.get_cookie_header(target_url, source_url=source_url) or jar.get_cookie_header(source_url, source_url=source_url)
        return _send_json(
            handler,
            {
                "ok": True,
                "source_url": source_url,
                "cookie": saved,
                "has_cookie": bool(saved),
            },
        )

    if path == "/api/legado/sources/optimize":
        db = _get_db(store)
        reinspect = _parse_bool(body.get("reinspect"), True)
        disable_red = _parse_bool(body.get("disable_red"), True)
        reenable_upgraded = _parse_bool(body.get("reenable_upgraded"), True)
        delete_non_text = _parse_bool(body.get("delete_non_text"), False)
        disable_yellow = _parse_bool(body.get("disable_yellow"), False)

        rows = db.execute(
            "SELECT * FROM book_sources WHERE deleted_at IS NULL"
        ).fetchall()

        before = {"green": 0, "yellow": 0, "red": 0}
        after = {"green": 0, "yellow": 0, "red": 0}
        upgraded_to_green = 0
        upgraded_from_red = 0
        disabled_red = 0
        disabled_yellow = 0
        deleted_non_text = 0
        updated_rows = 0
        ts = now_ms()

        with db.transaction() as conn:
            for r in rows:
                row = _row_to_dict(r)
                old_hl = str(row.get("health_level") or "green").lower()
                if old_hl in before:
                    before[old_hl] += 1

                source_url = str(row.get("source_url") or "")
                btype = _parse_int(row.get("book_source_type"), 0)
                if delete_non_text and btype != 0:
                    conn.execute(
                        "UPDATE book_sources SET deleted_at = ?, updated_at = ? WHERE source_url = ?",
                        (ts, ts, source_url),
                    )
                    deleted_non_text += 1
                    continue

                new_hl = old_hl
                new_note = str(row.get("health_note") or "")
                new_enabled = 1 if row.get("enabled") else 0

                if reinspect:
                    src = _row_to_source_obj(row)
                    report = inspect_book_source(src) or {}
                    new_hl = str(report.get("level") or "green").lower()
                    if new_hl not in {"green", "yellow", "red"}:
                        new_hl = "yellow"
                    reasons = report.get("reasons") or []
                    new_note = str(report.get("note") or "; ".join(str(x) for x in reasons if x))
                    if old_hl != "green" and new_hl == "green":
                        upgraded_to_green += 1
                    if old_hl == "red" and new_hl != "red":
                        upgraded_from_red += 1
                        if reenable_upgraded:
                            new_enabled = 1

                if disable_red and new_hl == "red" and new_enabled != 0:
                    new_enabled = 0
                    disabled_red += 1
                if disable_yellow and new_hl == "yellow" and new_enabled != 0:
                    new_enabled = 0
                    disabled_yellow += 1

                if new_hl in after:
                    after[new_hl] += 1

                if (
                    new_hl != old_hl
                    or new_note != str(row.get("health_note") or "")
                    or new_enabled != (1 if row.get("enabled") else 0)
                ):
                    conn.execute(
                        """
                        UPDATE book_sources
                        SET health_level = ?, health_note = ?, enabled = ?, updated_at = ?
                        WHERE source_url = ?
                        """,
                        (new_hl, new_note, new_enabled, ts, source_url),
                    )
                    updated_rows += 1

        return _send_json(
            handler,
            {
                "ok": True,
                "before": before,
                "after": after,
                "updated_rows": updated_rows,
                "upgraded_to_green": upgraded_to_green,
                "upgraded_from_red": upgraded_from_red,
                "disabled_red": disabled_red,
                "disabled_yellow": disabled_yellow,
                "deleted_non_text": deleted_non_text,
            },
        )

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

    if path == "/api/legado/search_stream":
        from concurrent.futures import ThreadPoolExecutor, as_completed

        keyword = str(body.get("keyword") or "").strip()
        if not keyword:
            return _send_json(handler, {"ok": False, "error": "missing keyword"}, status=400)
        page = max(1, _parse_int(body.get("page"), 1))
        worker_cap = 20 if _is_android_env() else 40
        max_workers = max(1, min(worker_cap, _parse_int(body.get("max_workers"), 18 if _is_android_env() else 28)))
        per_source_timeout = max(2.0, min(15.0, _parse_float(body.get("per_source_timeout"), 4.0)))
        max_sources = max(1, min(500, _parse_int(body.get("max_sources"), 120)))
        source_offset = max(0, _parse_int(body.get("source_offset"), 0))
        group_filter = str(body.get("group") or "").strip()
        exact_name = str(body.get("exact_name") or "").strip()
        exact_author = str(body.get("exact_author") or "").strip()
        aggregate = _parse_bool(body.get("aggregate"), True)

        db = _get_db(store)
        urls = _collect_source_urls(body)
        target_rows: list[dict[str, Any]] = []
        total_enabled_sources = 0
        if urls:
            for u in urls:
                r = _get_source_row(db, u)
                if r is not None:
                    target_rows.append(r)
            total_enabled_sources = len(target_rows)
        else:
            where = "deleted_at IS NULL AND enabled = 1 AND raw_json LIKE '%\"searchUrl\"%'"
            q_params: list[Any] = []
            if group_filter:
                where += " AND source_group LIKE ?"
                q_params.append(f"%{group_filter}%")
            elif not _parse_bool(body.get("include_non_novel"), False):
                where += (
                    " AND COALESCE(book_source_type, 0) = 0"
                    " AND COALESCE(source_group, '') NOT LIKE '%漫画%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%影视%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%游戏%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%听书%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%特殊%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%词典%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%百度知道%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%百度图片%'"
                )
            cnt_row = db.execute(f"SELECT COUNT(*) AS cnt FROM book_sources WHERE {where}", tuple(q_params)).fetchone()
            total_enabled_sources = int(cnt_row["cnt"] if cnt_row else 0)
            rows = db.execute(
                f"""
                SELECT * FROM book_sources
                WHERE {where}
                ORDER BY weight DESC,
                         CASE health_level WHEN 'green' THEN 0 WHEN 'yellow' THEN 1 ELSE 2 END ASC,
                         custom_order ASC,
                         source_name ASC
                LIMIT ? OFFSET ?
                """,
                tuple(q_params + [max_sources, source_offset]),
            ).fetchall()
            target_rows = [_row_to_dict(r) for r in rows]

        sources_objs = [_row_to_source_obj(r) for r in target_rows]
        source_weights = {str(r.get("source_url") or ""): _parse_int(r.get("weight"), 0) for r in target_rows}
        exact_key = _norm_exact_title(exact_name)
        exact_author_key = _norm_exact_title(exact_author)
        next_offset = source_offset + len(target_rows)
        has_more = (not urls) and (next_offset < total_enabled_sources)

        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache, no-transform")
        handler.send_header("Connection", "close")
        handler.send_header("X-Accel-Buffering", "no")
        handler.end_headers()

        def _sse_send(payload: dict[str, Any]) -> bool:
            try:
                raw = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                handler.wfile.write(raw)
                handler.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return False

        if not _sse_send({
            "type": "start",
            "keyword": keyword,
            "total": len(sources_objs),
            "scanned_sources": len(target_rows),
            "total_enabled_sources": total_enabled_sources,
            "next_offset": next_offset,
            "has_more_sources": has_more,
        }):
            return True

        # Load persisted cookies ONCE on the request thread so search worker threads touch ZERO SQLite connections.
        cookie_snapshot = SourceCookieJar.from_db_snapshot(db)
        engine = LegadoEngine(db=db, cookie_jar=cookie_snapshot)
        cancel_event = threading.Event()
        hit_urls: list[str] = []
        err_urls: list[str] = []
        checked = 0
        stopped = False

        def _run_one(src: dict[str, Any]) -> list[dict[str, Any]]:
            if cancel_event.is_set():
                return []
            try:
                return engine.search_books(
                    src,
                    keyword,
                    page=page,
                    timeout=per_source_timeout,
                    is_search=True,
                    cancel_event=cancel_event,
                )
            except TypeError:
                return engine.search_books(src, keyword)

        if sources_objs:
            workers = max(1, min(max_workers, len(sources_objs)))
            pool = ThreadPoolExecutor(max_workers=workers)
            try:
                fmap = {pool.submit(_run_one, src): src for src in sources_objs}
                for fut in as_completed(fmap):
                    if cancel_event.is_set():
                        stopped = True
                        break
                    src = fmap[fut]
                    s_url = str(src.get("bookSourceUrl") or "")
                    s_name = str(src.get("bookSourceName") or s_url)
                    s_weight = source_weights.get(s_url, 0)
                    checked += 1
                    err_msg = ""
                    res_list: list[dict[str, Any]] = []
                    try:
                        raw_res = fut.result(timeout=0.5)
                        if isinstance(raw_res, list):
                            for it in raw_res:
                                if isinstance(it, dict):
                                    it.setdefault("source_weight", s_weight)
                                    res_list.append(it)
                    except Exception as exc:
                        err_msg = str(exc)[:180]
                        if s_url:
                            err_urls.append(s_url)

                    if exact_key and res_list:
                        res_list = [it for it in res_list if _norm_exact_title(it.get("name") or it.get("title")) == exact_key]
                        if exact_author_key:
                            res_list.sort(
                                key=lambda it: (
                                    0 if _norm_exact_title(it.get("author")) == exact_author_key else 1,
                                    0 if str(it.get("latest_chapter") or it.get("latestChapter") or "").strip() else 1,
                                )
                            )

                    if res_list and s_url:
                        hit_urls.append(s_url)
                    out_books = (_aggregate_search_results(res_list, keyword=keyword) if aggregate else _flatten_search_results(res_list)) if res_list else []
                    ok_write = _sse_send({
                        "type": "result",
                        "source_url": s_url,
                        "source_name": s_name,
                        "checked": checked,
                        "total": len(sources_objs),
                        "hit": bool(out_books),
                        "books": out_books,
                        "error": err_msg,
                    })
                    if not ok_write:
                        stopped = True
                        cancel_event.set()
                        break
                if stopped:
                    for f in fmap:
                        if not f.done():
                            f.cancel()
            finally:
                cancel_event.set()
                pool.shutdown(wait=False, cancel_futures=True)

        hit_uniq = list(dict.fromkeys(hit_urls))
        err_uniq = list(dict.fromkeys(u for u in err_urls if u and u not in hit_uniq))
        if hit_uniq or err_uniq:
            try:
                ts = now_ms()
                with db.transaction() as conn:
                    for u in hit_uniq:
                        conn.execute(
                            "UPDATE book_sources SET weight = MIN(200, MAX(weight, 100) + 10), updated_at = ? WHERE source_url = ?",
                            (ts, u),
                        )
                    for u in err_uniq:
                        conn.execute(
                            "UPDATE book_sources SET weight = MAX(-50, weight - 5), updated_at = ? WHERE source_url = ?",
                            (ts, u),
                        )
            except Exception:
                pass

        if not stopped:
            _sse_send({
                "type": "done",
                "keyword": keyword,
                "checked_sources": checked,
                "scanned_sources": len(target_rows),
                "hit_sources_count": len(hit_uniq),
                "total_enabled_sources": total_enabled_sources,
                "next_offset": next_offset,
                "has_more_sources": has_more,
                "stopped": False,
            })
        return True

    if path == "/api/legado/search":
        keyword = str(body.get("keyword") or "").strip()
        if not keyword:
            return _send_json(handler, {"ok": False, "error": "missing keyword"}, status=400)
        page = max(1, _parse_int(body.get("page"), 1))
        max_workers = max(1, min(40, _parse_int(body.get("max_workers"), 28)))
        timeout_sec = max(2.0, min(60.0, _parse_float(body.get("timeout_sec"), 8.0)))
        per_source_timeout = max(2.0, min(15.0, _parse_float(body.get("per_source_timeout"), 3.8)))
        max_sources = max(1, min(500, _parse_int(body.get("max_sources"), 80)))
        source_offset = max(0, _parse_int(body.get("source_offset"), 0))
        group_filter = str(body.get("group") or "").strip()
        exact_name = str(body.get("exact_name") or "").strip()
        exact_author = str(body.get("exact_author") or "").strip()
        aggregate = _parse_bool(body.get("aggregate"), True)

        db = _get_db(store)
        urls = _collect_source_urls(body)
        target_rows: list[dict[str, Any]] = []
        total_enabled_sources = 0
        if urls:
            for u in urls:
                r = _get_source_row(db, u)
                if r is not None:
                    target_rows.append(r)
            total_enabled_sources = len(target_rows)
        else:
            where = "deleted_at IS NULL AND enabled = 1 AND raw_json LIKE '%\"searchUrl\"%'"
            q_params: list[Any] = []
            if group_filter:
                where += " AND source_group LIKE ?"
                q_params.append(f"%{group_filter}%")
            elif not _parse_bool(body.get("include_non_novel"), False):
                where += (
                    " AND COALESCE(book_source_type, 0) = 0"
                    " AND COALESCE(source_group, '') NOT LIKE '%漫画%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%影视%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%游戏%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%听书%'"
                    " AND COALESCE(source_group, '') NOT LIKE '%特殊%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%词典%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%百度知道%'"
                    " AND COALESCE(source_name, '') NOT LIKE '%百度图片%'"
                )
            cnt_row = db.execute(f"SELECT COUNT(*) AS cnt FROM book_sources WHERE {where}", tuple(q_params)).fetchone()
            total_enabled_sources = int(cnt_row["cnt"] if cnt_row else 0)
            rows = db.execute(
                f"""
                SELECT * FROM book_sources
                WHERE {where}
                ORDER BY weight DESC,
                         CASE health_level WHEN 'green' THEN 0 WHEN 'yellow' THEN 1 ELSE 2 END ASC,
                         custom_order ASC,
                         source_name ASC
                LIMIT ? OFFSET ?
                """,
                tuple(q_params + [max_sources, source_offset]),
            ).fetchall()
            target_rows = [_row_to_dict(r) for r in rows]

        sources_objs = [_row_to_source_obj(r) for r in target_rows]
        cookie_snapshot = SourceCookieJar.from_db_snapshot(db)
        engine = LegadoEngine(db=db, cookie_jar=cookie_snapshot)
        search_stats: dict[str, Any] = {}

        try:
            if len(sources_objs) == 1:
                raw_results = engine.search_books(sources_objs[0], keyword, page=page, timeout=min(timeout_sec, 12.0))
                search_stats["submitted"] = 1
                search_stats["checked"] = 1
                search_stats["hit_sources"] = [sources_objs[0].get("bookSourceUrl", "")] if raw_results else []
            elif sources_objs:
                raw_results = engine.search_multi_sources(
                    sources_objs,
                    keyword,
                    max_workers=max_workers,
                    timeout_sec=timeout_sec,
                    per_source_timeout=per_source_timeout,
                    page=page,
                    stats_out=search_stats,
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
        exact_key = _norm_exact_title(exact_name)
        if exact_key:
            results_list = [
                it for it in results_list
                if isinstance(it, dict) and _norm_exact_title(it.get("name") or it.get("title")) == exact_key
            ]
            exact_author_key = _norm_exact_title(exact_author)
            if exact_author_key:
                results_list.sort(
                    key=lambda it: (
                        0 if _norm_exact_title(it.get("author")) == exact_author_key else 1,
                        0 if str(it.get("latest_chapter") or it.get("latestChapter") or "").strip() else 1,
                    )
                )

        # Auto-boost weight of live sources that returned valid hits and gently demote
        # broken/errored sources so subsequent searches hit fast live sources in Batch 1!
        if exact_key:
            hit_urls = list(dict.fromkeys(
                str(it.get("origin") or it.get("source_url") or "").strip()
                for it in results_list
                if isinstance(it, dict) and (it.get("origin") or it.get("source_url"))
            ))
        else:
            hit_urls = list(dict.fromkeys(u for u in (search_stats.get("hit_sources") or []) if u))
        err_urls = list(dict.fromkeys(
            u for u in (search_stats.get("error_sources") or [])
            if u and u not in hit_urls
        ))
        if hit_urls or err_urls:
            try:
                ts = now_ms()
                with db.transaction() as conn:
                    for u in hit_urls:
                        conn.execute(
                            "UPDATE book_sources SET weight = MIN(200, MAX(weight, 100) + 10), updated_at = ? WHERE source_url = ?",
                            (ts, u),
                        )
                    for u in err_urls:
                        conn.execute(
                            "UPDATE book_sources SET weight = MAX(-50, weight - 5), updated_at = ? WHERE source_url = ?",
                            (ts, u),
                        )
            except Exception:
                pass

        books = _aggregate_search_results(results_list, keyword=keyword) if aggregate else _flatten_search_results(results_list)
        used_sources = [
            {
                "source_url": r.get("source_url", ""),
                "source_name": r.get("source_name", ""),
            }
            for r in target_rows
        ]
        next_offset = source_offset + len(target_rows)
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
                "scanned_sources": len(target_rows),
                "checked_sources": int(search_stats.get("checked") or len(target_rows)),
                "hit_sources_count": len(hit_urls),
                "total_enabled_sources": total_enabled_sources,
                "next_offset": next_offset,
                "has_more_sources": (not urls) and (next_offset < total_enabled_sources),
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
                chapters = engine.get_toc(src, toc_url, book_ctx=info, max_pages=50)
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
        sw_book_ctx: dict[str, Any] = {
            "name": str(book.get("name") or ""),
            "author": str(book.get("author") or ""),
            "kind": str(body.get("target_kind") or book.get("kind") or ""),
            "bookUrl": target_book_url,
            "tocUrl": target_toc_url,
            "origin": target_source_url,
            "originName": str(src.get("bookSourceName") or src_row.get("source_name") or ""),
        }
        try:
            # Resolve actual toc_url & book_ctx (e.g. book.kind) via get_book_info when switching from search results
            raw_rule_info = src.get("ruleBookInfo") or {}
            if isinstance(raw_rule_info, str):
                try:
                    raw_rule_info = json.loads(raw_rule_info)
                except Exception:
                    raw_rule_info = {}
            should_resolve_info = (not body.get("target_toc_url")) or (target_toc_url == target_book_url) or bool(
                isinstance(raw_rule_info, dict) and str(raw_rule_info.get("tocUrl") or "").strip()
            )
            remaining_toc_urls: list[str] = []
            sw_visited_urls: set[str] = set()
            sw_is_rev = source_toc_is_reverse(src)
            if should_resolve_info:
                try:
                    sw_info = engine.get_book_info(src, target_book_url, book_ctx=sw_book_ctx, timeout=8.0)
                    if isinstance(sw_info, dict):
                        if sw_info.get("kind"):
                            sw_book_ctx["kind"] = str(sw_info["kind"])
                        resolved_tu = str(sw_info.get("tocUrl") or sw_info.get("toc_url") or "").strip()
                        if resolved_tu:
                            target_toc_url = resolved_tu
                            sw_book_ctx["tocUrl"] = resolved_tu
                except Exception:
                    pass
            target_chapters = engine.get_toc(
                src,
                target_toc_url,
                book_ctx=sw_book_ctx,
                max_pages=50 if sw_is_rev else 7,
                timeout=10.0 if sw_is_rev else 8.0,
                remaining_out=remaining_toc_urls,
                visited_out=sw_visited_urls,
            )
        except SSRFError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=403)
        except NetworkFetchError as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=502)
        except Exception as exc:
            return _send_json(handler, {"ok": False, "error": str(exc)}, status=500)

        if not target_chapters:
            return _send_json(
                handler,
                {
                    "ok": False,
                    "error": "目标书源目录为空，已中止换源以保护现有章节",
                },
                status=422,
            )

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
        matched_ch_url = ""
        if 0 <= matched_index < len(target_chapters):
            ch = target_chapters[matched_index]
            matched_title = str(ch.get("title") or ch.get("name") or "")
            matched_ch_url = str(ch.get("url") or ch.get("chapter_url") or "").strip()

        verify_content = _parse_bool(body.get("verify_content"), False)
        prefetched_content = ""
        if verify_content and matched_ch_url:
            try:
                c_res = engine.get_chapter_content(
                    src,
                    matched_ch_url,
                    book_ctx=sw_book_ctx,
                    chapter_title=matched_title,
                    max_pages=4,
                    timeout=6.0,
                    total_timeout=9.0,
                )
                prefetched_content = str((c_res or {}).get("content") or "").strip()
            except Exception as exc:
                return _send_json(
                    handler,
                    {
                        "ok": False,
                        "error": f"目标书源正文拉取失败，已保留原书源：{exc}",
                    },
                    status=422,
                )
            if not prefetched_content:
                return _send_json(
                    handler,
                    {
                        "ok": False,
                        "error": "目标书源该章正文为空，已中止换源以保护当前进度",
                    },
                    status=422,
                )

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

        # Atomically update book metadata and replace chapter list in a single transaction
        with db.transaction() as conn:
            updated_book = db.upsert_book(
                {
                    **book,
                    "book_id": book_id,
                    "origin": target_source_url,
                    "origin_name": str(src.get("bookSourceName") or src_row.get("source_name") or ""),
                    "book_url": target_book_url,
                    "kind": str(sw_book_ctx.get("kind") or book.get("kind") or ""),
                    "total_chapters": len(target_chapters),
                    "latest_chapter_title": str(target_chapters[-1].get("title") or "") if target_chapters else "",
                    "dur_chapter_index": matched_index,
                    "dur_chapter_title": matched_title,
                    "extra_json": json.dumps(extra, ensure_ascii=False),
                }
            )
            conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
            db.upsert_chapters(book_id, normalized_chapters)

        if prefetched_content:
            try:
                db.put_chapter_content(book_id, matched_index, prefetched_content, title=matched_title, enforce_lru=True)
            except Exception:
                pass

        if remaining_toc_urls:
            # Complete remaining paginated TOC pages asynchronously so source switching returns instantly
            _sw_seed = list(target_chapters)
            _sw_rem = list(remaining_toc_urls)
            _sw_vis = set(sw_visited_urls)

            def _bg_finish_switch_toc() -> None:
                try:
                    bg_engine = LegadoEngine(db=db)
                    extra_chs = bg_engine.get_toc(
                        src,
                        "",
                        book_ctx=sw_book_ctx,
                        max_pages=43,
                        timeout=10.0,
                        initial_visited_urls=_sw_vis,
                        initial_pending_urls=_sw_rem,
                        skip_finalize=True,
                    )
                    if extra_chs:
                        full_chs = finalize_toc_chapters(_sw_seed + extra_chs, reverse=sw_is_rev, partial=False)
                        cur_bk = db.get_book(book_id)
                        if full_chs and cur_bk and str(cur_bk.get("origin") or "") == target_source_url:
                            full_norm = [
                                {
                                    "chapter_index": idx,
                                    "title": str(c.get("title") or c.get("name") or f"Chapter {idx + 1}"),
                                    "chapter_url": str(c.get("url") or c.get("chapter_url") or ""),
                                    "is_volume": 1 if c.get("is_volume") else 0,
                                    "update_time": str(c.get("update_time") or ""),
                                }
                                for idx, c in enumerate(full_chs)
                            ]
                            db.upsert_chapters(book_id, full_norm, prune_excess=True)
                            db.upsert_book(
                                {
                                    **cur_bk,
                                    "book_id": book_id,
                                    "total_chapters": len(full_norm),
                                    "latest_chapter_title": str(full_norm[-1].get("title") or ""),
                                }
                            )
                except Exception:
                    pass

            threading.Thread(target=_bg_finish_switch_toc, daemon=True, name="legado-sw-toc-bg").start()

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
                "toc_partial": bool(remaining_toc_urls),
                "prefetched_content": bool(prefetched_content),
                "book": updated_book,
                "chapters": target_chapters,
            },
        )

    return False
