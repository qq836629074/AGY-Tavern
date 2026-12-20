"""v0.8.0 B8 抗限流聚合包 WebDAV 同步引擎离线单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.reader_db import close_reader_db, get_reader_db, now_ms
from core.webdav_sync import (
    WebDavConfigManager,
    merge_progress_record,
    merge_record_lww,
    sync_with_webdav,
)


class _MockWebDavClient:
    """内存模拟 WebDAV 客户端，精确统计每次同步的 HTTP 请求次数。"""

    def __init__(self, storage: dict[str, bytes]) -> None:
        self.storage = storage
        self.http_requests = 0

    def propfind(self, rel_path: str = "") -> bool:
        self.http_requests += 1
        return True

    def mkcol(self, rel_path: str = "") -> bool:
        self.http_requests += 1
        return True

    def get(self, rel_path: str) -> bytes | None:
        self.http_requests += 1
        return self.storage.get(rel_path)

    def put(self, rel_path: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.http_requests += 1
        self.storage[rel_path] = bytes(data)

    def delete(self, rel_path: str) -> bool:
        self.http_requests += 1
        return self.storage.pop(rel_path, None) is not None


class TestV080B8WebDavSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_a = tempfile.TemporaryDirectory()
        self._tmp_b = tempfile.TemporaryDirectory()
        self.root_a = Path(self._tmp_a.name)
        self.root_b = Path(self._tmp_b.name)
        (self.root_a / "data").mkdir(parents=True, exist_ok=True)
        (self.root_b / "data").mkdir(parents=True, exist_ok=True)
        self.db_a = get_reader_db(self.root_a)
        self.db_b = get_reader_db(self.root_b)

    def tearDown(self) -> None:
        close_reader_db(self.root_a)
        close_reader_db(self.root_b)
        self._tmp_a.cleanup()
        self._tmp_b.cleanup()

    def test_config_https_enforced_and_secret_redacted(self) -> None:
        mgr = WebDavConfigManager(self.root_a)
        with self.assertRaises(ValueError):
            mgr.save_config({"url": "http://dav.example.com/agy", "username": "u", "password": "secret"})

        mgr.save_config(
            {
                "enabled": True,
                "url": "https://dav.jianguoyun.com/dav/AGY-Tavern/",
                "username": "cat@example.com",
                "password": "super-secret-password",
            }
        )
        pub = mgr.get_public_config()
        self.assertTrue(pub["has_password"])
        self.assertNotIn("password", pub)
        self.assertNotIn("super-secret-password", str(pub))

    def test_lww_tombstone_and_60s_furthest_progress(self) -> None:
        t0 = now_ms()
        # 软删除墓碑时间更新时不可被旧数据复活
        local_deleted = {"book_id": "b1", "name": "书", "updated_at": t0 + 1000, "deleted_at": t0 + 1000}
        remote_alive = {"book_id": "b1", "name": "书", "updated_at": t0, "deleted_at": None}
        merged = merge_record_lww(local_deleted, remote_alive)
        self.assertIsNotNone(merged["deleted_at"])

        # 60 秒内进度并发取较远者
        p_near = {
            "book_id": "b1",
            "dur_chapter_index": 10,
            "dur_char_offset": 100,
            "updated_at": t0 + 5000,
            "deleted_at": None,
        }
        p_far = {
            "book_id": "b1",
            "dur_chapter_index": 12,
            "dur_char_offset": 50,
            "updated_at": t0,
            "deleted_at": None,
        }
        mp = merge_progress_record(p_near, p_far)
        self.assertEqual(mp["dur_chapter_index"], 12)

    def test_two_device_aggregated_sync_low_http_and_tombstone(self) -> None:
        remote_storage: dict[str, bytes] = {}

        # 设备 A 写入一本书 + 推进阅读进度
        self.db_a.upsert_book({"book_id": "bk_sync_1", "name": "跨端同步书", "author": "测试作者", "origin": "local"})
        self.db_a.save_reading_progress("bk_sync_1", 5, char_offset=320, chapter_title="第五章")

        c1 = _MockWebDavClient(remote_storage)
        res1 = sync_with_webdav(self.root_a, self.db_a, client=c1)
        self.assertTrue(res1["ok"])
        self.assertLessEqual(res1["http_requests"], 6)
        self.assertIn("sync_manifest.json", remote_storage)
        # 确认生成了同步前本地快照
        self.assertTrue(res1.get("backup_path"))
        self.assertTrue(Path(res1["backup_path"]).exists())

        # 设备 B 首次同步拉取 A 的书和进度
        c2 = _MockWebDavClient(remote_storage)
        res2 = sync_with_webdav(self.root_b, self.db_b, client=c2)
        self.assertTrue(res2["ok"])
        self.assertLessEqual(res2["http_requests"], 10)
        b_book = self.db_b.get_book("bk_sync_1")
        self.assertIsNotNone(b_book)
        self.assertEqual(b_book["dur_chapter_index"], 5)

        # 设备 B 软删除该书并同步，设备 A 再同步必须同步删除且不复活
        self.db_b.soft_delete_book("bk_sync_1")
        c3 = _MockWebDavClient(remote_storage)
        res3 = sync_with_webdav(self.root_b, self.db_b, client=c3)
        self.assertTrue(res3["ok"])
        self.assertLessEqual(res3["http_requests"], 6)

        c4 = _MockWebDavClient(remote_storage)
        res4 = sync_with_webdav(self.root_a, self.db_a, client=c4)
        self.assertTrue(res4["ok"])
        self.assertIsNone(self.db_a.get_book("bk_sync_1", include_deleted=False))


if __name__ == "__main__":
    unittest.main()
