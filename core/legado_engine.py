"""Legado 3.0 书源执行引擎。

负责搜索、发现、书籍详情、目录多页拼接、正文多页拼接与清洗、
并发多源搜书以及换源时的章节对齐。
"""

from __future__ import annotations

import difflib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urljoin

from core.legado_js_runtime import LegadoJsRuntime
from core.legado_net import AnalyzeUrl, FetchResult, SourceCookieJar, fetch_url
from core.legado_rules import AnalyzeRule, apply_init_rule
from core.legado_webview_bridge import WebViewBridge
from core.reader_db import ReaderDB

_CHINESE_DIGITS: Dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_CHINESE_UNITS: Dict[str, int] = {
    "十": 10,
    "百": 100,
    "千": 1000,
    "万": 10000,
}


def _chinese_to_int(s: str) -> Optional[int]:
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    section = 0
    num = 0
    for ch in s:
        if ch in _CHINESE_DIGITS:
            num = _CHINESE_DIGITS[ch]
        elif ch in _CHINESE_UNITS:
            unit = _CHINESE_UNITS[ch]
            if unit == 10000:
                section = (section + (num if num else 0)) * unit
                total += section
                section = 0
                num = 0
            else:
                if num == 0:
                    num = 1
                section += num * unit
                num = 0
        else:
            return None
    return total + section + num


def parse_chinese_chapter_number(title: str) -> Optional[int]:
    """将章节标题中的中文或阿拉伯数字章节号转换为整数。"""
    if not title:
        return None
    m = re.search(r"第\s*([零〇一二两三四五六七八九十百千万\d]+)\s*[章节回卷集部篇话]", title)
    if m:
        return _chinese_to_int(m.group(1))
    m_num = re.match(r"^\s*(\d+)[\.\s、\-]", title)
    if m_num:
        return int(m_num.group(1))
    return None


def normalize_book_key(name: str, author: str = "") -> str:
    """规范化书名与作者作为多源聚合键。"""
    def _clean(s: str) -> str:
        s = re.sub(r"[《》〈〉【】\[\]\(\)（）\s·,，。.!！?？:：;；\"'‘’“”\-_]", "", s or "")
        return s.lower()

    n = _clean(name)
    a = _clean(author)
    return f"{n}::{a}" if a else n


def _clean_chapter_title_for_match(title: str) -> str:
    s = re.sub(r"^第\s*[零〇一二两三四五六七八九十百千万\d]+\s*[章节回卷集部篇话]\s*", "", title or "")
    s = re.sub(r"[\s·,，。.!！?？:：;；\-_【】\[\]\(\)（）]", "", s)
    return s.lower()


def match_chapter_for_source_switch(
    current_title: str,
    current_index: int,
    current_total: int,
    target_chapters: List[Dict[str, Any]],
) -> int:
    """换源时将当前阅读章节精确映射到目标书源目录索引。"""
    if not target_chapters:
        return 0
    max_idx = len(target_chapters) - 1

    # 1. 优先匹配规范化章节号
    cur_num = parse_chinese_chapter_number(current_title)
    if cur_num is not None:
        for idx, ch in enumerate(target_chapters):
            t_num = parse_chinese_chapter_number(str(ch.get("title") or ch.get("name") or ""))
            if t_num == cur_num:
                return idx

    # 2. 在 current_index ± 15 窗口内用 difflib.SequenceMatcher 对齐
    cur_clean = _clean_chapter_title_for_match(current_title)
    if cur_clean:
        win_start = max(0, current_index - 15)
        win_end = min(len(target_chapters), current_index + 16)
        best_idx: Optional[int] = None
        best_ratio = 0.0
        for idx in range(win_start, win_end):
            t_title = str(target_chapters[idx].get("title") or target_chapters[idx].get("name") or "")
            t_clean = _clean_chapter_title_for_match(t_title)
            if not t_clean:
                continue
            ratio = difflib.SequenceMatcher(None, cur_clean, t_clean).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_idx = idx
        if best_idx is not None and best_ratio >= 0.65:
            return best_idx

    # 3. 兜底按阅读进度比例映射并钳位
    ratio = current_index / max(1, current_total - 1)
    mapped = int(round(ratio * max_idx))
    return max(0, min(max_idx, mapped))


