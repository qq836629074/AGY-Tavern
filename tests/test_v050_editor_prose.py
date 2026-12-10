"""Comprehensive v0.5.0 Unit Tests for Pillar 3 (Scenario & World Tree Full Edit Loop)
and Pillar 4 (Safe Sampling/KoboldCpp, Novel Distillation 5-Quote mes_example, VN Quote-Split Toggle).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.llm_api import (
    LLMApiManager,
    _build_stream_request,
    build_chat_messages,
    is_koboldcpp_endpoint,
    supports_min_p,
)
from core.models import normalize_character_card
from core.novel import NovelWorkshop
from core.novel_distill import (
    _apply_distilled_result,
    extract_character_dialogue_quotes,
    format_mes_example_blocks,
)
from core.session import TavernStore
from core.tree_scenario_ops import (
    delete_branch,
    edit_tree_node,
    get_scenario_detail,
    get_tree_node_for_edit,
    handle_branch_delete_post,
    handle_branch_rename_post,
    handle_scenario_acts_post,
    handle_scenario_detail_get,
    handle_scenario_update_post,
    handle_tree_node_edit_post,
    handle_tree_node_get,
    mutate_scenario_acts,
    rename_branch,
    update_scenario,
)


class TestV050EditorAndProse(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._td.name)
        self.store = TavernStore(self.root)
        # Seed a minimal character and persona so sessions can start cleanly in isolated temp dir
        self.store._write_json(
            self.store.chars_dir / "heroine.json",
            normalize_character_card(
                {
                    "id": "heroine",
                    "name": "苏清寒",
                    "description": "天剑宗清冷剑仙。",
                    "personality": "外冷内热",
                    "scenario": "雪夜剑阁",
                    "first_mes": "风雪渐急，苏清寒立于檐下：“你来了。”",
                    "initial_state": {"time": "初冬子夜", "location": "听雪阁", "affection": 55},
                },
                card_id="heroine",
            ),
        )
        self.store._write_json(
            self.store.personas_dir / "default_user.json",
            {
                "id": "default_user",
                "name": "林墨",
                "description": "年轻剑修",
            },
        )

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_scenario_crud_act_reorder_and_live_session_sync(self) -> None:
        created = update_scenario(
            self.store,
            None,
            {
                "name": "听雪剑歌",
                "world": "太虚剑界",
                "genre": "古典仙侠",
                "category": "主线",
                "summary": "剑阁风雪夜的试炼。",
                "recommended_char": "heroine",
                "recommended_persona": "default_user",
                "director_rules": ["遵循修真境界设定", "首次登场人物自动建档"],
                "acts": [
                    {"id": "act1", "title": "第一幕 · 风雪叩门", "goal": "拜入听雪阁", "location": "山门"},
                    {"id": "act2", "title": "第二幕 · 剑冢试心", "goal": "唤醒古剑", "location": "剑冢"},
                ],
            },
        )
        sc_id = created["id"]
        detail = get_scenario_detail(self.store, sc_id)
        self.assertEqual(detail["genre"], "古典仙侠")
        self.assertEqual(len(detail["acts"]), 2)
        self.assertEqual(detail["acts"][0]["status"], "active")
        self.assertEqual(detail["acts"][1]["status"], "pending")

        # Start an active session bound to this scenario and mark act1 completed / act2 active
        sess = self.store.start_session(char_id="heroine", persona_id="default_user", scenario_id=sc_id)
        sess_obj = self.store.get_session(session_id=sess["id"])
        sess_obj["scenario"]["acts"][0]["status"] = "completed"
        sess_obj["scenario"]["acts"][1]["status"] = "active"
        self.store.save_session(sess_obj)

        # Add act3, edit act2, reorder [act1, act3, act2], and sync to active session
        mutate_scenario_acts(
            self.store,
            sc_id,
            "add",
            {"act": {"id": "act3", "title": "第三幕 · 夜探禁地", "goal": "查明真相", "hints": "暗桩现身"}},
        )
        mutate_scenario_acts(
            self.store,
            sc_id,
            "edit",
            {"act_id": "act2", "title": "第二幕 · 万剑归宗", "goal": "折服剑灵"},
        )
        reordered = mutate_scenario_acts(
            self.store,
            sc_id,
            "reorder",
            {"act_ids": ["act1", "act3", "act2"]},
            sync_active_session=True,
        )
        self.assertEqual([a["id"] for a in reordered["acts"]], ["act1", "act3", "act2"])
        self.assertEqual(reordered["acts"][0]["status"], "active")
        self.assertEqual(reordered["acts"][1]["status"], "pending")
        self.assertTrue(reordered.get("_synced_active_session"))

        # Verify active session preserved completed/active progress while receiving act3 & edited title
        synced_sess = self.store.get_session(session_id=sess["id"])
        s_acts = {a["id"]: a for a in synced_sess["scenario"]["acts"]}
        self.assertEqual([a["id"] for a in synced_sess["scenario"]["acts"]], ["act1", "act3", "act2"])
        self.assertEqual(s_acts["act1"]["status"], "completed")
        self.assertEqual(s_acts["act2"]["status"], "active")
        self.assertEqual(s_acts["act2"]["title"], "第二幕 · 万剑归宗")
        self.assertEqual(s_acts["act3"]["status"], "pending")

        # Delete act3 and verify last-act deletion guard
        after_del = mutate_scenario_acts(self.store, sc_id, "delete", {"act_id": "act3"})
        self.assertEqual([a["id"] for a in after_del["acts"]], ["act1", "act2"])
        mutate_scenario_acts(self.store, sc_id, "delete", {"act_id": "act2"})
        with self.assertRaises(ValueError):
            mutate_scenario_acts(self.store, sc_id, "delete", {"act_id": "act1"})

        # Verify thin HTTP handlers
        res_get = handle_scenario_detail_get(self.store, sc_id)
        self.assertTrue(res_get["ok"])
        res_upd = handle_scenario_update_post(
            self.store,
            {"id": sc_id, "scenario": {"name": "听雪剑歌·终定版", "director_rules": "规则A\n规则B", "acts": res_get["scenario"]["acts"]}},
        )
        self.assertEqual(res_upd["scenario"]["name"], "听雪剑歌·终定版")
        self.assertEqual(res_upd["scenario"]["director_rules"], ["规则A", "规则B"])
        res_act = handle_scenario_acts_post(self.store, {"scenario_id": sc_id, "action": "add", "title": "终幕"})
        self.assertEqual(len(res_act["scenario"]["acts"]), 2)

    def test_antigravity_transcript_node_edit_prefill_and_permanent_persistence(self) -> None:
        started = self.store.start_session(
            char_id="heroine",
            persona_id="default_user",
            conv_id="conv-agy-edit-01",
        )
        sid = started["id"]
        # Commit an Antigravity fast-play summary_only turn (short brief summary stored in node swipe)
        committed = self.store.commit_turn(
            user_input="推开听雪阁木门",
            assistant_reply="【本轮简报】苏清寒在雪夜檐下拔剑相迎。",
            summary_only=True,
            session_id=sid,
            conv_id="conv-agy-edit-01",
        )
        fl = committed["floor"]
        sess_before = self.store.get_session(session_id=sid)
        head_id = sess_before["branches"]["main"]
        self.assertTrue(sess_before["nodes"][head_id]["summary_only"])

        # Create matching local Antigravity transcript_full.jsonl inside a temporary brain_dir
        brain_dir = self.root / "mock_brain"
        logs_dir = brain_dir / "conv-agy-edit-01" / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        full_literary_prose = (
            "推开沉重的楠木阁门，凛冽风雪裹挟着梅香扑面而来。\n\n"
            "苏清寒独立于廊檐灯影之下，指尖轻按霜华剑柄，抬眸望向你：“既入了听雪阁，便莫要再问归途。”"
            "她的声音清冽如冰泉击石，却在替你拂去肩头积雪时放轻了力道。"
        )
        transcript_lines = [
            json.dumps(
                {
                    "type": "GENERIC",
                    "content": f'Command output:\n{{"ok": true, "session_id": "{sid}", "branch": "main", "floor": {fl}}}\nCompleted At: 2026-12-09T08:00:00Z',
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "content": full_literary_prose + "\n\n接下来你可以：\nA. 接过热茶\nB. 请教剑法",
                },
                ensure_ascii=False,
            ),
        ]
        (logs_dir / "transcript_full.jsonl").write_text("\n".join(transcript_lines), encoding="utf-8")

        # 1) Reading node for edit must prefill recovered full prose (stripped of trailing choices)
        edit_view = get_tree_node_for_edit(self.store, head_id, session_id=sid, brain_dir=brain_dir)
        self.assertTrue(edit_view["recovered_from_transcript"])
        self.assertIn("既入了听雪阁，便莫要再问归途", edit_view["content"])
        self.assertNotIn("接下来你可以", edit_view["content"])

        # 2) Saving manual edit must write permanently to swipes[active_swipe] and set summary_only=False
        revised_prose = edit_view["content"] + "\n\n你拱手行礼，剑意在胸中悄然激荡。"
        saved = edit_tree_node(
            self.store,
            head_id,
            title="风雪入阁",
            content=revised_prose,
            session_id=sid,
            brain_dir=brain_dir,
        )
        self.assertFalse(saved["summary_only"])
        self.assertEqual(saved["title"], "风雪入阁")

        # Delete brain_dir completely to prove prose now lives permanently in session JSON
        shutil.rmtree(brain_dir)
        sess_after = self.store.get_session(session_id=sid)
        persisted_node = sess_after["nodes"][head_id]
        self.assertFalse(persisted_node["summary_only"])
        self.assertEqual(persisted_node["title"], "风雪入阁")
        self.assertEqual(persisted_node["swipes"][persisted_node["active_swipe"]], revised_prose)

        # Verify HTTP wrappers
        self.assertEqual(handle_tree_node_get(self.store, head_id, session_id=sid)["node"]["title"], "风雪入阁")
        res_edit_http = handle_tree_node_edit_post(
            self.store, {"node_id": head_id, "title": "风雪夜归人", "content": revised_prose, "session_id": sid}
        )
        self.assertEqual(res_edit_http["title"], "风雪夜归人")

    def test_branch_rename_and_safe_delete_preserving_shared_ancestors(self) -> None:
        started = self.store.start_session(char_id="heroine", persona_id="default_user")
        sid = started["id"]

        # Build main chain: F0 -> F1(user)/F2(asst) -> F3(user)/F4(asst)
        self.store.commit_turn(user_input="主线行动一", assistant_reply="主线回应一", session_id=sid)
        sess_f2 = self.store.get_session(session_id=sid)
        f2_node_id = sess_f2["branches"]["main"]
        main_early_ids = set(sess_f2["nodes"].keys())  # {F0, F1, F2}

        self.store.commit_turn(user_input="主线行动二", assistant_reply="主线回应二", session_id=sid)
        sess_main_full = self.store.get_session(session_id=sid)
        all_main_ids = set(sess_main_full["nodes"].keys())  # {F0, F1, F2, F3, F4}

        # Fork branch_a from F2 (shared ancestor with main!) and advance one turn -> F3a, F4a
        self.store.fork_from_node("branch_a", f2_node_id, session_id=sid)
        self.store.commit_turn(user_input="支线A第一步", assistant_reply="支线A回应一", session_id=sid)
        sess_a1 = self.store.get_session(session_id=sid)
        shared_a_b_head = sess_a1["branches"]["branch_a"]
        shared_a_b_ids = set(sess_a1["nodes"].keys()) - all_main_ids  # {F3a, F4a} — shared between branch_a & branch_b!

        # Advance branch_a one more exclusive turn -> F5a, F6a (exclusive ONLY to branch_a)
        self.store.commit_turn(user_input="支线A独有步", assistant_reply="支线A独有结局", session_id=sid)
        sess_a2 = self.store.get_session(session_id=sid)
        exclusive_a_ids = set(sess_a2["nodes"].keys()) - all_main_ids - shared_a_b_ids
        self.assertEqual(len(exclusive_a_ids), 2)
        self.store.save_slot("slot_on_a", note="A线存档", session_id=sid)

        # Fork branch_b from shared_a_b_head and advance one turn -> F5b, F6b
        self.store.fork_from_node("branch_b", shared_a_b_head, session_id=sid)
        self.store.commit_turn(user_input="支线B独有步", assistant_reply="支线B独有结局", session_id=sid)
        sess_b = self.store.get_session(session_id=sid)
        exclusive_b_ids = set(sess_b["nodes"].keys()) - all_main_ids - shared_a_b_ids - exclusive_a_ids
        self.assertEqual(len(exclusive_b_ids), 2)

        # Checkout branch_a and rename it to crimson_route
        self.store.checkout_branch("branch_a", session_id=sid)
        with self.assertRaises(ValueError):
            rename_branch(self.store, "main", "not_allowed", session_id=sid)

        ren = handle_branch_rename_post(
            self.store, {"old_name": "branch_a", "new_name": "绯红支线", "session_id": sid}
        )
        self.assertEqual(ren["branch"], "绯红支线")
        self.assertEqual(ren["active_branch"], "绯红支线")
        sess_renamed = self.store.get_session(session_id=sid)
        self.assertEqual(sess_renamed["saves"]["slot_on_a"]["branch"], "绯红支线")

        # Refuses deleting "main" and refuses deleting active branch without switch_to_main=True
        with self.assertRaises(ValueError):
            delete_branch(self.store, "main", switch_to_main=True, session_id=sid)
        with self.assertRaises(ValueError):
            delete_branch(self.store, "绯红支线", switch_to_main=False, session_id=sid)

        # Delete active branch "绯红支线" with switch_to_main=True
        del_res = handle_branch_delete_post(
            self.store, {"branch": "绯红支线", "switch_to_main": True, "session_id": sid}
        )
        self.assertEqual(del_res["active_branch"], "main")
        self.assertEqual(set(del_res["pruned_node_ids"]), exclusive_a_ids)
        self.assertIn("slot_on_a", del_res["removed_saves"])

        # CRITICAL invariant: every node on main AND every shared ancestor of branch_b MUST survive!
        sess_after_a = self.store.get_session(session_id=sid)
        surviving_ids = set(sess_after_a["nodes"].keys())
        self.assertTrue(main_early_ids.issubset(surviving_ids))
        self.assertTrue(all_main_ids.issubset(surviving_ids))
        self.assertTrue(shared_a_b_ids.issubset(surviving_ids))
        self.assertTrue(exclusive_b_ids.issubset(surviving_ids))
        self.assertTrue(exclusive_a_ids.isdisjoint(surviving_ids))

        # Now delete inactive branch_b: prunes exclusive_b_ids + shared_a_b_ids, leaving all_main_ids intact!
        del_b = delete_branch(self.store, "branch_b", switch_to_main=False, session_id=sid)
        self.assertEqual(set(del_b["pruned_node_ids"]), exclusive_b_ids | shared_a_b_ids)
        sess_final = self.store.get_session(session_id=sid)
        self.assertEqual(set(sess_final["nodes"].keys()), all_main_ids)

    def test_min_p_provider_filtering_koboldcpp_and_prefix_cache_invariance(self) -> None:
        mgr = LLMApiManager(self.store)
        saved_pub = mgr.save_profile(
            {
                "id": "kobold_local",
                "name": "KoboldCpp Local",
                "provider": "koboldcpp",
                "base_url": "http://127.0.0.1:5001",
                "model": "Fimbulvetr-11B-v2",
                "min_p": 0.08,
                "frequency_penalty": 0.4,
                "presence_penalty": 0.2,
            }
        )
        k_prof = next(p for p in saved_pub["profiles"] if p["id"] == "kobold_local")
        self.assertEqual(k_prof["min_p"], 0.08)
        self.assertEqual(k_prof["frequency_penalty"], 0.4)
        self.assertEqual(k_prof["presence_penalty"], 0.2)

        # 1) Default None omits min_p, frequency_penalty, presence_penalty completely
        oai_default = {
            "provider": "openai_compat",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
        }
        body_def = json.loads(_build_stream_request(oai_default, "sys", [{"role": "user", "content": "hi"}]).data.decode("utf-8"))
        self.assertNotIn("min_p", body_def)
        self.assertNotIn("frequency_penalty", body_def)
        self.assertNotIn("presence_penalty", body_def)

        # 2) Official OpenAI, Anthropic Claude, Google Gemini native NEVER receive min_p
        for bad_prof in (
            {"provider": "openai_compat", "base_url": "https://api.openai.com/v1", "model": "gpt-4o", "min_p": 0.07},
            {"provider": "anthropic", "base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-20250514", "min_p": 0.07, "force_min_p": True},
            {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "model": "gemini-2.5-flash", "min_p": 0.07, "force_min_p": True},
            {"provider": "openai_compat", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4.5", "min_p": 0.07},
            {"provider": "openai_compat", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "min_p": 0.05},
        ):
            self.assertFalse(supports_min_p(bad_prof))
            req_b = _build_stream_request(bad_prof, "sys", [{"role": "user", "content": "hi"}])
            parsed_b = json.loads(req_b.data.decode("utf-8"))
            self.assertNotIn("min_p", parsed_b)
            if bad_prof["provider"] == "gemini":
                self.assertNotIn("min_p", parsed_b.get("generationConfig", {}))

        # 3) Compatible backends (KoboldCpp, llama.cpp, vLLM, OpenRouter, DeepSeek, Ollama, local IP, or force_min_p) include min_p
        for ok_prof in (
            {"provider": "openai_compat", "base_url": "https://openrouter.ai/api/v1", "model": "deepseek/deepseek-chat", "min_p": 0.06},
            {"provider": "openai_compat", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "min_p": 0.05, "force_min_p": True},
            {"provider": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:14b", "min_p": 0.08},
            {"provider": "openai_compat", "base_url": "http://192.168.1.20:8000/v1", "model": "vllm-model", "min_p": 0.05},
            {"provider": "openai_compat", "base_url": "https://relay.custom-gateway.example/v1", "model": "llama-3", "min_p": 0.05, "force_min_p": True},
        ):
            self.assertTrue(supports_min_p(ok_prof))
            parsed_ok = json.loads(_build_stream_request(ok_prof, "sys", [{"role": "user", "content": "hi"}]).data.decode("utf-8"))
            self.assertAlmostEqual(parsed_ok["min_p"], ok_prof["min_p"])

        # 4) KoboldCpp URL normalization & rep_pen mapping
        self.assertTrue(is_koboldcpp_endpoint(k_prof))
        req_k = _build_stream_request(mgr.get_active_profile("kobold_local"), "sys", [{"role": "user", "content": "hi"}])
        self.assertEqual(req_k.full_url, "http://127.0.0.1:5001/v1/chat/completions")
        body_k = json.loads(req_k.data.decode("utf-8"))
        self.assertAlmostEqual(body_k["min_p"], 0.08)
        self.assertAlmostEqual(body_k["frequency_penalty"], 0.4)
        self.assertAlmostEqual(body_k["presence_penalty"], 0.2)
        self.assertAlmostEqual(body_k["rep_pen"], 1.1)

        # 5) Prefix Cache structure invariance across turns
        started = self.store.start_session(char_id="heroine", persona_id="default_user")
        sid = started["id"]
        prep1 = self.store.prepare_turn("你好", session_id=sid)
        sys1, msgs1 = build_chat_messages(prep1, "你好", enable_meta_sync=True)
        self.store.commit_turn("你好", "苏清寒轻轻点头。", user_api_content=msgs1[-1]["content"], session_id=sid)
        prep2 = self.store.prepare_turn("今天风雪很大", session_id=sid)
        sys2, msgs2 = build_chat_messages(prep2, "今天风雪很大", enable_meta_sync=True)
        self.assertEqual(sys1, sys2)
        self.assertEqual(msgs2[0], msgs1[0])

    def test_novel_distill_five_quote_mes_example_extraction_and_spoiler_guard(self) -> None:
        novel_txt = "\n\n".join(
            [
                "第一章 雪夜初见\n\n"
                "听雪阁外寒鸦掠过枯枝，整座山峰都笼罩在苍茫暮色与漫天鹅毛大雪之中，石阶上积了厚厚一层寒霜。\n\n"
                "苏清寒指尖轻叩霜华剑鞘，清冷的目光落在雪地上：“剑心未定，便不要妄谈破境。”\n\n"
                "林墨对着苏清寒拱手笑道：“师尊放心，弟子定会在三日之内悟出第一式剑意！”\n\n"
                "苏清寒微微偏过头，耳尖泛起一丝不易察觉的薄红：“……下山记得带伞，别又淋湿了道袍。”\n\n"
                "苏清寒拂去石桌上的残雪，拎起青瓷茶壶倒了一盏热茶：“过来坐下喝茶，你的手都冻僵了。”",
                "第二章 剑冢问心\n\n"
                "万剑冢内残剑铮鸣，凛冽剑气在岩壁间激荡回响，常人踏入半步便会被割裂衣袍。\n\n"
                "苏清寒并指抹过剑锋，凛冽寒光映亮她冷冽的眉眼：“看好了，这一剑只教一次，记不住便罚抄剑谱百遍。”\n\n"
                "苏清寒收剑入鞘，转身背对着漫天风雪缓声开口：“天剑宗规矩虽严，但只要有我在，没人敢动你分毫。”\n\n"
                "苏清寒垂眸看着掌心碎裂的玉佩，轻声叹了口气：“二十年了，故人终究还是失了约。”\n\n"
                "苏清寒抬手拦在身前，衣袂在罡风中猎猎作响：“退到我身后去，这头妖兽不是现在的你能应付的。”",
                "第三章 终章·大结局\n\n"
                "千年浩劫散尽，九天仙门重归太平，昔日宿敌皆已化作飞灰。\n\n"
                "苏清寒褪去染血仙衣，在飞升仙门前微笑着握住你的手：“原来天道尽头的终极秘密竟是轮回重逢，全书完。”",
            ]
        )

        nw = NovelWorkshop(self.root)
        manifest = nw.import_novel_bytes("听雪剑仙传.txt", novel_txt.encode("utf-8"))
        self.assertEqual(manifest["chapter_count"], 3)

        # Direct helper verification
        quotes = extract_character_dialogue_quotes(novel_txt, "苏清寒", max_quotes=5, avoid_final_chapter=True)
        self.assertEqual(len(quotes), 5)
        for q in quotes:
            self.assertGreaterEqual(len(q), 25)
            self.assertLessEqual(len(q), 120)
            self.assertIn("“", q)
            self.assertIn("苏清寒", q)
            self.assertNotIn("弟子定会在三日之内", q)  # Must NOT misattribute Lin Mo speaking TO Su Qinghan
            self.assertNotIn("终极秘密", q)  # Must NOT leak final-chapter spoilers
            self.assertNotIn("寒鸦掠过枯枝", q)  # Must NOT include pure narration

        formatted = format_mes_example_blocks(quotes)
        self.assertEqual(formatted.count("<START>"), 5)

        # Full distillation pipeline (_apply_distilled_result) populates world_card & character card mes_example
        distilled_payload = {
            "world_name": "《听雪剑仙传》",
            "recommended_preset": "galgame_sweet",
            "world_card": {
                "name": "🌏 《听雪剑仙传》· 世界线",
                "description": "修真剑道世界",
                "first_mes": "大雪满山门。",
            },
            "lore_entries": [
                {"comment": "世界观核心法则", "keys": [], "content": "剑道九境设定", "constant": True},
                {"comment": "核心人物：苏清寒", "keys": ["苏清寒", "清寒师尊"], "content": "天剑宗清冷女剑仙，外冷内热。", "constant": False},
            ],
            "characters": [
                {"id": "su_qinghan_card", "name": "苏清寒", "description": "天剑宗师尊", "personality": "清冷护短"}
            ],
            "scenario": {
                "name": "《听雪剑仙传》主线",
                "summary": "拜师学剑",
                "acts": [{"id": "ch01_02", "title": "第1-2章 · 雪夜拜师", "goal": "习得剑意"}],
            },
            "persona": {"name": "林墨", "description": "少年剑修"},
        }
        res = _apply_distilled_result(self.store, nw, manifest, distilled_payload, 1, 2, mode="create")
        self.assertEqual(res["character_quotes"].get("苏清寒"), 5)

        wcard = self.store.get_character(res["world_id"])
        self.assertEqual(wcard["mes_example"].count("<START>"), 5)
        self.assertNotIn("终极秘密", wcard["mes_example"])

        ccard = self.store.get_character("su_qinghan_card")
        self.assertEqual(ccard["mes_example"].count("<START>"), 5)
        self.assertIn("剑心未定", ccard["mes_example"])

    def test_vn_stage_quote_split_toggle_preserves_speaker_attribution(self) -> None:
        vn_js = Path(__file__).resolve().parent.parent / "web" / "vn_stage_ui.js"
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node runtime unavailable")

        probe_script = r"""
