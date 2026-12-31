"""Legado 3.0 style 5-entry step-by-step book source debugger.

Supported entry syntaxes:
- ``++<tocUrl>``       -> start at ``toc``
- ``--<chapterUrl>``   -> start at ``content``
- ``<name>::<url>``    -> start at ``explore``
- ``http(s)://<url>``  -> start at ``info``
- ``<keyword>``        -> start at ``search``
"""

from __future__ import annotations

import time
from typing import Any

from core.legado_engine import LegadoEngine
from core.reader_db import ReaderDB

_CONTENT_PREVIEW_LIMIT = 400


def detect_debug_entry(query: str) -> tuple[str, str]:
    """Detect the Legado 3.0 debug entry type and normalized target."""
    q = (query or "").strip()
    if q.startswith("++"):
        return "toc", q[2:].strip()
    if q.startswith("--"):
        return "content", q[2:].strip()
    if "::" in q:
        return "explore", q.split("::", 1)[1].strip()
    if q.startswith(("http://", "https://")):
        return "info", q
    return "search", q


def _make_step(
    stage: str,
    ok: bool,
    elapsed_ms: int,
    summary: str,
    sample: Any = None,
    error: str = "",
) -> dict[str, Any]:
    return {
        "stage": stage,
        "ok": bool(ok),
        "elapsed_ms": int(elapsed_ms),
        "summary": summary,
        "sample": sample,
        "error": error,
    }


