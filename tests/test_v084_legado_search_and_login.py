"""Regression tests for v0.8.4 Legado search isolation, rule fixes, CookieJar domain matching, and loginUrl resolution."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from core.legado_engine import (
    LegadoEngine,
    _apply_source_replace_regex,
    clean_author_display,
    normalize_book_key,
)
from core.legado_net import (
    SourceCookieJar,
    _GLOBAL_SEMAPHORE,
    _get_search_semaphore,
    fetch_url,
)
from core.legado_rules import AnalyzeRule
from core.reader_db import ReaderDB
from routes.legado_sources import (
    _aggregate_search_results,
    resolve_source_login_url,
)


class TestV084LegadoSearchAndLogin(unittest.TestCase):
    def test_01_author_cleaning_and_book_key_merge(self) -> None:
        self.assertEqual(clean_author_display("作者：梦很轻"), "梦很轻")
        self.assertEqual(clean_author_display("梦很轻著"), "梦很轻")
        self.assertEqual(clean_author_display("文/梦很轻 作品"), "梦很轻")

        k1 = normalize_book_key("穿成丧尸小萝莉，凤傲天求放过", "梦很轻")
        k2 = normalize_book_key("穿成丧尸小萝莉，凤傲天求放过", "作者：梦很轻")
        k3 = normalize_book_key("穿成丧尸小萝莉，凤傲天求放过", "梦很轻著")
        self.assertEqual(k1, k2)
        self.assertEqual(k2, k3)

        merged = _aggregate_search_results(
            [
                {
                    "name": "穿成丧尸小萝莉，凤傲天求放过",
                    "author": "梦很轻",
                    "source_url": "http://www.a.com",
                    "source_name": "源A",
                    "book_url": "http://www.a.com/book/1",
                    "source_weight": 120,
                },
                {
                    "name": "穿成丧尸小萝莉，凤傲天求放过",
                    "author": "作者：梦很轻",
                    "source_url": "http://m.b.com#",
                    "source_name": "源B",
                    "book_url": "http://m.b.com/1",
                    "source_weight": 160,
                },
                {
                    "name": "穿成丧尸小萝莉，凤傲天求放过",
                    "author": "梦很轻著",
                    "source_url": "http://m.c.com/",
                    "source_name": "源C",
                    "book_url": "http://m.c.com/book/1",
                    "source_weight": 80,
                },
                {
                    "name": "穿成丧尸小萝莉，凤傲天求放过",
                    "author": "梦很轻",
                    "source_url": "http://broken.com",
                    "source_name": "空链接源",
                    "book_url": "",
                },
            ],
            keyword="穿成丧尸小萝莉，凤傲天求放过",
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source_count"], 3)
        # Highest weight source ordered first
        self.assertEqual(merged[0]["sources"][0]["source_name"], "源B")
        self.assertEqual(merged[0]["sources"][0]["source_host"], "m.b.com")

    def test_02_xpath_self_or_descendant_on_list_item(self) -> None:
        html = '<ul class="list"><li><a href="/book/457729/index.html"><img src="/c.jpg"/></a><p class="bookname"><a href="/book/457729/index.html">穿成丧尸小萝莉，凤傲天求放过</a></p></li></ul>'
        ar = AnalyzeRule(html, "https://m.88xiaoshuo.net")
        els = ar.get_elements("//ul[@class='list']/li")
        self.assertEqual(len(els), 1)
        item_ar = AnalyzeRule(els[0], "https://m.88xiaoshuo.net")
        url = item_ar.get_string("//li/a[1]/@href", is_url=True)
        self.assertEqual(url, "https://m.88xiaoshuo.net/book/457729/index.html")

    def test_03_chapter_title_template_in_content_regex_never_erases_body(self) -> None:
        html = '<div id="chaptercontent">001.只可惜(修)<br/>正文第一段内容在这里。<br/>最新网址：example.com</div>'
        # 1) With chapter_ctx provided, exact title (even with regex metachars `.` and `()`) is stripped cleanly
        ar = AnalyzeRule(
            html,
            "http://m.example.org/1.html",
            chapter_ctx={"title": "001.只可惜(修)", "name": "001.只可惜(修)"},
        )
        out = ar.get_string("#chaptercontent@html##{{chapter.title}}|最新网址.*")
        self.assertIn("正文第一段内容在这里。", out)
        self.assertNotIn("001.只可惜(修)", out)
        self.assertNotIn("最新网址", out)

        # 2) Even when chapter_ctx is MISSING, `{{chapter.title}}.*` MUST NOT degrade to `.*` and wipe the chapter!
        ar_empty = AnalyzeRule(html, "http://m.example.org/1.html")
        out_empty = ar_empty.get_string("#chaptercontent@html##{{chapter.title}}.*|最新网址.*")
        self.assertIn("正文第一段内容在这里。", out_empty)
        self.assertNotIn("最新网址", out_empty)

        # 3) Same protection in _apply_source_replace_regex
        cleaned = _apply_source_replace_regex(
            "第一章 标题\n正文内容很长",
            "##{{chapter.title}}.*|{{book.name}}",
            book_ctx={},
            chapter_ctx={},
        )
        self.assertIn("正文内容很长", cleaned)

    def test_04_cookie_jar_subdomain_matching_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = ReaderDB(Path(td))
            try:
                jar = SourceCookieJar(db=db, source_url="https://www.yodu.org##")
                jar.set_cookie_string("https://login.yodu.org/auth", "uid=42; tok=abc", source_url="https://www.yodu.org##")

                # Subdomain sharing within the SAME source_url works
                hdr_www = jar.get_cookie_header("https://www.yodu.org/book/1", source_url="https://www.yodu.org##")
                self.assertIn("uid=42", hdr_www)
                self.assertIn("tok=abc", hdr_www)

                # Different source_url stays strictly isolated (no cross-source leak)
                hdr_other = jar.get_cookie_header("https://www.yodu.org/book/1", source_url="https://other.source.org")
                self.assertEqual(hdr_other, "")

                # Snapshot loads into memory without keeping DB handle
                snap = SourceCookieJar.from_db_snapshot(db)
                self.assertIsNone(snap._db)
                self.assertIn("uid=42", snap.get_cookie_header("https://api.yodu.org/s", source_url="https://www.yodu.org##"))

                # Removal clears all subdomains for that source_url
                jar.remove_cookie("https://www.yodu.org##", source_url="https://www.yodu.org##")
                self.assertEqual(jar.get_cookie_header("https://www.yodu.org/book/1", source_url="https://www.yodu.org##"), "")
            finally:
                db.close_all()

    def test_05_resolve_source_login_url_patterns(self) -> None:
        # Real explicit login URL
        u, exp = resolve_source_login_url({"bookSourceUrl": "https://www.yodu.org", "loginUrl": "https://www.yodu.org/userdetail.php"})
        self.assertEqual(u, "https://www.yodu.org/userdetail.php")
        self.assertTrue(exp)

        # Relative login path
        u, exp = resolve_source_login_url({"bookSourceUrl": "https://www.hanwujinian.com##", "loginUrl": "/login.php"})
        self.assertEqual(u, "https://www.hanwujinian.com/login.php")
        self.assertTrue(exp)

        # Placeholder JSON {"url": "null"} falls back to homepage
        u, exp = resolve_source_login_url({"bookSourceUrl": "http://www.65xs.net#", "loginUrl": '{\n  "url": "null"\n}'})
        self.assertEqual(u, "http://www.65xs.net")
        self.assertFalse(exp)

        # JS snippet in loginUrl falls back to cleaned bookSourceUrl
        u, exp = resolve_source_login_url({"bookSourceUrl": "https://api.v2.sukimon.me:45554", "loginUrl": "// login\nfunction login_() { return 1; }"})
        self.assertEqual(u, "https://api.v2.sukimon.me:45554")
        self.assertFalse(exp)

        # Non-URL bookSourceUrl falls back to searchUrl origin
        u, exp = resolve_source_login_url({"bookSourceUrl": "DragonQuestQBqq1", "searchUrl": "https://so.html5.qq.com/ajax?q={{key}}"})
        self.assertEqual(u, "https://so.html5.qq.com")
        self.assertFalse(exp)

    def test_06_search_semaphore_isolated_and_cancel_fast_abort(self) -> None:
        # Interactive semaphore and search semaphore are distinct objects
        search_sem = _get_search_semaphore()
        self.assertIsNot(search_sem, _GLOBAL_SEMAPHORE)

        # Cancel event aborts fetch_url immediately without network I/O
        ev = threading.Event()
        ev.set()
        with self.assertRaises(Exception) as ctx:
            fetch_url("https://example.com/", is_search=True, cancel_event=ev)
        self.assertIn("cancel", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main()
