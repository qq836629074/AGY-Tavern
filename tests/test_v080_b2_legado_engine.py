"""Offline unit tests for AGY-Tavern v0.8.0 Batch B2 (Legado engine, net, QuickJS sandbox, WebView bridge, demo sources)."""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.legado_demo_sources import get_demo_book_sources, seed_demo_sources_if_empty
from core.legado_engine import (
    LegadoEngine,
    match_chapter_for_source_switch,
    normalize_book_key,
    parse_chinese_chapter_number,
)
from core.legado_js_runtime import (
    JsRuntimeError,
    JsSandboxViolation,
    LegadoJsRuntime,
    detect_js_risks,
    quickjs_available,
)
from core.legado_net import (
    AnalyzeUrl,
    FetchResult,
    SSRFError,
    SourceCookieJar,
    is_blocked_ip,
    validate_public_url,
)
from core.legado_rules import AnalyzeRule, apply_init_rule, inspect_book_source
from core.legado_webview_bridge import WebViewBridge, register_android_webview_handler
from core.reader_db import ReaderDB, close_reader_db


def _make_fetch(url: str, text: str, status: int = 200) -> FetchResult:
    raw = text.encode("utf-8")
    return FetchResult(url=url, status=status, headers={"Content-Type": "text/html; charset=utf-8"}, raw_bytes=raw, text=text, encoding="utf-8")