def _extract_first_book_url(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    for item in items:
        if isinstance(item, dict):
            url = item.get("bookUrl") or item.get("book_url") or item.get("url")
            if url:
                return str(url).strip()
    return ""


def _extract_toc_url(info: Any, fallback_url: str) -> str:
    if isinstance(info, dict):
        url = info.get("tocUrl") or info.get("toc_url")
        if url:
            return str(url).strip()
    return fallback_url


def _extract_first_chapter(toc_items: Any) -> tuple[str, str]:
    if not isinstance(toc_items, list):
        return "", ""
    for item in toc_items:
        if not isinstance(item, dict):
            continue
        is_volume = bool(item.get("isVolume") or item.get("is_volume"))
        url = item.get("url") or item.get("chapterUrl") or item.get("chapter_url")
        if not is_volume and url:
            title = str(item.get("title") or item.get("name") or "")
            return str(url).strip(), title
    return "", ""


def _truncate_content(content: Any, limit: int = _CONTENT_PREVIEW_LIMIT) -> str:
    if isinstance(content, dict):
        text = str(content.get("content") or content.get("text") or "")
    else:
        text = str(content or "")
    if len(text) > limit:
        return text[:limit]
    return text


def debug_book_source(
    source: dict[str, Any],
    query: str,
    *,
    db: ReaderDB | None = None,
    allow_fake_ip: bool = True,
) -> dict[str, Any]:
    """Run a cascading Legado-style debug session and return structured step logs."""
    overall_start = time.monotonic()
    entry_type, target = detect_debug_entry(query)
    source_name = str(
        (source or {}).get("bookSourceName")
        or (source or {}).get("name")
        or "Unnamed Source"
    )
    engine = LegadoEngine(db=db, allow_fake_ip=allow_fake_ip)
    steps: list[dict[str, Any]] = []
    overall_ok = True

    book_url = ""
    toc_url = ""
    chapter_url = ""
    chapter_title = ""

    # Stage: search
    if entry_type == "search":
        t0 = time.monotonic()
        try:
            res = engine.search_books(source, target, page=1)
            elapsed = int((time.monotonic() - t0) * 1000)
            items = res if isinstance(res, list) else []
            ok = len(items) > 0
            book_url = _extract_first_book_url(items)
            steps.append(
                _make_step(
                    "search",
                    ok,
                    elapsed,
                    f"返回 {len(items)} 本结果",
                    sample=items[:3],
                    error="" if ok else "未搜到书籍",
                )
            )
            if not ok:
                overall_ok = False
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            overall_ok = False
            steps.append(_make_step("search", False, elapsed, "搜索异常", error=str(exc)))

    # Stage: explore
    if entry_type == "explore":
        t0 = time.monotonic()
        try:
            res = engine.fetch_explore(source, target, page=1)
            elapsed = int((time.monotonic() - t0) * 1000)
            items = res if isinstance(res, list) else []
            ok = len(items) > 0
            book_url = _extract_first_book_url(items)
            steps.append(
                _make_step(
                    "explore",
                    ok,
                    elapsed,
                    f"发现返回 {len(items)} 本结果",
                    sample=items[:3],
                    error="" if ok else "发现列表为空",
                )
            )
            if not ok:
                overall_ok = False
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            overall_ok = False
            steps.append(_make_step("explore", False, elapsed, "发现异常", error=str(exc)))

    # Stage: info
    if entry_type == "info":
        book_url = target
    if entry_type in {"search", "explore", "info"} and book_url:
        t0 = time.monotonic()
        try:
            info = engine.get_book_info(source, book_url)
            elapsed = int((time.monotonic() - t0) * 1000)
            ok = bool(info)
            toc_url = _extract_toc_url(info, book_url)
            steps.append(
                _make_step(
                    "info",
                    ok,
                    elapsed,
                    "获取书籍详情成功" if ok else "书籍详情为空",
                    sample=info if isinstance(info, dict) else {"raw": str(info)[:400]},
                    error="" if ok else "详情解析为空",
                )
            )
            if not ok:
                overall_ok = False
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            overall_ok = False
            steps.append(_make_step("info", False, elapsed, "详情异常", error=str(exc)))

    # Stage: toc
    if entry_type == "toc":
        toc_url = target
    if entry_type in {"search", "explore", "info", "toc"} and toc_url:
        t0 = time.monotonic()
        try:
            toc = engine.get_toc(source, toc_url, max_pages=50)
            elapsed = int((time.monotonic() - t0) * 1000)
            items = toc if isinstance(toc, list) else []
            chapter_url, chapter_title = _extract_first_chapter(items)
            ok = bool(items) and bool(chapter_url)
            steps.append(
                _make_step(
                    "toc",
                    ok,
                    elapsed,
                    f"目录共 {len(items)} 章",
                    sample=items[:5],
                    error="" if ok else "未解析到可用非卷章节",
                )
            )
            if not ok:
                overall_ok = False
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            overall_ok = False
            steps.append(_make_step("toc", False, elapsed, "目录异常", error=str(exc)))

    # Stage: content
    if entry_type == "content":
        chapter_url = target
    if chapter_url:
        t0 = time.monotonic()
        try:
            raw_content = engine.get_chapter_content(
                source, chapter_url, book_ctx=None, chapter_title=chapter_title, max_pages=15
            )
            elapsed = int((time.monotonic() - t0) * 1000)
            preview = _truncate_content(raw_content, _CONTENT_PREVIEW_LIMIT)
            ok = bool(preview.strip())
            steps.append(
                _make_step(
                    "content",
                    ok,
                    elapsed,
                    f"正文长度 {len(str(raw_content or ''))} 字符"
                    + (f"（{chapter_title}）" if chapter_title else ""),
                    sample=preview,
                    error="" if ok else "正文为空",
                )
            )
            if not ok:
                overall_ok = False
        except Exception as exc:
            elapsed = int((time.monotonic() - t0) * 1000)
            overall_ok = False
            steps.append(_make_step("content", False, elapsed, "正文异常", error=str(exc)))

    total_ms = int((time.monotonic() - overall_start) * 1000)
    return {
        "ok": overall_ok and len(steps) > 0,
        "entry_type": entry_type,
        "query": query,
        "source_name": source_name,
        "total_ms": total_ms,
        "steps": steps,
    }
