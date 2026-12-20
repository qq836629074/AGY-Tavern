from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from core.backup import export_full_backup_zip
from core.reader_db import ReaderDB, close_reader_db, get_reader_db
from core.reader_migration import migrate_v07_reader_data
from core.updater import is_protected_user_path


class _DummyStore:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _store_lock(self):
        return self._lock


class TestV080B1ReaderDB(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        close_reader_db()
        self._tmpdir.cleanup()

    def test_wal_mode_busy_timeout_and_multithread_writes(self) -> None:
        db = ReaderDB(self.root)
        conn = db._get_conn()
        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        busy_timeout = int(conn.execute("PRAGMA busy_timeout;").fetchone()[0])
        self.assertEqual(journal_mode, "wal")
        self.assertGreaterEqual(busy_timeout, 5000)

        errors: list[BaseException] = []

        def worker(tid: int) -> None:
            try:
                bid = f"online:book_{tid}"
                db.upsert_book(
                    {
                        "book_id": bid,
                        "origin": "online",
                        "name": f"Book {tid}",
                        "local_novel_id": f"nv_{tid}",
                    }
                )
                db.upsert_chapters(
                    bid,
                    [{"chapter_index": i, "title": f"Ch {i}"} for i in range(1, 6)],
                )
                for i in range(1, 6):
                    db.save_reading_progress(bid, chapter_index=i, scroll_ratio=i * 0.1)
                _ = db.get_book(bid)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                db.close_thread_connection()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])

    def test_zlib_cache_lru_eviction_and_protection(self) -> None:
        db = ReaderDB(self.root, max_cache_bytes=2048)

        db.upsert_book(
            {
                "book_id": "online:normal",
                "origin": "online",
                "name": "Normal",
                "is_offline_pinned": 0,
                "dur_chapter_index": 1,
            }
        )
        db.upsert_book(
            {
                "book_id": "online:pinned",
                "origin": "online",
                "name": "Pinned",
                "is_offline_pinned": 1,
                "dur_chapter_index": 1,
            }
        )
        db.upsert_book(
            {
                "book_id": "local:demo",
                "origin": "local",
                "name": "Local",
                "is_offline_pinned": 0,
                "dur_chapter_index": 1,
            }
        )

        # High-entropy payload (~1000+ compressed bytes each) so 6 chapters reliably exceed 2048 bytes
        import random

        rng = random.Random(20260800)
        payload = "".join(rng.choices("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", k=2400))

        db.put_chapter_content("online:pinned", 40, payload)
        db.put_chapter_content("local:demo", 40, payload)
        db.put_chapter_content("online:normal", 10, payload)
        for ch in (30, 31, 32):
            db.put_chapter_content("online:normal", ch, payload)

        # Protected entries must still exist
        self.assertIsNotNone(db.get_chapter_content("online:pinned", 40))
        self.assertIsNotNone(db.get_chapter_content("local:demo", 40))
        self.assertIsNotNone(db.get_chapter_content("online:normal", 10))

        # Verify far-away chapters were evicted or total cache shrank under LRU
        far_remaining = sum(
            1 for ch in (30, 31, 32) if db.get_chapter_content("online:normal", ch) is not None
        )
        self.assertLess(far_remaining, 3)

    def test_v07_migration_idempotent_and_archive(self) -> None:
        novel_dir = self.root / "data" / "novels" / "nv_demo"
        chapters_dir = novel_dir / "chapters"
        chapters_dir.mkdir(parents=True, exist_ok=True)
        (novel_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "id": "nv_demo",
                    "title": "原始书名",
                    "author": "测试作者",
                    "chapters": [{"index": 1, "title": "第一章"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (chapters_dir / "0001.txt").write_text("第一章正文内容", encoding="utf-8")
        (self.root / "data" / "reader_progress.json").write_text(
            json.dumps(
                {"nv_demo": {"chapter_index": 1, "scroll_ratio": 0.42, "updated_at": 1700000000}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.root / "data" / "reader_bookshelf_meta.json").write_text(
            json.dumps({"nv_demo": {"custom_title": "自定义书名"}}, ensure_ascii=False),
            encoding="utf-8",
        )

        db = get_reader_db(self.root)
        res1 = migrate_v07_reader_data(self.root, db)
        self.assertTrue(res1["ok"])
        self.assertTrue(res1["migrated"])
        self.assertFalse(res1["skipped"])
        self.assertEqual(res1["books_migrated"], 1)
        self.assertEqual(res1["chapters_migrated"], 1)

        book = db.get_book("local:nv_demo")
        self.assertIsNotNone(book)
        assert book is not None
        self.assertEqual(book["name"], "自定义书名")
        self.assertEqual(book["dur_chapter_index"], 1)
        self.assertAlmostEqual(float(book["dur_scroll_ratio"]), 0.42, places=2)

        archived_prog = self.root / "data" / "reader" / "legacy_archive" / "reader_progress.migrated.json"
        self.assertTrue(archived_prog.is_file())

        res2 = migrate_v07_reader_data(self.root, db)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["skipped"])
        self.assertEqual(res2["books_migrated"], 0)

    def test_backup_sqlite_wal_consistency_and_webdav_secret_redaction(self) -> None:
        store = _DummyStore(self.root)
        db = get_reader_db(self.root)
        db.upsert_book(
            {
                "book_id": "online:wal_test",
                "origin": "online",
                "name": "WAL Consistency Book",
                "dur_chapter_index": 7,
                "dur_scroll_ratio": 0.75,
            }
        )
        (store.data_dir / "webdav_config.json").write_text(
            json.dumps({"url": "https://example.com/dav", "password": "fake-secret-password"}),
            encoding="utf-8",
        )

        _, zip_no_secrets, _ = export_full_backup_zip(store, include_secrets=False)
        with zipfile.ZipFile(io.BytesIO(zip_no_secrets), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("data/reader/reader.db", names)
            self.assertNotIn("data/reader/reader.db-wal", names)
            self.assertNotIn("data/reader/reader.db-shm", names)
            self.assertNotIn("data/webdav_config.json", names)

            extracted_db = self.root / "extracted_reader.db"
            extracted_db.write_bytes(zf.read("data/reader/reader.db"))

        conn = sqlite3.connect(str(extracted_db))
        try:
            row = conn.execute(
                "SELECT name, dur_chapter_index, dur_scroll_ratio FROM books WHERE book_id = ?",
                ("online:wal_test",),
            ).fetchone()
            self.assertIsNotNone(row)
            assert row is not None
            self.assertEqual(row[0], "WAL Consistency Book")
            self.assertEqual(row[1], 7)
            self.assertAlmostEqual(float(row[2]), 0.75, places=2)
        finally:
            conn.close()

        _, zip_with_secrets, _ = export_full_backup_zip(store, include_secrets=True)
        with zipfile.ZipFile(io.BytesIO(zip_with_secrets), "r") as zf:
            self.assertIn("data/webdav_config.json", zf.namelist())

    def test_updater_protects_reader_dir_and_webdav_config(self) -> None:
        self.assertTrue(is_protected_user_path("data/reader/reader.db"))
        self.assertTrue(is_protected_user_path("data/reader/chapters_cache/a/1.z"))
        self.assertTrue(is_protected_user_path("data/webdav_config.json"))

    def test_get_all_progress_dict_compatibility(self) -> None:
        db = ReaderDB(self.root)
        db.upsert_book(
            {
                "book_id": "local:nv_prog",
                "origin": "local",
                "name": "Progress Book",
                "local_novel_id": "nv_prog",
            }
        )
        db.save_reading_progress("local:nv_prog", chapter_index=3, scroll_ratio=0.55)
        progress = db.get_all_progress_dict()
        self.assertIn("nv_prog", progress)
        self.assertEqual(progress["nv_prog"]["chapter_index"], 3)
        self.assertAlmostEqual(float(progress["nv_prog"]["scroll_ratio"]), 0.55, places=2)


if __name__ == "__main__":
    unittest.main()
