"""Legado 3.0 书源执行引擎。

负责搜索、发现、书籍详情、目录多页拼接、正文多页拼接与清洗、
并发多源搜书以及换源时的章节对齐。
"""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urljoin

from core.legado_js_runtime import LegadoJsRuntime, is_pure_batchable_js
from core.legado_net import AnalyzeUrl, FetchResult, SourceCookieJar, fetch_url
from core.legado_rules import AnalyzeRule, apply_init_rule
from core.legado_webview_bridge import WebViewBridge, detect_local_browser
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


def clean_author_display(author: str) -> str:
    """去除常见书源污染前缀/后缀（如 `作者：`、`文/`、`著`），便于去重合并与展示。"""
    s = str(author or "").strip()
    if not s:
        return ""
    s = re.sub(r"^(?:作者|著者|文|by)\s*[:：/／\-]?\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*(?:编著|原著|作品|著|撰)$", "", s)
    return s.strip()


def normalize_book_key(name: str, author: str = "") -> str:
    """规范化书名与作者作为多源聚合键（统一剥离 作者：/著 等噪声避免同一本书裂成多张卡片）。"""
    def _clean(s: str) -> str:
        s = re.sub(r"[《》〈〉【】\[\]\(\)（）\s·,，。.!！?？:：;；\"'‘’“”\-_]", "", s or "")
        return s.lower()

    n = _clean(name)
    a = _clean(clean_author_display(author))
    return f"{n}::{a}" if a else n


def parse_toc_list_order(list_rule: str) -> tuple[str, bool]:
    """解析 Legado ruleToc.chapterList 顶层前导 `-`（整体倒序）与 `+`（强制正序）标记。"""
    r = str(list_rule or "").strip()
    if r.startswith("-") and not r.startswith("->"):
        return r[1:].strip(), True
    if r.startswith("+") and not r.startswith("++"):
        return r[1:].strip(), False
    return r, False


def source_toc_is_reverse(source: Optional[Dict[str, Any]]) -> bool:
    """判断书源 ruleToc.chapterList 是否启用了前导 `-` 整体倒序。"""
    if not isinstance(source, dict):
        return False
    rule = source.get("ruleToc") or {}
    if isinstance(rule, str):
        try:
            rule = json.loads(rule)
        except Exception:
            rule = {}
    if not isinstance(rule, dict):
        return False
    _, is_rev = parse_toc_list_order(str(rule.get("chapterList") or ""))
    return is_rev


_GENERIC_DUP_TITLES = frozenset(
    {
        "前言",
        "序言",
        "序章",
        "楔子",
        "引子",
        "番外",
        "感言",
        "上架感言",
        "完本感言",
        "请假",
        "请假条",
        "通知",
        "公告",
        "后记",
        "尾声",
        "目录",
        "正文",
    }
)


def _normalize_chapter_dedup_key(ch: Dict[str, Any]) -> Optional[str]:
    """为目录章节生成去重 URL 键（空 URL 或卷标题返回 None 避免误合并）。"""
    raw_u = str(ch.get("url") or ch.get("chapter_url") or "").strip()
    if not raw_u:
        return None
    if "," in raw_u and "{" in raw_u:
        # Legado URL + JSON options (e.g. POST body carrying chapterId) — preserve verbatim
        return raw_u
    base_u = raw_u.split("#", 1)[0].strip()
    if not base_u:
        return None
    m = re.match(r"^https?://([^/]+)(/.*)?$", base_u, flags=re.IGNORECASE)
    if m:
        return m.group(1).lower() + (m.group(2) or "/")
    return base_u


def _normalize_toc_title_key(title: str) -> str:
    s = re.sub(r"[\s·,，。.!！?？:：;；\"'‘’“”\-_【】\[\]\(\)（）]", "", str(title or ""))
    return s.lower()


