"""Unit tests for AGY-Tavern v0.6.0 (Scheme B Full Edition):
1. Pure-Python chapter-boundary act slicing (`build_fast_act_slices`)
2. 0-Token spoiler-free foreshadowing radar (`scan_foreshadowing_radar`)
3. Act-level completed grounding eviction (`evict_completed_act_grounding`)
4. Zero-token Direct-Read world creation + act-close live chronicle consolidation
5. Long-session early floor dossier archiving (`archive_early_floors_to_dossier`)
6. Character card lossless save preserving embedded `character_book`
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.direct_read import (
    archive_early_floors_to_dossier,
    build_fast_act_slices,
    consolidate_cleared_act_to_lore,
    create_direct_read_world,
    evict_completed_act_grounding,
    scan_foreshadowing_radar,
)
from core.models import normalize_character_card
from core.session import TavernStore


class TestV060DirectReadAndEditor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.store = TavernStore(self.root)
        self._seed_sample_novel("demo_novel")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed_sample_novel(self, novel_id: str) -> None:
        ndir = self.root / "data" / "novels" / novel_id
        cdir = ndir / "chapters"
        cdir.mkdir(parents=True, exist_ok=True)
        chapters_meta = []
        for idx in range(1, 13):
            if idx == 1:
                txt = (
                    "清晨的江城细雨绵绵。秋远在快递驿站偶遇了一位神色冷淡的女子，名叫赵清雪。"
                    "赵清雪只匆匆取走一只牛皮纸箱便转身离开。\n"
                    "秋远笑说：“有意思，这城里卧虎藏龙。”\n"
                ) * 40
            elif idx <= 3:
                txt = f"第{idx}章日常剧情展开，秋远在工作室里认真构思剧本。\n" * 60
            else:
                txt = (
                    f"第{idx}章风云突变，赵清雪再度现身资本谈判桌，与秋远正面交锋。"
                    "赵清雪沉声道：“当初驿站一面，你可曾料到今日？”\n"
                ) * 35
            (cdir / f"{idx:04d}.txt").write_text(txt, encoding="utf-8")
            chapters_meta.append({"index": idx, "title": f"第{idx}章 · 测试剧情{idx}", "chars": len(txt)})
        manifest = {
            "id": novel_id,
            "title": "江城风云录",
            "total_chapters": len(chapters_meta),
            "chapters": chapters_meta,
        }
        (ndir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    def test_fast_act_slicer_and_foreshadowing_radar(self) -> None:
        from core.direct_read import _load_novel_chapters

        _, chapters = _load_novel_chapters(self.root, "demo_novel")
        acts = build_fast_act_slices(chapters, target_chars=6000, max_chapters_per_act=4)
        self.assertGreaterEqual(len(acts), 3)
        self.assertEqual(acts[0]["status"], "active")
        self.assertTrue(acts[0]["id"].startswith("ch01"))

        # Cameo character "赵清雪" appears in ch1-3 lightly and recurs heavily in ch4-12
        # Adjust ch1 text to cameo frequency (2 mentions) for exact cameo verification
        ch1 = self.root / "data" / "novels" / "demo_novel" / "chapters" / "0001.txt"
        ch1.write_text(
            "清晨在快递驿站偶遇赵清雪，她只点点头就转身离去。秋远心里记下了赵清雪的名字。",
            encoding="utf-8",
        )
        # Touch manifest to bust cache
        mf = self.root / "data" / "novels" / "demo_novel" / "manifest.json"
        mf.write_text(mf.read_text(encoding="utf-8"), encoding="utf-8")

        alerts = scan_foreshadowing_radar(self.root, "demo_novel", 1, 3, known_names={"秋远"})
        names = [a["name"] for a in alerts]
        self.assertIn("赵清雪", names)
        hit = next(a for a in alerts if a["name"] == "赵清雪")
        self.assertGreaterEqual(hit["future_hits"], 12)
        self.assertGreaterEqual(hit["future_chapters"], 3)

    def test_evict_completed_act_grounding(self) -> None:
        tagged = (
            "<turn_context>\n[ACT_BRIEFING:ch01_03:full] 标题\n"
            '<act_source_grounding act="ch01_03">\n大量旧幕原著正文12345\n</act_source_grounding>\n'
            "</turn_context>\n玩家行动"
        )
        # Same act -> 100% preserved verbatim for Prefix Caching
        kept = evict_completed_act_grounding(tagged, active_act_id="ch01_03")
        self.assertEqual(kept, tagged)
        # Next act -> bulky old grounding evicted cleanly
        evicted = evict_completed_act_grounding(tagged, active_act_id="ch04_06")
        self.assertNotIn("大量旧幕原著正文12345", evicted)
        self.assertIn("已自动卸载", evicted)
        self.assertIn("玩家行动", evicted)

    def test_direct_read_world_and_act_close_consolidation(self) -> None:
        res = create_direct_read_world(
            self.store, "demo_novel", target_chars_per_act=8000, use_light_llm=False, build_agy_prompt=True
        )
        self.assertEqual(res["mode"], "agy_light")
        self.assertIn("10% 超轻预蒸", res.get("agy_prompt", ""))
        self.assertIn("data/personas/", res.get("agy_prompt", ""))
        self.assertIn("data/presets/", res.get("agy_prompt", ""))
        self.assertTrue(Path(res["brief_path"]).is_file())
        self.assertGreaterEqual(res["acts_count"], 2)
        # Verify new persona and custom writing-style preset were created & bound on scenario
        persona = self.store.get_persona(res["persona_id"])
        preset = self.store.get_preset(res["preset_id"])
        self.assertEqual(persona["default_preset"], res["preset_id"])
        self.assertIn("原著", preset["name"])

        sess = self.store.start_session(scenario_id=res["scenario_id"])
        self.assertEqual(sess["persona_id"], res["persona_id"])
        self.assertEqual(sess["preset_id"], res["preset_id"])
        acts = sess["scenario"]["acts"]
        info = consolidate_cleared_act_to_lore(
            self.store,
            sess,
            acts[0],
            summary_update="玩家改去楼道录歌引发蝴蝶效应",
            facts_added=["未点小龙虾，改为楼道清唱"],
            discovered_npcs=["赵清雪"],
            floor=12,
        )
        self.assertIsNotNone(info)
        self.assertIn(info["lorebook_id"], sess["lorebook_ids"])
        lb = self.store.get_lorebook(info["lorebook_id"])
        self.assertEqual(len(lb["entries"]), 1)
        self.assertIn("楼道录歌", lb["entries"][0]["content"])
        self.assertIn("赵清雪", lb["entries"][0]["keys"])

    def test_archive_early_floors_to_dossier_keeps_all_nodes(self) -> None:
        res = create_direct_read_world(self.store, "demo_novel", target_chars_per_act=8000, use_light_llm=False)
        sess = self.store.start_session(scenario_id=res["scenario_id"])
        # Commit 10 turns (20 floors + F0)
        for i in range(10):
            self.store.commit_turn(
                user_input=f"第{i+1}轮行动：前往盛华工作室",
                assistant_reply=f"第{i+1}轮正文：秋远与赵清雪在办公室展开精彩交锋。",
                session_id=sess["id"],
            )
        arch = archive_early_floors_to_dossier(self.store, session_id=sess["id"], keep_recent=8)
        self.assertGreater(arch["archived_count"], 8)
        reloaded = self.store.get_session(sess["id"])
        # All original nodes remain 100% intact on disk
        self.assertGreaterEqual(len(reloaded["nodes"]), 21)
        self.assertEqual(len(reloaded.get("archived_dossiers") or []), 1)
        lb = self.store.get_lorebook(arch["lorebook_id"])
        self.assertTrue(any("剧情卷宗" in e.get("comment", "") for e in lb["entries"]))

    def test_character_card_edit_preserves_embedded_book(self) -> None:
        card = normalize_character_card(
            {
                "name": "带书角色",
                "first_mes": "开场一",
                "alternate_greetings": ["开场二", "开场三"],
                "character_book": {
                    "name": "私密内嵌书",
                    "entries": [{"uid": 1, "comment": "背景", "keys": ["背景"], "content": "重要设定"}],
                },
            },
            card_id="book_char",
        )
        self.store._write_json(self.store.chars_dir / "book_char.json", card)
        loaded = self.store.get_character("book_char")
        self.assertEqual(len(loaded["alternate_greetings"]), 2)
        self.assertEqual(len(loaded["character_book"]["entries"]), 1)

    def test_load_novel_chapters_ch_prefix_manifest_file_and_butterfly_effects(self) -> None:
        from core.direct_read import _collect_butterfly_effects, _load_novel_chapters

        n_dir = self.root / "data" / "novels" / "ch_prefix_novel"
        ch_dir = n_dir / "chapters"
        ch_dir.mkdir(parents=True, exist_ok=True)
        # Ch1: explicit manifest file path; Ch2: ch_0002.txt fallback; Ch3: legacy 0003.txt fallback
        (ch_dir / "custom_01.txt").write_text("第一章正文：星港钟楼的黎明。", encoding="utf-8")
        (ch_dir / "ch_0002.txt").write_text("第二章正文：雪夜里的约定与蝴蝶效应。", encoding="utf-8")
        (ch_dir / "0003.txt").write_text("第三章正文：旧式无前缀章节依然兼容。", encoding="utf-8")
        manifest = {
            "id": "ch_prefix_novel",
            "title": "前缀直读测试书",
            "chapters": [
                {"index": 1, "title": "第1章 星港黎明", "file": "custom_01.txt", "chars": 16},
                {"index": 2, "title": "第2章 雪夜约定", "chars": 19},
                {"index": 3, "title": "第3章 兼容旧章", "chars": 16},
            ],
        }
        (n_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

        loaded_manifest, chapters = _load_novel_chapters(self.root, "ch_prefix_novel")
        self.assertIsNotNone(loaded_manifest)
        self.assertEqual(len(chapters), 3)
        self.assertIn("星港钟楼的黎明", chapters[0]["text"])
        self.assertIn("雪夜里的约定", chapters[1]["text"])
        self.assertIn("旧式无前缀章节", chapters[2]["text"])

        # P1 #7: _collect_butterfly_effects reads top-level memory_summary & key_facts (both dict & str)
        bf_text = _collect_butterfly_effects(
            {
                "memory_summary": "玩家改道楼道录歌，提前解锁隐藏支线。",
                "key_facts": [
                    {"floor": 4, "text": "已和林晚香达成音乐合作"},
                    "未前往小龙虾夜市",
                ],
            }
        )
        self.assertIn("楼道录歌", bf_text)
        self.assertIn("已和林晚香达成音乐合作", bf_text)
        self.assertIn("未前往小龙虾夜市", bf_text)


if __name__ == "__main__":
    unittest.main()