const fs = require("fs");
const vm = require("vm");
const store = {};
const ctx = {
  window: {},
  document: {
    addEventListener: () => {},
    getElementById: () => null,
    querySelector: () => null,
  },
  localStorage: {
    getItem: (k) => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
  },
  AudioContext: undefined,
  fetch: async () => ({ ok: false, json: async () => ({}) }),
  setTimeout: () => 1,
  clearTimeout: () => {},
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);

const sess = {
  id: "s1",
  is_world_card: true,
  character_name: "🌏 听雪剑界",
  persona_name: "林墨",
  entities: [
    { id: "su", kind: "NPC", name: "苏清寒", role: "师尊", affection: 70 }
  ]
};
const prose = "苏清寒指尖轻叩剑鞘，目光落在林墨身上：“剑心未定，便不要妄谈破境。”她转身望向漫天飞雪。\n\n夜风吹动廊下铜铃，发出清脆声响。";
const U = ctx.window.__VN_INTERNAL;

const defMode = ctx.window.isVnQuoteSplitMode();
const splitPages = U._parseTurnIntoPages(sess, prose, "平静");
ctx.window.setVnQuoteSplitMode(false);
const savedFlag = store["agy_tavern_vn_split_quotes"];
const wholePages = U._parseTurnIntoPages(sess, prose, "平静");
ctx.window.setVnQuoteSplitMode(true);
const restoredPages = U._parseTurnIntoPages(sess, prose, "平静");