def _strip_html_to_text(html_text: str) -> tuple[str, List[str]]:
    """将正文 HTML 转为保留段落换行与插图 URL 的纯文本。"""
    images: List[str] = []

    def _img_repl(m: re.Match[str]) -> str:
        url = m.group(1).strip()
        if url:
            images.append(url)
            return f"\n[img]{url}[/img]\n"
        return ""

    text = re.sub(
        r'<img[^>]+src=["\']([^"\']+)["\'][^>]*>',
        _img_repl,
        html_text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</div\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    lines = [ln.strip() for ln in text.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln)
    return cleaned, images


def _apply_source_replace_regex(text: str, replace_regex: str) -> str:
    if not replace_regex or not replace_regex.strip():
        return text
    for line in replace_regex.splitlines():
        line = line.strip()
        if not line:
            continue
        if "##" in line:
            body = line[2:] if line.startswith("##") else line
            parts = body.split("##", 1)
            pat = parts[0]
            if not pat:
                continue
            rep = parts[1] if len(parts) > 1 else ""
            py_rep = re.sub(r"\$(\d+)", r"\\g<\1>", rep)
            try:
                text = re.sub(pat, py_rep, text)
            except re.error:
                continue
    return text


class LegadoEngine:
    """Legado 3.0 书源执行引擎。"""

    def __init__(
        self,
        db: Optional[ReaderDB] = None,
        webview_bridge: Optional[WebViewBridge] = None,
        *,
        allow_fake_ip: bool = False,
    ) -> None:
        self.db = db
        self.webview_bridge = webview_bridge
        self.allow_fake_ip = allow_fake_ip
        self.cookie_jar = SourceCookieJar()
        self.js_runtime = LegadoJsRuntime()

    def _fetch(self, url_rule: str, *, key: str = "", page: int = 1, base_url: str = "", source: Optional[Dict[str, Any]] = None) -> FetchResult:
        analyzed = AnalyzeUrl(url_rule, key=key, page=page, base_url=base_url)
        headers: Dict[str, str] = {}
        if source and source.get("header"):
            h = source["header"]
            if isinstance(h, str):
                try:
                    headers.update(json.loads(h))
                except Exception:
                    pass
            elif isinstance(h, dict):
                headers.update(h)
        if getattr(analyzed, "headers", None):
            headers.update(analyzed.headers)
        return fetch_url(
            analyzed.url,
            method=getattr(analyzed, "method", "GET"),
            headers=headers or None,
            data=getattr(analyzed, "body", None),
            cookie_jar=self.cookie_jar,
            allow_fake_ip=self.allow_fake_ip,
        )

    def _parse_book_list(
        self,
        raw_text: str,
        base_url: str,
        rule: Dict[str, Any],
        source: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        content = apply_init_rule(raw_text, rule.get("init", ""), base_url, js_runtime=self.js_runtime, source_ctx=source)
        ar = AnalyzeRule(content, base_url, js_runtime=self.js_runtime, source_ctx=source)
        list_rule = rule.get("bookList", "")
        elements = ar.get_elements(list_rule) if list_rule else []
        books: List[Dict[str, Any]] = []
        for el in elements:
            er = AnalyzeRule(el, base_url, js_runtime=self.js_runtime, source_ctx=source)
            name = er.get_string(rule.get("name", ""))
            if not name:
                continue
            book_url = er.get_string(rule.get("bookUrl", ""), is_url=True)
            books.append(
                {
                    "name": name,
                    "author": er.get_string(rule.get("author", "")),
                    "kind": er.get_string(rule.get("kind", "")),
                    "intro": er.get_string(rule.get("intro", "")),
                    "coverUrl": er.get_string(rule.get("coverUrl", ""), is_url=True),
                    "lastChapter": er.get_string(rule.get("lastChapter", "")),
                    "bookUrl": book_url,
                    "wordCount": er.get_string(rule.get("wordCount", "")),
                    "sourceUrl": source.get("bookSourceUrl", ""),
                    "sourceName": source.get("bookSourceName", ""),
                }
            )
        return books

    def search_books(self, source: Dict[str, Any], keyword: str, page: int = 1) -> List[Dict[str, Any]]:
        search_url = source.get("searchUrl", "")
        if not search_url:
            return []
        base_url = source.get("bookSourceUrl", "")
        resp = self._fetch(search_url, key=keyword, page=page, base_url=base_url, source=source)

        # bookUrlPattern 直达详情页支持
        pattern = source.get("bookUrlPattern", "")
        if pattern:
            try:
                if re.search(pattern, resp.url):
                    info = self.get_book_info(source, resp.url, prefetched=resp)
                    if info.get("name"):
                        return [info]
            except re.error:
                pass

        rule_search = source.get("ruleSearch") or {}
        if isinstance(rule_search, str):
            rule_search = json.loads(rule_search)
        return self._parse_book_list(resp.text, resp.url or base_url, rule_search, source)

    def parse_explore_categories(self, source: Dict[str, Any]) -> List[Dict[str, Any]]:
        explore_raw = source.get("exploreUrl", "")
        if not explore_raw:
            return []
        if isinstance(explore_raw, list):
            return [
                {"title": str(x.get("title", "")), "url": str(x.get("url", "")), "style": x.get("style")}
                for x in explore_raw
                if isinstance(x, dict) and x.get("title")
            ]
        text = str(explore_raw).strip()
        if text.startswith("["):
            try:
                arr = json.loads(text)
                if isinstance(arr, list):
                    return [
                        {"title": str(x.get("title", "")), "url": str(x.get("url", "")), "style": x.get("style")}
                        for x in arr
                        if isinstance(x, dict) and x.get("title")
                    ]
            except Exception:
                pass
        cats: List[Dict[str, Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            if "::" in line:
                title, url = line.split("::", 1)
                cats.append({"title": title.strip(), "url": url.strip()})
            else:
                cats.append({"title": line, "url": ""})
        return cats

    def fetch_explore(self, source: Dict[str, Any], explore_url: str, page: int = 1) -> List[Dict[str, Any]]:
        base_url = source.get("bookSourceUrl", "")
        resp = self._fetch(explore_url, page=page, base_url=base_url, source=source)
        rule_search = source.get("ruleSearch") or {}
        if isinstance(rule_search, str):
            rule_search = json.loads(rule_search)
        rule_explore = source.get("ruleExplore") or {}
        if isinstance(rule_explore, str):
            rule_explore = json.loads(rule_explore)
        merged = dict(rule_search)
        for k, v in rule_explore.items():
            if v:
                merged[k] = v
        return self._parse_book_list(resp.text, resp.url or base_url, merged, source)

    def get_book_info(
        self,
        source: Dict[str, Any],
        book_url: str,
        *,
        prefetched: Optional[FetchResult] = None,
    ) -> Dict[str, Any]:
        base_url = source.get("bookSourceUrl", "")
        resp = prefetched if prefetched is not None else self._fetch(book_url, base_url=base_url, source=source)
        final_url = resp.url or book_url
        rule = source.get("ruleBookInfo") or {}
        if isinstance(rule, str):
            rule = json.loads(rule)
        content = apply_init_rule(resp.text, rule.get("init", ""), final_url, js_runtime=self.js_runtime, source_ctx=source)
        ar = AnalyzeRule(content, final_url, js_runtime=self.js_runtime, source_ctx=source)
        toc_url = ar.get_string(rule.get("tocUrl", ""), is_url=True) or final_url
        return {
            "name": ar.get_string(rule.get("name", "")),
            "author": ar.get_string(rule.get("author", "")),
            "kind": ar.get_string(rule.get("kind", "")),
            "intro": ar.get_string(rule.get("intro", "")),
            "coverUrl": ar.get_string(rule.get("coverUrl", ""), is_url=True),
            "lastChapter": ar.get_string(rule.get("lastChapter", "")),
            "tocUrl": toc_url,
            "wordCount": ar.get_string(rule.get("wordCount", "")),
            "bookUrl": final_url,
            "sourceUrl": source.get("bookSourceUrl", ""),
            "sourceName": source.get("bookSourceName", ""),
        }

    def get_toc(self, source: Dict[str, Any], toc_url: str, *, max_pages: int = 50) -> List[Dict[str, Any]]:
        rule = source.get("ruleToc") or {}
        if isinstance(rule, str):
            rule = json.loads(rule)
        base_url = source.get("bookSourceUrl", "")
        visited: Set[str] = set()
        chapters: List[Dict[str, Any]] = []
        current_url = toc_url
        pages = 0

        while current_url and current_url not in visited and pages < max_pages:
            visited.add(current_url)
            pages += 1
            resp = self._fetch(current_url, base_url=base_url, source=source)
            page_url = resp.url or current_url
            raw_text = resp.text

            pre_js = rule.get("preUpdateJs", "")
            if pre_js:
                try:
                    raw_text = str(
                        self.js_runtime.eval_js(pre_js, result=raw_text, base_url=page_url, source_ctx=source)
                    )
                except Exception:
                    pass

            content = apply_init_rule(raw_text, rule.get("init", ""), page_url, js_runtime=self.js_runtime, source_ctx=source)
            ar = AnalyzeRule(content, page_url, js_runtime=self.js_runtime, source_ctx=source)
            list_rule = rule.get("chapterList", "")
            elements = ar.get_elements(list_rule) if list_rule else []
            for el in elements:
                er = AnalyzeRule(el, page_url, js_runtime=self.js_runtime, source_ctx=source)
                title = er.get_string(rule.get("chapterName", ""))
                if not title:
                    continue
                is_vol_raw = er.get_string(rule.get("isVolume", ""))
                is_volume = bool(is_vol_raw and is_vol_raw.lower() not in ("false", "0"))
                ch_url = er.get_string(rule.get("chapterUrl", ""), is_url=True)
                update_time = er.get_string(rule.get("updateTime", ""))
                format_js = rule.get("formatJs", "")
                if format_js:
                    try:
                        title = str(
                            self.js_runtime.eval_js(format_js, result=title, base_url=page_url, source_ctx=source)
                        )
                    except Exception:
                        pass
                chapters.append(
                    {
                        "title": title,
                        "url": ch_url,
                        "is_volume": is_volume,
                        "update_time": update_time,
                    }
                )

            next_rule = rule.get("nextTocUrl", "")
            if not next_rule:
                break
            next_url = ar.get_string(next_rule, is_url=True)
            if next_url and next_url not in visited:
                current_url = next_url
            else:
                break
        return chapters

    def get_chapter_content(
        self,
        source: Dict[str, Any],
        chapter_url: str,
        *,
        book_ctx: Optional[Dict[str, Any]] = None,
        max_pages: int = 15,
    ) -> Dict[str, Any]:
        rule = source.get("ruleContent") or {}
        if isinstance(rule, str):
            rule = json.loads(rule)
        base_url = source.get("bookSourceUrl", "")
        visited: Set[str] = set()
        parts: List[str] = []
        all_images: List[str] = []
        current_url = chapter_url
        final_url = chapter_url
        pages = 0

        while current_url and current_url not in visited and pages < max_pages:
            visited.add(current_url)
            pages += 1
            resp = self._fetch(current_url, base_url=base_url, source=source)
            final_url = resp.url or current_url
            content = apply_init_rule(
                resp.text,
                rule.get("init", ""),
                final_url,
                js_runtime=self.js_runtime,
                source_ctx=source,
                book_ctx=book_ctx,
            )
            ar = AnalyzeRule(
                content,
                final_url,
                js_runtime=self.js_runtime,
                source_ctx=source,
                book_ctx=book_ctx,
            )
            raw_html = ar.get_string(rule.get("content", ""))
            text, imgs = _strip_html_to_text(raw_html)
            for img in imgs:
                abs_img = urljoin(final_url, img)
                if abs_img not in all_images:
                    all_images.append(abs_img)
            if text:
                parts.append(text)

            next_rule = rule.get("nextContentUrl", "")
            if not next_rule:
                break
            next_url = ar.get_string(next_rule, is_url=True)
            if next_url and next_url not in visited:
                current_url = next_url
            else:
                break

        cleaned = "\n\n".join(parts)
        cleaned = _apply_source_replace_regex(cleaned, rule.get("replaceRegex", ""))
        return {
            "url": final_url,
            "text": cleaned,
            "images": all_images,
            "pages_fetched": pages,
        }

    def search_multi_sources(
        self,
        sources: List[Dict[str, Any]],
        keyword: str,
        *,
        max_workers: int = 6,
        timeout_sec: float = 12.0,
    ) -> List[Dict[str, Any]]:
        aggregated: Dict[str, Dict[str, Any]] = {}
        if not sources or not keyword.strip():
            return []
        workers = max(1, min(max_workers, len(sources)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_map = {
                pool.submit(self.search_books, src, keyword): src for src in sources
            }
            for fut in as_completed(future_map, timeout=timeout_sec):
                try:
                    results = fut.result(timeout=timeout_sec)
                except Exception:
                    continue
                for item in results:
                    key = normalize_book_key(item.get("name", ""), item.get("author", ""))
                    if not key:
                        continue
                    if key not in aggregated:
                        entry = dict(item)
                        entry["sources"] = [
                            {
                                "sourceUrl": item.get("sourceUrl", ""),
                                "sourceName": item.get("sourceName", ""),
                                "bookUrl": item.get("bookUrl", ""),
                                "lastChapter": item.get("lastChapter", ""),
                            }
                        ]
                        aggregated[key] = entry
                    else:
                        aggregated[key]["sources"].append(
                            {
                                "sourceUrl": item.get("sourceUrl", ""),
                                "sourceName": item.get("sourceName", ""),
                                "bookUrl": item.get("bookUrl", ""),
                                "lastChapter": item.get("lastChapter", ""),
                            }
                        )
        return list(aggregated.values())