def finalize_toc_chapters(
    chapters: List[Dict[str, Any]],
    *,
    reverse: bool = False,
    partial: bool = False,
) -> List[Dict[str, Any]]:
    """对齐正版 Legado（BookChapterList.kt）的目录逆序去重与倒序翻转逻辑。

    - 正序目录（reverse=False）：先翻转 -> 按 URL 去重保留先出现（即原列表最后一次出现）-> 翻转回来。
      从而天然剔除笔趣阁/listmain/#list 顶部「最新章节」重复块及多页重复抓取的第 1 页，
      同时把最新章节完好留在目录末尾。
    - 倒序目录（reverse=True）：直接按 URL 去重保留降序列表靠前项 -> 最后整体翻转为正序。
    - 额外安全兜底：
      1) 若头部连续项的标题全部重复出现在末尾窗口（即使顶部最新章节块用了不同 URL 前缀），剔除顶部重复段；
      2) 若处于分页快开未拉完尾页态（partial=True 且非倒序），顶部若出现明显降序高编号最新章预览紧接第 1~3 章，先剥离预览块。
    """
    if not chapters:
        return []

    work = list(chapters)
    if not reverse:
        work.reverse()

    deduped: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set()
    for ch in work:
        key = _normalize_chapter_dedup_key(ch)
        if key is not None:
            if key in seen_keys:
                continue
            seen_keys.add(key)
        deduped.append(ch)

    deduped.reverse()

    # Guard 1: Trim leading "最新章节" preview block whose titles duplicate the real tail
    # even when the top box uses slightly different URLs from the main chapter list.
    n = len(deduped)
    if n >= 20:
        tail_len = min(30, n // 2)
        tail_titles: Set[str] = set()
        for ch in deduped[-tail_len:]:
            if ch.get("is_volume"):
                continue
            raw_t = str(ch.get("title") or ch.get("name") or "").strip()
            nt = _normalize_toc_title_key(raw_t)
            if len(nt) >= 3 and raw_t not in _GENERIC_DUP_TITLES:
                tail_titles.add(nt)
        if tail_titles:
            max_head = min(25, n // 3)
            k = 0
            while k < max_head:
                ch = deduped[k]
                if ch.get("is_volume"):
                    break
                raw_t = str(ch.get("title") or ch.get("name") or "").strip()
                nt = _normalize_toc_title_key(raw_t)
                if len(nt) >= 3 and raw_t not in _GENERIC_DUP_TITLES and nt in tail_titles:
                    k += 1
                else:
                    break
            if k > 0 and k < n:
                next_raw = str(deduped[k].get("title") or deduped[k].get("name") or "").strip()
                if _normalize_toc_title_key(next_raw) not in tail_titles:
                    deduped = deduped[k:]

    # Guard 2: When fast-loading only the first pages of a multi-page ascending TOC,
    # the real tail pages haven't arrived yet; strip an obvious descending high-numbered
    # "最新章节" preview header immediately preceding chapters 1, 2, 3.
    if partial and not reverse and len(deduped) >= 12:
        nums = [parse_chinese_chapter_number(str(c.get("title") or c.get("name") or "")) for c in deduped[:28]]
        max_k = min(20, len(deduped) - 4)
        for k in range(1, max_k + 1):
            head_nums = nums[:k]
            if any(x is None or x < 20 for x in head_nums):
                break
            if k >= 2 and not all(head_nums[i] > head_nums[i + 1] and (head_nums[i] - head_nums[i + 1]) <= 10 for i in range(k - 1)):
                continue
            m0, m1, m2 = nums[k], nums[k + 1], nums[k + 2]
            if (
                m0 is not None
                and m1 is not None
                and m2 is not None
                and 1 <= m0 <= 5
                and m0 < m1 < m2 <= 10
                and (head_nums[-1] - m0) >= 20
            ):
                if k >= 2 or (k == 1 and head_nums[0] >= 30 and m0 == 1 and m1 == 2 and m2 == 3):
                    deduped = deduped[k:]
                    break

    return deduped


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


def _apply_source_replace_regex(
    text: str,
    replace_regex: str,
    *,
    book_ctx: Optional[Dict[str, Any]] = None,
    chapter_ctx: Optional[Dict[str, Any]] = None,
) -> str:
    if not replace_regex or not replace_regex.strip():
        return text

    def _resolve_tpl_in_regex(pat_str: str) -> str:
        if "{{" not in pat_str or "}}" not in pat_str:
            return pat_str
        bctx = book_ctx or {}
        cctx = chapter_ctx or {}

        def _sub(m: re.Match[str]) -> str:
            expr = m.group(1).strip()
            val = ""
            if expr.startswith("book."):
                k = expr[5:].strip()
                val = str(bctx.get(k) or "")
            elif expr.startswith("chapter."):
                k = expr[8:].strip()
                val = str(cctx.get(k) or cctx.get("title") or cctx.get("name") or "") if k in ("title", "name") else str(cctx.get(k) or "")
            val = val.strip()
            # Never replace an unresolved template with empty string inside a regex (would turn `{{chapter.title}}.*` into `.*`)!
            return re.escape(val) if val else "(?!)"

        return re.sub(r"\{\{(.+?)\}\}", _sub, pat_str)

    for line in replace_regex.splitlines():
        line = line.strip()
        if not line:
            continue
        if "##" in line:
            body = line[2:] if line.startswith("##") else line
            parts = body.split("##", 1)
            pat = _resolve_tpl_in_regex(parts[0])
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
        allow_fake_ip: bool = True,
        cookie_jar: Optional[SourceCookieJar] = None,
    ) -> None:
        self.db = db
        if webview_bridge is not None:
            self.webview_bridge: Optional[WebViewBridge] = webview_bridge
        else:
            # Lazily wire on-demand WebViewBridge when local Edge/Chrome or Android handler exists
            try:
                from core.legado_webview_bridge import _ANDROID_HANDLER
                self.webview_bridge = WebViewBridge() if (_ANDROID_HANDLER is not None or detect_local_browser()) else None
            except Exception:
                self.webview_bridge = None
        self.allow_fake_ip = allow_fake_ip
        self.cookie_jar = cookie_jar if cookie_jar is not None else SourceCookieJar(db=db)
        self._tls = threading.local()

        def _js_net_fetcher(url: str) -> str:
            active_src = self._active_source_url
            is_search = bool(getattr(self._tls, "is_search", False))
            t_out = float(getattr(self._tls, "active_timeout", 15.0) or 15.0)
            c_ev = getattr(self._tls, "cancel_event", None)
            res = fetch_url(
                AnalyzeUrl(url, base_url=active_src),
                source_url=active_src,
                db=None if is_search else self.db,
                cookie_jar=self.cookie_jar if is_search else None,
                timeout=t_out,
                webview_bridge=None if is_search else self.webview_bridge,
                allow_fake_ip=self.allow_fake_ip,
                is_search=is_search,
                cancel_event=c_ev,
                skip_challenge_webview=is_search,
            )
            return res.text

        def _js_http_request(url: str, *, method: str = "GET", body: str = "", headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
            active_src = self._active_source_url
            is_search = bool(getattr(self._tls, "is_search", False))
            t_out = float(getattr(self._tls, "active_timeout", 15.0) or 15.0)
            c_ev = getattr(self._tls, "cancel_event", None)
            opts: Dict[str, Any] = {"method": method}
            if body:
                opts["body"] = body
            if headers:
                opts["headers"] = headers
            analyzed = AnalyzeUrl(f"{url},{json.dumps(opts, ensure_ascii=False)}", base_url=active_src)
            res = fetch_url(
                analyzed,
                source_url=active_src,
                db=None if is_search else self.db,
                cookie_jar=self.cookie_jar if is_search else None,
                timeout=t_out,
                webview_bridge=None if is_search else self.webview_bridge,
                allow_fake_ip=self.allow_fake_ip,
                is_search=is_search,
                cancel_event=c_ev,
                skip_challenge_webview=is_search,
            )
            return {
                "body": res.text,
                "url": res.url,
                "headers": res.headers,
                "status": res.status,
                "cookies": getattr(res, "cookies", {}) or {},
            }

        def _js_webview_fetcher(html_s: str = "", url: str = "", web_js: str = "") -> str:
            if not url or self.webview_bridge is None:
                return html_s
            is_search = bool(getattr(self._tls, "is_search", False))
            t_out = float(getattr(self._tls, "active_timeout", 12.0) or 12.0)
            active_src = self._active_source_url
            res = self.webview_bridge.fetch(
                url,
                web_js=web_js,
                timeout_sec=min(t_out, 6.0) if is_search else min(t_out, 20.0),
                cookie_jar=None if is_search else self.cookie_jar,
                source_url=active_src,
                allow_fake_ip=self.allow_fake_ip,
            )
            return res.html

        self.js_runtime = LegadoJsRuntime(
            net_fetcher=_js_net_fetcher,
            http_request=_js_http_request,
            webview_fetcher=_js_webview_fetcher,
            cookie_jar=self.cookie_jar,
        )

    @property
    def _active_source_url(self) -> str:
        return str(getattr(self._tls, "active_source_url", "") or "")

    @_active_source_url.setter
    def _active_source_url(self, value: str) -> None:
        self._tls.active_source_url = str(value or "")

    def _eval_js_rule_value(
        self,
        raw: str,
        *,
        base_url: str = "",
        key: str = "",
        page: int = 1,
        source: Optional[Dict[str, Any]] = None,
    ) -> Any:
        text = (raw or "").strip()
        if not text:
            return text
        if text.startswith("@js:"):
            code = text[4:].strip()
            return self.js_runtime.eval_js(code, result="", base_url=base_url, key=key, page=page, source_ctx=source)
        m = re.match(r"^<js>([\s\S]*?)</js>$", text, flags=re.IGNORECASE)
        if m:
            code = m.group(1).strip()
            return self.js_runtime.eval_js(code, result="", base_url=base_url, key=key, page=page, source_ctx=source)
        return text

    def _eval_js_rule_string(
        self,
        raw: str,
        *,
        base_url: str = "",
        key: str = "",
        page: int = 1,
        source: Optional[Dict[str, Any]] = None,
    ) -> str:
        out = self._eval_js_rule_value(raw, base_url=base_url, key=key, page=page, source=source)
        if out is None:
            return ""
        if isinstance(out, (dict, list)):
            return json.dumps(out, ensure_ascii=False)
        return str(out)

    def _fetch(
        self,
        url_rule: str,
        *,
        key: str = "",
        page: int = 1,
        base_url: str = "",
        source: Optional[Dict[str, Any]] = None,
        timeout: float = 15.0,
        is_search: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> FetchResult:
        src_url = str((source or {}).get("bookSourceUrl") or base_url or "")
        prev_src_url = self._active_source_url
        prev_is_search = bool(getattr(self._tls, "is_search", False))
        prev_timeout = getattr(self._tls, "active_timeout", 15.0)
        prev_cancel = getattr(self._tls, "cancel_event", None)
        self._active_source_url = src_url
        self._tls.is_search = bool(is_search)
        self._tls.active_timeout = float(timeout)
        self._tls.cancel_event = cancel_event
        try:
            effective_url_rule = url_rule
            if isinstance(url_rule, str) and (url_rule.strip().startswith("@js:") or url_rule.strip().lower().startswith("<js>")):
                try:
                    effective_url_rule = self._eval_js_rule_string(url_rule, base_url=base_url or src_url, key=key, page=page, source=source)
                except Exception:
                    # Fallback for simple ternary `<js>page==1?'a':'b'</js>` when JS runtime unavailable
                    m_t = re.search(r"page\s*==\s*1\s*\?\s*['\"]([^'\"]+)['\"]\s*:\s*['\"]([^'\"]+)['\"]", url_rule)
                    if m_t:
                        effective_url_rule = m_t.group(1) if page <= 1 else m_t.group(2)

            def _url_js_eval(expr: str) -> Any:
                return self.js_runtime.eval_js(expr, result="", base_url=base_url or src_url, key=key, page=page, source_ctx=source)

            analyzed = AnalyzeUrl(effective_url_rule, key=key, page=page, base_url=base_url, js_eval=_url_js_eval)
            merged_headers: Dict[str, str] = {}
            if source and source.get("header"):
                h = source["header"]
                if isinstance(h, str):
                    hs = h.strip()
                    if hs.startswith(("@js:", "<js>")):
                        try:
                            hs = self._eval_js_rule_string(hs, base_url=base_url or src_url, key=key, page=page, source=source).strip()
                        except Exception:
                            hs = ""
                    if hs.startswith("{"):
                        try:
                            parsed_h = json.loads(hs)
                            if isinstance(parsed_h, dict):
                                merged_headers.update({str(k): str(v) for k, v in parsed_h.items()})
                        except Exception:
                            pass
                    elif hs:
                        # Many community sources put a bare User-Agent string in header
                        merged_headers["User-Agent"] = hs
                elif isinstance(h, dict):
                    merged_headers.update({str(k): str(v) for k, v in h.items()})
            if getattr(analyzed, "headers", None):
                merged_headers.update(analyzed.headers)
            if getattr(analyzed, "url_js", ""):
                try:
                    hook_code = (
                        f"java.url = {json.dumps(analyzed.url, ensure_ascii=False)};"
                        f"var __hm = {json.dumps(merged_headers, ensure_ascii=False)};"
                        "java.headerMap = { put: function(k,v){ __hm[String(k)]=String(v); }, get: function(k){ return __hm[String(k)]||''; }, putAll: function(m){ if(m && typeof m==='object'){ Object.assign(__hm, m); } } };"
                        f"var __ret = (function(){{ {analyzed.url_js} }})();"
                        "JSON.stringify({ url: (typeof __ret === 'string' && /^https?:\\/\\//i.test(__ret)) ? __ret : java.url, headers: __hm });"
                    )
                    hook_out = self.js_runtime.eval_js(hook_code, result=analyzed.url, base_url=base_url or src_url, key=key, page=page, source_ctx=source)
                    if isinstance(hook_out, str) and hook_out.strip().startswith("{"):
                        parsed_hook = json.loads(hook_out)
                        if isinstance(parsed_hook, dict):
                            if parsed_hook.get("url"):
                                analyzed.url = str(parsed_hook["url"])
                            if isinstance(parsed_hook.get("headers"), dict):
                                merged_headers.update({str(k): str(v) for k, v in parsed_hook["headers"].items()})
                except Exception:
                    pass
            analyzed.headers = merged_headers
            conc_rate = (source or {}).get("concurrentRate")
            return fetch_url(
                analyzed,
                source_url=src_url,
                db=None if is_search else self.db,
                cookie_jar=self.cookie_jar if is_search else None,
                timeout=timeout,
                webview_bridge=self.webview_bridge,
                concurrent_rate=str(conc_rate) if conc_rate else None,
                allow_fake_ip=self.allow_fake_ip,
                is_search=is_search,
                cancel_event=cancel_event,
                skip_challenge_webview=is_search,
            )
        finally:
            self._active_source_url = prev_src_url
            self._tls.is_search = prev_is_search
            self._tls.active_timeout = prev_timeout
            self._tls.cancel_event = prev_cancel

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
            author = er.get_string(rule.get("author", ""))
            kind = er.get_string(rule.get("kind", ""))
            intro = er.get_string(rule.get("intro", ""))
            cover_url = er.get_string(rule.get("coverUrl", ""), is_url=True)
            last_chapter = er.get_string(rule.get("lastChapter", ""))
            word_count = er.get_string(rule.get("wordCount", ""))
            er.book_ctx = {
                "name": name,
                "author": author,
                "kind": kind,
                "intro": intro,
                "coverUrl": cover_url,
                "lastChapter": last_chapter,
                "wordCount": word_count,
                "origin": source.get("bookSourceUrl", ""),
                "originName": source.get("bookSourceName", ""),
            }
            book_url_rule = str(rule.get("bookUrl", "") or "").strip()
            book_url = er.get_string(book_url_rule, is_url=True)
            # Filter out broken entries where bookUrl rule was defined yet resolved empty (unopenable dead cards)
            if book_url_rule and not book_url:
                continue
            books.append(
                {
                    "name": name,
                    "author": clean_author_display(author) or author,
                    "kind": kind,
                    "intro": intro,
                    "coverUrl": cover_url,
                    "lastChapter": last_chapter,
                    "bookUrl": book_url,
                    "wordCount": word_count,
                    "sourceUrl": source.get("bookSourceUrl", ""),
                    "sourceName": source.get("bookSourceName", ""),
                }
            )
        return books

    def search_books(
        self,
        source: Dict[str, Any],
        keyword: str,
        page: int = 1,
        *,
        timeout: float = 15.0,
        is_search: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[Dict[str, Any]]:
        search_url = source.get("searchUrl", "")
        if not search_url:
            return []
        base_url = source.get("bookSourceUrl", "")
        resp = self._fetch(
            search_url,
            key=keyword,
            page=page,
            base_url=base_url,
            source=source,
            timeout=timeout,
            is_search=is_search,
            cancel_event=cancel_event,
        )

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
        prev_is_search = bool(getattr(self._tls, "is_search", False))
        prev_timeout = getattr(self._tls, "active_timeout", 15.0)
        prev_cancel = getattr(self._tls, "cancel_event", None)
        prev_src_url = self._active_source_url
        self._tls.is_search = bool(is_search)
        self._tls.active_timeout = float(timeout)
        self._tls.cancel_event = cancel_event
        self._active_source_url = str(base_url or "")
        try:
            return self._parse_book_list(resp.text, resp.url or base_url, rule_search, source)
        finally:
            self._tls.is_search = prev_is_search
            self._tls.active_timeout = prev_timeout
            self._tls.cancel_event = prev_cancel
            self._active_source_url = prev_src_url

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
        if text.startswith(("@js:", "<js>")):
            prev_src_url = self._active_source_url
            cur_src_url = str(source.get("bookSourceUrl") or "")
            self._active_source_url = cur_src_url
            try:
                text = self._eval_js_rule_string(text, base_url=cur_src_url, source=source).strip()
            except Exception:
                return []
            finally:
                self._active_source_url = prev_src_url
        if text.startswith("["):
            try:
                arr = json.loads(text)
                if isinstance(arr, list):
                    parsed_cats: List[Dict[str, Any]] = []
                    for x in arr:
                        if isinstance(x, str) and x.strip().startswith("{"):
                            try:
                                x = json.loads(x)
                            except Exception:
                                pass
                        if isinstance(x, dict) and x.get("title"):
                            parsed_cats.append({"title": str(x.get("title", "")), "url": str(x.get("url") or ""), "style": x.get("style")})
                    if parsed_cats:
                        return parsed_cats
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
        book_ctx: Optional[Dict[str, Any]] = None,
        timeout: float = 15.0,
    ) -> Dict[str, Any]:
        base_url = source.get("bookSourceUrl", "")
        resp = prefetched if prefetched is not None else self._fetch(book_url, base_url=base_url, source=source, timeout=timeout)
        final_url = resp.url or book_url
        self._tls.last_book_resp = resp
        self._tls.last_book_req_url = book_url
        rule = source.get("ruleBookInfo") or {}
        if isinstance(rule, str):
            rule = json.loads(rule)
        merged_ctx: Dict[str, Any] = dict(book_ctx or {})
        merged_ctx.setdefault("bookUrl", final_url)
        merged_ctx.setdefault("origin", source.get("bookSourceUrl", ""))
        merged_ctx.setdefault("originName", source.get("bookSourceName", ""))
        content = apply_init_rule(
            resp.text, rule.get("init", ""), final_url, js_runtime=self.js_runtime, source_ctx=source, book_ctx=merged_ctx
        )
        ar = AnalyzeRule(content, final_url, js_runtime=self.js_runtime, source_ctx=source, book_ctx=merged_ctx)
        name = ar.get_string(rule.get("name", "")) or str(merged_ctx.get("name") or "")
        author = ar.get_string(rule.get("author", "")) or str(merged_ctx.get("author") or "")
        kind = ar.get_string(rule.get("kind", "")) or str(merged_ctx.get("kind") or "")
        intro = ar.get_string(rule.get("intro", "")) or str(merged_ctx.get("intro") or "")
        cover_url = ar.get_string(rule.get("coverUrl", ""), is_url=True) or str(merged_ctx.get("coverUrl") or "")
        last_chapter = ar.get_string(rule.get("lastChapter", "")) or str(merged_ctx.get("lastChapter") or "")
        word_count = ar.get_string(rule.get("wordCount", "")) or str(merged_ctx.get("wordCount") or "")
        ar.book_ctx = {
            **merged_ctx,
            "name": name,
            "author": author,
            "kind": kind,
            "intro": intro,
            "coverUrl": cover_url,
            "lastChapter": last_chapter,
            "wordCount": word_count,
            "bookUrl": final_url,
        }
        toc_url = ar.get_string(rule.get("tocUrl", ""), is_url=True) or final_url
        return {
            "name": name,
            "author": author,
            "kind": kind,
            "intro": intro,
            "coverUrl": cover_url,
            "lastChapter": last_chapter,
            "tocUrl": toc_url,
            "wordCount": word_count,
            "bookUrl": final_url,
            "sourceUrl": source.get("bookSourceUrl", ""),
            "sourceName": source.get("bookSourceName", ""),
        }

    def get_toc(
        self,
        source: Dict[str, Any],
        toc_url: str,
        *,
        book_ctx: Optional[Dict[str, Any]] = None,
        max_pages: int = 50,
        timeout: float = 15.0,
        prefetched: Optional[FetchResult] = None,
        remaining_out: Optional[List[str]] = None,
        visited_out: Optional[Set[str]] = None,
        initial_visited_urls: Optional[Set[str]] = None,
        initial_pending_urls: Optional[List[str]] = None,
        skip_finalize: bool = False,
    ) -> List[Dict[str, Any]]:
        rule = source.get("ruleToc") or {}
        if isinstance(rule, str):
            rule = json.loads(rule)
        base_url = source.get("bookSourceUrl", "")
        raw_list_rule = str(rule.get("chapterList") or "")
        clean_list_rule, is_reverse_toc = parse_toc_list_order(raw_list_rule)

        visited: Set[str] = set(initial_visited_urls or ())
        pending_urls: List[str] = []
        if toc_url and toc_url not in visited:
            pending_urls.append(toc_url)
        if initial_pending_urls:
            for u in initial_pending_urls:
                if u and u not in visited and u not in pending_urls:
                    pending_urls.append(u)
        chapters: List[Dict[str, Any]] = []
        pages = 0
        ctx_map: Dict[str, Any] = dict(book_ctx or {})
        ctx_map.setdefault("tocUrl", toc_url)
        ctx_map.setdefault("origin", base_url)
        ctx_map.setdefault("originName", source.get("bookSourceName", ""))

        def _norm_u(u: str) -> str:
            return (u or "").split(",", 1)[0].strip().rstrip("/")

        reusable_resp: Optional[FetchResult] = prefetched
        if reusable_resp is None:
            cand = getattr(self._tls, "last_book_resp", None)
            cand_req = str(getattr(self._tls, "last_book_req_url", "") or "")
            if cand is not None and toc_url:
                t_norm = _norm_u(toc_url)
                if t_norm and (t_norm == _norm_u(getattr(cand, "url", "")) or t_norm == _norm_u(cand_req)):
                    reusable_resp = cand
                    self._tls.last_book_resp = None
        used_prefetched = False

        def _parse_toc_page(target_url: str) -> tuple[List[Dict[str, Any]], List[str]]:
            nonlocal used_prefetched
            if (
                reusable_resp is not None
                and not used_prefetched
                and _norm_u(target_url) in {_norm_u(toc_url), _norm_u(getattr(reusable_resp, "url", ""))}
            ):
                used_prefetched = True
                resp = reusable_resp
            else:
                resp = self._fetch(target_url, base_url=base_url, source=source, timeout=timeout)
            page_url = resp.url or target_url
            raw_text = resp.text

            pre_js = rule.get("preUpdateJs", "")
            if pre_js:
                try:
                    raw_text = str(
                        self.js_runtime.eval_js(
                            pre_js, result=raw_text, base_url=page_url, source_ctx=source, book_ctx=ctx_map
                        )
                    )
                except Exception:
                    pass

            content = apply_init_rule(
                raw_text, rule.get("init", ""), page_url, js_runtime=self.js_runtime, source_ctx=source, book_ctx=ctx_map
            )
            ar = AnalyzeRule(content, page_url, js_runtime=self.js_runtime, source_ctx=source, book_ctx=ctx_map)
            elements = ar.get_elements(clean_list_rule) if clean_list_rule else []
            page_chs: List[Dict[str, Any]] = []

            # Fast batch path for pure `@js:` chapterUrl (e.g. 企鹅浏览 / API-POST sources):
            # collapses 1,000+ per-chapter cross-process/WebView JS calls into 1 batched V8 loop (~50x-2000x faster).
            ch_url_rule_raw = str(rule.get("chapterUrl", "") or "").strip()
            batch_pre_rule: Optional[str] = None
            batch_js_code: Optional[str] = None
            if (
                len(elements) >= 2
                and "@js:" in ch_url_rule_raw
                and "<js>" not in ch_url_rule_raw.lower()
                and "@put:" not in ch_url_rule_raw.lower()
                and "@get:" not in ch_url_rule_raw.lower()
            ):
                _pre_part, _js_part = ch_url_rule_raw.split("@js:", 1)
                _pre_clean = _pre_part.strip()
                _js_clean = _js_part.strip()
                if (
                    "{{" not in _pre_clean
                    and "}}" not in _pre_clean
                    and "##" not in _pre_clean
                    and is_pure_batchable_js(_js_clean)
                ):
                    batch_pre_rule = _pre_clean
                    batch_js_code = _js_clean

            raw_items: List[tuple[str, bool, str, Any, Any]] = []
            for el in elements:
                er = AnalyzeRule(el, page_url, js_runtime=self.js_runtime, source_ctx=source, book_ctx=ctx_map)
                title = er.get_string(rule.get("chapterName", ""))
                if not title:
                    continue
                is_vol_raw = er.get_string(rule.get("isVolume", ""))
                is_volume = bool(is_vol_raw and is_vol_raw.lower() not in ("false", "0"))
                update_time = er.get_string(rule.get("updateTime", ""))
                if batch_js_code is not None:
                    if not batch_pre_rule:
                        pre_val: Any = el
                    else:
                        pre_list = er._eval_combinators(batch_pre_rule, el)
                        if not pre_list:
                            pre_val = ""
                        elif len(pre_list) == 1:
                            pre_val = pre_list[0]
                        else:
                            pre_val = pre_list
                    raw_items.append((title, is_volume, update_time, pre_val, er))
                else:
                    ch_url = er.get_string(ch_url_rule_raw, is_url=True)
                    raw_items.append((title, is_volume, update_time, ch_url, er))

            resolved_urls: Optional[List[str]] = None
            if batch_js_code is not None and raw_items:
                try:
                    batch_out = self.js_runtime.eval_js_batch(
                        batch_js_code,
                        [it[3] for it in raw_items],
                        base_url=page_url,
                        source_ctx=source,
                        book_ctx=ctx_map,
                    )
                    from urllib.parse import urljoin as _urljoin

                    resolved_urls = []
                    for v in batch_out:
                        s = "" if v is None else str(v).strip()
                        if s and page_url:
                            s = _urljoin(page_url, s)
                        resolved_urls.append(s)
                except Exception:
                    resolved_urls = None

            format_js = str(rule.get("formatJs", "") or "").strip()
            formatted_titles: Optional[List[str]] = None
            if format_js and len(raw_items) >= 2 and is_pure_batchable_js(format_js):
                try:
                    ft_out = self.js_runtime.eval_js_batch(
                        format_js,
                        [it[0] for it in raw_items],
                        base_url=page_url,
                        source_ctx=source,
                        book_ctx=ctx_map,
                    )
                    formatted_titles = [str(v) if v is not None else raw_items[i][0] for i, v in enumerate(ft_out)]
                except Exception:
                    formatted_titles = None

            for idx_it, (title, is_volume, update_time, url_or_pre, er) in enumerate(raw_items):
                if batch_js_code is not None:
                    if resolved_urls is not None:
                        ch_url = resolved_urls[idx_it]
                    else:
                        ch_url = er.get_string(ch_url_rule_raw, is_url=True)
                else:
                    ch_url = str(url_or_pre or "")
                if formatted_titles is not None:
                    title = formatted_titles[idx_it]
                elif format_js:
                    try:
                        title = str(
                            self.js_runtime.eval_js(
                                format_js, result=title, base_url=page_url, source_ctx=source, book_ctx=ctx_map
                            )
                        )
                    except Exception:
                        pass
                page_chs.append(
                    {
                        "title": title,
                        "url": ch_url,
                        "is_volume": is_volume,
                        "update_time": update_time,
                    }
                )
            next_rule = rule.get("nextTocUrl", "")
            next_urls = ar.get_string_list(next_rule, is_url=True) if next_rule else []
            return page_chs, next_urls

        while pending_urls and pages < max_pages:
            # When nextTocUrl yielded multiple page URLs (e.g. index_1..index_25),
            # fetch them in parallel batches of up to 6 while preserving exact page order!
            remaining_budget = max_pages - pages
            batch: List[str] = []
            while pending_urls and len(batch) < min(6, remaining_budget):
                cand_u = pending_urls.pop(0)
                if cand_u and cand_u not in visited:
                    visited.add(cand_u)
                    batch.append(cand_u)
            if not batch:
                break
            pages += len(batch)
            if len(batch) == 1:
                page_chs, next_urls = _parse_toc_page(batch[0])
                chapters.extend(page_chs)
                for nu in next_urls:
                    if nu and nu not in visited and nu not in pending_urls:
                        pending_urls.append(nu)
            else:
                batch_results: List[Optional[tuple[List[Dict[str, Any]], List[str]]]] = [None] * len(batch)
                with ThreadPoolExecutor(max_workers=min(6, len(batch))) as toc_pool:
                    fmap = {toc_pool.submit(_parse_toc_page, u): i for i, u in enumerate(batch)}
                    for fut in as_completed(fmap):
                        idx_b = fmap[fut]
                        try:
                            batch_results[idx_b] = fut.result()
                        except Exception:
                            batch_results[idx_b] = ([], [])
                for res_item in batch_results:
                    if not res_item:
                        continue
                    page_chs, next_urls = res_item
                    chapters.extend(page_chs)
                    for nu in next_urls:
                        if nu and nu not in visited and nu not in pending_urls:
                            pending_urls.append(nu)
        remaining_unvisited = [u for u in pending_urls if u and u not in visited]
        if remaining_out is not None and remaining_unvisited:
            remaining_out.extend(remaining_unvisited)
        if visited_out is not None:
            visited_out.update(visited)
        if skip_finalize:
            return chapters
        return finalize_toc_chapters(
            chapters,
            reverse=is_reverse_toc,
            partial=bool(remaining_unvisited),
        )

    def get_chapter_content(
        self,
        source: Dict[str, Any],
        chapter_url: str,
        *,
        book_ctx: Optional[Dict[str, Any]] = None,
        chapter_title: str = "",
        max_pages: int = 10,
        timeout: float = 8.0,
        total_timeout: float = 14.0,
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
        deadline = time.monotonic() + max(2.0, float(total_timeout or 14.0))
        ch_ctx = {"title": str(chapter_title or ""), "name": str(chapter_title or ""), "url": str(chapter_url or "")}

        while current_url and current_url not in visited and pages < max_pages:
            remaining = deadline - time.monotonic()
            if pages > 0 and remaining <= 0.5:
                break
            page_timeout = min(max(2.0, float(timeout or 8.0)), max(2.0, remaining))
            visited.add(current_url)
            pages += 1
            try:
                resp = self._fetch(current_url, base_url=base_url, source=source, timeout=page_timeout)
            except Exception:
                if parts:
                    break
                raise
            final_url = resp.url or current_url
            ch_ctx["url"] = final_url
            content = apply_init_rule(
                resp.text,
                rule.get("init", ""),
                final_url,
                js_runtime=self.js_runtime,
                source_ctx=source,
                book_ctx=book_ctx,
                chapter_ctx=ch_ctx,
            )
            ar = AnalyzeRule(
                content,
                final_url,
                js_runtime=self.js_runtime,
                source_ctx=source,
                book_ctx=book_ctx,
                chapter_ctx=ch_ctx,
            )
            raw_html = ar.get_string(rule.get("content", ""))
            text, imgs = _strip_html_to_text(raw_html)
            for img in imgs:
                abs_img = urljoin(final_url, img)
                if abs_img not in all_images:
                    all_images.append(abs_img)
            if text:
                parts.append(text)
            elif pages > 1:
                break

            next_rule = rule.get("nextContentUrl", "")
            if not next_rule:
                break
            next_url = ar.get_string(next_rule, is_url=True)
            if next_url and next_url not in visited:
                current_url = next_url
            else:
                break

        cleaned = "\n\n".join(parts)
        cleaned = _apply_source_replace_regex(
            cleaned,
            rule.get("replaceRegex", ""),
            book_ctx=book_ctx,
            chapter_ctx=ch_ctx,
        )
        return {
            "url": final_url,
            "content": cleaned,
            "text": cleaned,
            "images": all_images,
            "pages_fetched": pages,
        }

    def search_multi_sources(
        self,
        sources: List[Dict[str, Any]],
        keyword: str,
        *,
        max_workers: int = 16,
        timeout_sec: float = 12.0,
        per_source_timeout: float = 5.0,
        max_results: int = 80,
        page: int = 1,
        stats_out: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        aggregated: Dict[str, Dict[str, Any]] = {}
        if not sources or not keyword.strip():
            return []
        valid_sources = [s for s in sources if isinstance(s, dict) and str(s.get("searchUrl") or "").strip()]
        if not valid_sources:
            return []
        workers = max(1, min(max_workers, len(valid_sources)))
        src_timeout = max(2.0, min(per_source_timeout, timeout_sec))
        checked = 0
        hit_sources: List[str] = []
        failed_sources: List[str] = []
        error_sources: List[str] = []
        timed_out_sources: List[str] = []
        overall_timed_out = False
        completed_urls: set[str] = set()
        cancel_event = threading.Event()
        slot_sem = threading.BoundedSemaphore(workers)

        def _run_one(src: Dict[str, Any]) -> List[Dict[str, Any]]:
            if cancel_event.is_set():
                raise TimeoutError("search cancelled")
            acquired = slot_sem.acquire(timeout=src_timeout)
            if not acquired:
                raise TimeoutError("search concurrency slot timed out")
            try:
                if cancel_event.is_set():
                    raise TimeoutError("search cancelled")
                try:
                    return self.search_books(
                        src,
                        keyword,
                        page,
                        timeout=src_timeout,
                        is_search=True,
                        cancel_event=cancel_event,
                    )
                except TypeError:
                    return self.search_books(src, keyword)
            finally:
                slot_sem.release()

        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            future_map = {
                pool.submit(_run_one, src): src
                for src in valid_sources
            }
            try:
                for fut in as_completed(future_map, timeout=timeout_sec):
                    src = future_map[fut]
                    s_url = str(src.get("bookSourceUrl") or "")
                    checked += 1
                    if s_url:
                        completed_urls.add(s_url)
                    try:
                        results = fut.result(timeout=0.5)
                    except (FuturesTimeoutError, TimeoutError):
                        if s_url:
                            timed_out_sources.append(s_url)
                            error_sources.append(s_url)
                        continue
                    except Exception:
                        if s_url:
                            failed_sources.append(s_url)
                            error_sources.append(s_url)
                        continue
                    if results:
                        if s_url:
                            hit_sources.append(s_url)
                    else:
                        if s_url:
                            failed_sources.append(s_url)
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
                    if max_results > 0 and len(aggregated) >= max_results and len(hit_sources) >= 3:
                        break
            except (FuturesTimeoutError, TimeoutError):
                # Graceful degradation: return results collected from responsive sources
                overall_timed_out = True
            finally:
                cancel_event.set()
            for fut, src in future_map.items():
                if not fut.done():
                    fut.cancel()
                s_url = str(src.get("bookSourceUrl") or "")
                if s_url and s_url not in completed_urls and s_url not in timed_out_sources:
                    timed_out_sources.append(s_url)
        finally:
            cancel_event.set()
            pool.shutdown(wait=False, cancel_futures=True)
        if stats_out is not None:
            stats_out["submitted"] = len(valid_sources)
            stats_out["checked"] = checked
            stats_out["hit_sources"] = hit_sources
            stats_out["failed_sources"] = failed_sources
            stats_out["error_sources"] = error_sources
            stats_out["timed_out_sources"] = timed_out_sources
            stats_out["timed_out"] = overall_timed_out
        return list(aggregated.values())