console.log(JSON.stringify({
  defMode,
  savedFlag,
  splitLen: splitPages.length,
  splitDlgSpeaker: splitPages.find(p => p.kind === "dialogue")?.speakerLabel,
  wholeLen: wholePages.length,
  wholeFirstKind: wholePages[0]?.kind,
  wholeFirstSpeaker: wholePages[0]?.speakerLabel,
  wholeFirstText: wholePages[0]?.text,
  restoredLen: restoredPages.length
}));
"""
        proc = subprocess.run(
            [node_bin, "-e", probe_script, str(vn_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        out = json.loads(proc.stdout.strip())
        self.assertTrue(out["defMode"])
        self.assertEqual(out["savedFlag"], "0")
        self.assertGreaterEqual(out["splitLen"], 4)  # Pre-narr + Quote + Post-narr + 2nd para
        self.assertEqual(out["splitDlgSpeaker"], "苏清寒")
        self.assertEqual(out["wholeLen"], 2)  # Regrouped cleanly into 2 whole-paragraph pages!
        self.assertEqual(out["wholeFirstKind"], "dialogue")
        self.assertEqual(out["wholeFirstSpeaker"], "苏清寒")  # Verified subject/object attribution preserved!
        self.assertIn("她转身望向漫天飞雪", out["wholeFirstText"])
        self.assertEqual(out["restoredLen"], out["splitLen"])


if __name__ == "__main__":
    unittest.main()
