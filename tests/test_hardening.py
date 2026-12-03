"""Security, persistence, concurrency, CoW snapshot, dice toggle, Web UI & CLI tests (100% sandboxed)."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.lorebook import evaluate_lorebooks
from core.models import expand_macros, extract_png_character_json, safe_id_path
from core.novel import NovelWorkshop
from core.renderer import format_turn_brief
from core.session import TavernStore
import web_ui


def _make_sandbox(tmp_dir: str) -> Path:
    sb = Path(tmp_dir) / "sb"
    for sub in ("characters", "lorebooks", "personas", "presets", "scenarios"):
        src = ROOT / "data" / sub
        if src.exists():
            shutil.copytree(src, sb / "data" / sub)
    (sb / "data" / "sessions").mkdir(parents=True, exist_ok=True)
    (sb / "data" / "avatars").mkdir(parents=True, exist_ok=True)
    return sb


class HardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.sb = _make_sandbox(self._td.name)
        self.store = TavernStore(self.sb)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_safe_id_path_blocks_traversal_and_keeps_chinese(self) -> None:
        ok = safe_id_path(self.store.sessions_dir, "我真的不想谈恋爱_main_20261126", ".json")
        self.assertEqual(ok.parent.resolve(), self.store.sessions_dir.resolve())
        for bad in ("../config", "..\\config", "a/b", "a\\b", ".", "..", "", "bad\x00id"):
            with self.assertRaises(ValueError):
                safe_id_path(self.store.sessions_dir, bad, ".json")

    def test_novel_prefix_bypass_blocked(self) -> None:
        nw = NovelWorkshop(self.sb)
        with self.assertRaises(ValueError):
            nw.delete_novel("../novelsX")

    def test_expand_macros_with_backslash_and_png_crc(self) -> None:
        txt = expand_macros("Hi {{char}} and {{user}}!", r"Cat\1girl", r"Dr.\g<0>")
        self.assertEqual(txt, r"Hi Cat\1girl and Dr.\g<0>!")

        # Corrupted PNG CRC must raise ValueError cleanly
        bad_png = Path(self._td.name) / "bad_crc.png"
        sig = b"\x89PNG\r\n\x1a\n"
        ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        bad_chunk = struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + struct.pack(">I", 0xDEADBEEF)
        bad_png.write_bytes(sig + bad_chunk)
        with self.assertRaises(ValueError):
            extract_png_character_json(bad_png)

    def test_lorebook_token_budget_and_freeze_probability(self) -> None:
        book = {
            "id": "b_budget",
            "name": "BudgetBook",
            "token_budget": 400,
            "entries": [
                {"uid": "e1", "comment": "A", "content": "甲" * 400, "keys": ["触发"], "enabled": True, "order": 10},
                {"uid": "e2", "comment": "B", "content": "乙" * 400, "keys": ["触发"], "enabled": True, "order": 20},
                {"uid": "e3", "comment": "C", "content": "丙" * 50, "keys": ["触发"], "enabled": True, "order": 5, "probability": 0},
            ],
        }
        hits_normal, _ = evaluate_lorebooks([book], ["触发一下"], current_floor=1)
        names_normal = [h["comment"] for h in hits_normal]
        # Higher order (B=20) has priority over lower order (A=10); budget=400*1.4=560 fits only B
        self.assertIn("B", names_normal)
        self.assertNotIn("A", names_normal)
        self.assertNotIn("C", names_normal)  # probability=0 skipped normally

        hits_frozen, _ = evaluate_lorebooks([book], ["触发一下"], current_floor=1, freeze_probability=True)
        self.assertIn("C", [h["comment"] for h in hits_frozen])

    def test_cow_codex_ref_and_rewind(self) -> None:
        sid = "测试中文会话_cow"
        self.store.start_session("su_xingci", session_id=sid, conv_id="c-cow")
        # Turn 1: no codex change -> should store codex_ref instead of full codex_snapshot
        self.store.commit_turn(user_input="喝茶", assistant_reply="茶香四溢。", session_id=sid, conv_id="c-cow")
        s1 = self.store.get_session(session_id=sid)
        head1 = self.store.current_head(s1)
        self.assertIn("codex_ref", head1)
        self.assertNotIn("codex_snapshot", head1)
        # Turn 2: add NPC -> must store full codex_snapshot
        self.store.commit_turn(
            user_input="偶遇新角色",
            assistant_reply="路人登场。",
            npcs_spec=["路人甲|情报贩子|背景=本地居民|技能=打听消息"],
            session_id=sid,
            conv_id="c-cow",
        )
        s2 = self.store.get_session(session_id=sid)
        head2 = self.store.current_head(s2)
        self.assertIn("codex_snapshot", head2)
        # Turn 3: unchanged -> references head2
        self.store.commit_turn(user_input="继续聊", assistant_reply="又聊了几句。", session_id=sid, conv_id="c-cow")
        s3 = self.store.get_session(session_id=sid)
        self.assertEqual(self.store.current_head(s3).get("codex_ref"), head2["id"])
        # Rewind to Floor 2 (which uses codex_ref -> n0) -> 路人甲 must disappear!
        self.store.rewind(2, session_id=sid, conv_id="c-cow")
        s_rw = self.store.get_session(session_id=sid)
        self.assertEqual(len(s_rw["entities"]), 0)

    def test_dice_mode_default_off_and_toggle(self) -> None:
        sid = "dice_test_sess"
        sess = self.store.start_session("su_xingci", session_id=sid, conv_id="c-dice")
        self.assertIs(sess["dice_enabled"], False)
        prep_off = self.store.prepare_turn("我推开门", session_id=sid, conv_id="c-dice")
        self.assertIs(prep_off["dice_enabled"], False)
        self.assertIn("后台掷骰检定模式**: 关闭", format_turn_brief(prep_off, delta=True))

        res_on = self.store.set_dice_enabled(True, session_id=sid)
        self.assertIs(res_on["dice_enabled"], True)
        prep_on = self.store.prepare_turn("我推开门", session_id=sid, conv_id="c-dice")
        self.assertIn("后台掷骰检定模式**: **开启**", format_turn_brief(prep_on, delta=True))

        # Swipe clears pending_check and commit_turn echoes dice_enabled
        c1 = self.store.commit_turn(user_input="试探", assistant_reply="第一版回复", session_id=sid, conv_id="c-dice")
        self.assertIs(c1["dice_enabled"], True)
        self.store.perform_check("试探", session_id=sid, conv_id="c-dice")
        self.store.commit_turn(user_input="试探", assistant_reply="第二版回复", session_id=sid, conv_id="c-dice", as_swipe=True)
        self.assertNotIn("pending_check", self.store.get_session(session_id=sid))

    def test_concurrent_writes_and_delete_cascade(self) -> None:
        errors: list[Exception] = []

        def worker(idx: int) -> None:
            try:
                self.store.set_binding(f"conv-t-{idx}", f"sess-{idx}", tavern_mode=True)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        cfg = self.store.get_config()
        self.assertEqual(len(cfg["bindings"]), 12)

        # Delete session cascades bindings cleanup
        self.store.start_session("su_xingci", session_id="to_delete", conv_id="conv-del")
        self.assertIn("conv-del", self.store.get_config()["bindings"])
        self.store.delete_session("to_delete")
        cfg_after = self.store.get_config()
        self.assertNotIn("conv-del", cfg_after["bindings"])
        self.assertNotEqual(cfg_after.get("active_session"), "to_delete")

    def test_web_ui_csrf_etag_304_and_dice_route(self) -> None:
        self.store.start_session("su_xingci", session_id="web_test", conv_id="conv-web")

        class _TestHandler(web_ui.TavernRequestHandler):
            store = self.store

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            # 1) GET /api/live returns ETag + dice_enabled=False
            with urllib.request.urlopen(f"{base}/api/live") as resp:
                self.assertEqual(resp.status, 200)
                etag = resp.headers.get("ETag")
                self.assertTrue(etag)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertIs(data["active_session"]["dice_enabled"], False)

            # 2) Second GET with If-None-Match returns 304
            req304 = urllib.request.Request(f"{base}/api/live", headers={"If-None-Match": etag})
            with self.assertRaises(urllib.error.HTTPError) as ctx304:
                urllib.request.urlopen(req304)
            self.assertEqual(ctx304.exception.code, 304)
            ctx304.exception.close()

            # 3) Cross-origin POST blocked with 403 CSRF guard
            req_csrf = urllib.request.Request(
                f"{base}/api/session/dice",
                data=b'{"enabled": true}',
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx403:
                urllib.request.urlopen(req_csrf)
            self.assertEqual(ctx403.exception.code, 403)
            ctx403.exception.close()

            # 4) Same-origin POST toggles dice_enabled to True
            req_ok = urllib.request.Request(
                f"{base}/api/session/dice",
                data=b'{"enabled": true}',
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with urllib.request.urlopen(req_ok) as resp_ok:
                out = json.loads(resp_ok.read().decode("utf-8"))
                self.assertIs(out["dice_enabled"], True)

            # 5) Path traversal POST /api/session/delete rejected with 400
            req_trav = urllib.request.Request(
                f"{base}/api/session/delete",
                data=b'{"session_id": "../config"}',
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx400:
                urllib.request.urlopen(req_trav)
            self.assertEqual(ctx400.exception.code, 400)
            ctx400.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_cli_bad_json_friendly_error(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tavern.py"), "turn-commit", "--state", "{not-json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("不是合法的 JSON", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_deletes_ai_auto_remove_and_custom_presets(self) -> None:
        sid = "del_and_preset_test"
        self.store.start_session("su_xingci", session_id=sid)

        # Turn 1: add 2 NPCs
        self.store.commit_turn(
            user_input="遇上两个人",
            assistant_reply="路人甲和反派乙同时现身。",
            npcs_spec=[
                "路人甲|情报贩子|背景=本地居民|技能=打听情报",
                "反派乙|黑帮头目|背景=地下帮派|技能=暗器",
            ],
            session_id=sid,
        )
        s1 = self.store.get_session(session_id=sid)
        self.assertIn("路人甲", s1["entities"])
        self.assertIn("反派乙", s1["entities"])

        # Turn 2: AI auto-removes 反派乙 upon death via remove_npcs
        c2 = self.store.commit_turn(
            user_input="击败反派乙",
            assistant_reply="反派乙彻底陨落退场。",
            remove_npcs=["反派乙"],
            session_id=sid,
        )
        self.assertEqual(c2["removed_npcs"], ["反派乙"])
        s2 = self.store.get_session(session_id=sid)
        self.assertNotIn("反派乙", s2["entities"])
        self.assertIn("路人甲", s2["entities"])

        # Manual delete entity 路人甲
        self.store.delete_entity("路人甲", session_id=sid)
        s3 = self.store.get_session(session_id=sid)
        self.assertNotIn("路人甲", s3["entities"])

        # World tree delete node (F3/F4) re-anchors active branch back to F2 and restores F2 Codex!
        head_f4 = self.store.current_head(s3)
        u_f3_id = head_f4["parent"]
        del_res = self.store.delete_tree_node(u_f3_id, session_id=sid)
        self.assertEqual(del_res["deleted_count"], 2)
        self.assertEqual(del_res["floor"], 2)
        s_after_tree_del = self.store.get_session(session_id=sid)
        self.assertIn("反派乙", s_after_tree_del["entities"])  # Back to F2 timeline!

        # Root F0 cannot be deleted
        with self.assertRaises(ValueError):
            self.store.delete_tree_node("n0", session_id=sid)

        # Delete character, scenario, lore entry & lorebook safely
        self.assertTrue(self.store.delete_character("su_xingci"))
        self.assertTrue(self.store.delete_scenario("ak_main_act1"))
        book = self.store.get_lorebook("mistport_world")
        first_uid = str(book["entries"][0]["uid"])
        self.assertTrue(self.store.delete_lore_entry("mistport_world", first_uid))
        self.assertTrue(self.store.delete_lorebook("mistport_world"))

        # Custom writing preset create, update & delete
        pr = self.store.save_preset(
            {
                "name": "赛博冷硬侦探风",
                "system_instructions": "第二人称冷峻叙事",
                "style_guidelines": "短句、霓虹雨夜氛围",
            }
        )
        loaded_pr = self.store.get_preset(pr["id"])
        self.assertEqual(loaded_pr["name"], "赛博冷硬侦探风")
        self.assertTrue(self.store.delete_preset(pr["id"]))

    def test_review_fixes_sl_guard_swipe_choices_agent_aliases_and_dice_lore(self) -> None:
        from core.agent_tools import execute_agent_tool
        from core.dice import extract_stat_bonus
        from core.lorebook import evaluate_lorebooks

        # 1. Agent tool alias normalization: save_preset, update_player_profile, char_aff relative string
        sess = self.store.start_session(char_id="su_xingci", session_id="review_fix_sess")
        sid = sess["id"]
        pr = execute_agent_tool(
            self.store,
            "save_preset",
            {"id": "alias_pr", "name": "别名测试", "system_prompt": "硬核指令", "post_history": "短句细则"},
        )
        self.assertTrue(pr["ok"])
        loaded_pr = self.store.get_preset("alias_pr")
        self.assertEqual(loaded_pr["system_instructions"], "硬核指令")
        self.assertEqual(loaded_pr["style_guidelines"], "短句细则")

        pp = execute_agent_tool(
            self.store,
            "update_player_profile",
            {"name": "林渊", "identity": "罗德岛", "abilities": ["源石技艺|精通|操控微光", "战术推演"]},
        )
        self.assertTrue(pp["ok"])
        self.assertEqual(pp["player_profile"]["basic"]["name"], "林渊")
        self.assertEqual(pp["player_profile"]["basic"]["faction"], "罗德岛")
        self.assertEqual(pp["player_profile"]["abilities"][0]["name"], "源石技艺")
        self.assertEqual(pp["player_profile"]["abilities"][1]["name"], "战术推演")

        execute_agent_tool(self.store, "upsert_entity", {"name": "阿米娅", "affection": 70})
        ca = execute_agent_tool(self.store, "update_session_state", {"char_aff": {"阿米娅": "+12"}})
        self.assertEqual(ca["char_aff_updated"]["阿米娅"], 82)
        ca_abs = execute_agent_tool(self.store, "update_session_state", {"char_aff": {"阿米娅": -25}})
        self.assertEqual(ca_abs["char_aff_updated"]["阿米娅"], -25)

        # 2. Swipe updates choices & select_swipe switches matching choices cleanly
        self.store.commit_turn(
            user_input="问候",
            assistant_reply="版本一正文",
            choices=["A. 旧选项1", "B. 旧选项2"],
            session_id=sid,
        )
        self.store.commit_turn(
            user_input="问候",
            assistant_reply="版本二正文",
            choices=["A. 新选项1", "B. 新选项2", "C. 新选项3"],
            session_id=sid,
            as_swipe=True,
        )
        s_sw = self.store.get_session(session_id=sid)
        self.assertEqual(self.store.current_head(s_sw)["choices"], ["A. 新选项1", "B. 新选项2", "C. 新选项3"])
        self.store.select_swipe(0, session_id=sid)
        self.assertEqual(self.store.current_head(self.store.get_session(session_id=sid))["choices"], ["A. 旧选项1", "B. 旧选项2"])

        # 3. Deleting a tree node prunes dangling SL saves & load_slot refuses missing nodes
        self.store.save_slot("slot_f2", "at floor 2", session_id=sid)
        s_now = self.store.get_session(session_id=sid)
        f1_id = self.store.current_head(s_now)["parent"]
        del_r = self.store.delete_tree_node(f1_id, session_id=sid)
        self.assertIn("slot_f2", del_r["removed_saves"])
        # Manually inject a broken slot to verify load_slot guard directly
        s_bad = self.store.get_session(session_id=sid)
        s_bad["saves"]["broken"] = {"name": "broken", "branch": "main", "node_id": "n_missing"}
        self.store.save_session(s_bad)
        with self.assertRaises(ValueError):
            self.store.load_slot("broken", session_id=sid)

        # 4. Dice low stat (15) should produce negative penalty, not +15
        self.assertLess(extract_stat_bonus({"custom": {"体能": "15"}}, "体能"), 0)
        self.assertEqual(extract_stat_bonus({"custom": {"体能": "+8"}}, "体能"), 8)

        # 5. Lorebook budget-dropped entries must NOT commit sticky/cooldown timers
        books = [
            {
                "id": "b_test",
                "token_budget": 100,
                "entries": [
                    {"uid": "big", "comment": "Big", "keys": ["触发"], "content": "甲" * 200, "order": 100, "sticky": 3, "enabled": True},
                    {"uid": "drop", "comment": "Drop", "keys": ["触发"], "content": "乙" * 200, "order": 10, "sticky": 5, "cooldown": 4, "enabled": True},
                ],
            }
        ]
        kept, eff = evaluate_lorebooks(books, ["触发"], current_floor=1, budget_chars=220)
        self.assertEqual([k["uid"] for k in kept], ["big"])
        self.assertIn("b_test:big", eff)
        self.assertNotIn("b_test:drop", eff)

    def test_dice_preroll_zero_latency_and_dc_defaults(self) -> None:
        from core.dice import DEFAULT_DC, roll_check

        self.assertEqual(DEFAULT_DC, 45)
        self.assertEqual(roll_check("试探")["difficulty"], 45)

        sid = "preroll_test_sess"
        self.store.start_session("su_xingci", session_id=sid, conv_id="c-pre")
        on_res = self.store.set_dice_enabled(True, session_id=sid)
        seeded = on_res.get("next_raw_d100")
        self.assertIsInstance(seeded, int)
        self.assertTrue(1 <= seeded <= 100)

        # Turn without a check keeps the same unused pre-roll (prevents silent rerolling)
        c1 = self.store.commit_turn(user_input="日常聊天", assistant_reply="随口聊了两句。", session_id=sid, conv_id="c-pre")
        self.assertIsNone(c1["check_result"])
        self.assertEqual(c1["next_raw_d100"], seeded)
        self.assertNotIn("dice_tip", c1)

        # 4 consecutive dry turns with dice enabled triggers a gentle dice_tip reminder
        c_dry = c1
        for i in range(3):
            c_dry = self.store.commit_turn(user_input=f"闲聊{i}", assistant_reply="继续闲聊。", session_id=sid, conv_id="c-pre")
        self.assertIn("dice_tip", c_dry)
        self.assertIn("连续 4 轮未触发检定", c_dry["dice_tip"])

        # Turn consuming pre-roll in 1 single commit_turn evaluates exact raw_roll, clears dice_tip & generates fresh next_raw_d100
        c2 = self.store.commit_turn(
            user_input="试探隐情",
            assistant_reply="她微微一顿。",
            preroll_check={"action": "试探隐情", "stat": "交涉", "dc": 45},
            session_id=sid,
            conv_id="c-pre",
        )
        self.assertNotIn("dice_tip", c2)
        chk = c2["check_result"]
        self.assertIsNotNone(chk)
        self.assertEqual(chk["raw_roll"], seeded)
        self.assertEqual(chk["difficulty"], 45)
        self.assertEqual(chk["action"], "试探隐情")
        self.assertIsInstance(c2["next_raw_d100"], int)
        self.assertTrue(1 <= c2["next_raw_d100"] <= 100)

        # Verify persisted on floor node
        sess_now = self.store.get_session(session_id=sid)
        self.assertEqual(self.store.current_head(sess_now)["check_result"]["raw_roll"], seeded)
        self.assertIn("next_raw_d100", format_turn_brief(self.store.prepare_turn("继续", session_id=sid, conv_id="c-pre"), delta=True))

        # Turning dice OFF cleans up next_raw_d100
        self.store.set_dice_enabled(False, session_id=sid)
        self.assertNotIn("next_raw_d100", self.store.get_session(session_id=sid))

        # Stat bonus extraction: unmatched "交涉" on World Card must be 0 (never -10 from dummy affection=20!),
        # and player_profile.abilities (Lv.N & EX/A ranks) + compound state.custom skills must be honored
        from core.dice import extract_stat_bonus

        wc_state = {"affection": 20, "custom": {"核心技能": "绘画39 / 唱歌56 / 书法55"}}
        pp = {
            "abilities": [
                {"name": "书法", "level": "Lv.55"},
                {"name": "战术指挥", "level": "EX"},
                {"name": "战场洞察", "level": "A"},
            ]
        }
        self.assertEqual(extract_stat_bonus(wc_state, "交涉", player_profile=pp, is_world_card=True), 0)
        self.assertEqual(extract_stat_bonus(wc_state, "书法", player_profile=pp, is_world_card=True), 11)
        self.assertEqual(extract_stat_bonus(wc_state, "唱歌", player_profile=pp, is_world_card=True), 11)
        self.assertEqual(extract_stat_bonus(wc_state, "绘画", player_profile=pp, is_world_card=True), 7)
        self.assertEqual(extract_stat_bonus(wc_state, "战术", player_profile=pp, is_world_card=True), 18)
        self.assertEqual(extract_stat_bonus(wc_state, "观察", player_profile=pp, is_world_card=True), 8)
        self.assertEqual(extract_stat_bonus({"affection": 68}, "好感", is_world_card=False), 6)
        self.assertEqual(extract_stat_bonus({"affection": 20}, "好感", is_world_card=True), 0)

    def test_turn_commit_compact_hint_and_full_prep_reset(self) -> None:
        sid = "compact_hint_sess"
        cid = "c-compact"
        self.store.start_session("su_xingci", session_id=sid, conv_id=cid)
        for i in range(1, 16):
            r = self.store.commit_turn(user_input=f"第{i}轮", assistant_reply="推进。", session_id=sid, conv_id=cid)
            self.assertFalse(r["compact_hint"], f"Turn {i} should not trigger compact_hint yet")
        # Turn 16 triggers compact_hint
        r16 = self.store.commit_turn(user_input="第16轮", assistant_reply="推进。", session_id=sid, conv_id=cid)
        self.assertTrue(r16["compact_hint"])
        # Turn 17 stays quiet (no nagging every turn), Turn 21 reminds again
        r17 = self.store.commit_turn(user_input="第17轮", assistant_reply="推进。", session_id=sid, conv_id=cid)
        self.assertFalse(r17["compact_hint"])
        for i in range(18, 21):
            self.store.commit_turn(user_input=f"第{i}轮", assistant_reply="推进。", session_id=sid, conv_id=cid)
        r21 = self.store.commit_turn(user_input="第21轮", assistant_reply="推进。", session_id=sid, conv_id=cid)
        self.assertTrue(r21["compact_hint"])

        # Full turn-prep reset clears turns_in_conv cleanly
        self.store.reset_conv_turns(cid)
        r_after = self.store.commit_turn(user_input="压缩后第1轮", assistant_reply="全新出发。", session_id=sid, conv_id=cid)
        self.assertEqual(r_after["turns_in_conv"], 1)
        self.assertFalse(r_after["compact_hint"])

        # Unbound fallback triggers every 30 floors
        self.assertFalse(self.store._should_hint_compact(0, 28))
        self.assertTrue(self.store._should_hint_compact(0, 30))

    def test_slim_commit_output_compact_and_lossless(self) -> None:
        import tavern as cli_mod

        full = {
            "session_id": "demo",
            "branch": "main",
            "floor": 236,
            "turns_in_conv": 4,
            "compact_hint": False,
            "dice_enabled": True,
            "next_raw_d100": 77,
            "check_result": None,
            "swipe_index": 0,
            "swipe_count": 1,
            "state": {
                "time": "6月5日 09:00",
                "location": "剧组片场",
                "mood": "从容",
                "inventory": ["物品A", "物品B", "超长背包道具" * 20],
                "inner_thought": "很长很长的内心独白" * 20,
                "custom": {"银行卡余额": "120000元", "大段自定义状态": "x" * 500},
            },
            "affection_delta": 0,
            "triggered_lore": [],
            "recalled_floors": [],
            "triggered_entities": [],
            "newly_discovered_npcs": [],
            "removed_npcs": [],
            "promoted_companions": [],
            "married_partners": [],
            "born_children": [],
            "affection_changes": [{"name": "林晚香", "delta": 2, "value": 82}],
            "scenario_progress": None,
            "codex_tip": "下轮顺手刷新动向。",
        }
        slim = cli_mod._slim_commit_output(full)
        self.assertTrue(slim["ok"])
        self.assertEqual(slim["floor"], 236)
        self.assertEqual(slim["next_raw_d100"], 77)
        self.assertEqual(slim["loc"], "剧组片场")
        self.assertEqual(slim["time"], "6月5日 09:00")
        self.assertEqual(slim["affection_changes"], full["affection_changes"])
        self.assertEqual(slim["codex_tip"], full["codex_tip"])
        self.assertNotIn("state", slim)
        self.assertNotIn("triggered_lore", slim)
        compact_str = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        full_str = json.dumps(full, ensure_ascii=False, indent=2)
        self.assertLess(len(compact_str), len(full_str) // 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
