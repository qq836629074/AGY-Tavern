"""Sandboxed tests for API Novel Distillation, AI Copilot Agent, and Card F0 choices."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.novel import NovelWorkshop
from core.novel_distill import run_novel_distill_stream
from core.session import TavernStore
from core.tavern_agent import run_tavern_agent_stream


class _MockLLMServer:
    """Local mock OpenAI SSE server serving queued scripted responses."""

    def __init__(self, replies: list[tuple[str, str]]):
        self.replies = list(replies)
        self.calls = 0

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                idx = min(outer.calls, len(outer.replies) - 1)
                outer.calls += 1
                think_txt, content_txt = outer.replies[idx]

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                if think_txt:
                    ev = {"choices": [{"delta": {"reasoning_content": think_txt}}]}
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                # Split into small chunks to test tag boundary safety
                step = 11
                for i in range(0, len(content_txt), step):
                    ev = {"choices": [{"delta": {"content": content_txt[i : i + step]}}]}
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def profile(self) -> dict:
        return {
            "id": "mock",
            "name": "Mock",
            "provider": "openai_compat",
            "base_url": f"http://127.0.0.1:{self.port}/v1",
            "api_key": "test-key",
            "model": "mock-v4",
            "temperature": 0.5,
            "max_tokens": 4096,
            "timeout": 15,
        }


class CopilotAndDistillTests(unittest.TestCase):
    def test_novel_distill_create_and_incremental_append(self) -> None:
        create_json = json.dumps(
            {
                "world_name": "《星海归途》· 轨道都市",
                "recommended_preset": "literary_immersion",
                "world_card": {
                    "name": "🌏 《星海归途》世界线",
                    "description": "轨道电梯与星港交织的近未来舞台",
                    "first_mes": "警报声在星港回荡，你望向窗外的蓝星。",
                    "initial_choices": ["A. 潜入机库", "B. 联络指挥官", "C. 静观其变"],
                },
                "lore_entries": [
                    {"comment": "轨道法则", "keys": [], "content": "低重力环境与量子跃迁规则", "constant": True, "order": 120},
                    {"comment": "林汐", "keys": ["林汐", "星港领航员"], "content": "冷静理性的领航员少女", "constant": False, "order": 100},
                ],
                "scenario": {
                    "name": "《星海归途》第一卷",
                    "summary": "从星港叛乱开始的逃亡之旅",
                    "opening": "星港警报骤响。",
                    "initial_choices": ["A. 潜入机库", "B. 联络指挥官", "C. 静观其变"],
                    "acts": [{"id": "act1", "title": "第一幕 · 星港夜袭", "goal": "逃离封锁区"}],
                },
                "persona": {"name": "陆沉", "description": "前轨道工程师"},
            },
            ensure_ascii=False,
        )
        append_json = json.dumps(
            {
                "new_lore_entries": [
                    {"comment": "林汐", "keys": ["林汐"], "content": "重复条目应自动跳过"},
                    {"comment": "红曜石舰队", "keys": ["红曜石", "舰队"], "content": "盘踞外环的私人武装"},
                ],
                "new_acts": [{"id": "act2", "title": "第二幕 · 外环交锋", "goal": "突破红曜石封锁"}],
                "summary_append": "遭遇红曜石舰队拦截",
            },
            ensure_ascii=False,
        )

        sample_novel = (
            "第一章 星港夜袭\n\n" + ("陆沉在低重力走廊中疾奔，领航员林汐在通讯频道呼唤。" * 10) + "\n\n"
            "第二章 红曜石阴影\n\n" + ("外环轨道浮现红曜石舰队的暗红信号灯，危机步步紧逼。" * 10)
        )

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            nw = NovelWorkshop(store.root)
            manifest = nw.import_novel_bytes("星海归途.txt", sample_novel.encode("utf-8"))
            nid = manifest["id"]

            with _MockLLMServer([("构思四件套中", f"```json\n{create_json}\n```"), ("增量提取中", append_json)]) as srv:
                events1 = list(run_novel_distill_stream(store, srv.profile(), nid, 1, 1, mode="create"))
                done1 = next(e for e in events1 if e["type"] == "done")["result"]
                self.assertEqual(done1["mode"], "create")
                self.assertEqual(done1["lore_count"], 2)
                self.assertEqual(done1["act_count"], 1)

                # Verify card F0 initial_choices works too!
                sess = store.start_session(char_id=done1["world_id"])
                self.assertEqual(len(sess["nodes"]["n0"]["choices"]), 3)

                # Incremental append
                events2 = list(run_novel_distill_stream(store, srv.profile(), nid, 2, 2, mode="append"))
                done2 = next(e for e in events2 if e["type"] == "done")["result"]
                self.assertEqual(done2["added_lore"], 1)  # Duplicate "林汐" skipped!
                self.assertEqual(done2["added_acts"], 1)
                sc = store.get_scenario(done1["scenario_id"])
                self.assertEqual(len(sc["acts"]), 2)

    def test_copilot_agent_multi_step_tools(self) -> None:
        step1_reply = (
            "好的，我先帮你创建角色卡并添加导演规则。"
            '<agent_action>{"tool":"save_character","args":{"id":"cyber_zero","name":"零号黑客","description":"霓虹雨夜的义体少女","first_mes":"雨滴滑过全息终端。","initial_choices":["A. 接入网络","B. 递上芯片"]}}</agent_action>'
            '<agent_action>{"tool":"save_directive","args":{"title":"赛博冷峻风","content":"突出雨夜霓虹与电子噪音质感","scope":"global"}}</agent_action>'
        )
        step2_reply = "已经全部帮你创建好啦！角色卡 `cyber_zero` 与全局规则「赛博冷峻风」都已生效。"

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with _MockLLMServer([("先规划工具调用", step1_reply), ("确认结果并汇报", step2_reply)]) as srv:
                events = list(run_tavern_agent_stream(store, srv.profile(), [], "帮我写个赛博黑客卡并加条规则"))
                tool_results = [e for e in events if e["type"] == "tool_result"]
                self.assertEqual(len(tool_results), 2)
                self.assertTrue(all(e["ok"] for e in tool_results))
                done = next(e for e in events if e["type"] == "done")
                self.assertTrue(done["mutated"])
                self.assertNotIn("<agent_action>", done["reply"])
                # Verify real persisted files
                card = store.get_character("cyber_zero")
                self.assertEqual(card["name"], "零号黑客")
                self.assertEqual(len(card["initial_choices"]), 2)
                dirs = store.list_directives()
                self.assertTrue(any(d["title"] == "赛博冷峻风" for d in dirs))

    def test_copilot_recovers_from_deepseek_dsml_and_silent_end(self) -> None:
        # Simulate exact DeepSeek-Flash bug: stray </agent_action>, then silent </｜DSML｜calls> end,
        # triggering automatic self-healing summary turn with zero leaked tags.
        step1 = '<agent_action>{"tool":"save_directive","args":{"title":"选项外置规则","content":"严禁在正文罗列选项","scope":"global"}}</agent_action></agent_action>'
        step2 = "</ | | DSML | | calls> </｜DSML｜calls>"
        step3 = "已为你新增全局导演规则「选项外置规则」，下一轮剧情生成时就会生效啦！"

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with _MockLLMServer([("思考1", step1), ("思考2", step2), ("总结汇报", step3)]) as srv:
                events = list(run_tavern_agent_stream(store, srv.profile(), [], "不要只在文本上显示选项"))
                deltas = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
                done = next(e for e in events if e["type"] == "done")
                self.assertNotIn("DSML", deltas)
                self.assertNotIn("agent_action", deltas)
                self.assertIn("选项外置规则", done["reply"])
                self.assertTrue(done["mutated"])

            # Also verify deterministic fallback if summary turn ALSO outputs only stray tags
            with _MockLLMServer([("思考1", step1), ("思考2", "</agent_action>"), ("思考3", "</｜DSML｜calls>")]) as srv2:
                events2 = list(run_tavern_agent_stream(store, srv2.profile(), [], "再加一条规则"))
                deltas2 = "".join(e.get("text", "") for e in events2 if e.get("type") == "delta")
                done2 = next(e for e in events2 if e["type"] == "done")
                self.assertNotIn("DSML", deltas2)
                self.assertNotIn("agent_action", deltas2)
                self.assertIn("新增/更新导演规则", done2["reply"])
                self.assertIn("选项外置规则", done2["reply"])

    def test_copilot_overview_batch_affection_and_tolerant_parsers(self) -> None:
        from core.agent_tools import execute_agent_tool
        from core.codex_parser import merge_entity_record, parse_entity_spec
        from core.novel_distill import extract_json_object
        from core.tavern_agent import _extract_actions_with_errors

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            execute_agent_tool(store, "save_character", {"id": "ak_test", "name": "泰拉世界", "first_mes": "醒来吧。"})
            execute_agent_tool(store, "save_persona", {"id": "doc", "name": "博士", "description": "罗德岛指挥官"})
            execute_agent_tool(store, "save_preset", {"id": "ak_p", "name": "方舟风", "system_prompt": "硬核"})
            store.start_session(char_id="ak_test", persona_id="doc", preset_id="ak_p")

            # Attitude-aware initial affection (never blindly 40!)
            ents: dict = {}
            rec_stranger, _ = merge_entity_record(ents, parse_entity_spec("路人|身份=市民|态度=初见/中立"), 2)
            rec_enemy, _ = merge_entity_record(ents, parse_entity_spec("整合运动侦察兵|身份=敌兵|态度=敌对：奉命截杀"), 2)
            rec_ally, _ = merge_entity_record(ents, parse_entity_spec("阿米娅|身份=干员|态度=对博士毫无保留的信任"), 2)
            self.assertEqual(rec_stranger["affection"], 0)
            self.assertEqual(rec_enemy["affection"], -40)
            self.assertEqual(rec_ally["affection"], 72)

            execute_agent_tool(store, "upsert_entity", {"name": "阿米娅", "tier": "npc", "attitude": "信赖", "affection": 72})
            execute_agent_tool(store, "upsert_entity", {"name": "整合运动侦察兵", "attitude": "敌对", "affection": -40})

            # get_overview MUST expose active_session + entities + head state
            ov = execute_agent_tool(store, "get_overview", {})
            self.assertIsNotNone(ov["active_session"])
            self.assertEqual(len(ov["active_session"]["entities"]), 2)

            # Batch char_aff + global affection updates head["state"] & codex_snapshot
            upd = execute_agent_tool(
                store,
                "update_session_state",
                {"affection": 68, "char_aff": {"阿米娅": 88, "整合运动侦察兵": -75}},
            )
            self.assertTrue(upd["ok"])
            self.assertEqual(upd["char_aff_updated"], {"阿米娅": 88, "整合运动侦察兵": -75})
            sess = store.get_session()
            head = store.current_head(sess)
            self.assertEqual(head["state"]["affection"], 68)
            self.assertEqual(sess["entities"]["阿米娅"]["affection"], 88)
            self.assertEqual(sess["entities"]["阿米娅"]["tier"], "character")
            self.assertEqual(head["codex_snapshot"]["entities"]["整合运动侦察兵"]["affection"], -75)

        # Resilient action parsing (fences, trailing commas, unclosed tag) & distill trailing comma JSON
        a1, e1 = _extract_actions_with_errors('<agent_action>```json\n{"tool":"update_session_state","args":{"affection":80,},}\n```</agent_action>')
        self.assertEqual(len(a1), 1)
        self.assertEqual(e1, [])
        a2, e2 = _extract_actions_with_errors('<agent_action>{"tool":"upsert_entity","args":{"name":"阿米娅","affection":90}}')
        self.assertEqual(len(a2), 1)
        self.assertEqual(e2, [])
        parsed_distill = extract_json_object('```json\n{"world_name": "测试世界", "acts": [{"id": "a1",},],}\n```')
        self.assertEqual(parsed_distill["world_name"], "测试世界")

    def test_chapter_grounding_and_scenario_act_sync(self) -> None:
        from core.chapter_grounding import parse_act_chapter_range
        from core.llm_api import build_chat_messages

        self.assertEqual(parse_act_chapter_range({"id": "ch45_47"}), (45, 47))
        self.assertEqual(parse_act_chapter_range({"title": "第200-203章 · 大结局"}), (200, 203))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = TavernStore(root)
            nw = NovelWorkshop(root)
            sample_txt = (
                "第1章 雨夜小树林\n"
                "雨滴敲打着梧桐叶，林晚香把伞斜过来半寸，轻哼一声：「你背得稳不稳啊，待会摔了算你的。」\n"
                "路灯下石阶泛着水光，远处传来夜宵摊铁勺敲锅的脆响。\n\n"
                "第2章 帝江都景\n"
                "推开帝江都景的玄关门，温热灯光洒在红木地板上，厨房飘来炖红豆粥的甜香。\n"
                "白小玉抱着抱枕歪在沙发里，瞪圆眼睛嘀咕：「怎么回来得这么晚。」\n"
            )
            mf = nw.import_novel_bytes("测试网文.txt", sample_txt.encode("utf-8"))
            nid = mf["id"]

            store.save_character_dict = None
            from core.agent_tools import execute_agent_tool
            execute_agent_tool(store, "save_character", {"id": "w1", "name": "测试世界", "first_mes": "开局。"})
            execute_agent_tool(store, "save_persona", {"id": "p1", "name": "主角", "description": "大学生"})
            execute_agent_tool(store, "save_preset", {"id": "pr1", "name": "都市", "system_instructions": "细腻", "style_guidelines": "口语"})
            sc = {
                "id": "sc_novel",
                "name": "测试主线",
                "source_novel": nid,
                "recommended_char": "w1",
                "recommended_persona": "p1",
                "recommended_preset": "pr1",
                "opening": "开局。",
                "acts": [
                    {"id": "ch01_02", "title": "第1-2章 · 雨夜与红豆粥", "goal": "回帝江都景", "hints": "林晚香与白小玉", "status": "active"},
                ],
            }
            store.save_scenario(sc)
            sess = store.start_session(scenario_id="sc_novel")
            sid = sess["id"]

            # 1. Grounding retrieves matching excerpt & keeps system_prompt pure static!
            prep_on = store.prepare_turn("我背着林晚香走进雨夜小树林", session_id=sid)
            cg = prep_on.get("chapter_grounding")
            self.assertIsNotNone(cg)
            self.assertEqual(cg["chapter_range"], [1, 2])
            joined_ex = "\n".join(e["text"] for e in cg["excerpts"])
            self.assertIn("林晚香", joined_ex)
            sys_on, msgs_on = build_chat_messages(prep_on, "我背着林晚香走进雨夜小树林")
            self.assertIn("当前幕原著参考素材", msgs_on[-1]["content"])
            self.assertNotIn("林晚香把伞斜过来", sys_on)

            # 2. Turning grounding off yields None while system_prompt stays byte-identical!
            store.set_chapter_grounding("off", session_id=sid)
            prep_off = store.prepare_turn("我背着林晚香走进雨夜小树林", session_id=sid)
            self.assertIsNone(prep_off.get("chapter_grounding"))
            sys_off, _ = build_chat_messages(prep_off, "我背着林晚香走进雨夜小树林")
            self.assertEqual(sys_on, sys_off)

            # 3. Scenario hot-sync appends new acts without losing existing progress
            sc["acts"].append({"id": "ch03_05", "title": "第3-5章 · 后续新卷", "goal": "推进主线", "status": "pending"})
            store.save_scenario(sc)
            self.assertEqual(store.count_syncable_scenario_acts(store.get_session(session_id=sid)), 1)
            sync_res = store.sync_scenario_acts(session_id=sid)
            self.assertEqual(sync_res["added_acts"], 1)
            self.assertEqual(sync_res["total_acts"], 2)
            s_after = store.get_session(session_id=sid)
            self.assertEqual(s_after["scenario"]["acts"][0]["status"], "active")
            self.assertEqual(s_after["scenario"]["acts"][1]["status"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)
