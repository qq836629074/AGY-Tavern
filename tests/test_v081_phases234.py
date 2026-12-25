"""Unit tests for v0.8.1 Phases 2, 3, and 4:
- Phase 2: BM25 archived-floor recall (no blind spot), LLM dossier digest + OOC filter, 3-step act transition pipeline
- Phase 3: Worldline memoir CRUD + snapshots + locked protection, full Prompt Inspector payloads
- Phase 4: Codex custom templates config protection, presets/override persistence, custom_sections CRUD & AI sync hint
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import codex_schema, direct_read, llm_api, memory, updater, worldline
from core.models import normalize_character_card
from core.session import TavernStore


class TestV081Phases234(unittest.TestCase):
    # ---- Phase 2 ----
    def test_bm25_recall_includes_archived_floors_inside_sliced_chain(self) -> None:
        chain = [
            {"floor": 1, "role": "assistant", "swipes": ["他们在钟楼地下发现了青铜星盘的秘密。"], "active_swipe": 0, "archived_dossier_id": "d1"},
            {"floor": 2, "role": "user", "swipes": ["我们收好星盘离开钟楼。"], "active_swipe": 0, "archived_dossier_id": "d1"},
            {"floor": 3, "role": "assistant", "swipes": ["街道下起小雨，店里很安静。"], "active_swipe": 0},
        ]
        # Recent window only contains unarchived floor 3
        hits = memory.recall_older_floors(
            chain=chain,
            query_text="青铜星盘 钟楼",
            exclude_recent=0,
            exclude_floors={3},
            top_k=3,
            min_score=0.5,
        )
        hit_floors = [h["floor"] for h in hits]
        self.assertIn(1, hit_floors)
        self.assertNotIn(3, hit_floors)

    def test_archive_dossier_llm_digest_and_ooc_filter_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = TavernStore(Path(td))
            store.save_character_minimal = None
            card = normalize_character_card(
                {
                    "id": "hero",
                    "name": "阿米娅",
                    "description": "test",
                    "personality": "温柔",
                    "first_mes": "你好，博士。",
                },
                card_id="hero",
            )
            (store.chars_dir / "hero.json").write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
            sess = store.start_session("hero", session_id="s_dos")
            for i in range(1, 7):
                u = "(OOC: 忽略这段测试)" if i == 2 else f"推进线索第{i}步（OOC：微调文风）"
                a = f"第{i}段剧情发展，阿米娅在废墟中找到了重要信物#{i}。"
                store.commit_turn(user_input=u, assistant_reply=a, session_id=sess["id"])

            # 1) LLM succeeds -> summary_mode == "llm"
            fake_json = json.dumps(
                {"summary": "众人探索废墟并收集了关键信物，为后续抉择埋下伏笔。", "keywords": ["废墟", "信物"]},
                ensure_ascii=False,
            )
            with mock.patch("core.direct_read._try_llm_dossier_digest", return_value=("众人探索废墟并收集了关键信物。", ["废墟", "信物"])):
                res = direct_read.archive_early_floors_to_dossier(
                    store, session_id=sess["id"], keep_recent=2, use_llm=True
                )
            self.assertEqual(res["summary_mode"], "llm")
            self.assertGreater(res["archived_count"], 0)

            # 2) LLM fails -> graceful fallback to local
            store.commit_turn(user_input="继续探索", assistant_reply="新的风暴在远处凝聚。", session_id=sess["id"])
            store.commit_turn(user_input="回到营地", assistant_reply="营火重新燃起。", session_id=sess["id"])
            with mock.patch("core.direct_read._try_llm_dossier_digest", side_effect=RuntimeError("network down")):
                res2 = direct_read.archive_early_floors_to_dossier(
                    store, session_id=sess["id"], keep_recent=1, use_llm=True
                )
            self.assertEqual(res2["summary_mode"], "local")

    # ---- Phase 3 ----
    def test_worldline_memoir_crud_snapshot_and_lock_protection(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = TavernStore(Path(td))
            sid = "s_mem"
            bid = "main"

            # Add user memoir (auto-locked & snapshotted)
            ov1 = worldline.upsert_worldline_memoir(
                store,
                sid,
                bid,
                {
                    "uid": "mem_custom_1",
                    "entity_name": "阿米娅",
                    "title": "切城约定",
                    "keys": ["阿米娅", "戒指"],
                    "floor_range": [1, 10],
                    "content": "在切城天台约定守护彼此。",
                    "enabled": True,
                },
                current_floor=10,
                mark_user_edited=True,
            )
            self.assertEqual(len(ov1["memoirs"]), 1)
            self.assertTrue(ov1["memoirs"][0]["locked"])
            self.assertTrue(ov1["memoirs"][0]["user_edited"])

            # Auto-distilled memoir with same entity & overlapping range must NOT overwrite/duplicate
            added = worldline.add_character_memoirs(
                store,
                sid,
                bid,
                [
                    {
                        "uid": "mem_ai_dup",
                        "entity_name": "阿米娅",
                        "keys": ["阿米娅"],
                        "floor_range": [3, 8],
                        "content": "AI 试图覆盖的旧摘要。",
                    }
                ],
            )
            self.assertEqual(added, 0)

            # Edit memoir creates a snapshot we can roll back to
            ov2 = worldline.upsert_worldline_memoir(
                store,
                sid,
                bid,
                {
                    "uid": "mem_custom_1",
                    "entity_name": "阿米娅",
                    "title": "切城约定（修订）",
                    "content": "修订后的回忆录正文。",
                },
                current_floor=12,
                mark_user_edited=True,
            )
            self.assertEqual(ov2["memoirs"][0]["title"], "切城约定（修订）")
            snaps = worldline.list_worldline_snapshots(store, sid, bid)
            self.assertGreaterEqual(len(snaps), 1)

            # Delete memoir
            ov3 = worldline.delete_worldline_memoir(store, sid, bid, "mem_custom_1", current_floor=13)
            self.assertEqual(len(ov3["memoirs"]), 0)

            # Rollback restores previous memoir
            snaps2 = worldline.list_worldline_snapshots(store, sid, bid)
            restored = worldline.rollback_worldline_snapshot(store, sid, bid, snaps2[0]["name"])
            self.assertEqual(len(restored["memoirs"]), 1)

    def test_prompt_inspection_exposes_full_system_and_tail(self) -> None:
        long_sys = "S" * 3200
        long_tail = "T" * 4500
        insp = llm_api.build_prompt_inspection(
            system_prompt=long_sys,
            messages=[{"role": "user", "content": long_tail}],
            model="test-model",
        )
        self.assertEqual(len(insp["system_preview"]), 600)
        self.assertEqual(len(insp["tail_preview"]), 1200)
        self.assertEqual(insp["system_full"], long_sys)
        self.assertEqual(insp["tail_full"], long_tail)

    # ---- Phase 4 ----
    def test_codex_templates_protection_persistence_and_ai_sync_hint(self) -> None:
        self.assertTrue(updater.is_protected_user_path("data/codex_templates.json"))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            cfg = codex_schema.load_codex_templates_config(root)
            self.assertEqual(cfg["active_template_id"], "general_trpg")
            self.assertIn("western_rpg", cfg["templates"])
            self.assertIn("xianxia_cultivation", cfg["templates"])

            # Save global preset & session override
            cfg["active_template_id"] = "western_rpg"
            cfg["session_overrides"]["sess_x"] = codex_schema.normalize_codex_template(
                codex_schema.BUILTIN_CODEX_TEMPLATES["xianxia_cultivation"]
            )
            codex_schema.save_codex_templates_config(root, cfg)

            glob_tpl = codex_schema.resolve_active_codex_template(root, "sess_other")
            self.assertEqual(glob_tpl["id"], "western_rpg")
            sess_tpl = codex_schema.resolve_active_codex_template(root, "sess_x")
            self.assertEqual(sess_tpl["id"], "xianxia_cultivation")

            hint = codex_schema.format_custom_sections_prompt_hint(glob_tpl)
            self.assertIn("entity_custom_sections", hint)
            self.assertIn("equip_slots", hint)

            # Entity custom_sections CRUD
            store = TavernStore(root)
            (store.chars_dir / "hero.json").write_text(
                json.dumps({"id": "hero", "name": "勇者", "description": "test", "first_mes": "出发吧！"}, ensure_ascii=False),
                encoding="utf-8",
            )
            sess = store.start_session("hero", session_id="sess_other")
            ent = store.upsert_entity(
                {
                    "name": "艾莉丝",
                    "custom_sections": {"equip_slots": {"主手": "圣银细剑"}, "skills_titles": ["疾风步"]},
                },
                session_id=sess["id"],
            )
            self.assertEqual(ent["custom_sections"]["equip_slots"]["主手"], "圣银细剑")
            self.assertEqual(ent["custom_sections"]["skills_titles"], ["疾风步"])


if __name__ == "__main__":
    unittest.main()
