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
        self.requests: list[dict] = []

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    raw = self.rfile.read(length)
                    try:
                        outer.requests.append(json.loads(raw.decode("utf-8")))
                    except Exception:
                        pass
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

    def test_copilot_attachments_multimodal_and_png_card(self) -> None:
        import base64
        import struct
        import zlib
        from core.llm_api import _build_stream_request
        from core.tavern_agent import _prepare_agent_attachments

        def _make_png_chunk(ctype: bytes, data: bytes) -> bytes:
            crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
            return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

        # 1) Text file + plain image attachment parsing
        tiny_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
        txt_block, imgs, has_card = _prepare_agent_attachments([
            {"kind": "file", "name": "设定集.md", "content": "# 世界观\n浮空城协议"},
            {"kind": "image", "name": "立绘.png", "mime": "image/png", "data_url": f"data:image/png;base64,{tiny_b64}"},
        ])
        self.assertIn("设定集.md", txt_block)
        self.assertIn("浮空城协议", txt_block)
        self.assertEqual(len(imgs), 1)
        self.assertEqual(imgs[0]["mime"], "image/png")
        self.assertEqual(imgs[0]["data"], tiny_b64)
        self.assertFalse(has_card)

        # 1b) Real SillyTavern PNG character card with tEXt 'chara' base64 JSON chunk
        card_payload = {
            "spec": "chara_card_v2",
            "data": {
                "name": "星见凛",
                "description": "掌管观星台钟楼的银发猫耳少女，随身携带黄铜星盘。",
                "first_mes": "星盘的指针刚刚停在你的名字上。",
            },
        }
        chara_b64 = base64.b64encode(json.dumps(card_payload, ensure_ascii=False).encode("utf-8"))
        png_card_bytes = (
            b"\x89PNG\r\n\x1a\n"
            + _make_png_chunk(b"tEXt", b"chara\x00" + chara_b64)
            + _make_png_chunk(b"IEND", b"")
        )
        png_card_b64 = base64.b64encode(png_card_bytes).decode("ascii")
        card_txt, card_imgs, card_found = _prepare_agent_attachments([
            {
                "kind": "image",
                "name": "xingjian_rin.png",
                "mime": "image/png",
                "data_url": f"data:image/png;base64,{png_card_b64}",
            }
        ])
        self.assertTrue(card_found)
        self.assertEqual(card_imgs, [])  # Extracted PNG card must NOT be sent as raw image base64
        self.assertIn("星见凛", card_txt)
        self.assertIn("黄铜星盘", card_txt)

        # 2) Multimodal request payloads for OpenAI-compat, Gemini, and Anthropic
        mm_msgs = [{"role": "user", "content": "请看这张图", "images": imgs}]

        oai_req = _build_stream_request(
            {"provider": "openai_compat", "base_url": "https://api.openai.com/v1", "model": "gpt-4o"},
            "sys",
            mm_msgs,
        )
        oai_body = json.loads(oai_req.data.decode("utf-8"))
        self.assertIsInstance(oai_body["messages"][1]["content"], list)
        self.assertEqual(oai_body["messages"][1]["content"][1]["type"], "image_url")
        self.assertIn(f"data:image/png;base64,{tiny_b64}", oai_body["messages"][1]["content"][1]["image_url"]["url"])

        gem_req = _build_stream_request(
            {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "model": "gemini-2.5-flash"},
            "sys",
            mm_msgs,
        )
        gem_body = json.loads(gem_req.data.decode("utf-8"))
        self.assertEqual(gem_body["contents"][0]["parts"][1]["inlineData"]["mimeType"], "image/png")
        self.assertEqual(gem_body["contents"][0]["parts"][1]["inlineData"]["data"], tiny_b64)

        ant_req = _build_stream_request(
            {"provider": "anthropic", "base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-20250514"},
            "sys",
            mm_msgs,
        )
        ant_body = json.loads(ant_req.data.decode("utf-8"))
        self.assertEqual(ant_body["messages"][0]["content"][0]["type"], "image")
        self.assertEqual(ant_body["messages"][0]["content"][0]["source"]["data"], tiny_b64)

        # 3) Multi-step ReAct strips raw image base64 after step 1 so step 2+ does not re-upload it
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            step1 = '<agent_action>{"tool":"get_overview","args":{}}</agent_action>'
            step2 = "我看完图并检查完酒馆快照啦！"
            with _MockLLMServer([("看图", step1), ("回复", step2)]) as srv:
                events = list(
                    run_tavern_agent_stream(
                        store,
                        srv.profile(),
                        [],
                        "帮我看看这张截图",
                        attachments=[
                            {"kind": "image", "name": "shot.png", "mime": "image/png", "data_url": f"data:image/png;base64,{tiny_b64}"}
                        ],
                    )
                )
                self.assertEqual(len(srv.requests), 2)
                # Step 1 user message has multimodal list with image_url; Step 2 user message is plain text with marker
                self.assertIsInstance(srv.requests[0]["messages"][1]["content"], list)
                self.assertIsInstance(srv.requests[1]["messages"][1]["content"], str)
                self.assertIn("[图片已于第1步审阅]", srv.requests[1]["messages"][1]["content"])
                self.assertTrue(any(e["type"] == "done" for e in events))

    def test_directives_hot_merge_preserves_user_enabled_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)

            # Seed an older local directives.json where user disabled dir_builtin_1 and added a custom rule
            local_dirs = [
                {
                    "id": "dir_builtin_1",
                    "title": "旧版内置规则",
                    "content": "旧内容",
                    "scope": "global",
                    "target": "",
                    "category": "文风",
                    "enabled": False,
                    "order": 10,
                    "updated_at": "2026-11-26 12:00:00",
                },
                {
                    "id": "dir_user_custom",
                    "title": "我的自定义规则",
                    "content": "保持原样",
                    "scope": "global",
                    "target": "",
                    "category": "自定义",
                    "enabled": True,
                    "order": 99,
                    "updated_at": "2026-11-30 10:00:00",
                },
            ]
            default_dirs = [
                {
                    "id": "dir_builtin_1",
                    "title": "新版内置规则",
                    "content": "更新后的高质量规则正文",
                    "scope": "global",
                    "target": "",
                    "category": "节奏",
                    "enabled": True,
                    "order": 15,
                    "updated_at": "2026-12-03 18:00:00",
                },
                {
                    "id": "dir_builtin_new",
                    "title": "全新内置红线",
                    "content": "自动追加的默认规则",
                    "scope": "global",
                    "target": "",
                    "category": "红线",
                    "enabled": True,
                    "order": 20,
                    "updated_at": "2026-12-03 18:00:00",
                },
            ]
            (data_dir / "directives.json").write_text(json.dumps(local_dirs, ensure_ascii=False, indent=2), encoding="utf-8")
            (data_dir / "directives.default.json").write_text(json.dumps(default_dirs, ensure_ascii=False, indent=2), encoding="utf-8")

            store = TavernStore(root)
            merged = {d["id"]: d for d in store.list_directives()}
            self.assertIn("dir_builtin_1", merged)
            self.assertIn("dir_builtin_new", merged)
            self.assertIn("dir_user_custom", merged)
            # Updated fields applied, while user's enabled=False MUST be strictly preserved!
            self.assertEqual(merged["dir_builtin_1"]["title"], "新版内置规则")
            self.assertEqual(merged["dir_builtin_1"]["content"], "更新后的高质量规则正文")
            self.assertEqual(merged["dir_builtin_1"]["category"], "节奏")
            self.assertEqual(merged["dir_builtin_1"]["order"], 15)
            self.assertEqual(merged["dir_builtin_1"]["updated_at"], "2026-12-03 18:00:00")
            self.assertFalse(merged["dir_builtin_1"]["enabled"])
            self.assertEqual(merged["dir_builtin_new"]["title"], "全新内置红线")
            self.assertEqual(merged["dir_user_custom"]["content"], "保持原样")

            # Re-initializing with no newer defaults should NOT rewrite directives.json
            mtime_before = (data_dir / "directives.json").stat().st_mtime_ns
            TavernStore(root)
            mtime_after = (data_dir / "directives.json").stat().st_mtime_ns
            self.assertEqual(mtime_before, mtime_after)

    def test_distill_act_calibration_cn_chapters_and_grounding_short_circuit(self) -> None:
        from core.chapter_grounding import get_chapter_grounding_for_turn, parse_act_chapter_range
        from core.llm_api import _build_stream_request, build_chat_messages
        from core.novel_distill import _apply_distilled_result

        # 1) Chinese numeral chapter range parsing
        self.assertEqual(parse_act_chapter_range({"title": "第一至三章 · 序幕"}), (1, 3))
        self.assertEqual(parse_act_chapter_range({"title": "第四章 · 觉醒"}), (4, 4))
        self.assertEqual(parse_act_chapter_range({"title": "第十二～十五章 · 终战"}), (12, 15))
        self.assertEqual(parse_act_chapter_range({"title": "第一百零八章 · 尾声"}), (108, 108))

        # 2) Structured JSON tasks can zero out DeepSeek frequency/presence penalties
        ds_base = {
            "provider": "openai_compat",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
        }
        rp_body = json.loads(_build_stream_request(ds_base, "sys", [{"role": "user", "content": "hi"}]).data.decode("utf-8"))
        self.assertEqual(rp_body["frequency_penalty"], 0.35)
        self.assertEqual(rp_body["presence_penalty"], 0.25)

        json_prof = dict(ds_base, frequency_penalty=0.0, presence_penalty=0.0)
        json_body = json.loads(_build_stream_request(json_prof, "sys", [{"role": "user", "content": "hi"}]).data.decode("utf-8"))
        self.assertNotIn("frequency_penalty", json_body)
        self.assertNotIn("presence_penalty", json_body)

        # 3) Distill calibration fixes unnumbered acts -> valid ch01_02 / ch03_04 -> real grounding + O(1) short-circuit
        sample_novel = "\n\n".join(
            [
                "第一章 雾港启程\n\n" + ("林墨背起行囊走向雾港码头，铁桥上响起清脆的汽笛声。" * 6),
                "第二章 铜钟密信\n\n" + ("守塔人递来一封盖着青铜火漆的密信，信纸上画着古老星图。" * 6),
                "第三章 潮汐反转\n\n" + ("子夜潮汐骤降，海底遗迹的石门在月光下缓缓浮出水面。" * 6),
                "第四章 星门初开\n\n" + ("林墨将铜匙嵌入石门凹槽，璀璨星光瞬间照亮整个港湾。" * 6),
                "第五章 深渊回廊\n\n" + ("众人步入深渊回廊，墙面浮雕映出千年前的航行记录。" * 6),
                "第六章 沉船遗骨\n\n" + ("古船残骸中藏着一册完好的航海日志与怀表。" * 6),
            ]
        )

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            nw = NovelWorkshop(store.root)
            manifest = nw.import_novel_bytes("雾港星图.txt", sample_novel.encode("utf-8"))
            nid = manifest["id"]

            distilled_create = {
                "world_name": "《雾港星图》· 潮汐群岛",
                "world_card": {"name": "🌏 《雾港星图》", "first_mes": "海雾笼罩码头。"},
                "lore_entries": [{"comment": "潮汐法则", "keys": [], "content": "潮汐随星图波动", "constant": True}],
                "scenario": {
                    "name": "《雾港星图》主线",
                    "acts": [
                        {"id": "act1", "title": "第一幕 · 开端", "goal": "获得铜钟密信"},
                        {"id": "act2", "title": "第二幕 · 转折", "goal": "开启海底星门"},
                    ],
                },
                "persona": {"name": "林墨", "description": "年轻航海士"},
            }
            res1 = _apply_distilled_result(store, nw, manifest, distilled_create, 1, 4, mode="create")
            sc = store.get_scenario(res1["scenario_id"])
            self.assertEqual(sc["acts"][0]["id"], "ch01_02")
            self.assertTrue(sc["acts"][0]["title"].startswith("第1-2章 · "))
            self.assertEqual(sc["acts"][1]["id"], "ch03_04")
            self.assertTrue(sc["acts"][1]["title"].startswith("第3-4章 · "))

            # Append mode where LLM mistakenly puts full batch range (5, 6) on every act -> auto-split into ch05_05 & ch06_06
            manifest2 = nw.get_novel(nid)
            distilled_append = {
                "new_lore_entries": [],
                "new_acts": [
                    {"id": "ch05_06", "title": "第5-6章 · 深入回廊", "goal": "探索回廊"},
                    {"id": "ch05_06", "title": "第5-6章 · 发现沉船", "goal": "取得怀表"},
                ],
            }
            _apply_distilled_result(store, nw, manifest2, distilled_append, 5, 6, mode="append")
            sc_after = store.get_scenario(res1["scenario_id"])
            self.assertEqual(sc_after["acts"][2]["id"], "ch05_05")
            self.assertEqual(sc_after["acts"][3]["id"], "ch06_06")

            # Start session & verify Turn 1 loads real novel text, Turn 2 triggers O(1) already_cached short-circuit
            sess = store.start_session(scenario_id=res1["scenario_id"], session_id="calib_grounding_sess")
            p1 = store.prepare_turn("我去码头找守塔人", session_id=sess["id"], recent_turns=16)
            cg1 = p1["chapter_grounding"]
            self.assertIsNotNone(cg1)
            self.assertFalse(cg1.get("already_cached", False))
            self.assertGreater(len(cg1["excerpts"]), 0)
            self.assertEqual(cg1["chapter_range"], [1, 2])

            _, m1 = build_chat_messages(p1, "我去码头找守塔人", enable_meta_sync=True)
            self.assertIn("[ACT_BRIEFING:ch01_02:full]", m1[-1]["content"])
            self.assertIn("青铜火漆的密信", m1[-1]["content"])

            store.commit_turn(
                user_input="我去码头找守塔人",
                assistant_reply="守塔人向你点点头，递来密信。",
                session_id=sess["id"],
                prep=p1,
                user_api_content=m1[-1]["content"],
                assistant_api_content="守塔人向你点点头，递来密信。",
            )

            # Turn 2 in same act -> O(1) short-circuit with already_cached=True and empty excerpts
            sess2 = store.get_session(session_id=sess["id"])
            p2 = store.prepare_turn("拆开火漆查看星图", session_id=sess["id"], recent_turns=16)
            cg2 = p2["chapter_grounding"]
            self.assertIsNotNone(cg2)
            self.assertTrue(cg2.get("already_cached"))
            self.assertEqual(cg2["excerpts"], [])
            self.assertEqual(cg2["chars"], 0)
            self.assertEqual(cg2["level"], "full")

            # Direct call to get_chapter_grounding_for_turn also short-circuits cleanly
            cg_direct = get_chapter_grounding_for_turn(store.root, sess2, p2["recent_history"], "继续查看")
            self.assertIsNotNone(cg_direct)
            self.assertTrue(cg_direct["already_cached"])

            # build_chat_messages still recognizes cached briefing tag and stays lean
            _, m2 = build_chat_messages(p2, "拆开火漆查看星图", enable_meta_sync=True)
            self.assertIn("同幕续写", m2[-1]["content"])
            self.assertNotIn("当前幕原著参考素材", m2[-1]["content"])

    def test_long_window_eviction_aligns_to_user_node_and_session_list_cache(self) -> None:
        from core.agent_tools import execute_agent_tool
        import web_ui

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            execute_agent_tool(
                store,
                "save_character",
                {"id": "win_char", "name": "窗口测试角色", "first_mes": "开场白 F0。"},
            )
            execute_agent_tool(
                store,
                "save_persona",
                {"id": "win_user", "name": "测试玩家", "description": "普通玩家"},
            )
            execute_agent_tool(
                store,
                "save_preset",
                {"id": "win_preset", "name": "测试预设", "system_prompt": "自然推进"},
            )
            sess = store.start_session(
                char_id="win_char",
                persona_id="win_user",
                preset_id="win_preset",
                session_id="win_align_sess",
            )

            # Advance 29 turns so chain length grows from 1 -> 59, crossing window_nodes(32)+stride(16)=48
            for turn in range(1, 30):
                store.commit_turn(
                    user_input=f"第 {turn} 轮玩家行动",
                    assistant_reply=f"第 {turn} 轮剧情推进。",
                    session_id=sess["id"],
                )
                if turn >= 25:
                    prep = store.prepare_turn(f"第 {turn + 1} 轮测试", session_id=sess["id"], recent_turns=16)
                    self.assertGreater(len(prep["recent_history"]), 0)
                    self.assertEqual(
                        prep["recent_history"][0]["role"],
                        "user",
                        f"Turn {turn}: sliced window must start on a user node!",
                    )

            # Verify /api/live session summary cache populates, reuses on unchanged stat, and refreshes on write
            web_ui._SESSION_LIST_CACHE.clear()
            st1 = web_ui.build_state_payload(store)
            self.assertEqual(len(st1["sessions"]), 1)
            self.assertEqual(st1["sessions"][0]["char_label"], "窗口测试角色")
            self.assertEqual(st1["sessions"][0]["floor"], 58)
            self.assertEqual(len(web_ui._SESSION_LIST_CACHE), 1)

            st2 = web_ui.build_state_payload(store)
            self.assertEqual(st2["sessions"][0]["floor"], 58)
            self.assertEqual(st2["sessions"][0]["char_label"], "窗口测试角色")

            store.commit_turn("第 26 轮", "第 26 轮回复", session_id=sess["id"])
            st3 = web_ui.build_state_payload(store)
            self.assertEqual(st3["sessions"][0]["floor"], 60)


if __name__ == "__main__":
    unittest.main(verbosity=2)
