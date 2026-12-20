"""Regression tests for AGY-Tavern v0.7.4 fixes and upgrades."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from core.agent_tools import execute_agent_tool
from core.auto_sprite import import_sprite_pack_zip
from core.backup import SECRET_CONFIG_FILES, export_full_backup_zip, restore_full_backup_zip
from core.companion import CompanionManager
from core.llm_api import LLMApiManager, _build_stream_request, _safe_json_loads, build_chat_messages
from core.session import TavernStore
from core.tavern_agent import sanitize_copilot_text
from core.tts_edge import is_rate_str, list_voices
from core.updater import DEFAULT_MIRROR_PREFIXES, _is_valid_probe_payload, build_download_candidates


class V074RegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = TavernStore(self.root)
        # Seed a basic character and persona
        (self.store.chars_dir / "hero_a.json").write_text(
            json.dumps(
                {
                    "id": "hero_a",
                    "name": "阿米娅（罗德岛领袖）",
                    "description": "温和而坚定的领袖",
                    "personality": "坚定",
                    "scenario": "罗德岛舰桥日常",
                    "mes_example": "",
                    "system_prompt": "",
                    "post_history_instructions": "",
                    "first_mes": "你好，博士。",
                    "initial_state": {"location": "舰桥", "affection": 60},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.store.chars_dir / "hero_b.json").write_text(
            json.dumps(
                {
                    "id": "hero_b",
                    "name": "凯尔希（医疗部）",
                    "description": "冷静的医生",
                    "personality": "冷静",
                    "scenario": "罗德岛医疗部",
                    "mes_example": "",
                    "system_prompt": "",
                    "post_history_instructions": "",
                    "first_mes": "保持警惕。",
                    "initial_state": {"location": "医疗室", "affection": 45},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.store.scenarios_dir / "group_sc.json").write_text(
            json.dumps(
                {
                    "id": "group_sc",
                    "name": "罗德岛群像",
                    "recommended_char": "hero_a",
                    "recommended_cast": ["hero_a", "hero_b", "deleted_ghost_card"],
                    "acts": [{"id": "a1", "title": "序章", "goal": "集合", "status": "active"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deepseek_native_thinking_disable_and_zero_price_and_trailing_comma(self) -> None:
        prof = {
            "provider": "openai_compat",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-test",
            "model": "deepseek-chat",
            "reasoning_effort": "none",
            "max_tokens": 2048,
        }
        req = _build_stream_request(prof, "SYS", [{"role": "user", "content": "hi"}])
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body.get("thinking"), {"type": "disabled"})
        self.assertNotIn("reasoning_effort", body)

        # Trailing comma JSON parsing
        parsed = _safe_json_loads('{"a": 1, "b": [2, 3,],}')
        self.assertEqual(parsed, {"a": 1, "b": [2, 3]})

        # Zero price preserved instead of falling back to default non-zero price
        mgr = LLMApiManager(self.store)
        mgr.save_profile(
            {
                "id": "free_local",
                "name": "免费本地",
                "provider": "openai_compat",
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "qwen2.5",
                "input_price_per_m": 2.0,
                "cached_price_per_m": 1.0,
                "output_price_per_m": 4.0,
            }
        )
        mgr.save_profile(
            {
                "id": "free_local",
                "name": "免费本地",
                "provider": "openai_compat",
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "qwen2.5",
                "input_price_per_m": 0,
                "cached_price_per_m": 0,
                "output_price_per_m": 0,
            }
        )
        saved = mgr.get_active_profile("free_local")
        self.assertEqual(saved["input_price_per_m"], 0.0)
        self.assertEqual(saved["output_price_per_m"], 0.0)

    def test_history_preserves_whitespace_for_prefix_cache(self) -> None:
        prep = {
            "recent_history": [
                {"role": "user", "content": "  前导空格  \n"},
                {"role": "assistant", "content": "\n保留首尾换行\n\n", "api_content": "\n保留首尾换行\n\n"},
            ],
            "character": {"name": "A"},
            "persona": {"name": "P"},
            "preset": {"name": "Default"},
            "current_state": {},
        }
        _, msgs = build_chat_messages(prep, "本轮输入", enable_meta_sync=False)
        self.assertEqual(msgs[0]["content"], "  前导空格  \n")
        self.assertEqual(msgs[1]["content"], "\n保留首尾换行\n\n")

    def test_recommended_cast_codex_and_memory_crud_and_swipe_isolation(self) -> None:
        sess = self.store.start_session(scenario_id="group_sc")
        self.assertEqual(sess["character_name"], "阿米娅（罗德岛领袖）")
        self.assertEqual(sess["scenario_id"], "group_sc")
        ents = sess["entities"]
        names = {e["name"] for e in ents.values()}
        self.assertIn("阿米娅", names)
        self.assertIn("凯尔希", names)
        amiya = next(e for e in ents.values() if e["name"] == "阿米娅")
        self.assertEqual(amiya["promoted_card_id"], "hero_a")
        self.assertIn("罗德岛领袖", amiya.get("aliases") or [])

        # In-place memory CRUD
        res_sum = self.store.update_session_memory(
            action="set_summary",
            memory_summary="第一阶段摘要",
            session_id=sess["id"],
        )
        self.assertEqual(res_sum["memory_summary"], "第一阶段摘要")
        res_add = self.store.update_session_memory(
            action="add_fact",
            fact_text="发现了关键密钥",
            pinned=True,
            session_id=sess["id"],
        )
        self.assertEqual(len(res_add["key_facts"]), 1)
        res_del = self.store.update_session_memory(
            action="delete_fact",
            fact_index=0,
            session_id=sess["id"],
        )
        self.assertEqual(len(res_del["key_facts"]), 0)

        # Swipe isolation & reasoning_tokens persistence
        self.store.commit_turn(
            user_input="打招呼",
            assistant_reply="回复一",
            npcs_spec=["路人甲|NPC|偶遇|冷静|40"],
            facts_add=["第一版分支事实"],
            session_id=sess["id"],
            usage={"prompt_tokens": 1000, "cached_tokens": 800, "completion_tokens": 200, "reasoning_tokens": 120},
        )
        s1 = self.store.get_session(session_id=sess["id"])
        head1 = self.store.current_head(s1)
        self.assertEqual(head1["usage"]["reasoning_tokens"], 120)
        self.assertTrue(any(e["name"] == "路人甲" for e in s1["entities"].values()))

        # Re-swipe should rewind entities/facts to parent and not leak 路人甲 into swipe 2
        prep_sw = self.store.prepare_turn("打招呼", session_id=sess["id"], as_swipe=True)
        self.store.commit_turn(
            user_input="打招呼",
            assistant_reply="回复二",
            npcs_spec=["路人乙|NPC|偶遇|热情|55"],
            facts_add=["第二版分支事实"],
            session_id=sess["id"],
            as_swipe=True,
            prep=prep_sw,
        )
        s2 = self.store.get_session(session_id=sess["id"])
        names_s2 = {e["name"] for e in s2["entities"].values()}
        self.assertIn("路人乙", names_s2)
        self.assertNotIn("路人甲", names_s2)

        # Switching back to swipe 0 restores 路人甲
        self.store.select_swipe(0, session_id=sess["id"])
        s0 = self.store.get_session(session_id=sess["id"])
        names_s0 = {e["name"] for e in s0["entities"].values()}
        self.assertIn("路人甲", names_s0)
        self.assertNotIn("路人乙", names_s0)

    def test_backup_secret_redaction_and_zip_bomb_and_companion_pin(self) -> None:
        self.assertIn("ext_engines.json", SECRET_CONFIG_FILES)
        (self.store.data_dir / "ext_engines.json").write_text('{"secret_key": "topsecret"}', encoding="utf-8")
        _, zbytes, _ = export_full_backup_zip(self.store, include_secrets=False)
        with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
            names = zf.namelist()
        self.assertFalse(any("ext_engines.json" in n for n in names))

        # Symlink in backup zip must be rejected or skipped safely
        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zi = zipfile.ZipInfo("data/characters/evil.json")
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "/etc/passwd")
        with self.assertRaises(ValueError):
            restore_full_backup_zip(self.store, bad_buf.getvalue())

        # Symlink in sprite zip must be rejected
        bad_sp = io.BytesIO()
        with zipfile.ZipFile(bad_sp, "w") as zf:
            zi = zipfile.ZipInfo("normal.png")
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "evil")
        with self.assertRaises(ValueError):
            import_sprite_pack_zip(self.store, "hero_a", bad_sp.getvalue())

        # Companion short PIN rejected
        cm = CompanionManager()
        with self.assertRaises(ValueError):
            cm.enable(custom_pin="12")

    def test_updater_fake_200_and_double_mirror_and_agent_tag_and_whitelist(self) -> None:
        class _FakeResp:
            def __init__(self, ctype: str, body: bytes) -> None:
                self.headers = {"Content-Type": ctype}
                self._body = body
            def read(self, n: int = -1) -> bytes:
                return self._body[:n] if n >= 0 else self._body

        self.assertFalse(_is_valid_probe_payload(_FakeResp("text/html; charset=utf-8", b"<html>blocked</html>"), 200))
        self.assertTrue(_is_valid_probe_payload(_FakeResp("application/octet-stream", b"PK\x03\x04apk"), 200))

        raw_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.7.4/app.apk"
        mirrored = DEFAULT_MIRROR_PREFIXES[0] + raw_url
        cands = build_download_candidates(mirrored)
        for c in cands:
            self.assertNotIn(DEFAULT_MIRROR_PREFIXES[0] + DEFAULT_MIRROR_PREFIXES[0], c)
        self.assertEqual(cands[-1], raw_url)

        # Agent tool whitelist warning on save_character
        res = execute_agent_tool(
            self.store,
            "save_character",
            {
                "id": "hero_a",
                "name": "阿米娅",
                "bogus_hallucinated_field": "should_be_ignored",
            },
        )
        self.assertTrue(res.get("ok"))
        self.assertIn("bogus_hallucinated_field", res.get("ignored_unknown_fields") or [])
        saved_card = self.store.get_character("hero_a")
        self.assertNotIn("bogus_hallucinated_field", saved_card)

        # Copilot sanitize_copilot_text must NOT truncate prose containing backticked unclosed <agent_action>
        sample = "还有全套 `<agent_action>` 工具标签都能用，后半句绝对不能被吞掉！"
        cleaned = sanitize_copilot_text(sample)
        self.assertIn("后半句绝对不能被吞掉", cleaned)

        # Edge-TTS stdlib helpers
        self.assertEqual(is_rate_str(1.25), "+25%")
        self.assertEqual(is_rate_str(0.8), "-20%")
        self.assertGreaterEqual(len(list_voices()), 5)

    def test_entities_list_compatibility_and_affection_dict(self) -> None:
        sess = self.store.start_session(char_id="hero_a")
        # Simulate legacy/corrupted list-format entities and dict-format affection
        sess["entities"] = [{"id": "e1", "name": "陈", "affection": 50}]
        self.store.save_session(sess)
        loaded = self.store.get_session(session_id=sess["id"])
        self.assertIsInstance(loaded["entities"], dict)
        self.assertIn("e1", loaded["entities"])

        updated = self.store.update_session_state_patch(
            {"affection": {"阿米娅": 88, "凯尔希": 55}},
            session_id=sess["id"],
        )
        self.assertEqual(updated["state"]["affection"], {"阿米娅": 88, "凯尔希": 55})


if __name__ == "__main__":
    unittest.main()
