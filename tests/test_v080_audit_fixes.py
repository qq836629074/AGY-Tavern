"""Regression tests for v0.8.0-test Part A & Part B audit fixes and act-extension loops."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.agent_tools import execute_agent_tool
from core.direct_read import (
    append_free_continue_act,
    create_direct_read_world,
    extend_direct_read_acts,
    get_scenario_coverage,
)
from core.reader_ai_bridge import transmigrate_from_chapter
from core.reader_db import ReaderDB
from core.reader_migration import migrate_v07_reader_data
from core.session import TavernStore
from routes import legado_sources, novel as novel_routes


class _DummyHandler:
    def __init__(self, store: Any) -> None:
        self.store = store
        self.status: int | None = None
        self.payload: dict[str, Any] | None = None

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        self.status = status
        self.payload = payload


def _make_local_novel(root: Path, novel_id: str, chapter_count: int, chars_per_ch: int = 4000) -> Path:
    novel_dir = root / "data" / "novels" / novel_id
    ch_dir = novel_dir / "chapters"
    ch_dir.mkdir(parents=True, exist_ok=True)
    chapters_meta = []
    for i in range(1, chapter_count + 1):
        fname = f"ch_{i:04d}.txt"
        body = f"第{i}章正文。" + ("风云变幻剑气纵横，" * max(1, chars_per_ch // 9))
        (ch_dir / fname).write_text(body, encoding="utf-8")
        chapters_meta.append(
            {
                "index": i,
                "title": f"第{i}章 试炼{i}",
                "file": fname,
                "chars": len(body),
            }
        )
    manifest = {
        "id": novel_id,
        "title": f"测试小说_{novel_id}",
        "author": "测试作者",
        "chapter_count": len(chapters_meta),
        "total_chars": sum(c["chars"] for c in chapters_meta),
        "chapters": chapters_meta,
    }
    (novel_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return novel_dir


def _seed_online_book(db: ReaderDB, book_id: str, total_chapters: int, cached_chapters: int, chars_per_ch: int = 4000) -> None:
    db.upsert_book(
        {
            "book_id": book_id,
            "origin": "https://demo.source.test",
            "origin_name": "测试书源",
            "name": "书源长篇测试",
            "author": "佚名",
            "total_chapters": total_chapters,
            "dur_chapter_index": 0,
        }
    )
    rows = [
        {
            "chapter_index": idx,
            "title": f"第{idx + 1}章 远征{idx + 1}",
            "url": f"https://demo.source.test/ch/{idx + 1}",
        }
        for idx in range(total_chapters)
    ]
    db.upsert_chapters(book_id, rows)
    for idx in range(cached_chapters):
        text = f"书源第{idx + 1}章正文内容。" + ("长河落日星辰大海，" * max(1, chars_per_ch // 9))
        db.put_chapter_content(book_id, idx, text, title=f"第{idx + 1}章 远征{idx + 1}")


class TestV080AuditFixes(unittest.TestCase):
    def test_1_11_chapters_3_acts_auto_free_continue_and_append_act(self) -> None:
        """Scenario 1: 11 chapters -> 3 acts, clearing the last act triggers AI free-continue & append_act tool works."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TavernStore(root)
            _make_local_novel(root, "short_11", chapter_count=11, chars_per_ch=2800)

            res = create_direct_read_world(store, "short_11", target_chars_per_act=12000, auto_start=True)
            self.assertEqual(res["chapters_count"], 11)
            self.assertEqual(res["acts_count"], 3)
            self.assertIsInstance(res.get("coverage"), dict)
            self.assertEqual(res["coverage"]["ready_chapters"], 11)
            self.assertEqual(res["coverage"]["total_chapters"], 11)
            self.assertEqual(res["coverage"]["act_count"], 3)

            sid = res["session_id"]
            sess = store.get_session(sid)
            sc = sess["scenario"]
            acts = sc["acts"]
            self.assertEqual(len(acts), 3)

            # Clear act 1 -> act 2 active; clear act 2 -> act 3 active; clear act 3 -> auto AI free-continue act 4 active
            for step in range(3):
                out = store.commit_turn(
                    user_input=f"推进第{step + 1}幕剧情",
                    assistant_reply=f"剧情顺利收束进入新阶段{step + 1}。",
                    act_next=True,
                    summary_update=f"第{step + 1}幕圆满收束，开启新线索。",
                    session_id=sid,
                )
                self.assertIsNotNone(out)

            sess_after = store.get_session(sid)
            acts_after = sess_after["scenario"]["acts"]
            self.assertEqual(len(acts_after), 4)
            self.assertEqual(acts_after[0]["status"], "done")
            self.assertEqual(acts_after[1]["status"], "done")
            self.assertEqual(acts_after[2]["status"], "done")
            self.assertEqual(acts_after[3]["status"], "active")
            self.assertEqual(acts_after[3].get("source"), "ai_continue")
            self.assertTrue(acts_after[3].get("free_continue"))

            # Copilot append_act tool appends 1 act cleanly without overwriting existing 4 acts
            tool_res = execute_agent_tool(
                store,
                "append_act",
                {
                    "title": "番外·星海回响",
                    "goal": "探索未解伏笔",
                    "hints": "留意旧日遗物",
                    "location": "星港",
                    "time": "深夜",
                },
            )
            self.assertTrue(tool_res.get("ok"))
            self.assertEqual(tool_res.get("acts"), 5)
            sess_tool = store.get_session(sid)
            self.assertEqual(len(sess_tool["scenario"]["acts"]), 5)
            self.assertEqual(sess_tool["scenario"]["acts"][-1]["title"], "番外·星海回响")
            self.assertEqual(sess_tool["scenario"]["acts"][-1]["source"], "ai_continue")

            # Also verify POST /api/session/extend_act in explicit ai mode
            handler = _DummyHandler(store)
            handled = novel_routes.handle_post(
                handler,
                "/api/session/extend_act",
                urlparse("/api/session/extend_act"),
                {"session_id": sid, "mode": "ai", "title": "自由续章六"},
            )
            self.assertTrue(handled)
            self.assertEqual(handler.status, 200)
            self.assertTrue(handler.payload["ok"])
            self.assertEqual(handler.payload["source"], "ai_continue")
            self.assertEqual(len(store.get_session(sid)["scenario"]["acts"]), 6)

    def test_2_online_bridge_auto_extends_from_reader_db_beyond_3_acts(self) -> None:
        """Scenario 2: Online book initially materialized with 11 chapters (3 acts), then auto-extends from reader.db."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            store = TavernStore(root)
            db = ReaderDB(root)
            try:
                # 60 total chapters in reader.db, 50 already cached
                _seed_online_book(db, "bk_online_long", total_chapters=60, cached_chapters=50, chars_per_ch=2800)

                # Simulate an old-style initial transmigrate with only 11 chapters materialized in rdr_bk_online_long
                from core.reader_bridge import materialize_window_as_novel

                mat = materialize_window_as_novel(root, db, "bk_online_long", center_index=0, back=0, forward=10)
                self.assertEqual(mat["chapter_count"], 11)
                self.assertEqual(mat["total_book_chapters"], 60)

                created = create_direct_read_world(store, mat["novel_id"], target_chars_per_act=12000, auto_start=True)
                self.assertEqual(created["acts_count"], 3)
                self.assertTrue(created["has_more_acts"])
                self.assertEqual(created["coverage"]["ready_chapters"], 11)
                self.assertEqual(created["coverage"]["total_chapters"], 60)
                self.assertTrue(created["coverage"]["is_online_bridge"])

                sid = created["session_id"]
                sess = store.get_session(sid)
                sc = sess["scenario"]

                # Trigger extend_direct_read_acts -> must pull next batch of cached chapters from reader.db & slice beyond 3 acts
                new_acts = extend_direct_read_acts(store, sc, mat["novel_id"], batch_size=40, fetch_online=False)
                self.assertGreater(len(new_acts), 0)
                self.assertGreater(len(sc["acts"]), 3)
                self.assertEqual(sc.get("last_extend_source"), "online_cache")

                cov_after = get_scenario_coverage(root, sc)
                self.assertGreater(cov_after["ready_chapters"], 11)
                self.assertEqual(cov_after["total_chapters"], 60)
                self.assertEqual(cov_after["act_count"], len(sc["acts"]))

                # Also verify transmigrate_from_chapter all_cached strategy materializes all 50 cached chapters zero-network
                tm = transmigrate_from_chapter(
                    store,
                    db,
                    "bk_online_long",
                    chapter_index=0,
                    cache_strategy="all_cached",
                )
                self.assertTrue(tm.get("direct_read_created"))
                sc_all = store.get_scenario(tm["scenario_id"])
                cov_all = get_scenario_coverage(root, sc_all)
                self.assertEqual(cov_all["ready_chapters"], 50)
                self.assertGreater(len(sc_all["acts"]), 10)
            finally:
                db.close_thread_connection()

    def test_3_over_40_acts_lazy_batch_extension(self) -> None:
        """Scenario 3: Novels exceeding 40 acts slice first 40, then lazily extend next batch."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = TavernStore(root)
            # 100 chapters * 6500 chars with target 12000 chars/act => ~50 acts (> 40)
            _make_local_novel(root, "epic_100", chapter_count=100, chars_per_ch=6500)

            res = create_direct_read_world(store, "epic_100", target_chars_per_act=12000, auto_start=False)
            self.assertEqual(res["acts_count"], 40)
            self.assertTrue(res["has_more_acts"])
            self.assertLess(res["sliced_until_chapter"], 100)

            sc = store.get_scenario(res["scenario_id"])
            more1 = extend_direct_read_acts(store, sc, "epic_100", batch_size=40)
            self.assertEqual(len(more1), 40)
            self.assertEqual(len(sc["acts"]), 80)
            self.assertTrue(sc["has_more_acts"])

            more2 = extend_direct_read_acts(store, sc, "epic_100", batch_size=40)
            self.assertEqual(len(more2), 20)
            self.assertEqual(len(sc["acts"]), 100)
            self.assertEqual(sc["sliced_until_chapter"], 100)
            self.assertFalse(sc["has_more_acts"])

    def test_4_dirty_fields_bom_migration_and_transactional_source_import(self) -> None:
        """Scenario 4: Dirty fields & UTF-8 BOM migration never aborts, dual meta merges, batch import transactional."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            novels_dir = data_dir / "novels"
            novels_dir.mkdir(parents=True, exist_ok=True)

            # Book 1: UTF-8 BOM manifest + dirty chapter index
            b1_dir = novels_dir / "book_bom_dirty"
            (b1_dir / "chapters").mkdir(parents=True, exist_ok=True)
            (b1_dir / "chapters" / "ch_0001.txt").write_text("\ufeff第一章正文内容", encoding="utf-8")
            manifest1 = {
                "id": "book_bom_dirty",
                "title": "原始书名一",
                "author": "作者甲",
                "chapters": [
                    {"index": "not_a_number", "title": "脏序号章", "chars": "bad"},
                    {"index": "2", "title": "正常第二章", "chars": 120},
                ],
            }
            (b1_dir / "manifest.json").write_text("\ufeff" + json.dumps(manifest1, ensure_ascii=False), encoding="utf-8")

            # Book 2: corrupted non-JSON manifest (simulates single-book severe failure)
            b2_dir = novels_dir / "book_corrupt"
            b2_dir.mkdir(parents=True, exist_ok=True)
            (b2_dir / "manifest.json").write_text("{not valid json", encoding="utf-8")

            # Book 3: normal book after corrupted book — must still migrate!
            b3_dir = novels_dir / "book_good_after"
            b3_dir.mkdir(parents=True, exist_ok=True)
            manifest3 = {
                "id": "book_good_after",
                "title": "后续正常书",
                "chapters": [{"index": 1, "title": "序章", "chars": 50}],
            }
            (b3_dir / "manifest.json").write_text(json.dumps(manifest3, ensure_ascii=False), encoding="utf-8")

            # Dirty progress with BOM + NaN/string values
            progress_payload = {
                "book_bom_dirty": {"chapter_index": "bad_idx", "scroll_ratio": "NaN", "updated_at": "invalid_ts"},
                "book_good_after": {"chapter_index": "1", "scroll_ratio": "0.55", "updated_at": 1700000000},
            }
            (data_dir / "reader_progress.json").write_text(
                "\ufeff" + json.dumps(progress_payload, ensure_ascii=False), encoding="utf-8"
            )

            # Both legacy reader_meta.json and newer reader_bookshelf_meta.json exist (must merge, not pick only one)
            (data_dir / "reader_meta.json").write_text(
                "\ufeff" + json.dumps({"book_bom_dirty": {"cover_file": "cover1.png", "custom_title": "旧自定义名"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            (data_dir / "reader_bookshelf_meta.json").write_text(
                "\ufeff" + json.dumps({"book_bom_dirty": {"custom_title": "新自定义名"}}, ensure_ascii=False),
                encoding="utf-8",
            )

            db = ReaderDB(root)
            res1 = migrate_v07_reader_data(root, db)
            # Book 1 and Book 3 both migrated despite Book 2 failing
            self.assertEqual(res1["books_migrated"], 2)
            self.assertEqual(len(res1["failed_books"]), 1)
            # Because Book 2 failed, migrated_v07_at must NOT be stamped yet
            self.assertFalse(db.get_meta("migrated_v07_at"))
            self.assertTrue((data_dir / "reader_progress.json").is_file())

            # Merged meta preserved cover_file from reader_meta.json AND custom_title from reader_bookshelf_meta.json
            b1_row = db.get_book("local:book_bom_dirty")
            self.assertIsNotNone(b1_row)
            self.assertEqual(b1_row["name"], "新自定义名")
            self.assertEqual(b1_row["cover_url"], "/api/novel/reader_cover/book_bom_dirty")
            self.assertEqual(b1_row["dur_chapter_index"], 0)
            self.assertEqual(b1_row["dur_scroll_ratio"], 0.0)

            b3_row = db.get_book("local:book_good_after")
            self.assertIsNotNone(b3_row)
            self.assertEqual(b3_row["dur_chapter_index"], 1)
            self.assertAlmostEqual(b3_row["dur_scroll_ratio"], 0.55, places=2)

            # Fix Book 2 and re-run -> now succeeds cleanly and stamps migrated_v07_at
            (b2_dir / "manifest.json").write_text(
                json.dumps({"id": "book_corrupt", "title": "已修复书籍", "chapters": []}, ensure_ascii=False),
                encoding="utf-8",
            )
            res2 = migrate_v07_reader_data(root, db)
            self.assertEqual(len(res2["failed_books"]), 0)
            self.assertTrue(bool(db.get_meta("migrated_v07_at")))

            # Test transactional batch book-source import + BOM + missing param wording + over-limit guard
            store = TavernStore(root)
            handler = _DummyHandler(store)

            # Missing param wording includes raw_json
            legado_sources.handle_post(
                handler,
                "/api/legado/sources/import",
                urlparse("/api/legado/sources/import"),
                {},
            )
            self.assertEqual(handler.status, 400)
            self.assertIn("raw_json", handler.payload["error"])

            # UTF-8 BOM in raw_text & raw_json
            sample_sources = [
                {"bookSourceUrl": f"https://src{i}.example.com", "bookSourceName": f"示例源{i}"}
                for i in range(1, 26)
            ]
            bom_text = "\ufeff" + json.dumps(sample_sources, ensure_ascii=False)
            legado_sources.handle_post(
                handler,
                "/api/legado/sources/import",
                urlparse("/api/legado/sources/import"),
                {"raw_text": bom_text},
            )
            self.assertEqual(handler.status, 200)
            self.assertTrue(handler.payload["ok"])
            self.assertEqual(handler.payload["imported"], 25)

            # Over MAX_IMPORT_SOURCES returns 400 protection
            too_many = [
                {"bookSourceUrl": f"https://over{i}.example.com", "bookSourceName": f"源{i}"}
                for i in range(legado_sources.MAX_IMPORT_SOURCES + 1)
            ]
            legado_sources.handle_post(
                handler,
                "/api/legado/sources/import",
                urlparse("/api/legado/sources/import"),
                {"sources": too_many},
            )
            self.assertEqual(handler.status, 400)
            self.assertFalse(handler.payload["ok"])
            db.close_thread_connection()
            try:
                legado_sources._get_db(store).close_thread_connection()
            except Exception:
                pass

    def test_5_sparse_cached_chapters_never_create_gap_acts_and_sync_name(self) -> None:
        """Scenario 5: Sparse cached chapters (e.g. 1..15 + 250..255) never create gap acts like 第15-250章."""
        from core.direct_read import build_fast_act_slices
        from core.reader_bridge import materialize_window_as_novel

        # Direct unit test on build_fast_act_slices gap boundary
        gap_acts = build_fast_act_slices(
            [
                {"index": 41, "title": "第41章 A", "chars": 2000, "text": "aaa"},
                {"index": 42, "title": "第42章 B", "chars": 2000, "text": "bbb"},
                {"index": 254, "title": "第254章 C", "chars": 2000, "text": "ccc"},
            ],
            target_chars=12000,
        )
        self.assertEqual(len(gap_acts), 2)
        self.assertEqual(gap_acts[0]["id"], "ch41_42")
        self.assertEqual(gap_acts[1]["id"], "ch254")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            store = TavernStore(root)
            db = ReaderDB(root)
            try:
                # 300 total chapters; cache 0..14 (1-based 1..15) AND sparse 249..254 (1-based 250..255)
                _seed_online_book(db, "bk_sparse", total_chapters=300, cached_chapters=15, chars_per_ch=2800)
                for idx in range(249, 255):
                    db.put_chapter_content(
                        "bk_sparse",
                        idx,
                        f"稀疏缓存第{idx + 1}章。" + ("星海孤帆，" * 350),
                        title=f"第{idx + 1}章 远方{idx + 1}",
                    )

                mat = materialize_window_as_novel(root, db, "bk_sparse", center_index=0, back=0, forward=10)
                created = create_direct_read_world(store, mat["novel_id"], target_chars_per_act=12000, auto_start=True)
                self.assertEqual(created["acts_count"], 3)
                sess = store.get_session(created["session_id"])
                sc = sess["scenario"]
                self.assertIn("（3幕）", sc["name"])

                # First extend: pulls only contiguous 12..15, stops before missing ch 16 (never jumps to ch 250)
                added = extend_direct_read_acts(store, sc, mat["novel_id"], batch_size=40, fetch_online=False)
                self.assertGreater(len(added), 0)
                self.assertEqual(sc["sliced_until_chapter"], 15)
                self.assertTrue(sc["has_more_acts"])
                self.assertIn(f"（{len(sc['acts'])}幕）", sc["name"])
                for a in sc["acts"]:
                    self.assertNotIn("250", str(a.get("title") or ""))
                    self.assertNotIn("250", str(a.get("id") or ""))

                # Second extend at the gap (ch 16 missing): must not jump to ch 250, must report clear error
                added2 = extend_direct_read_acts(store, sc, mat["novel_id"], batch_size=40, fetch_online=False)
                self.assertEqual(added2, [])
                self.assertEqual(sc["sliced_until_chapter"], 15)
                self.assertTrue(sc["has_more_acts"])
                self.assertIn("16", str(sc.get("last_extend_error") or ""))
            finally:
                db.close_thread_connection()


if __name__ == "__main__":
    unittest.main()
