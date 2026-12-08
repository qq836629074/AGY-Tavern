"""Unit tests for v0.4.2 long-session memory resilience, aux profile, draft rescue, state patch & customizable inspector."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import web_ui
from core.agent_tools import execute_agent_tool
from core.llm_api import (
    LLMApiManager,
    _escape_control_chars_in_json,
    build_chat_messages,
    generate_fallback_meta,
    parse_tavern_meta,
    summarize_overflow_history,
)
from core.memory import merge_summary_safely, prune_key_facts, split_facts_by_tier
from core.models import normalize_character_card
from core.session import TavernStore


class MemoryGuardAndInspectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="agy_v042_test_"))
        (self.tmp / "data").mkdir(parents=True, exist_ok=True)
        self.store = TavernStore(self.tmp)
        self.store._write_json(
            self.store.chars_dir / "char_alice.json",
            normalize_character_card(
                {
                    "id": "char_alice",
                    "name": "爱丽丝",
                    "description": "学院风少女",
                    "personality": "聪明细心",
                    "scenario": "学院日常",
                    "first_mes": "你好，今天去哪里？",
                },
                card_id="char_alice",
            ),
        )
        self.store._write_json(
            self.store.personas_dir / "default_user.json",
            {"id": "default_user", "name": "主角", "description": "旅人"},
        )
        self.store.save_preset({"id": "galgame_sweet", "name": "默认", "system_instructions": "保持沉浸"})

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_summary_guard_prevents_short_overwrite(self) -> None:
        long_old = "第一章主线：" + ("主角在学院结识爱丽丝并签下契约，完成星辉试炼拿到关键徽章。" * 12)
        short_lazy = "刚刚两人在咖啡馆聊了两句天，喝完了拿铁。"
        merged = merge_summary_safely(long_old, short_lazy)
        self.assertIn("星辉试炼", merged)
        self.assertIn("咖啡馆", merged)
        self.assertGreater(len(merged), len(long_old))

        # Full updated summary of comparable length replaces cleanly
        proper_new = long_old + "随后两人前往旧钟楼调查失踪案并拿到线索。"
        replaced = merge_summary_safely(long_old, proper_new)
        self.assertEqual(replaced, proper_new)

    def test_prune_key_facts_protects_pinned_and_splits_20(self) -> None:
        facts = [{"text": f"开局铁律_{i}", "importance": 5, "pinned": True, "floor": i} for i in range(15)]
        facts += [{"text": f"琐事_{i}", "importance": 3, "pinned": False, "floor": 20 + i} for i in range(130)]
        pruned = prune_key_facts(facts, max_total=120)
        self.assertEqual(len(pruned), 120)
        kept_texts = {f["text"] for f in pruned}
        for i in range(15):
            self.assertIn(f"开局铁律_{i}", kept_texts)

        # Default max_pinned is now 20
        pinned_22 = [{"text": f"核心_{i}", "importance": 5, "pinned": True, "floor": i} for i in range(22)]
        active, _ = split_facts_by_tier(pinned_22)
        self.assertEqual(len(active), 20)

    def test_rewind_quarantines_future_facts_and_branch_restores(self) -> None:
        sess = self.store.start_session("char_alice", persona_id="default_user", preset_id="galgame_sweet")
        sid = sess["id"]
        self.store.commit_turn(
            user_input="去图书馆",
            assistant_reply="我们在图书馆找到了古书。",
            facts_add=[{"text": "拿到古书", "pinned": True, "importance": 5}],
            session_id=sid,
        )
        # Create branch at floor 2 before advancing main to floor 4
        self.store.commit_turn(
            user_input="去钟楼",
            assistant_reply="在钟楼打败了守护者。",
            facts_add=[{"text": "击败钟楼守护者", "pinned": True, "importance": 5}],
            session_id=sid,
        )
        s = self.store.get_session(session_id=sid)
        s["last_auto_summary_floor"] = 4
        self.store.save_session(s)

        # Save future branch tip before rewinding main to floor 2
        self.store.create_branch("future_line", from_floor=4, session_id=sid)
        self.store.checkout_branch("main", session_id=sid)
        res = self.store.rewind(2, session_id=sid)
        self.assertEqual(res["floor"], 2)

        s_after = self.store.get_session(session_id=sid)
        active_texts = [f["text"] for f in s_after.get("key_facts", [])]
        quar_texts = [f["text"] for f in s_after.get("quarantined_facts", [])]
        self.assertIn("拿到古书", active_texts)
        self.assertNotIn("击败钟楼守护者", active_texts)
        self.assertIn("击败钟楼守护者", quar_texts)
        self.assertLessEqual(s_after.get("last_auto_summary_floor", -1), 2)
        self.assertTrue(s_after.get("summary_stale"))

        # Switching back to future_line restores future fact
        self.store.checkout_branch("future_line", session_id=sid)
        s_fut = self.store.get_session(session_id=sid)
        fut_texts = [f["text"] for f in s_fut.get("key_facts", [])]
        self.assertIn("击败钟楼守护者", fut_texts)

    def test_json_control_char_escape_and_fallback_npcs(self) -> None:
        raw_broken = '{"summary": "第一行\n第二行\t细节", "facts": ["拿到钥匙"]}'
        fixed = _escape_control_chars_in_json(raw_broken)
        prose, meta = parse_tavern_meta(f"正文内容\n<tavern_meta>{raw_broken}</tavern_meta>")
        self.assertEqual(prose, "正文内容")
        self.assertIn("第二行", meta.get("summary", ""))
        self.assertIn("\\n", fixed)

        fake_prof = {"provider": "openai_compat", "base_url": "http://127.0.0.1:9999/v1", "api_key": "", "model": "mock"}
        fake_json = '{"title":"初遇铁匠","mood":"好奇","npcs":["老格雷|铁匠|胡子花白|友善|45"],"choices":["A. 询问锻造","B. 看看武器","C. 离开铁匠铺"]}'
        with mock.patch("core.llm_api.stream_llm_events", return_value=iter([("content", fake_json)])):
            fb = generate_fallback_meta(fake_prof, "老格雷擦着铁锤向主角打招呼。", need_state=True, need_choices=True)
        self.assertEqual(fb.get("npcs"), ["老格雷|铁匠|胡子花白|友善|45"])
        self.assertEqual(len(fb.get("choices") or []), 3)

        st_out: dict = {}
        with mock.patch("core.llm_api.stream_llm_events", side_effect=RuntimeError("timeout")):
            old_s, nf = summarize_overflow_history(
                fake_prof, "旧摘要", [{"floor": 1, "role": "user", "content": "测试"}], status_out=st_out
            )
        self.assertFalse(st_out.get("ok"))
        self.assertEqual(old_s, "旧摘要")
        self.assertEqual(nf, [])

    def test_length_mode_preserves_static_system_prompt(self) -> None:
        sess = self.store.start_session("char_alice", persona_id="default_user", preset_id="galgame_sweet")
        prep = self.store.prepare_turn("你好", session_id=sess["id"])
        sys_default, msgs_default = build_chat_messages(prep, "你好", length_mode="")
        sys_long, msgs_long = build_chat_messages(prep, "你好", length_mode="long")
        self.assertEqual(sys_default, sys_long)
        self.assertIn("2500~4000", msgs_long[-1]["content"])
        self.assertNotIn("2500~4000", msgs_default[-1]["content"])

    def test_aux_profile_selection_and_prices(self) -> None:
        mgr = LLMApiManager(self.store)
        mgr.save_profile(
            {
                "id": "cheap_aux",
                "name": "免费辅助",
                "provider": "openai_compat",
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "glm-4-9b",
                "input_price_per_m": 0.5,
                "cached_price_per_m": 0.1,
                "output_price_per_m": 1.2,
            },
            activate=False,
        )
        pub = mgr.select_aux_profile("cheap_aux")
        self.assertEqual(pub["aux_profile"], "cheap_aux")
        aux = mgr.get_aux_profile()
        self.assertEqual(aux["id"], "cheap_aux")
        self.assertAlmostEqual(aux["output_price_per_m"], 1.2)

        # Deleting aux profile clears aux_profile back to ""
        pub2 = mgr.delete_profile("cheap_aux")
        self.assertEqual(pub2["aux_profile"], "")

    def test_inspector_customization_copilot_tool_and_state_patch(self) -> None:
        # AI tool reorders, hides a panel, adds a custom button
        r1 = execute_agent_tool(self.store, "customize_inspector", {"action": "move", "panel_id": "memory", "direction": "top"})
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["layout"]["order"][0], "memory")

        r2 = execute_agent_tool(self.store, "customize_inspector", {"action": "toggle_panel", "panel_id": "lorebooks", "visible": False})
        self.assertIn("lorebooks", r2["layout"]["hidden"])

        r3 = execute_agent_tool(
            self.store,
            "customize_inspector",
            {
                "action": "upsert_button",
                "label": "领工资",
                "icon": "💰",
                "style": "gold",
                "action_type": "state_patch",
                "payload": {"custom": {"银行卡余额": "5000元"}},
            },
        )
        self.assertEqual(len(r3["layout"]["custom_buttons"]), 1)
        self.assertEqual(r3["layout"]["custom_buttons"][0]["label"], "领工资")

        # Direct session state patch (add/edit/remove custom keys)
        sess = self.store.start_session("char_alice", persona_id="default_user", preset_id="galgame_sweet")
        p1 = self.store.update_session_state_patch(
            {"location": "商业街", "affection": 72, "custom": {"银行卡余额": "5000元", "体力": "95"}},
            session_id=sess["id"],
        )
        self.assertEqual(p1["state"]["location"], "商业街")
        self.assertEqual(p1["state"]["affection"], 72)
        self.assertEqual(p1["state"]["custom"]["银行卡余额"], "5000元")

        p2 = self.store.update_session_state_patch({"custom_remove": ["体力"]}, session_id=sess["id"])
        self.assertNotIn("体力", p2["state"]["custom"])
        self.assertIn("银行卡余额", p2["state"]["custom"])

        # Rescue turn error writes log + draft file
        rescued = web_ui._rescue_turn_error(
            self.store,
            sess["id"],
            "继续探索",
            "这是一段已经生成到一半的长篇剧情正文，绝对不能因为断网而直接被吞掉！<tavern_meta>{",
            RuntimeError("connection reset"),
        )
        self.assertIn("draft_text", rescued)
        self.assertNotIn("<tavern_meta>", rescued["draft_text"])
        self.assertTrue((self.tmp / "data" / "logs" / "api_errors.log").exists())
        self.assertTrue((self.tmp / rescued["draft_file"]).exists())


if __name__ == "__main__":
    unittest.main()
