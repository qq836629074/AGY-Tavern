"""v0.8.0 B7 AI 双向闭环（穿书、Prefix Cache 续写虚拟章、非 constant 世界书、零剧透防脸盲）单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.reader_ai_bridge import (
    build_continue_prompt_parts,
    build_lore_entry_from_reading,
    collapse_virtual_chapters_if_official_updated,
    get_virtual_chapter_content,
    list_virtual_chapters,
    save_reading_lore_entry,
    save_virtual_chapter,
    spoiler_free_entity_lookup,
    transmigrate_from_chapter,
)
from core.reader_db import close_reader_db, get_reader_db


class _MiniStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.data_dir = root / "data"


class TestV080B7AIBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "data" / "lorebooks").mkdir(parents=True, exist_ok=True)
        (self.root / "data" / "characters").mkdir(parents=True, exist_ok=True)
        self.store = _MiniStore(self.root)
        self.db = get_reader_db(self.root)

        self.db.upsert_book({"book_id": "bk_ai_1", "name": "苍穹星语", "author": "测试君", "origin": "local"})
        chapters = [
            {"chapter_index": 0, "title": "第一章 初见苏晴"},
            {"chapter_index": 1, "title": "第二章 学院试炼"},
            {"chapter_index": 2, "title": "第三章 终极剧透反转"},
        ]
        self.db.upsert_chapters("bk_ai_1", chapters)
        self.db.put_chapter_content(
            "bk_ai_1",
            0,
            "林风在星港第一次遇见了银发少女苏晴，她是气象台的见习观测员。",
            title="第一章 初见苏晴",
        )
        self.db.put_chapter_content(
            "bk_ai_1",
            1,
            "试炼场上，苏晴替林风挡下了一记雷击，两人约好一起去北方高塔。",
            title="第二章 学院试炼",
        )
        self.db.put_chapter_content(
            "bk_ai_1",
            2,
            "终极大反转：苏晴其实是失踪千年的星海帝国皇女，隐藏着灭世密钥！",
            title="第三章 终极剧透反转",
        )

    def tearDown(self) -> None:
        close_reader_db(self.root)
        self._tmp.cleanup()

    def test_spoiler_free_lookup_hard_cutoff(self) -> None:
        # 读到第 1 章（index=1）时查“苏晴”，绝对不能泄漏第 2 章的“星海帝国皇女 / 灭世密钥”！
        res = spoiler_free_entity_lookup(self.root, self.db, "bk_ai_1", "苏晴", current_chapter_index=1)
        self.assertTrue(res["ok"])
        self.assertTrue(res["spoiler_free"])
        self.assertEqual(res["max_chapter_scanned"], 1)
        self.assertEqual(res["first_seen_chapter"], 0)
        blob = json.dumps(res, ensure_ascii=False)
        self.assertIn("见习观测员", blob)
        self.assertNotIn("星海帝国皇女", blob)
        self.assertNotIn("灭世密钥", blob)

    def test_continue_prompt_prefix_cache_invariance_and_if_collapse(self) -> None:
        # 两次不同分支方向续写，静态 system_prompt 与 style_sample_hash 必须逐字节完全相同！
        p1 = build_continue_prompt_parts(self.root, self.db, "bk_ai_1", after_chapter_index=1, direction="走甜宠日常线")
        p2 = build_continue_prompt_parts(self.root, self.db, "bk_ai_1", after_chapter_index=1, direction="走黑化复仇线")
        self.assertEqual(p1["style_sample_hash"], p2["style_sample_hash"])
        self.assertEqual(p1["system_prompt"], p2["system_prompt"])
        self.assertNotIn("甜宠日常线", p1["system_prompt"])
        self.assertIn("甜宠日常线", p1["user_prompt"])
        self.assertIn("黑化复仇线", p2["user_prompt"])

        # 保存两条分支虚拟章（variants 0, 1）并测试压缩读取
        v0 = save_virtual_chapter(
            self.root,
            self.db,
            "bk_ai_1",
            1,
            title="IF线：温柔星夜",
            content="星光洒落在观测台屋顶。",
            direction="甜宠",
            style_sample_hash=p1["style_sample_hash"],
        )
        v1 = save_virtual_chapter(
            self.root,
            self.db,
            "bk_ai_1",
            1,
            title="IF线：雷雨夜变",
            content="黑云压城，钟声骤响。",
            direction="黑化",
            style_sample_hash=p2["style_sample_hash"],
        )
        self.assertGreaterEqual(v0["variant_index"], 0)
        self.assertEqual(v1["variant_index"], v0["variant_index"] + 1)
        loaded = get_virtual_chapter_content(self.root, self.db, v0["vchap_id"])
        self.assertIsNotNone(loaded)
        self.assertIn("观测台屋顶", loaded["content"])

        # 作者更新正版第 3 章后，旧虚拟章自动折叠为 IF 平行线
        collapsed = collapse_virtual_chapters_if_official_updated(self.db, "bk_ai_1", new_total_chapters=3)
        self.assertGreaterEqual(collapsed, 2)
        vlist = list_virtual_chapters(self.db, "bk_ai_1")
        self.assertTrue(all(int(v["is_collapsed_if"]) == 1 for v in vlist))

    def test_reading_lore_forces_non_constant_and_transmigrate_butterfly(self) -> None:
        # 哪怕恶意传 constant=True，保存进世界书时必须被强压为 False 保护 Prefix Cache
        entry = build_lore_entry_from_reading("苍穹星语", "苏晴", "气象台银发见习观测员", keys=["苏晴"], chapter_index=0)
        self.assertFalse(entry["constant"])
        entry["constant"] = True
        saved = save_reading_lore_entry(self.store, "bk_ai_1", "苍穹星语", entry)
        self.assertTrue(saved.get("ok", True))
        lore_files = list((self.root / "data" / "lorebooks").glob("reader_*.json"))
        self.assertEqual(len(lore_files), 1)
        lore_json = json.loads(lore_files[0].read_text(encoding="utf-8"))
        entries = lore_json.get("entries") or []
        self.assertTrue(len(entries) >= 1)
        for e in entries:
            self.assertFalse(bool(e.get("constant")))

        # 一键穿书 + 原地改写意难平（动态槽注入）
        tr = transmigrate_from_chapter(
            self.store,
            self.db,
            "bk_ai_1",
            chapter_index=1,
            protagonist_name="林风",
            mode="fast",
            butterfly_wish="这次我要亲自替苏晴挡下雷击！",
        )
        self.assertTrue(tr["ok"])
        dyn = tr["dynamic_injection"]
        self.assertTrue(dyn["divergence_mode"])
        self.assertTrue(any("挡下雷击" in n for n in dyn["butterfly_notes"]))


if __name__ == "__main__":
    unittest.main()
