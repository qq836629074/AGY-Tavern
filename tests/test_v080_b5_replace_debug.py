"""v0.8.0 B5 净化规则、TXT 目录重映射与 5 入口单步调试器单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.legado_debug import debug_book_source, detect_debug_entry
from core.legado_replace import (
    export_replace_rule_legado,
    import_replace_rules,
    is_unsafe_regex,
    java_replacement_to_python,
    list_replace_rules,
    make_text_fingerprint,
    purify_text,
    re_split_local_book_toc,
    seed_default_txt_toc_rules_if_empty,
    split_txt_with_toc_rule,
)
from core.reader_db import close_reader_db, get_reader_db, now_ms


class TestV080B5ReplaceAndDebug(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "data").mkdir(parents=True, exist_ok=True)
        self.db = get_reader_db(self.root)

    def tearDown(self) -> None:
        close_reader_db(self.root)
        self._tmp.cleanup()

    def test_java_capture_redos_guard_and_purify_pipeline(self) -> None:
        # 1. Java 捕获组转换
        self.assertEqual(java_replacement_to_python("[$1]-$2"), r"[\g<1>]-\g<2>")

        # 2. ReDoS 灾难回溯拦截
        unsafe, reason = is_unsafe_regex(r"(a+)+$")
        self.assertTrue(unsafe)
        self.assertTrue(bool(reason))

        # 3. Legado JSON 导入/导出 + 净化顺序（source replaceRegex -> ReplaceRule -> 防重标题）
        res = import_replace_rules(
            self.db,
            [
                {
                    "name": "去水印",
                    "pattern": r"【广告(\d+)】",
                    "replacement": "",
                    "isRegex": True,
                    "scope": "测试小说",
                    "scopeContent": True,
                    "isEnabled": True,
                    "order": 1,
                },
                {
                    "name": "高危跳过",
                    "pattern": r"(a+)+$",
                    "replacement": "X",
                    "isRegex": True,
                    "scopeContent": True,
                    "isEnabled": True,
                    "order": 2,
                },
            ],
        )
        self.assertGreaterEqual(res.get("imported", 0) + res.get("updated", 0), 2)
        rules = list_replace_rules(self.db, enabled_only=True)
        exported = export_replace_rule_legado(rules[0])
        self.assertIn("isRegex", exported)
        self.assertIn("scopeContent", exported)

        raw_text = "第一章 启程\n源内脏字内容\n正文【广告123】干净句子。"
        out = purify_text(
            raw_text,
            rules,
            book_name="测试小说",
            source_url="https://src.example.com",
            source_replace_regex="##源内脏字##",
            strip_duplicate_title="第一章 启程",
        )
        self.assertTrue(out["removed_duplicate_title"])
        self.assertNotIn("源内脏字", out["text"])
        self.assertNotIn("广告123", out["text"])
        self.assertIn("干净句子", out["text"])
        self.assertGreaterEqual(len(out["skipped_rules"]), 1)

    def test_txt_toc_resplit_preserves_progress_and_bookmarks(self) -> None:
        seeded = seed_default_txt_toc_rules_if_empty(self.db)
        self.assertGreaterEqual(seeded, 4)

        full_text = (
            "序章 梦开始的地方\n这是一段序章里的独特锚点文字用于检验重切目录定位。\n\n"
            "第1章 初入学院\n林风推开了厚重的铁门，看见远处的星塔。\n\n"
            "第2章 危机降临\n警报响彻整个大厅，众人迅速集结。\n"
        )
        # 初始错误粗切（全书 1 章），把进度和书签定在“林风推开了厚重的铁门”处
        anchor_phrase = "林风推开了厚重的铁门，看见远处的星塔。"
        global_off = full_text.index(anchor_phrase)
        fp = make_text_fingerprint(full_text, global_off, 32)

        self.db.upsert_book(
            {
                "book_id": "bk_txt_1",
                "name": "星塔物语",
                "origin": "local",
                "total_chapters": 1,
                "dur_chapter_index": 0,
                "dur_char_offset": global_off,
                "dur_text_fingerprint": fp,
            }
        )
        ts = now_ms()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO bookmarks (
                    bookmark_id, book_id, chapter_index, chapter_title,
                    char_offset, text_fingerprint, quote_text, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("bm_1", "bk_txt_1", 0, "全文", global_off, fp, anchor_phrase, "重点", ts),
            )

        # 更换标准第X章规则重切
        toc_regex = r"(?m)^(?:序章|第[0-9一二三四五六七八九十百千万]+[章回节]).*$"
        chs = split_txt_with_toc_rule(full_text, toc_regex)
        self.assertEqual(len(chs), 3)

        report = re_split_local_book_toc(self.db, "bk_txt_1", full_text, "rule_std", toc_regex)
        self.assertEqual(report["total_chapters"], 3)
        book_after = self.db.get_book("bk_txt_1")
        self.assertEqual(book_after["dur_chapter_index"], 1)
        self.assertIn("第1章", book_after["dur_chapter_title"])

        with self.db.transaction() as conn:
            bm_after = conn.execute("SELECT * FROM bookmarks WHERE bookmark_id = 'bm_1'").fetchone()
        self.assertEqual(bm_after["chapter_index"], 1)

    def test_5_entry_debugger(self) -> None:
        self.assertEqual(detect_debug_entry("诡秘之主")[0], "search")
        self.assertEqual(detect_debug_entry("玄幻::https://a.com/x")[0], "explore")
        self.assertEqual(detect_debug_entry("https://a.com/book/1")[0], "info")
        self.assertEqual(detect_debug_entry("++https://a.com/toc/1")[0], "toc")
        self.assertEqual(detect_debug_entry("--https://a.com/ch/1")[0], "content")

        src = {"bookSourceName": "测试源", "bookSourceUrl": "https://a.com"}
        with (
            mock.patch(
                "core.legado_debug.LegadoEngine.search_books",
                return_value=[{"name": "测试书", "book_url": "https://a.com/book/1"}],
            ),
            mock.patch(
                "core.legado_debug.LegadoEngine.get_book_info",
                return_value={"name": "测试书", "toc_url": "https://a.com/toc/1"},
            ),
            mock.patch(
                "core.legado_debug.LegadoEngine.get_toc",
                return_value=[
                    {"index": 0, "title": "第一卷", "url": "", "is_volume": True},
                    {"index": 1, "title": "第一章 正文", "url": "https://a.com/ch/1", "is_volume": False},
                ],
            ),
            mock.patch(
                "core.legado_debug.LegadoEngine.get_chapter_content",
                return_value={"content": "这是测试正文内容。"},
            ),
        ):
            dbg = debug_book_source(src, "测试书", db=self.db)
        self.assertTrue(dbg["ok"])
        self.assertEqual(dbg["entry_type"], "search")
        stages = [s["stage"] for s in dbg["steps"]]
        self.assertEqual(stages, ["search", "info", "toc", "content"])


if __name__ == "__main__":
    unittest.main()