class TestV080B2LegadoEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        register_android_webview_handler(None)
        close_reader_db()
        self._tmp.cleanup()

    def test_01_ssrf_guards(self) -> None:
        for ip in ("127.0.0.1", "10.0.0.5", "172.16.1.1", "192.168.1.2", "169.254.169.254", "100.64.0.1", "::1", "fc00::1", "fe80::1"):
            self.assertTrue(is_blocked_ip(ip), f"Expected blocked IP: {ip}")
        self.assertFalse(is_blocked_ip("93.184.216.34"))

        for bad_url in ("file:///etc/passwd", "ftp://example.com/a", "http://127.0.0.1:8080/x", "http://[::1]/x"):
            with self.assertRaises(SSRFError):
                validate_public_url(bad_url)

        fake_priv = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 80))]
        with mock.patch("socket.getaddrinfo", return_value=fake_priv):
            with self.assertRaises(SSRFError):
                validate_public_url("https://internal.example.test/book")

        fake_pub = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with mock.patch("socket.getaddrinfo", return_value=fake_pub):
            self.assertEqual(validate_public_url("https://example.com/book"), "https://example.com/book")

    def test_02_analyze_url_relaxed_option_gbk_and_omit_first_page(self) -> None:
        a1 = AnalyzeUrl("https://book.example.com/list/<,page_{{page}}.html>", page=1)
        self.assertEqual(a1.url, "https://book.example.com/list/")
        a2 = AnalyzeUrl("https://book.example.com/list/<,page_{{page}}.html>", page=3)
        self.assertEqual(a2.url, "https://book.example.com/list/page_3.html")

        raw = "https://book.example.com/search,{method: 'POST', charset: 'gbk', body: 'q={{key}}&offset={{(page-1)*20}}'}"
        ap = AnalyzeUrl(raw, key="修仙", page=3)
        self.assertEqual(ap.method, "POST")
        self.assertIn("offset=40", ap.body or "")
        # "修仙" in GBK is %D0%DE%CF%C9
        self.assertIn("%D0%DE%CF%C9", (ap.body or "").upper())

        aj = AnalyzeUrl('/api/v1/search,{"method":"POST","body":"{\\"q\\":\\"{{key}}\\"}"}', base_url="https://api.example.com/", key="剑来")
        self.assertEqual(aj.url, "https://api.example.com/api/v1/search")
        self.assertEqual(aj.method, "POST")
        self.assertIn("剑来", aj.body or "")

    def test_03_isolated_cookie_jar_sqlite_persistence(self) -> None:
        db = ReaderDB(self.root)
        jar_a = SourceCookieJar(source_url="https://src-a.example", db=db)
        jar_b = SourceCookieJar(source_url="https://src-b.example", db=db)
        jar_a.set_cookie_string("https://shared.example/ch1", "sid=AAA; theme=dark")
        jar_b.set_cookie_string("https://shared.example/ch1", "sid=BBB")

        self.assertIn("sid=AAA", jar_a.get_cookie_header("https://shared.example/ch2"))
        self.assertIn("sid=BBB", jar_b.get_cookie_header("https://shared.example/ch2"))

        jar_a_reloaded = SourceCookieJar(source_url="https://src-a.example", db=db)
        self.assertIn("sid=AAA", jar_a_reloaded.get_cookie_header("https://shared.example/ch3"))

    def test_04_analyze_rule_pipeline(self) -> None:
        html = """
        <html><body>
          <div class="book">
            <a href="/b/1">主书名<span>广告标签</span></a>
            <ul class="list">
              <li><a href="/c/1">第一章</a></li>
              <li><a href="/c/2">第二章</a></li>
              <li><a href="/c/3">第三章</a></li>
            </ul>
          </div>
        </body></html>
        """
        rule = AnalyzeRule(html, base_url="https://novel.example/")
        self.assertEqual(rule.get_string("class.book@tag.a.0@href", is_url=True), "https://novel.example/b/1")
        self.assertEqual(rule.get_string("class.book@tag.a.0@ownText"), "主书名")
        ch_urls = rule.get_string_list("//ul[@class='list']/li/a/@href", is_url=True)
        self.assertEqual(ch_urls, ["https://novel.example/c/1", "https://novel.example/c/2", "https://novel.example/c/3"])

        # Exclusion index and reverse
        excl = rule.get_string_list("class.list@tag.li!-1@tag.a@text")
        self.assertEqual(excl, ["第一章", "第二章"])
        rev = rule.get_string_list("-class.list@tag.li@tag.a@text")
        self.assertEqual(rev, ["第三章", "第二章", "第一章"])

        # Combinators || && and regex replacement
        self.assertEqual(rule.get_string("class.missing@text||class.book@tag.a.0@ownText##主##新"), "新书名")

        # JSONPath + init + @put/@get
        jdata = json.dumps({"data": {"items": [{"title": "甲", "url": "/1"}, {"title": "乙", "url": "/2"}]}}, ensure_ascii=False)
        init_res = apply_init_rule(jdata, "$.data", base_url="https://api.example/")
        jrule = AnalyzeRule(init_res, base_url="https://api.example/")
        self.assertEqual(jrule.get_string_list("$.items[*].title"), ["甲", "乙"])
        self.assertEqual(jrule.get_string("@put:{t:$.items[0].title}@get:{t}"), "甲")

    def test_05_inspect_book_source_traffic_lights(self) -> None:
        green_src = {"bookSourceName": "静态源", "bookSourceUrl": "https://g.example", "bookSourceType": 0, "ruleSearch": {"bookList": "class.item"}}
        yellow_src = {"bookSourceName": "过盾源", "bookSourceUrl": "https://y.example", "bookSourceType": 0, "searchUrl": "https://y.example/s,{webView:true}"}
        red_reflect = {"bookSourceName": "反射源", "bookSourceUrl": "https://r1.example", "bookSourceType": 0, "ruleContent": {"content": "<js>Packages.java.io.File('/x')</js>"}}
        red_manga = {"bookSourceName": "漫画源", "bookSourceUrl": "https://r2.example", "bookSourceType": 2}

        self.assertEqual(inspect_book_source(green_src)["level"], "green")
        self.assertTrue(inspect_book_source(green_src)["enabled_recommended"])
        self.assertEqual(inspect_book_source(yellow_src)["level"], "yellow")
        self.assertEqual(inspect_book_source(red_reflect)["level"], "red")
        self.assertFalse(inspect_book_source(red_reflect)["enabled_recommended"])
        self.assertEqual(inspect_book_source(red_manga)["level"], "red")

    def test_06_js_runtime_sandbox_and_risk_detection(self) -> None:
        self.assertTrue(detect_js_risks("var x = Packages.java.lang.Runtime.getRuntime();"))
        rt = LegadoJsRuntime(timeout_ms=200)
        with self.assertRaises(JsSandboxViolation):
            rt.eval_js("Packages.java.lang.Runtime.getRuntime()")
        if quickjs_available():
            out = rt.eval_js("java.put('k', java.base64Encode('hi')); java.get('k');")
            self.assertEqual(out, "aGk=")
        else:
            with self.assertRaises(JsRuntimeError):
                rt.eval_js("1 + 1")

    def test_07_engine_full_pipeline_book_url_pattern_volume_and_multipage(self) -> None:
        src = {
            "bookSourceName": "Mock源",
            "bookSourceUrl": "https://mock.example",
            "bookSourceType": 0,
            "bookUrlPattern": r".*/book/\d+$",
            "searchUrl": "https://mock.example/search?q={{key}}",
            "ruleSearch": {"bookList": "class.item", "name": "tag.a@text", "bookUrl": "tag.a@href"},
            "ruleBookInfo": {"name": "class.title@text", "author": "class.author@text", "tocUrl": "class.toc-link@href"},
            "ruleToc": {
                "chapterList": "class.toc@tag.li",
                "chapterName": "tag.a@text||ownText",
                "chapterUrl": "tag.a@href",
                "isVolume": "class.vol",
                "nextTocUrl": "class.next-toc@href",
            },
            "ruleContent": {
                "content": "id.content@html",
                "nextContentUrl": "class.next-page@href",
                "replaceRegex": "##广告词##",
                "imageStyle": "FULL",
            },
        }
        pages = {
            "https://mock.example/search?q=%E7%9B%B4%E8%BE%BE": _make_fetch(
                "https://mock.example/book/99",
                '<div class="title">直达测试书</div><div class="author">作者甲</div><a class="toc-link" href="/toc/99/1">目录</a>',
            ),
            "https://mock.example/toc/99/1": _make_fetch(
                "https://mock.example/toc/99/1",
                '<ul class="toc"><li class="vol">第一卷 初入江湖</li><li><a href="/ch/1">第一章 起步</a></li></ul><a class="next-toc" href="/toc/99/2">下一页</a>',
            ),
            "https://mock.example/toc/99/2": _make_fetch(
                "https://mock.example/toc/99/2",
                '<ul class="toc"><li><a href="/ch/2">第二章 进阶</a></li></ul><a class="next-toc" href="/toc/99/1">回环页</a>',
            ),
            "https://mock.example/ch/1": _make_fetch(
                "https://mock.example/ch/1",
                '<div id="content"><p>第一页正文广告词</p><img src="/img/1.jpg"></div><a class="next-page" href="/ch/1_2">下页</a>',
            ),
            "https://mock.example/ch/1_2": _make_fetch(
                "https://mock.example/ch/1_2",
                '<div id="content"><p>第二页续文</p></div>',
            ),
        }

        def _fake_fetch(analyzed, **kwargs):
            u = analyzed.url if isinstance(analyzed, AnalyzeUrl) else str(analyzed)
            if u not in pages:
                raise AssertionError(f"Unexpected URL fetched: {u}")
            return pages[u]

        eng = LegadoEngine()
        with mock.patch("core.legado_engine.fetch_url", side_effect=_fake_fetch):
            hits = eng.search_books(src, "直达")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["name"], "直达测试书")
            self.assertEqual(hits[0]["bookUrl"], "https://mock.example/book/99")

            toc = eng.get_toc(src, "https://mock.example/toc/99/1")
            self.assertEqual(len(toc), 3)
            self.assertTrue(toc[0]["is_volume"])
            self.assertEqual(toc[1]["title"], "第一章 起步")
            self.assertEqual(toc[2]["title"], "第二章 进阶")

            ch = eng.get_chapter_content(src, "https://mock.example/ch/1")
            self.assertEqual(ch["pages_fetched"], 2)
            self.assertIn("第一页正文", ch["text"])
            self.assertIn("第二页续文", ch["text"])
            self.assertNotIn("广告词", ch["text"])
            self.assertIn("https://mock.example/img/1.jpg", ch["images"])

    def test_08_multi_source_search_and_chapter_switch(self) -> None:
        self.assertEqual(normalize_book_key("《凡人修仙传》", "忘语"), normalize_book_key("凡人修仙传", "忘语"))
        self.assertEqual(parse_chinese_chapter_number("第一百二十三章 决战青云"), 123)
        self.assertEqual(parse_chinese_chapter_number("第十二节 暗流"), 12)
        self.assertEqual(parse_chinese_chapter_number("第35回 终局"), 35)

        target_toc = [
            {"title": "序章"},
            {"title": "第122章 前夜"},
            {"title": "第123章 决战青云"},
            {"title": "第124章 余波"},
        ]
        self.assertEqual(match_chapter_for_source_switch("第一百二十三章 决战", 2, 4, target_toc), 2)
        fuzzy_toc = [{"title": "引子"}, {"title": "寒风中的决战青云峰"}, {"title": "尾声"}]
        self.assertEqual(match_chapter_for_source_switch("决战青云峰之夜", 1, 3, fuzzy_toc), 1)

        s_ok = {"bookSourceName": "好源", "bookSourceUrl": "https://ok.example", "searchUrl": "https://ok.example/s?q={{key}}", "ruleSearch": {}}
        s_bad = {"bookSourceName": "坏源", "bookSourceUrl": "https://bad.example", "searchUrl": "https://bad.example/s?q={{key}}", "ruleSearch": {}}
        eng = LegadoEngine()

        def _fake_search(source, kw, page=1):
            if source["bookSourceUrl"] == "https://bad.example":
                raise RuntimeError("boom")
            return [{"name": "《测试书》", "author": "甲", "bookUrl": "https://ok.example/b/1"}]

        with mock.patch.object(eng, "search_books", side_effect=_fake_search):
            agg = eng.search_multi_sources([s_ok, s_bad], "测试")
            self.assertEqual(len(agg), 1)
            self.assertEqual(len(agg[0]["sources"]), 1)

    def test_09_webview_bridge_android_callback_and_cookie_writeback(self) -> None:
        db = ReaderDB(self.root)
        jar = SourceCookieJar(source_url="https://cf.example", db=db)

        def _android_cb(url, headers, web_js, source_regex, timeout_sec):
            return {
                "url": url,
                "html": "<html><body>passed challenge</body></html>",
                "cookies": {"cf_clearance": "token_xyz_123"},
            }

        register_android_webview_handler(_android_cb)
        with mock.patch("core.legado_webview_bridge.validate_public_url", side_effect=lambda u, **kw: u):
            res = WebViewBridge().fetch("https://cf.example/book/1", cookie_jar=jar, source_url="https://cf.example")
        self.assertIn("passed challenge", res.html)
        self.assertIn("cf_clearance=token_xyz_123", jar.get_cookie_header("https://cf.example/book/2"))

    def test_10_demo_sources_green_and_idempotent_seed(self) -> None:
        demos = get_demo_book_sources()
        self.assertEqual(len(demos), 2)
        for src in demos:
            self.assertEqual(inspect_book_source(src)["level"], "green")

        db = ReaderDB(self.root)
        n1 = seed_demo_sources_if_empty(db)
        n2 = seed_demo_sources_if_empty(db)
        self.assertEqual(n1, 2)
        self.assertEqual(n2, 0)


if __name__ == "__main__":
    unittest.main()
