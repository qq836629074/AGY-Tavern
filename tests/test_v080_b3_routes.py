"""v0.8.0 B3 后端路由回归与集成测试（离线 Mock，零外网依赖）。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

from core.reader_db import close_reader_db, get_reader_db
import routes


class _FakeStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.data_dir = root / "data"


class _FakeHandler:
    """轻量模拟 TavernRequestHandler，用于直接测试 routes 分发器。"""

    def __init__(self, store: _FakeStore) -> None:
        self.store = store
        self.status: int | None = None
        self.content_type: str | None = None
        self.body_bytes: bytes = b""
        self.json_data: dict | list | None = None
        self.extra_headers: dict[str, str] = {}

    def _send_json(self, payload: object, status: int = 200) -> None:
        self.status = status
        self.content_type = "application/json; charset=utf-8"
        self.json_data = payload  # type: ignore[assignment]
        self.body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.content_type = content_type
        self.body_bytes = data
        self.extra_headers = dict(extra_headers or {})


def _dispatch_get(store: _FakeStore, url: str) -> _FakeHandler:
    h = _FakeHandler(store)
    parsed = urlparse(url)
    for fn in routes.GET_DISPATCHERS:
        if fn(h, parsed.path, parsed):
            return h
    raise AssertionError(f"GET route not matched: {url}")


def _dispatch_post(store: _FakeStore, path: str, body: dict) -> _FakeHandler:
    h = _FakeHandler(store)
    parsed = urlparse(path)
    for fn in routes.POST_DISPATCHERS:
        if fn(h, parsed.path, parsed, body):
            return h
    raise AssertionError(f"POST route not matched: {path}")


class TestV080B3Routes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "data").mkdir(parents=True, exist_ok=True)
        self.store = _FakeStore(self.root)

    def tearDown(self) -> None:
        close_reader_db(self.root)
        self._tmp.cleanup()

    def test_shelf_crud_bookmarks_stats_progress_and_export(self) -> None:
        # 1. 初次拉书架会自动触发幂等迁移与演示源播种
        r = _dispatch_get(self.store, "/api/reader/shelf")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.json_data["ok"])

        # 2. 加入一本本地书
        r_add = _dispatch_post(
            self.store,
            "/api/reader/shelf/add",
            {
                "book_id": "bk_test_01",
                "name": "测试轻小说",
                "author": "猫猫作者",
                "origin": "local",
                "group_name": "追更",
            },
        )
        self.assertEqual(r_add.status, 200)
        self.assertEqual(r_add.json_data["book"]["book_id"], "bk_test_01")

        # 写入两章缓存内容
        db = get_reader_db(self.root)
        db.upsert_chapters(
            "bk_test_01",
            [
                {"chapter_index": 0, "title": "第一章 初遇", "char_count": 20},
                {"chapter_index": 1, "title": "第二章 启程", "char_count": 22},
            ],
        )
        db.put_chapter_content("bk_test_01", 0, "第一章正文内容测试。", title="第一章 初遇")
        db.put_chapter_content("bk_test_01", 1, "第二章正文内容测试。", title="第二章 启程")

        # 3. 读章 + 进度
        r_ch = _dispatch_get(self.store, "/api/reader/chapter?book_id=bk_test_01&index=1&include_toc=1")
        self.assertEqual(r_ch.status, 200)
        self.assertEqual(r_ch.json_data["title"], "第二章 启程")
        self.assertIn("第二章正文", r_ch.json_data["content"])
        self.assertEqual(len(r_ch.json_data["toc"]), 2)

        r_prog = _dispatch_post(
            self.store,
            "/api/reader/progress",
            {
                "book_id": "bk_test_01",
                "chapter_index": 1,
                "char_offset": 10,
                "scroll_ratio": 0.5,
                "chapter_title": "第二章 启程",
            },
        )
        self.assertEqual(r_prog.status, 200)

        # 4. 更新书架元信息（置顶 / 分组 / 禁更新）
        r_upd = _dispatch_post(
            self.store,
            "/api/reader/shelf/update",
            {"book_id": "bk_test_01", "is_pinned": 1, "can_update": 0, "group_name": "置顶精选"},
        )
        self.assertEqual(r_upd.status, 200)
        self.assertEqual(r_upd.json_data["book"]["is_pinned"], 1)

        # 5. 书签增删
        r_bm = _dispatch_post(
            self.store,
            "/api/reader/bookmarks/add",
            {"book_id": "bk_test_01", "chapter_index": 1, "char_offset": 5, "quote_text": "正文内容", "note": "亮点"},
        )
        self.assertEqual(r_bm.status, 200)
        bm_id = r_bm.json_data["bookmark"]["bookmark_id"]
        r_bms = _dispatch_get(self.store, "/api/reader/bookmarks?book_id=bk_test_01")
        self.assertEqual(len(r_bms.json_data["bookmarks"]), 1)
        r_bmd = _dispatch_post(self.store, "/api/reader/bookmarks/delete", {"bookmark_id": bm_id})
        self.assertEqual(r_bmd.status, 200)
        r_bms2 = _dispatch_get(self.store, "/api/reader/bookmarks?book_id=bk_test_01")
        self.assertEqual(len(r_bms2.json_data["bookmarks"]), 0)

        # 6. 阅读统计
        r_st1 = _dispatch_post(
            self.store,
            "/api/reader/stats/record",
            {"book_id": "bk_test_01", "read_seconds": 120, "chars_read": 1500, "chapters_finished": 1},
        )
        self.assertEqual(r_st1.status, 200)
        r_st2 = _dispatch_get(self.store, "/api/reader/stats?days=7")
        self.assertEqual(r_st2.status, 200)
        self.assertGreaterEqual(r_st2.json_data["summary"]["total_seconds"], 120)

        # 7. TXT 导出
        r_txt = _dispatch_get(self.store, "/api/reader/export_txt?book_id=bk_test_01")
        self.assertEqual(r_txt.status, 200)
        exported = r_txt.body_bytes.decode("utf-8")
        self.assertIn("第一章 初遇", exported)
        self.assertIn("第二章正文内容测试", exported)

        # 8. 软删除
        r_del = _dispatch_post(self.store, "/api/reader/shelf/delete", {"book_id": "bk_test_01"})
        self.assertEqual(r_del.status, 200)
        r_shelf_after = _dispatch_get(self.store, "/api/reader/shelf")
        self.assertEqual(len(r_shelf_after.json_data["books"]), 0)

    def test_image_proxy_ssrf_blocked(self) -> None:
        r = _dispatch_get(self.store, "/api/reader/image_proxy?url=http://127.0.0.1:8080/secret.png")
        self.assertEqual(r.status, 403)

    def test_legado_sources_import_health_export_search_and_switch(self) -> None:
        # 1. 导入 3 个书源：绿灯、黄灯（webView）、红灯（Packages 反射）
        sample_sources = [
            {
                "bookSourceUrl": "https://green.example.com",
                "bookSourceName": "绿灯源",
                "bookSourceGroup": "测试组",
                "bookSourceType": 0,
                "enabled": True,
                "searchUrl": "https://green.example.com/s?q={{key}}",
            },
            {
                "bookSourceUrl": "https://yellow.example.com",
                "bookSourceName": "黄灯过盾源",
                "bookSourceGroup": "测试组",
                "bookSourceType": 0,
                "enabled": True,
                "searchUrl": "https://yellow.example.com/s?q={{key}},{\"webView\":true}",
            },
            {
                "bookSourceUrl": "https://red.example.com",
                "bookSourceName": "红灯反射源",
                "bookSourceGroup": "高危",
                "bookSourceType": 0,
                "enabled": True,
                "ruleSearch": {"bookList": "<js>Packages.java.lang.Runtime.getRuntime()</js>"},
            },
        ]
        r_imp = _dispatch_post(self.store, "/api/legado/sources/import", {"sources": sample_sources})
        self.assertEqual(r_imp.status, 200)
        self.assertTrue(r_imp.json_data["ok"])
        self.assertEqual(r_imp.json_data["counts"]["red"], 1)

        # 红灯源必须默认禁用
        r_list = _dispatch_get(self.store, "/api/legado/sources")
        self.assertEqual(r_list.status, 200)
        by_url = {s["source_url"]: s for s in r_list.json_data["sources"]}
        self.assertEqual(by_url["https://red.example.com"]["health_level"], "red")
        self.assertEqual(by_url["https://red.example.com"]["enabled"], 0)
        self.assertEqual(by_url["https://yellow.example.com"]["health_level"], "yellow")

        # 导出 JSON
        r_exp = _dispatch_get(self.store, "/api/legado/sources/export?format=json")
        self.assertEqual(r_exp.status, 200)
        self.assertGreaterEqual(len(r_exp.json_data["sources"]), 3)

        # 2. Mock 多源聚合搜索
        fake_results = [
            {
                "name": "诡秘之主",
                "author": "爱潜水的乌贼",
                "book_url": "https://green.example.com/b/1",
                "source_url": "https://green.example.com",
                "source_name": "绿灯源",
                "latest_chapter": "第100章",
            },
            {
                "name": "诡秘之主",
                "author": "爱潜水的乌贼",
                "book_url": "https://yellow.example.com/b/99",
                "source_url": "https://yellow.example.com",
                "source_name": "黄灯过盾源",
                "latest_chapter": "第105章",
            },
        ]
        with mock.patch("routes.legado_sources.LegadoEngine.search_multi_sources", return_value=fake_results):
            r_srch = _dispatch_post(self.store, "/api/legado/search", {"keyword": "诡秘", "aggregate": True})
        self.assertEqual(r_srch.status, 200)
        self.assertEqual(len(r_srch.json_data["books"]), 1)
        self.assertEqual(r_srch.json_data["books"][0]["source_count"], 2)

        # 3. 精准换源测试
        _dispatch_post(
            self.store,
            "/api/reader/shelf/add",
            {
                "book_id": "bk_online_1",
                "name": "诡秘之主",
                "author": "爱潜水的乌贼",
                "origin": "https://green.example.com",
                "origin_name": "绿灯源",
                "book_url": "https://green.example.com/b/1",
            },
        )
        db = get_reader_db(self.root)
        db.upsert_chapters(
            "bk_online_1",
            [
                {"chapter_index": 0, "title": "第一章 绯红", "chapter_url": "https://green.example.com/c/1"},
                {"chapter_index": 1, "title": "第二章 情况", "chapter_url": "https://green.example.com/c/2"},
            ],
        )
        db.save_reading_progress("bk_online_1", 1, chapter_title="第二章 情况")

        target_toc = [
            {"index": 0, "title": "楔子", "url": "https://yellow.example.com/c/0", "is_volume": False},
            {"index": 1, "title": "第1章 绯红", "url": "https://yellow.example.com/c/1", "is_volume": False},
            {"index": 2, "title": "第2章 情况", "url": "https://yellow.example.com/c/2", "is_volume": False},
        ]
        with mock.patch("routes.legado_sources.LegadoEngine.get_toc", return_value=target_toc):
            r_sw = _dispatch_post(
                self.store,
                "/api/legado/switch_source",
                {
                    "book_id": "bk_online_1",
                    "target_source_url": "https://yellow.example.com",
                    "target_book_url": "https://yellow.example.com/b/99",
                },
            )
        self.assertEqual(r_sw.status, 200)
        self.assertEqual(r_sw.json_data["matched_index"], 2)
        self.assertEqual(r_sw.json_data["book"]["origin"], "https://yellow.example.com")

        # 4. 并发查更新测试
        newer_toc = target_toc + [
            {"index": 3, "title": "第3章 梅丽莎", "url": "https://yellow.example.com/c/3", "is_volume": False},
            {"index": 4, "title": "第4章 占卜", "url": "https://yellow.example.com/c/4", "is_volume": False},
        ]
        with mock.patch("routes.reader_shelf.LegadoEngine.get_toc", return_value=newer_toc):
            r_chk = _dispatch_post(self.store, "/api/reader/shelf/check_updates", {})
        self.assertEqual(r_chk.status, 200)
        self.assertEqual(r_chk.json_data["checked"], 1)
        self.assertEqual(len(r_chk.json_data["updated_books"]), 1)
        self.assertEqual(r_chk.json_data["updated_books"][0]["added"], 2)


if __name__ == "__main__":
    unittest.main()
