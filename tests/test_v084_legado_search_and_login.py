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
    finalize_toc_chapters,
    normalize_book_key,
    parse_toc_list_order,
    source_toc_is_reverse,
)
from core.legado_net import (
    AnalyzeUrl,
    FetchResult,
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
from routes.reader_shelf import heal_duplicate_online_tocs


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

    def test_07_toc_reverse_dedup_drops_biquge_top_latest_chapters(self) -> None:
        # Classic biquge / listmain page: top 12 latest chapters (descending) followed by full chapters 1..407
        top_latest = [
            {"title": f"{i:03d}.章节{i}", "url": f"http://www.rulianshi.cc/b/{i}.html", "is_volume": False}
            for i in range(407, 395, -1)
        ]
        main_list = [
            {"title": f"{i:03d}.章节{i}", "url": f"http://www.rulianshi.cc/b/{i}.html", "is_volume": False}
            for i in range(1, 408)
        ]
        cleaned = finalize_toc_chapters(top_latest + main_list, reverse=False)
        self.assertEqual(len(cleaned), 407)
        self.assertEqual(cleaned[0]["title"], "001.章节1")
        self.assertEqual(cleaned[-1]["title"], "407.章节407")

        # Also handles leading latest chapters with DIFFERENT URLs but identical titles to tail
        diff_url_latest = [
            {"title": f"第{i}章 测试标题{i}", "url": f"http://m.example.com/latest/{i}.html", "is_volume": False}
            for i in range(60, 54, -1)
        ]
        main_diff = [
            {"title": f"第{i}章 测试标题{i}", "url": f"http://www.example.com/read/{i}.html", "is_volume": False}
            for i in range(1, 61)
        ]
        cleaned_diff = finalize_toc_chapters(diff_url_latest + main_diff, reverse=False)
        self.assertEqual(len(cleaned_diff), 60)
        self.assertEqual(cleaned_diff[0]["title"], "第1章 测试标题1")
        self.assertEqual(cleaned_diff[-1]["title"], "第60章 测试标题60")

        # Partial multi-page fast-start strips obvious descending high-number preview before ch 1..3
        partial_list = [
            {"title": f"{i:03d}.最新章{i}", "url": f"http://site.test/{i}.html", "is_volume": False}
            for i in range(407, 395, -1)
        ] + [
            {"title": f"{i:03d}.正文{i}", "url": f"http://site.test/{i}.html", "is_volume": False}
            for i in range(1, 51)
        ]
        cleaned_partial = finalize_toc_chapters(partial_list, reverse=False, partial=True)
        self.assertEqual(len(cleaned_partial), 50)
        self.assertEqual(cleaned_partial[0]["title"], "001.正文1")

    def test_08_multipage_reverse_toc_and_plus_prefix_rules(self) -> None:
        from unittest import mock

        self.assertEqual(parse_toc_list_order("-.chapters p"), (".chapters p", True))
        self.assertEqual(parse_toc_list_order("+@css:.cataloglist li a"), ("@css:.cataloglist li a", False))

        # `+` prefix works directly in AnalyzeRule
        ar_plus = AnalyzeRule('<div class="cataloglist"><li><a href="/1">第一章</a></li><li><a href="/2">第二章</a></li></div>', "https://site.test")
        els = ar_plus.get_elements("+@css:.cataloglist li a")
        self.assertEqual(len(els), 2)

        # Multi-page `-` reverse TOC: page 1 has ch 6..4, page 2 has ch 3..1
        # Must concatenate raw pages first, then reverse WHOLE list -> ch 1..6 (NOT [4,5,6,1,2,3]!)
        src = {
            "bookSourceName": "倒序分页源",
            "bookSourceUrl": "https://rev.example",
            "ruleToc": {
                "chapterList": "-.chapters a",
                "chapterName": "text",
                "chapterUrl": "href",
                "nextTocUrl": ".next@href",
            },
        }
        self.assertTrue(source_toc_is_reverse(src))
        pages = {
            "https://rev.example/toc/1": FetchResult(
                url="https://rev.example/toc/1",
                status=200,
                headers={},
                raw_bytes=b"",
                text='<div class="chapters"><a href="/c/6">第6章</a><a href="/c/5">第5章</a><a href="/c/4">第4章</a></div><a class="next" href="/toc/2">下页</a>',
                encoding="utf-8",
            ),
            "https://rev.example/toc/2": FetchResult(
                url="https://rev.example/toc/2",
                status=200,
                headers={},
                raw_bytes=b"",
                text='<div class="chapters"><a href="/c/3">第3章</a><a href="/c/2">第2章</a><a href="/c/1">第1章</a></div>',
                encoding="utf-8",
            ),
        }

        def _fake_fetch(analyzed, **kwargs):
            u = analyzed.url if isinstance(analyzed, AnalyzeUrl) else str(analyzed)
            return pages[u]

        eng = LegadoEngine()
        with mock.patch("core.legado_engine.fetch_url", side_effect=_fake_fetch):
            toc = eng.get_toc(src, "https://rev.example/toc/1", max_pages=10)
        self.assertEqual([c["title"] for c in toc], ["第1章", "第2章", "第3章", "第4章", "第5章", "第6章"])

    def test_09_upsert_chapters_prune_cache_invalidation_and_startup_heal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = ReaderDB(Path(td))
            try:
                db.upsert_book(
                    {
                        "book_id": "bk_dup_test",
                        "book_url": "http://www.rulianshi.cc/b/",
                        "origin": "http://www.rulianshi.org/",
                        "origin_name": "白色小说",
                        "name": "测试书",
                        "author": "测试作者",
                        "total_chapters": 5,
                        "dur_chapter_index": 0,
                        "dur_chapter_title": "第3章",
                    }
                )
                # Broken TOC saved previously: [ch3, ch2, ch1, ch2, ch3]
                broken_rows = [
                    {"chapter_index": 0, "title": "第3章", "chapter_url": "http://www.rulianshi.cc/b/3.html"},
                    {"chapter_index": 1, "title": "第2章", "chapter_url": "http://www.rulianshi.cc/b/2.html"},
                    {"chapter_index": 2, "title": "第1章", "chapter_url": "http://www.rulianshi.cc/b/1.html"},
                    {"chapter_index": 3, "title": "第2章", "chapter_url": "http://www.rulianshi.cc/b/2.html"},
                    {"chapter_index": 4, "title": "第3章", "chapter_url": "http://www.rulianshi.cc/b/3.html"},
                ]
                db.upsert_chapters("bk_dup_test", broken_rows)
                db.put_chapter_content("bk_dup_test", 0, "这是第3章的旧缓存正文", title="第3章")
                self.assertEqual(db.get_chapter_content("bk_dup_test", 0), "这是第3章的旧缓存正文")

                # 1) Test startup auto-heal removes duplicates, prunes excess rows, and clears shifted stale cache
                healed_cnt = heal_duplicate_online_tocs(db)
                self.assertEqual(healed_cnt, 1)
                chs = db.list_chapters("bk_dup_test")
                self.assertEqual([c["title"] for c in chs], ["第1章", "第2章", "第3章"])
                self.assertIsNone(db.get_chapter_content("bk_dup_test", 0))
                bk = db.get_book("bk_dup_test")
                self.assertEqual(bk["total_chapters"], 3)
                self.assertEqual(bk["dur_chapter_index"], 0)
                self.assertEqual(bk["dur_chapter_title"], "第1章")

                # 2) Test upsert_chapters(prune_excess=True) invalidates cache when chapter_url changes at index 0
                db.put_chapter_content("bk_dup_test", 0, "第1章旧内容", title="第1章")
                self.assertEqual(db.get_chapter_content("bk_dup_test", 0), "第1章旧内容")
                db.upsert_chapters(
                    "bk_dup_test",
                    [
                        {"chapter_index": 0, "title": "第0章 序章", "chapter_url": "http://www.rulianshi.cc/b/0.html"},
                        {"chapter_index": 1, "title": "第1章", "chapter_url": "http://www.rulianshi.cc/b/1.html"},
                    ],
                    prune_excess=True,
                )
                chs2 = db.list_chapters("bk_dup_test")
                self.assertEqual(len(chs2), 2)
                self.assertIsNone(db.get_chapter_content("bk_dup_test", 0))
            finally:
                db.close_all()


if __name__ == "__main__":
    unittest.main()
