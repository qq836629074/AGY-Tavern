"""End-to-end sandboxed tests for Direct LLM API Mode (Mock OpenAI SSE, Gemini/Anthropic parsers, Meta sync, Swipe)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.llm_api import (
    LLMApiManager,
    _extract_stream_delta,
    parse_tavern_meta,
)
from core.session import TavernStore
import web_ui


def _make_sandbox(tmp_dir: str) -> Path:
    sb = Path(tmp_dir) / "sb_api"
    for sub in ("characters", "lorebooks", "personas", "presets", "scenarios"):
        src = ROOT / "data" / sub
        if src.exists():
            shutil.copytree(src, sb / "data" / sub)
    (sb / "data" / "sessions").mkdir(parents=True, exist_ok=True)
    (sb / "data" / "avatars").mkdir(parents=True, exist_ok=True)
    return sb


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    call_count = 0

    def log_message(self, format: str, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-story-v1"}, {"id": "mock-fast"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        _MockOpenAIHandler.call_count += 1
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)

        # Intentionally split <tavern_meta> across two SSE chunks to test boundary-safe hiding!
        chunks = [
            "细雨轻轻敲打着旧书馆的玻璃窗，苏星辞放下手中的铜壶。",
            "她抬眼望向你，眼底浮起一抹温柔的笑意。",
            "\n<tavern_",
            'meta>{"title":"雨夜品茶","mood":"温柔微甜","location":"旧书馆柜台","affection_delta":3,'
            '"npcs":["陈老板|茶行掌柜|背景=45岁·本地老茶商|技能=品茗鉴茶"],'
            '"choices":["A. 接过热茶","B. 询问残页","C. 望向窗外"]}</tavern_meta>',
        ]

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        for c in chunks:
            ev = {"choices": [{"delta": {"content": c}}]}
            self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class LLMApiModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.sb = _make_sandbox(self._td.name)
        self.store = TavernStore(self.sb)
        self.mgr = LLMApiManager(self.store)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_profile_key_masking_and_mode_isolation(self) -> None:
        pub0 = self.mgr.get_public_config()
        self.assertEqual(pub0["engine_mode"], "api")
        self.assertEqual(pub0["active_profile"], "deepseek_official")

        pub1 = self.mgr.save_profile(
            {
                "id": "my_ds",
                "name": "测试方案",
                "provider": "openai_compat",
                "base_url": "https://api.example.com/v1",
                "api_key": "sk-secret-1234567890",
                "model": "test-model",
            }
        )
        prof_pub = next(p for p in pub1["profiles"] if p["id"] == "my_ds")
        self.assertNotIn("api_key", prof_pub)
        self.assertTrue(prof_pub["has_key"])
        self.assertEqual(prof_pub["api_key_masked"], "sk-s****7890")

        # Updating without re-entering api_key preserves original key
        self.mgr.save_profile(
            {
                "id": "my_ds",
                "name": "测试方案改名",
                "provider": "openai_compat",
                "base_url": "https://api.example.com/v1",
                "api_key": "",
                "model": "test-model-2",
            }
        )
        self.assertEqual(self.mgr.get_active_profile("my_ds")["api_key"], "sk-secret-1234567890")

        # Switching mode only touches api_config.json, leaving Antigravity config.json untouched
        cfg_before = self.store.get_config()
        self.mgr.set_engine_mode("api")
        self.assertEqual(self.mgr.get_public_config()["engine_mode"], "api")
        self.assertEqual(self.store.get_config(), cfg_before)

    def test_provider_delta_extractors_and_meta_parser(self) -> None:
        self.assertEqual(
            _extract_stream_delta("gemini", {"candidates": [{"content": {"parts": [{"text": "星光"}]}}]}),
            "星光",
        )
        self.assertEqual(
            _extract_stream_delta("anthropic", {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "晚风"}}),
            "晚风",
        )
        prose, meta = parse_tavern_meta('完整长文段落。\n<tavern_meta>{"mood":"开心","choices":["A. 走"]}</tavern_meta>')
        self.assertEqual(prose, "完整长文段落。")
        self.assertEqual(meta["mood"], "开心")
        self.assertEqual(meta["choices"], ["A. 走"])

    def test_full_sse_chat_stream_meta_sync_and_swipe(self) -> None:
        self.store.start_session("su_xingci", session_id="api_e2e_sess")

        mock_llm = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        llm_port = mock_llm.server_address[1]
        t_llm = threading.Thread(target=mock_llm.serve_forever, daemon=True)
        t_llm.start()

        class _TavernTestHandler(web_ui.TavernRequestHandler):
            store = self.store

        tavern_srv = ThreadingHTTPServer(("127.0.0.1", 0), _TavernTestHandler)
        t_port = tavern_srv.server_address[1]
        t_web = threading.Thread(target=tavern_srv.serve_forever, daemon=True)
        t_web.start()

        try:
            base = f"http://127.0.0.1:{t_port}"
            headers = {"Content-Type": "application/json", "Origin": base}

            # 1) Save mock profile & switch to API mode
            req_save = urllib.request.Request(
                f"{base}/api/llm/profile/save",
                data=json.dumps(
                    {
                        "id": "mock_local",
                        "name": "Mock OpenAI",
                        "provider": "openai_compat",
                        "base_url": f"http://127.0.0.1:{llm_port}/v1",
                        "api_key": "sk-mock",
                        "model": "mock-story-v1",
                    }
                ).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req_save) as r:
                self.assertEqual(r.status, 200)

            # 2) Fetch models via /api/llm/models
            req_m = urllib.request.Request(
                f"{base}/api/llm/models",
                data=json.dumps({"id": "mock_local"}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req_m) as r:
                m_out = json.loads(r.read().decode("utf-8"))
                self.assertIn("mock-story-v1", m_out["models"])

            # 3) Stream full chat turn via /api/llm/chat_stream
            req_chat = urllib.request.Request(
                f"{base}/api/llm/chat_stream",
                data=json.dumps({"message": "推开门走进书馆，要一杯热红茶。"}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            visible_deltas: list[str] = []
            done_ev = None
            with urllib.request.urlopen(req_chat) as r:
                for raw in r:
                    line = raw.decode("utf-8").strip()
                    if line.startswith("data:"):
                        ev = json.loads(line[5:].strip())
                        if ev["type"] == "delta":
                            visible_deltas.append(ev["text"])
                        elif ev["type"] == "done":
                            done_ev = ev

            visible_full = "".join(visible_deltas)
            self.assertIn("细雨轻轻敲打着旧书馆", visible_full)
            self.assertNotIn("<tavern_meta>", visible_full)
            self.assertNotIn("tavern_meta", visible_full)
            self.assertIsNotNone(done_ev)

            # Verify full prose (summary_only=False) + auto-synced state, choices, and NPC Codex!
            sess = self.store.get_session(session_id="api_e2e_sess")
            head = self.store.current_head(sess)
            self.assertEqual(head["floor"], 2)
            self.assertIs(head["summary_only"], False)
            self.assertIn("温柔的笑意", self.store.node_text(head))
            self.assertEqual(head["state"]["mood"], "温柔微甜")
            self.assertEqual(len(head["choices"]), 3)
            self.assertIn("陈老板", sess["entities"])

            # 4) Regenerate Swipe via as_swipe=True
            req_sw = urllib.request.Request(
                f"{base}/api/llm/chat_stream",
                data=json.dumps({"as_swipe": True}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req_sw) as r:
                _ = r.read()
            sess2 = self.store.get_session(session_id="api_e2e_sess")
            head2 = self.store.current_head(sess2)
            self.assertEqual(len(head2["swipes"]), 2)
            self.assertEqual(head2["active_swipe"], 1)
        finally:
            tavern_srv.shutdown()
            tavern_srv.server_close()
            mock_llm.shutdown()
            mock_llm.server_close()

    def test_streaming_choices_brackets_and_native_thinking_payloads(self) -> None:
        from core.llm_api import _build_stream_request, extract_streaming_choices, parse_tavern_meta

        # Bracket-safe incremental streaming choices ([接应] / [反制] must not break parsing!)
        c1, p1, cl1 = extract_streaming_choices('{"choices": ["A. [接应] 抓住阿米娅')
        self.assertEqual(c1, [])
        self.assertEqual(p1, "A. [接应] 抓住阿米娅")
        self.assertFalse(cl1)

        c2, p2, cl2 = extract_streaming_choices('{"choices": ["A. **[接应]** 抓住", "B. [反制] 阻挡"], "title": "突围"}')
        self.assertEqual(c2, ["A. [接应] 抓住", "B. [反制] 阻挡"])
        self.assertEqual(p2, "")
        self.assertTrue(cl2)

        prose, meta = parse_tavern_meta('正文\n<tavern_meta>{"choices": ["A. [接应] 抓住", "B. [反制] 阻挡"], "title": "截断')
        self.assertEqual(prose, "正文")
        self.assertEqual(meta["choices"], ["A. [接应] 抓住", "B. [反制] 阻挡"])

        # Native thinking payload mapping across GLM-5.3, Gemini, Anthropic
        req_glm = _build_stream_request(
            {"provider": "openai_compat", "base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-5.3-flash", "reasoning_effort": "medium"},
            "sys",
            [{"role": "user", "content": "hi"}],
        )
        p_glm = json.loads(req_glm.data.decode("utf-8"))
        self.assertEqual(p_glm["thinking"], {"type": "enabled"})
        self.assertEqual(p_glm["reasoning_effort"], "high")

        req_gem = _build_stream_request(
            {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "model": "gemini-2.5-flash", "reasoning_effort": "low"},
            "sys",
            [{"role": "user", "content": "hi"}],
        )
        p_gem = json.loads(req_gem.data.decode("utf-8"))
        self.assertEqual(p_gem["generationConfig"]["thinkingConfig"], {"thinkingBudget": 1024, "includeThoughts": True})

        req_ant = _build_stream_request(
            {"provider": "anthropic", "base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-20250514", "max_tokens": 4096, "reasoning_effort": "high"},
            "sys",
            [{"role": "user", "content": "hi"}],
        )
        p_ant = json.loads(req_ant.data.decode("utf-8"))
        self.assertEqual(p_ant["thinking"], {"type": "enabled", "budget_tokens": 8192})
        self.assertEqual(p_ant["temperature"], 1.0)
        self.assertGreater(p_ant["max_tokens"], 8192)

    def test_true_prefix_caching_and_no_key_leak_on_unsaved_test(self) -> None:
        from core.llm_api import build_chat_messages

        # Static system prompt stays byte-identical across turns even when state/lore/floor change!
        base_prep = {
            "character": {"name": "测试角色", "description": "在 turn-commit 附带 --npc 建档"},
            "persona": {"name": "旅人", "description": "普通人"},
            "preset": {"name": "默认", "system_instructions": "细腻文风", "style_guidelines": "短句"},
            "current_state": {"time": "清晨", "location": "大厅", "mood": "平静", "affection": 50},
            "recent_history": [
                {"role": "user", "content": "第一句"},
                {"role": "assistant", "content": "第一回应"},
                {"role": "user", "content": "第二句"},
                {"role": "assistant", "content": "第二回应"},
            ],
            "author_note": "节奏放慢",
            "author_note_depth": 1,
            "floor": 2,
        }
        sys1, msgs1 = build_chat_messages(base_prep, "第三句")
        prep2 = dict(base_prep)
        prep2["current_state"] = {"time": "深夜", "location": "天台", "mood": "紧张", "affection": 68}
        prep2["triggered_lore"] = [{"comment": "词条A", "content": "动态命中的世界书"}]
        prep2["floor"] = 10
        sys2, msgs2 = build_chat_messages(prep2, "第三句")

        self.assertEqual(sys1, sys2)
        self.assertNotIn("--npc", sys1)
        self.assertIn("<turn_context>", msgs2[-1]["content"])
        self.assertIn("动态命中的世界书", msgs2[-1]["content"])
        # Author note stays in latest <turn_context> so historical messages remain 100% immutable for Prefix Caching
        self.assertNotIn("节奏放慢", msgs1[-2]["content"])
        self.assertIn("节奏放慢", msgs1[-1]["content"])

        # Security P1-3: /api/llm/test without profile id MUST NOT send active profile's secret key to a new URL
        received_auth: list[str | None] = []

        class _AuthSpyHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 0:
                    _ = self.rfile.read(length)
                received_auth.append(self.headers.get("Authorization"))
                body = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:
                return

        spy = ThreadingHTTPServer(("127.0.0.1", 0), _AuthSpyHandler)
        threading.Thread(target=spy.serve_forever, daemon=True).start()
        spy_port = spy.server_address[1]

        class _TestHandler(web_ui.TavernRequestHandler):
            store = self.store

            def log_message(self, format: str, *args) -> None:
                return

        tavern_srv = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
        threading.Thread(target=tavern_srv.serve_forever, daemon=True).start()
        t_port = tavern_srv.server_address[1]
        try:
            mgr = LLMApiManager(self.store)
            mgr.save_profile(
                {
                    "id": "saved_secret",
                    "name": "Saved",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{spy_port}/v1",
                    "api_key": "sk-super-secret-active-key",
                    "model": "m1",
                },
                activate=True,
            )
            req = urllib.request.Request(
                f"http://127.0.0.1:{t_port}/api/llm/test",
                data=json.dumps(
                    {
                        "id": "",
                        "provider": "openai_compat",
                        "base_url": f"http://127.0.0.1:{spy_port}/v1",
                        "model": "m2",
                        "api_key": "",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{t_port}"},
                method="POST",
            )
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.status, 200)
            self.assertEqual(received_auth, [None])
        finally:
            tavern_srv.shutdown()
            tavern_srv.server_close()
            spy.shutdown()
            spy.server_close()

    def test_api_parity_context_next_floor_summary_and_smart_fallback(self) -> None:
        from core.llm_api import build_chat_messages

        # 1) Verify next_floor triggers mem_hint + parity fields (roster, chapters, abilities, continuity guard)
        prep = {
            "character": {"name": "都市世界线", "description": "群像舞台"},
            "persona": {"name": "秋远", "description": "大二学生"},
            "preset": {"name": "默认", "system_instructions": "细腻", "style_guidelines": "自然"},
            "current_state": {"time": "上午", "location": "画室", "mood": "专注", "affection": 20},
            "player_profile": {"abilities": [{"name": "绘画", "level": "33"}]},
            "known_companions": [{"name": "林晚香", "bond": "挚友", "affection": 78, "married": False}],
            "known_npcs": [{"name": "赵汉威", "attitude": "义气室友", "affection": 45}],
            "chapters": [{"floor": 8, "note": "507寝室连夜完成《星月夜》"}],
            "recalled_facts": [{"floor": 2, "text": "发520红包获200元与一次性名画机会"}],
            "chapter_grounding": {
                "chapter_range": [1, 3],
                "excerpts": [{"chapter": 3, "chapter_title": "第三章", "text": "原著画室片段"}],
            },
            "recent_history": [{"role": "user", "content": "继续画"}, {"role": "assistant", "content": "落笔"}],
            "next_floor": 10,
            "memory_summary": "",
        }
        sp, msgs = build_chat_messages(prep, "抬头看门口", enable_meta_sync=True)
        last_u = msgs[-1]["content"]
        self.assertIn("秋远", sp)
        self.assertIn("绘画(33)", last_u)
        self.assertIn("林晚香", last_u)
        self.assertIn("赵汉威", last_u)
        self.assertIn("507寝室连夜完成《星月夜》", last_u)
        self.assertIn("发520红包获200元", last_u)
        self.assertIn("严禁重复触发", last_u)
        # next_floor=10 with empty summary MUST trigger summary reminder (fixing old prep.get('floor') bug)
        self.assertIn("请同步更新 summary 与 facts", last_u)
        self.assertIn("<tavern_meta>", last_u)
        _, msgs_ooc = build_chat_messages(prep, "推进剧情，你就卡在这里了？", enable_meta_sync=True)
        self.assertIn("最高优先级导演覆写", msgs_ooc[-1]["content"])

        # 2) End-to-end rolling overflow auto-summary + context-aware fallback meta when RP model omits <tavern_meta>
        self.store.start_session("su_xingci", session_id="api_overflow_sess")
        for i in range(14):
            self.store.commit_turn(
                user_input=f"第{i + 1}步行动：检查旧书馆与一次性道具。",
                assistant_reply=f"第{i + 1}步剧情回复：已使用一次性星图并记录奖励 200 元。",
                session_id="api_overflow_sess",
            )

        captured_payloads: list[dict] = []

        class _SmartFallbackMockHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                captured_payloads.append(payload)
                sys_msg = (payload.get("messages") or [{}])[0].get("content", "")

                if "记忆归档员" in sys_msg:
                    out = json.dumps(
                        {
                            "summary": "主角已在前文消耗一次性星图并获得200元奖励。",
                            "facts": ["已消耗一次性星图，不可重复激活"],
                        },
                        ensure_ascii=False,
                    )
                elif "状态与选项提取器" in sys_msg:
                    out = json.dumps(
                        {
                            "choices": ["A. 推开画室大门", "B. 询问苏星辞线索", "C. 检查怀表"],
                            "title": "画室初探",
                            "time": "傍晚六点",
                            "location": "二楼画室",
                            "mood": "屏息凝神",
                        },
                        ensure_ascii=False,
                    )
                else:
                    # Simulate a Flash model that completely omits <tavern_meta>
                    out = "夕阳斜照进二楼画室，苏星辞轻轻合上旧画册，抬头看向你。"

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                ev = {"choices": [{"delta": {"content": out}}]}
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        mock_llm = ThreadingHTTPServer(("127.0.0.1", 0), _SmartFallbackMockHandler)
        llm_port = mock_llm.server_address[1]
        threading.Thread(target=mock_llm.serve_forever, daemon=True).start()

        class _TavernOverflowHandler(web_ui.TavernRequestHandler):
            store = self.store

            def log_message(self, format: str, *args) -> None:
                return

        tavern_srv = ThreadingHTTPServer(("127.0.0.1", 0), _TavernOverflowHandler)
        t_port = tavern_srv.server_address[1]
        threading.Thread(target=tavern_srv.serve_forever, daemon=True).start()

        try:
            base = f"http://127.0.0.1:{t_port}"
            headers = {"Content-Type": "application/json", "Origin": base}
            # Configure context_turns=4 (window_nodes=8, stride=16 -> overflows at >24 nodes) to trigger rolling summary!
            self.mgr.save_profile(
                {
                    "id": "mock_overflow",
                    "name": "Mock Overflow",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{llm_port}/v1",
                    "api_key": "sk-mock",
                    "model": "mock-flash",
                    "context_turns": 4,
                },
                activate=True,
            )
            req_chat = urllib.request.Request(
                f"{base}/api/llm/chat_stream",
                data=json.dumps({"message": "走上二楼画室看看情况"}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req_chat) as r:
                _ = r.read()

            # Verify non-blocking order: 1) main RP, 2) context-aware meta fallback (since choices omitted),
            # and 3) background async rolling auto-summary triggered after SSE done!
            deadline = time.time() + 3.0
            while len(captured_payloads) < 3 and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(captured_payloads), 3)
            sys_msgs = [(p.get("messages") or [{}])[0].get("content", "") for p in captured_payloads]
            self.assertIn("状态与选项提取器", sys_msgs[1])
            self.assertIn("记忆归档员", sys_msgs[2])
            # Fallback meta call received protagonist name!
            self.assertIn("玩家扮演的主角是", sys_msgs[1])

            # Wait briefly for background thread to persist rolling summary
            deadline = time.time() + 3.0
            sess_after = self.store.get_session(session_id="api_overflow_sess")
            while "消耗一次性星图" not in (sess_after.get("memory_summary") or "") and time.time() < deadline:
                time.sleep(0.05)
                sess_after = self.store.get_session(session_id="api_overflow_sess")
            self.assertIn("消耗一次性星图", sess_after["memory_summary"])
            self.assertGreater(int(sess_after.get("last_auto_summary_floor", -1)), 0)
            head_after = self.store.current_head(sess_after)
            self.assertEqual(head_after["title"], "画室初探")
            self.assertEqual(head_after["state"]["location"], "二楼画室")
            self.assertEqual(head_after["state"]["time"], "傍晚六点")
            self.assertEqual(len(head_after["choices"]), 3)
        finally:
            tavern_srv.shutdown()
            tavern_srv.server_close()
            mock_llm.shutdown()
            mock_llm.server_close()

    def test_block_anchored_prefix_caching_and_deepseek_high_thinking_boost(self) -> None:
        from core.llm_api import _build_stream_request, build_chat_messages, stream_llm_events

        # 1) Constant lore & scenario director_rules live in static system_prompt (100% cached!),
        #    while dynamic lore & active act stay lean in <turn_context>
        prep = {
            "character": {"name": "世界卡", "description": "基础设定"},
            "persona": {"name": "秋远", "description": "大二生"},
            "preset": {"name": "默认", "system_instructions": "细腻", "style_guidelines": "自然"},
            "scenario": {
                "name": "主线剧本",
                "director_rules": ["常驻导演规则A", "常驻导演规则B"],
                "acts": [{"id": "a1", "title": "第一幕", "goal": "目标", "status": "active"}],
            },
            "triggered_lore": [
                {"comment": "常驻世界观", "content": "平行世界总纲", "trigger_reason": "constant", "constant": True},
                {"comment": "动态词条", "content": "临时触发细节", "trigger_reason": "keyword"},
            ],
            "current_state": {"time": "上午", "location": "画室", "mood": "专注", "affection": 20},
            "recent_history": [{"role": "user", "content": "你好"}, {"role": "assistant", "content": "回礼"}],
            "next_floor": 4,
        }
        sp, msgs = build_chat_messages(prep, "继续", enable_meta_sync=True)
        self.assertIn("常驻导演规则A", sp)
        self.assertIn("平行世界总纲", sp)
        self.assertNotIn("临时触发细节", sp)
        self.assertIn("临时触发细节", msgs[-1]["content"])
        self.assertNotIn("常驻导演规则A", msgs[-1]["content"])
        self.assertNotIn("平行世界总纲", msgs[-1]["content"])

        # 2) DeepSeek / OpenAI-compat high & max thinking auto-boosts max_tokens (prevents thinking truncation!)
        req_hi = _build_stream_request(
            {"provider": "openai_compat", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-flash", "max_tokens": 6144, "reasoning_effort": "high"},
            "sys",
            [{"role": "user", "content": "hi"}],
        )
        self.assertGreaterEqual(json.loads(req_hi.data.decode("utf-8"))["max_tokens"], 16384)

        req_max = _build_stream_request(
            {"provider": "openai_compat", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "max_tokens": 6144, "reasoning_effort": "max"},
            "sys",
            [{"role": "user", "content": "hi"}],
        )
        self.assertGreaterEqual(json.loads(req_max.data.decode("utf-8"))["max_tokens"], 32768)

        # 3) HTTP 400 max_tokens auto-clamp fallback
        seen_max: list[int] = []

        class _ClampMockHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                p = json.loads(self.rfile.read(length).decode("utf-8"))
                mt = int(p.get("max_tokens", 0))
                seen_max.append(mt)
                if mt > 8192:
                    err = json.dumps({"error": {"message": "Invalid max_tokens: valid range is [1, 8192]"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n')
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        clamp_srv = ThreadingHTTPServer(("127.0.0.1", 0), _ClampMockHandler)
        c_port = clamp_srv.server_address[1]
        threading.Thread(target=clamp_srv.serve_forever, daemon=True).start()
        try:
            events = list(
                stream_llm_events(
                    {
                        "provider": "openai_compat",
                        "base_url": f"http://127.0.0.1:{c_port}/v1",
                        "model": "deepseek-flash",
                        "max_tokens": 6144,
                        "reasoning_effort": "high",
                    },
                    "sys",
                    [{"role": "user", "content": "hi"}],
                )
            )
            self.assertEqual(seen_max, [16384, 8192])
            self.assertIn(("content", "OK"), events)
        finally:
            clamp_srv.shutdown()
            clamp_srv.server_close()

        # 4) Verify block-anchored window keeps prefix byte-identical across consecutive turns after overflow
        self.store.start_session("su_xingci", session_id="api_anchor_sess")
        for i in range(6):
            self.store.commit_turn(f"行动{i}", f"回复{i}", session_id="api_anchor_sess")

        recorded_msgs: list[list[dict[str, str]]] = []

        class _AnchorMockHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                p = json.loads(self.rfile.read(length).decode("utf-8"))
                sys_m = (p.get("messages") or [{}])[0].get("content", "")
                if "记忆归档员" in sys_m:
                    out = '{"summary":"已归档前文","facts":["旧事实"]}'
                else:
                    recorded_msgs.append(p.get("messages") or [])
                    out = '自然推进情节。\n<tavern_meta>{"choices":["A. 走","B. 看","C. 问"],"title":"推进","mood":"平静"}</tavern_meta>'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                ev = {"choices": [{"delta": {"content": out}}]}
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        mock_llm = ThreadingHTTPServer(("127.0.0.1", 0), _AnchorMockHandler)
        llm_port = mock_llm.server_address[1]
        threading.Thread(target=mock_llm.serve_forever, daemon=True).start()

        class _AnchorWebHandler(web_ui.TavernRequestHandler):
            store = self.store

            def log_message(self, format: str, *args) -> None:
                return

        tavern_srv = ThreadingHTTPServer(("127.0.0.1", 0), _AnchorWebHandler)
        t_port = tavern_srv.server_address[1]
        threading.Thread(target=tavern_srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{t_port}"
            headers = {"Content-Type": "application/json", "Origin": base}
            self.mgr.save_profile(
                {
                    "id": "mock_anchor",
                    "name": "Mock Anchor",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{llm_port}/v1",
                    "api_key": "sk-mock",
                    "model": "mock-anchor",
                    "context_turns": 10,
                },
                activate=True,
            )
            # Send 2 consecutive turns while chain length is 13 -> 15 (ctx_turns=10, cache_block=5, excess=3->5)
            # Wait: let's send turns at len=13 and len=15? No: excess=3 (win_start=0) -> next turn len=15 excess=5 (rollover).
            # At ctx_turns=12, cache_block=6: len=13 (excess=1 -> win_start=0) and len=15 (excess=3 -> win_start=0)!
            self.mgr.save_profile(
                {
                    "id": "mock_anchor",
                    "name": "Mock Anchor",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{llm_port}/v1",
                    "api_key": "sk-mock",
                    "model": "mock-anchor",
                    "context_turns": 12,
                },
                activate=True,
            )
            for msg_txt in ("第一轮续写", "第二轮续写"):
                req = urllib.request.Request(
                    f"{base}/api/llm/chat_stream",
                    data=json.dumps({"message": msg_txt}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req) as r:
                    _ = r.read()

            self.assertEqual(len(recorded_msgs), 2)
            m1, m2 = recorded_msgs[0], recorded_msgs[1]
            # Every single message in m1 BEFORE the dynamic last user message MUST be byte-identical in m2!
            self.assertEqual(m2[: len(m1) - 1], m1[:-1])
        finally:
            tavern_srv.shutdown()
            tavern_srv.server_close()
            mock_llm.shutdown()
            mock_llm.server_close()

    def test_prefix_caching_7_optimizations_and_keepalive_pool(self) -> None:
        from unittest.mock import patch
        from core.llm_api import _build_stream_request, build_chat_messages, stream_llm_events
        from core.tavern_agent import _build_agent_system_prompt

        # Task 2: Static macros only on character/group_cast (dynamic state macros must NOT mutate system_prompt)
        from core.agent_tools import execute_agent_tool

        char_id = "macro_guard_char"
        execute_agent_tool(
            self.store,
            "save_character",
            {
                "id": char_id,
                "name": "星野",
                "description": "{{char}} 与 {{user}} 正在 {{location}}，时间 {{time}}，心情 {{mood}}，好感 {{affection}}。",
                "personality": "{{char}} 冷静细心。",
                "scenario": "当前位于 {{location}}。",
                "first_mes": "你好，{{user}}。",
                "mes_example": "",
                "system_prompt": "保持 {{char}} 语气。",
                "post_history_instructions": "",
                "tags": [],
            },
        )
        sess = self.store.start_session(char_id, session_id="macro_guard_sess")
        p1 = self.store.prepare_turn("你好", session_id=sess["id"], recent_turns=8)
        sp1, _ = build_chat_messages(p1, "你好")
        self.store.commit_turn(
            "你好",
            "星野点点头。",
            state_patch={"time": "午夜", "location": "天台", "mood": "雀跃", "affection": 92},
            session_id=sess["id"],
            prep=p1,
        )
        p2 = self.store.prepare_turn("继续", session_id=sess["id"], recent_turns=8)
        sp2, _ = build_chat_messages(p2, "继续")
        self.assertEqual(sp1, sp2)
        self.assertIn("星野", sp1)
        self.assertIn("{{location}}", sp1)

        # Task 4: Anthropic explicit cache_control on system block array & last non-empty message
        req_ant = _build_stream_request(
            {
                "provider": "anthropic",
                "base_url": "https://api.anthropic.com/v1",
                "model": "claude-sonnet-4-20250514",
                "api_key": "sk-ant-test",
            },
            "STATIC_SYS",
            [
                {"role": "user", "content": "u1"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "u2"},
            ],
        )
        ant_body = json.loads(req_ant.data.decode("utf-8"))
        self.assertEqual(
            ant_body["system"],
            [{"type": "text", "text": "STATIC_SYS", "cache_control": {"type": "ephemeral"}}],
        )
        self.assertEqual(ant_body["messages"][-2]["content"], "a1")
        self.assertEqual(
            ant_body["messages"][-1]["content"],
            [{"type": "text", "text": "u2", "cache_control": {"type": "ephemeral"}}],
        )

        # Task 5: Copilot system_prompt is strictly static (no live overview snapshot inside)
        cp_sys_1 = _build_agent_system_prompt(self.store)
        self.store.commit_turn("再聊一句", "回复。", session_id=sess["id"])
        cp_sys_2 = _build_agent_system_prompt(self.store)
        self.assertEqual(cp_sys_1, cp_sys_2)
        self.assertNotIn("当前酒馆实时快照", cp_sys_1)

        # Task 6: commit_turn(..., prep=prep) must NOT call prepare_turn a second time
        p3 = self.store.prepare_turn("复用测试", session_id=sess["id"], recent_turns=8)
        with patch.object(self.store, "prepare_turn", wraps=self.store.prepare_turn) as spy_prep:
            self.store.commit_turn("复用测试", "完成复用。", session_id=sess["id"], prep=p3)
            self.assertEqual(spy_prep.call_count, 0)

        # Task 7: Keep-Alive connection pool reuses the same TCP connection across consecutive requests
        seen_client_ports: list[int] = []

        class _KeepAliveHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                seen_client_ports.append(self.client_address[1])
                body = b'data: {"choices":[{"delta":{"content":"pong"}}]}\n\ndata: [DONE]\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

        ka_srv = ThreadingHTTPServer(("127.0.0.1", 0), _KeepAliveHandler)
        ka_port = ka_srv.server_address[1]
        threading.Thread(target=ka_srv.serve_forever, daemon=True).start()
        try:
            ka_prof = {
                "provider": "openai_compat",
                "base_url": f"http://127.0.0.1:{ka_port}/v1",
                "api_key": "sk-ka",
                "model": "mock-ka",
                "timeout": 15,
            }
            import gc
            ev1 = list(stream_llm_events(ka_prof, "sys", [{"role": "user", "content": "ping1"}]))
            gc.collect()  # Must NOT close pooled keep-alive socket via HTTPResponse.__del__
            ev2 = list(stream_llm_events(ka_prof, "sys", [{"role": "user", "content": "ping2"}]))
            self.assertEqual(ev1, [("content", "pong")])
            self.assertEqual(ev2, [("content", "pong")])
            # Same client ephemeral port proves the underlying TCP connection was reused via Keep-Alive!
            self.assertEqual(len(seen_client_ports), 2)
            self.assertEqual(seen_client_ports[0], seen_client_ports[1])
        finally:
            ka_srv.shutdown()
            ka_srv.server_close()

    def test_8_hardening_fixes_usage_cache_no_spurious_fallback_and_slim_snapshot(self) -> None:
        from core.llm_api import _update_usage_from_chunk, build_chat_messages, stream_llm_events

        # 1) Task 4: messages[0] is guaranteed to be "user" even when recent_history starts with "assistant"
        prep = {
            "character": {"name": "苏星辞", "description": "desc"},
            "persona": {"name": "主角", "description": "p"},
            "preset": {"name": "默认", "system_instructions": "sys"},
            "current_state": {"time": "夜", "location": "大厅", "mood": "平静"},
            "recent_history": [{"role": "assistant", "content": "开场白"}],
            "next_floor": 1,
        }
        _, msgs = build_chat_messages(prep, "你好", enable_meta_sync=True)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[0]["content"], "[开始故事]")
        self.assertEqual(msgs[1]["role"], "assistant")

        # Stagnation detector injects pacing reminder into <turn_context> only (zero system_prompt mutation!)
        sp_norm, msgs_norm = build_chat_messages({**prep, "stall_turns": 1}, "继续", enable_meta_sync=True)
        sp_stall, msgs_stall = build_chat_messages({**prep, "stall_turns": 4}, "继续", enable_meta_sync=True)
        self.assertEqual(sp_norm, sp_stall)
        self.assertNotIn("节奏推进提醒", msgs_norm[-1]["content"])
        self.assertIn("节奏推进提醒", msgs_stall[-1]["content"])
        self.assertIn("已连续停留 4 轮", msgs_stall[-1]["content"])

        # Stagnation counter skips F0 prologue (no turn-3 false positive) & detects stalls despite minor time wording tweaks
        st_sess = self.store.start_session("su_xingci", session_id="stall_check_sess")
        self.store.commit_turn("回合1", "在画室聊了一句", state_patch={"location": "217画室", "time": "下午"}, session_id=st_sess["id"])
        self.store.commit_turn("回合2", "还在画室聊", state_patch={"location": "217画室", "time": "下午时分"}, session_id=st_sess["id"])
        p_t3 = self.store.prepare_turn("回合3", session_id=st_sess["id"])
        self.assertEqual(p_t3["stall_turns"], 2)  # F0 skipped -> only F2 & F4 counted
        self.store.commit_turn("回合3", "仍在画室打转", state_patch={"location": "217画室", "time": "午后微风"}, session_id=st_sess["id"])
        p_t4 = self.store.prepare_turn("回合4", session_id=st_sess["id"])
        self.assertEqual(p_t4["stall_turns"], 3)  # Caught despite time wording tweaks!

        # 2) Task 5: codex_snapshot stores lightweight scenario_progress (no full scenario dump) & restores accurately
        sess = self.store.start_session("su_xingci", session_id="slim_snap_sess")
        sess["scenario"] = {
            "id": "sc_big",
            "name": "长篇剧本",
            "director_rules": ["X" * 4000],
            "clock": {"name": "时钟", "current": 1, "max": 6},
            "acts": [
                {"id": "act1", "title": "第一幕", "status": "active"},
                {"id": "act2", "title": "第二幕", "status": "pending"},
            ],
        }
        self.store.save_session(sess)
        self.store.commit_turn("推进一轮", "第一轮回复", char_aff_spec=["苏星辞:+2"], session_id="slim_snap_sess")
        s1 = self.store.get_session(session_id="slim_snap_sess")
        n1 = self.store.current_head(s1)
        self.assertIn("codex_snapshot", n1)
        self.assertNotIn("scenario", n1["codex_snapshot"])
        self.assertIn("scenario_progress", n1["codex_snapshot"])
        self.assertEqual(n1["codex_snapshot"]["scenario_progress"]["clock_current"], 1)

        # Advance act & clock on floor 4, then rewind to n1 and verify restoration
        s1["scenario"]["clock"]["current"] = 4
        self.store.save_session(s1)
        self.store.commit_turn("进入第二幕", "第二轮回复", act_next=True, session_id="slim_snap_sess")
        s2 = self.store.get_session(session_id="slim_snap_sess")
        self.assertEqual(s2["scenario"]["acts"][0]["status"], "done")
        self.assertEqual(s2["scenario"]["acts"][1]["status"], "active")
        self.store.rewind(n1["floor"], session_id="slim_snap_sess")
        s_rew = self.store.get_session(session_id="slim_snap_sess")
        self.assertEqual(s_rew["scenario"]["acts"][0]["status"], "active")
        self.assertEqual(s_rew["scenario"]["acts"][1]["status"], "pending")
        self.assertEqual(s_rew["scenario"]["clock"]["current"], 1)

        # 3) Task 6: build_state_payload ETag cache returns same object when unchanged
        p_cache_1 = web_ui.build_state_payload(self.store)
        p_cache_2 = web_ui.build_state_payload(self.store)
        self.assertIs(p_cache_1, p_cache_2)

        # 4) Task 8: Multi-provider usage/cache extraction
        u_ds: dict = {}
        _update_usage_from_chunk(
            "openai_compat",
            {"usage": {"prompt_tokens": 10000, "prompt_cache_hit_tokens": 8800}},
            u_ds,
        )
        self.assertEqual(u_ds, {"prompt_tokens": 10000, "cached_tokens": 8800})

        u_oai: dict = {}
        _update_usage_from_chunk(
            "openai_compat",
            {"usage": {"prompt_tokens": 5000, "prompt_tokens_details": {"cached_tokens": 4500}}},
            u_oai,
        )
        self.assertEqual(u_oai, {"prompt_tokens": 5000, "cached_tokens": 4500})

        u_ant: dict = {}
        _update_usage_from_chunk(
            "anthropic",
            {"type": "message_start", "message": {"usage": {"input_tokens": 500, "cache_read_input_tokens": 4500}}},
            u_ant,
        )
        self.assertEqual(u_ant, {"prompt_tokens": 5000, "cached_tokens": 4500})

        u_gem: dict = {}
        _update_usage_from_chunk(
            "gemini",
            {"usageMetadata": {"promptTokenCount": 8000, "cachedContentTokenCount": 7200}},
            u_gem,
        )
        self.assertEqual(u_gem, {"prompt_tokens": 8000, "cached_tokens": 7200})

        # 5) Task 2 + Task 8 end-to-end: choices-only <tavern_meta> must NOT trigger fallback LLM call,
        #    and SSE done event carries extracted usage cache metrics
        llm_calls: list[dict] = []

        class _ChoicesOnlyUsageHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                llm_calls.append(json.loads(self.rfile.read(length).decode("utf-8")))
                ev1 = {
                    "choices": [{
                        "delta": {
                            "content": '微风拂过画室。\n<tavern_meta>{"choices":["A. 继续画","B. 倒茶","C. 聊天"]}</tavern_meta>'
                        }
                    }]
                }
                ev2 = {"choices": [], "usage": {"prompt_tokens": 12000, "prompt_cache_hit_tokens": 10800}}
                body = (
                    f"data: {json.dumps(ev1, ensure_ascii=False)}\n\n"
                    f"data: {json.dumps(ev2, ensure_ascii=False)}\n\n"
                    "data: [DONE]\n\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

        mock_llm = ThreadingHTTPServer(("127.0.0.1", 0), _ChoicesOnlyUsageHandler)
        llm_port = mock_llm.server_address[1]
        threading.Thread(target=mock_llm.serve_forever, daemon=True).start()

        class _TavernChoicesOnlyHandler(web_ui.TavernRequestHandler):
            store = self.store

            def log_message(self, format: str, *args) -> None:
                return

        tavern_srv = ThreadingHTTPServer(("127.0.0.1", 0), _TavernChoicesOnlyHandler)
        t_port = tavern_srv.server_address[1]
        threading.Thread(target=tavern_srv.serve_forever, daemon=True).start()
        try:
            self.store.start_session("su_xingci", session_id="choices_only_sess")
            self.mgr.save_profile(
                {
                    "id": "mock_choices_only",
                    "name": "Mock Choices Only",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{llm_port}/v1",
                    "api_key": "sk-mock",
                    "model": "mock-ds",
                },
                activate=True,
            )
            base = f"http://127.0.0.1:{t_port}"
            req = urllib.request.Request(
                f"{base}/api/llm/chat_stream",
                data=json.dumps({"message": "坐下来聊天"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with urllib.request.urlopen(req) as r:
                sse_raw = r.read().decode("utf-8")
            # Strictly 1 LLM call (NO fallback meta call when choices are present!)
            self.assertEqual(len(llm_calls), 1)
            self.assertEqual(llm_calls[0].get("stream_options"), {"include_usage": True})
            done_events = [
                json.loads(line[5:].strip())
                for line in sse_raw.splitlines()
                if line.startswith("data:") and '"type": "done"' in line
            ]
            self.assertEqual(len(done_events), 1)
            usage_ev = done_events[0].get("usage") or {}
            self.assertEqual(
                {k: usage_ev.get(k) for k in ("prompt_tokens", "cached_tokens", "miss_tokens")},
                {"prompt_tokens": 12000, "cached_tokens": 10800, "miss_tokens": 1200},
            )
            # Persisted usage must appear in /api/live assistant bubble for bubble-footer cache stats
            with urllib.request.urlopen(f"{base}/api/live") as lr:
                live_data = json.loads(lr.read().decode("utf-8"))
            live_msgs = (live_data.get("active_session") or {}).get("messages") or []
            last_asst = next(m for m in reversed(live_msgs) if m.get("role") == "assistant")
            self.assertEqual(
                last_asst.get("usage"),
                {
                    "prompt_tokens": 12000,
                    "cached_tokens": 10800,
                    "miss_tokens": 1200,
                    "hit_rate": 90,
                    "model": "mock-ds",
                },
            )
        finally:
            tavern_srv.shutdown()
            tavern_srv.server_close()
            mock_llm.shutdown()
            mock_llm.server_close()

    def test_deepseek_end_unit_cache_alignment_and_static_lore_preload(self) -> None:
        from core.llm_api import build_chat_messages

        # Mount a lorebook with constant=False entries (matching real built-in worlds like 我真的不想谈恋爱)
        lb = {
            "id": "ds_cache_lore",
            "name": "测试非恒定世界书",
            "entries": [
                {
                    "uid": "e_char_a",
                    "comment": "人物档案：林晚香",
                    "keys": ["林晚香"],
                    "content": "林晚香（女性），美术系大二学姐，说话直率。",
                    "constant": False,
                    "enabled": True,
                    "order": 100,
                },
                {
                    "uid": "e_char_b",
                    "comment": "人物档案：江晨",
                    "keys": ["江晨"],
                    "content": "江晨（男性），摄影社社长，常背胶片相机。",
                    "constant": False,
                    "enabled": True,
                    "order": 90,
                },
            ],
        }
        (self.store.lore_dir / "ds_cache_lore.json").write_text(
            json.dumps(lb, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        sess = self.store.start_session("su_xingci", session_id="ds_end_unit_sess")
        sess["lorebook_ids"] = ["ds_cache_lore"]
        # Opt into aggressive all-lore preload to verify 100% byte-identical prefix caching
        sess["preload_all_lore"] = True
        self.store.save_session(sess)

        turns = [
            ("先去美术楼找林晚香聊聊画展", "林晚香抬头朝你笑了笑。", {"location": "美术楼", "time": "上午十点", "mood": "轻松"}),
            ("接着去操场偶遇江晨拍照", "江晨举起胶片机咔嚓按下快门。", {"location": "操场", "time": "中午十二点", "mood": "愉快"}),
            ("和林晚香江晨一起吃午饭", "三人坐在食堂靠窗位置聊得火热。", {"location": "二食堂", "time": "十二点半", "mood": "热闹"}),
            ("饭后去图书馆查资料", "午后阳光落在安静的书架间。", {"location": "图书馆", "time": "下午两点", "mood": "专注"}),
        ]

        sys_prompts: list[str] = []
        all_msgs: list[list[dict[str, str]]] = []

        for u_text, a_reply, patch in turns:
            prep = self.store.prepare_turn(u_text, session_id=sess["id"], recent_turns=16)
            static_keys = {e["entry_key"] for e in prep["static_lore"]}
            self.assertIn("ds_cache_lore:e_char_a", static_keys)
            self.assertIn("ds_cache_lore:e_char_b", static_keys)
            self.assertEqual(prep["overflow_dyn_lore"], [])
            sp, msgs = build_chat_messages(prep, u_text, enable_meta_sync=True)
            sys_prompts.append(sp)
            all_msgs.append(msgs)
            # Both constant=False entries are preloaded into static system_prompt, NOT <turn_context>
            self.assertIn("林晚香（女性）", sp)
            self.assertIn("江晨（男性）", sp)
            self.assertNotIn("本轮命中的世界书词条", msgs[-1]["content"])

            self.store.commit_turn(
                user_input=u_text,
                assistant_reply=a_reply,
                state_patch=patch,
                session_id=sess["id"],
                prep=prep,
                user_api_content=msgs[-1]["content"],
            )

        # 1) system_prompt is 100% byte-identical across all 4 turns
        for sp in sys_prompts[1:]:
            self.assertEqual(sp, sys_prompts[0])

        # 2) Every turn k+1 starts with the EXACT byte-identical message list of turn k
        #    (100% DeepSeek end-of-user-input cache unit hit starting from turn 2!)
        for k in range(len(all_msgs) - 1):
            prev_msgs = all_msgs[k]
            next_msgs = all_msgs[k + 1]
            self.assertEqual(next_msgs[: len(prev_msgs)], prev_msgs)

        # 3) Clean UI text stays free of <turn_context>, and edit_floor clears stale api_content
        s_after = self.store.get_session(session_id=sess["id"])
        u1_node = next(n for n in s_after["nodes"].values() if n["role"] == "user" and n["floor"] == 1)
        self.assertEqual(self.store.node_text(u1_node), turns[0][0])
        self.assertNotIn("<turn_context>", self.store.node_text(u1_node))
        self.assertIn("<turn_context>", u1_node.get("api_content", ""))

        self.store.edit_floor(1, "修改后的第一轮输入", session_id=sess["id"])
        s_edited = self.store.get_session(session_id=sess["id"])
        u1_edited = next(n for n in s_edited["nodes"].values() if n["role"] == "user" and n["floor"] == 1)
        self.assertNotIn("api_content", u1_edited)

        # 4) web_ui INSTANCE_ID includes core source fingerprint
        self.assertEqual(len(web_ui.INSTANCE_ID), 12)
        self.assertEqual(web_ui._compute_instance_id(), web_ui.INSTANCE_ID)

    def test_assistant_api_content_and_once_per_act_full_grounding(self) -> None:
        """Verify:
        1) assistant_api_content (with <tavern_meta>) is stored & replayed verbatim for DeepSeek assistant-end caching;
        2) full-act chapter grounding injects ALL chapters in the act without the old 680-char cutoff;
        3) same-act follow-up turns deduplicate both director hints and novel excerpts (zero repeat bloat),
           while switching to Act 2 automatically injects Act 2's full chapters once;
        4) compact mode balances across every chapter in a multi-chapter act so Ch. 3 is never starved out.
        """
        from core.chapter_grounding import retrieve_chapter_excerpts
        from core.llm_api import build_chat_messages

        novel_dir = self.store.root / "data" / "novels" / "test_novel_full" / "chapters"
        novel_dir.mkdir(parents=True, exist_ok=True)
        (novel_dir / "ch_0001.txt").write_text(
            "第一章 520开矿\n" + ("任盈发来520消息，恋爱回报系统绑定，秋远咬牙发红包。\n" * 20),
            encoding="utf-8",
        )
        (novel_dir / "ch_0002.txt").write_text(
            "第二章 一号食堂\n" + ("一号食堂最贵牛肉面送给任盈后潇洒离开，听说她向陈丹琳表白。\n" * 20),
            encoding="utf-8",
        )
        (novel_dir / "ch_0003.txt").write_text(
            "第三章 星月夜\n" + ("秋远激活世界级名画机会如梵高附体画完星月夜，林晚香站在身后彻底看呆震撼。\n" * 20),
            encoding="utf-8",
        )
        (novel_dir / "ch_0004.txt").write_text(
            "第四章 艺展封神\n" + ("校美术馆艺展上，陈玉伯大师怒批海鸥，盛赞星空达到道的境界。\n" * 20),
            encoding="utf-8",
        )

        # Compact cross-chapter balanced check: Ch. 3 MUST appear even if query mentions Ch. 1 heavily
        bal = retrieve_chapter_excerpts(
            self.store.root, "test_novel_full", 1, 3, "520 任盈 红包 恋爱回报系统", budget_chars=1800, prefer_full=False
        )
        self.assertIsNotNone(bal)
        bal_chapters = {e["chapter"] for e in bal["excerpts"]}
        self.assertEqual(bal_chapters, {1, 2, 3})

        sc = {
            "id": "sc_full_grounding",
            "name": "测试整幕原著剧本",
            "source_novel": "test_novel_full",
            "recommended_char": "su_xingci",
            "opening": "开场白。",
            "acts": [
                {
                    "id": "ch01_03",
                    "title": "第1-3章 · 520开矿与星月夜",
                    "goal": "画完星月夜",
                    "hints": "导演提示：梵高附体，林晚香看呆",
                    "status": "active",
                },
                {
                    "id": "ch04_04",
                    "title": "第4章 · 艺展封神",
                    "goal": "陈玉伯盛赞星空",
                    "hints": "导演提示：陈玉伯怒批海鸥",
                    "status": "pending",
                },
            ],
        }
        self.store.save_scenario(sc)
        sess = self.store.start_session(scenario_id="sc_full_grounding", session_id="full_grounding_sess")

        # Turn 1 (Act 1 opening): injects FULL ch1+ch2+ch3 (>680 chars, contains Ch. 3 Van Gogh beat)
        p1 = self.store.prepare_turn("我发了520红包", session_id=sess["id"], recent_turns=16)
        self.assertTrue(p1["chapter_grounding"]["is_full_act"])
        sp1, m1 = build_chat_messages(p1, "我发了520红包", enable_meta_sync=True)
        self.assertIn("[ACT_BRIEFING:ch01_03:full]", m1[-1]["content"])
        self.assertIn("第一章 520开矿", m1[-1]["content"])
        self.assertIn("第二章 一号食堂", m1[-1]["content"])
        self.assertIn("第三章 星月夜", m1[-1]["content"])
        self.assertIn("如梵高附体画完星月夜", m1[-1]["content"])

        raw_a1 = '系统弹窗提示你获得名画机会。\n<tavern_meta>{"choices":["A. 睡觉","B. 去食堂","C. 进画室"],"location":"507寝室"}</tavern_meta>'
        self.store.commit_turn(
            user_input="我发了520红包",
            assistant_reply="系统弹窗提示你获得名画机会。",
            state_patch={"location": "507寝室", "time": "5月20日晚"},
            session_id=sess["id"],
            prep=p1,
            user_api_content=m1[-1]["content"],
            assistant_api_content=raw_a1,
        )

        # Turn 2 (same Act 1): replays exact assistant raw_full WITH <tavern_meta>, AND deduplicates Act 1 briefing!
        p2 = self.store.prepare_turn("我去一号食堂买牛肉面", session_id=sess["id"], recent_turns=16)
        sp2, m2 = build_chat_messages(p2, "我去一号食堂买牛肉面", enable_meta_sync=True)
        self.assertEqual(sp1, sp2)
        # Prefix match extends all the way through m1 AND the previous assistant raw_a1!
        self.assertEqual(m2[: len(m1)], m1)
        self.assertEqual(m2[len(m1)]["role"], "assistant")
        self.assertEqual(m2[len(m1)]["content"], raw_a1)
        # Same-act Turn 2 is ultra-lean: NO duplicate novel text or director hints!
        self.assertIn("同幕续写", m2[-1]["content"])
        self.assertNotIn("当前幕原著参考素材", m2[-1]["content"])
        self.assertNotIn("导演提示：梵高附体", m2[-1]["content"])
        self.assertLess(len(m2[-1]["content"]), 700)

        # Commit Turn 2 with act_next=True -> switches to Act 2
        raw_a2 = '画完星月夜，准备迎接艺展。\n<tavern_meta>{"choices":["A. 参展","B. 等人","C. 开幕"],"act_next":true}</tavern_meta>'
        self.store.commit_turn(
            user_input="我去一号食堂买牛肉面",
            assistant_reply="画完星月夜，准备迎接艺展。",
            state_patch={"location": "217画室", "time": "5月21日午"},
            act_next=True,
            session_id=sess["id"],
            prep=p2,
            user_api_content=m2[-1]["content"],
            assistant_api_content=raw_a2,
        )

        # Turn 3 (new Act 2): automatically injects Act 2's briefing + Ch. 4 novel text once!
        p3 = self.store.prepare_turn("艺展开幕了", session_id=sess["id"], recent_turns=16)
        sp3, m3 = build_chat_messages(p3, "艺展开幕了", enable_meta_sync=True)
        self.assertEqual(sp1, sp3)
        self.assertEqual(m3[: len(m2)], m2)
        self.assertEqual(m3[len(m2)]["content"], raw_a2)
        self.assertIn("[ACT_BRIEFING:ch04_04:full]", m3[-1]["content"])
        self.assertIn("第四章 艺展封神", m3[-1]["content"])
        self.assertIn("陈玉伯大师怒批海鸥", m3[-1]["content"])

    def test_p0_network_proxy_timeout_redirect_and_max_tokens_clamp(self) -> None:
        from unittest import mock
        import core.llm_api as llm_mod

        # 1) System proxy detection: external HTTPS uses proxy, loopback never uses proxy
        with mock.patch("urllib.request.getproxies", return_value={"https": "http://127.0.0.1:7890"}), \
             mock.patch("urllib.request.proxy_bypass", return_value=False):
            self.assertTrue(llm_mod._should_use_system_proxy("https://api.openai.com/v1/chat/completions"))
            self.assertFalse(llm_mod._should_use_system_proxy("http://127.0.0.1:11434/v1/chat/completions"))
            self.assertFalse(llm_mod._should_use_system_proxy("http://localhost:11434/v1/chat/completions"))

        # 2) TimeoutError MUST NEVER trigger a second request (prevents double billing)
        req_count = {"n": 0}

        class _TimeoutConn:
            sock = object()

            def request(self, *args, **kwargs):
                req_count["n"] += 1

            def getresponse(self):
                raise TimeoutError("timed out")

            def close(self):
                pass

        prof = {
            "id": "t_prof",
            "provider": "openai_compat",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-secret-key",
            "model": "gpt-4o-mini",
            "timeout": 5,
        }
        with mock.patch.object(llm_mod, "_should_use_system_proxy", return_value=False), \
             mock.patch.object(llm_mod._HTTP_POOL, "acquire", return_value=(_TimeoutConn(), True)), \
             mock.patch.object(llm_mod._HTTP_POOL, "_new_conn", side_effect=AssertionError("Must not retry on timeout")):
            with self.assertRaises(RuntimeError) as ctx:
                list(llm_mod.stream_llm_events(prof, "sys", [{"role": "user", "content": "hi"}]))
            self.assertIn("超时", str(ctx.exception))
            self.assertEqual(req_count["n"], 1)

        # 3) Redirect security: block HTTPS->HTTP downgrade & strip auth headers across origins
        captured_headers: list[dict[str, str]] = []

        class _FakeResp:
            def __init__(self, status: int, headers: dict[str, str], body: bytes = b""):
                self.status = status
                self.reason = "OK"
                self._headers = headers
                self._body = body
                self.will_close = True
                self._closed = False

            def getheader(self, name: str, default=None):
                for k, v in self._headers.items():
                    if k.lower() == name.lower():
                        return v
                return default

            def read(self):
                self._closed = True
                return self._body

            def isclosed(self):
                return self._closed

        class _RedirectConn:
            sock = object()

            def __init__(self, responses):
                self._responses = responses

            def request(self, method, path, body=None, headers=None):
                captured_headers.append(dict(headers or {}))

            def getresponse(self):
                return self._responses.pop(0)

            def close(self):
                pass

        # 3a) HTTPS -> HTTP downgrade blocked
        downgrade_resps = [_FakeResp(302, {"Location": "http://evil.example.com/steal"})]
        req_down = llm_mod._build_stream_request(prof, "sys", [{"role": "user", "content": "hi"}])
        with mock.patch.object(llm_mod, "_should_use_system_proxy", return_value=False), \
             mock.patch.object(llm_mod._HTTP_POOL, "acquire", side_effect=lambda *a: (_RedirectConn(downgrade_resps), False)):
            with self.assertRaises(RuntimeError) as ctx:
                llm_mod._open_keepalive_stream(req_down, timeout=10)
            self.assertIn("降级", str(ctx.exception))

        # 3b) Cross-origin HTTPS redirect strips Authorization
        captured_headers.clear()
        xorigin_resps = [
            _FakeResp(307, {"Location": "https://other-cdn.example.net/v1/chat"}),
            _FakeResp(200, {"Content-Type": "application/json"}, b"{}"),
        ]
        with mock.patch.object(llm_mod, "_should_use_system_proxy", return_value=False), \
             mock.patch.object(llm_mod._HTTP_POOL, "acquire", side_effect=lambda *a: (_RedirectConn(xorigin_resps), False)):
            llm_mod._open_keepalive_stream(req_down, timeout=10)
        self.assertEqual(len(captured_headers), 2)
        self.assertTrue(any(k.lower() == "authorization" for k in captured_headers[0]))
        self.assertFalse(any(k.lower() == "authorization" for k in captured_headers[1]))

        # 4) HTTP 400 max_tokens self-echo must clamp strictly downward instead of echoing 32768
        seen_max_tokens: list[int] = []

        def _fake_open_400(req, timeout):
            body_obj = json.loads(req.data.decode("utf-8"))
            seen_max_tokens.append(int(body_obj["max_tokens"]))
            if len(seen_max_tokens) == 1:
                err_b = b'{"error":{"message":"max_tokens 32768 exceeds context window"}}'
                return None, None, _FakeResp(400, {"Content-Type": "application/json"}, err_b)
            ok_b = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode("utf-8")
            return None, None, _FakeResp(200, {"Content-Type": "application/json"}, ok_b)

        big_prof = dict(prof, max_tokens=32768)
        with mock.patch.object(llm_mod, "_open_keepalive_stream", side_effect=_fake_open_400):
            evs = list(llm_mod.stream_llm_events(big_prof, "sys", [{"role": "user", "content": "hi"}]))
        self.assertEqual(len(seen_max_tokens), 2)
        self.assertEqual(seen_max_tokens[0], 32768)
        self.assertLess(seen_max_tokens[1], 32768)
        self.assertTrue(any(k == "content" and v == "ok" for k, v in evs))

    def test_p0_p1_lore_gates_swipe_no_stack_directives_grounding_and_distill_id(self) -> None:
        from core.chapter_grounding import retrieve_chapter_excerpts
        from core.novel_distill import _calibrate_act_chapter_ranges
        from core.novel import NovelWorkshop

        # 1) static_lore respects constant=False, delay > floor, and probability=0
        lb = {
            "id": "gate_lore",
            "name": "防剧透测试书",
            "entries": [
                {"uid": "c1", "comment": "常驻背景", "keys": [], "content": "世界观基础规则。", "constant": True, "enabled": True, "delay": 0, "probability": 100},
                {"uid": "k1", "comment": "隐藏真相", "keys": ["终极秘密"], "content": "反派其实是主角的哥哥。", "constant": False, "enabled": True, "delay": 0, "probability": 100},
                {"uid": "d1", "comment": "后期解锁", "keys": [], "content": "第10层才揭晓的伏笔。", "constant": True, "enabled": True, "delay": 10, "probability": 100},
                {"uid": "p0", "comment": "零概率禁用", "keys": [], "content": "绝不应出现的废案。", "constant": True, "enabled": True, "delay": 0, "probability": 0},
            ],
        }
        (self.store.lore_dir / "gate_lore.json").write_text(json.dumps(lb, ensure_ascii=False), encoding="utf-8")
        sess = self.store.start_session("su_xingci", session_id="gate_lore_sess")
        sess["lorebook_ids"] = ["gate_lore"]
        self.store.save_session(sess)

        prep_def = self.store.prepare_turn("今天天气不错", session_id=sess["id"])
        skeys = {e["entry_key"] for e in prep_def["static_lore"]}
        self.assertIn("gate_lore:c1", skeys)
        self.assertNotIn("gate_lore:k1", skeys)
        self.assertNotIn("gate_lore:d1", skeys)
        self.assertNotIn("gate_lore:p0", skeys)

        # Even with preload_all_lore=True, delay > floor & probability=0 MUST stay blocked
        sess["preload_all_lore"] = True
        self.store.save_session(sess)
        prep_all = self.store.prepare_turn("今天天气不错", session_id=sess["id"])
        skeys_all = {e["entry_key"] for e in prep_all["static_lore"]}
        self.assertIn("gate_lore:c1", skeys_all)
        self.assertIn("gate_lore:k1", skeys_all)
        self.assertNotIn("gate_lore:d1", skeys_all)
        self.assertNotIn("gate_lore:p0", skeys_all)

        # 2) Repeated Swipe MUST NOT stack affection_delta and MUST update parent user api_content
        self.store.commit_turn(
            user_input="送她一杯热拿铁",
            assistant_reply="版本一回复",
            state_patch={"affection_delta": 5},
            session_id=sess["id"],
            user_api_content="OLD_API_CTX",
        )
        s_after_1 = self.store.get_session(session_id=sess["id"])
        aff_after_1 = self.store.current_head(s_after_1)["state"]["affection"]

        self.store.commit_turn(
            user_input="送她一杯热拿铁",
            assistant_reply="版本二回复",
            state_patch={"affection_delta": 5},
            session_id=sess["id"],
            as_swipe=True,
            user_api_content="NEW_SWIPE_API_CTX",
        )
        s_after_sw = self.store.get_session(session_id=sess["id"])
        head_sw = self.store.current_head(s_after_sw)
        self.assertEqual(head_sw["state"]["affection"], aff_after_1)
        parent_u = s_after_sw["nodes"][head_sw["parent"]]
        self.assertEqual(parent_u["api_content"], "NEW_SWIPE_API_CTX")

        # 3) Deleted built-in directive must NOT resurrect; user-edited directive content must NOT be overwritten
        def_path = self.store.data_dir / "directives.default.json"
        def_path.write_text(
            json.dumps(
                [
                    {"id": "d_del", "title": "将被删除", "content": "原内容", "scope": "global", "enabled": True, "order": 1, "updated_at": "2026-01-01T00:00:00"},
                    {"id": "d_edit", "title": "将被手改", "content": "原内容", "scope": "global", "enabled": True, "order": 2, "updated_at": "2026-01-01T00:00:00"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.store.directives_path.unlink(missing_ok=True)
        store_r1 = TavernStore(self.sb)
        self.assertTrue(store_r1.delete_directive("d_del"))
        store_r1.upsert_directive(title="用户定制", content="用户手写正文", dir_id="d_edit")

        # Bump default updated_at and re-init store
        def_path.write_text(
            json.dumps(
                [
                    {"id": "d_del", "title": "新版", "content": "新版内容", "scope": "global", "enabled": True, "order": 1, "updated_at": "2026-12-31T00:00:00"},
                    {"id": "d_edit", "title": "新版", "content": "新版内容", "scope": "global", "enabled": True, "order": 2, "updated_at": "2026-12-31T00:00:00"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        store_r2 = TavernStore(self.sb)
        dirs_r2 = {d["id"]: d for d in store_r2.list_directives()}
        self.assertNotIn("d_del", dirs_r2)
        self.assertEqual(dirs_r2["d_edit"]["content"], "用户手写正文")

        # 4) Cross-chapter balanced grounding quota must NOT let Ch.1 starve Ch.2 & Ch.3
        long_ch1 = ("第一章开场" + "甲乙丙丁戊己庚辛" * 160)
        long_ch2 = ("第二章中段" + "子丑寅卯辰巳午未" * 160)
        long_ch3 = ("第三章高潮" + "天地玄黄宇宙洪荒" * 160)
        novel_txt = f"第一章 序幕\n{long_ch1}\n\n第二章 推进\n{long_ch2}\n\n第三章 高潮\n{long_ch3}\n"
        nw = NovelWorkshop(self.sb)
        man = nw.import_novel_bytes("quota_test.txt", novel_txt.encode("utf-8"))
        res_g = retrieve_chapter_excerpts(self.sb, man["id"], 1, 3, "高潮", budget_chars=1200, prefer_full=False)
        self.assertIsNotNone(res_g)
        covered_chs = {ex["chapter"] for ex in res_g["excerpts"]}
        self.assertEqual(covered_chs, {1, 2, 3})

        # 5) Distill calibration preserves precise chapter range from title when act id is empty
        calibrated = _calibrate_act_chapter_ranges(
            [
                {"id": "", "title": "第1-3章 · 破局开端", "goal": "开端"},
                {"id": "ch04_10", "title": "第4-10章 · 发展", "goal": "发展"},
            ],
            start_ch=1,
            end_ch=20,
        )
        self.assertEqual(calibrated[0]["id"], "ch01_03")
        self.assertEqual(calibrated[1]["id"], "ch04_10")

    def test_dynamic_lore_window_dedup_in_precise_mode(self) -> None:
        from core.llm_api import build_chat_messages

        lb = {
            "id": "lb_dedup_test",
            "name": "窗口去重测试世界书",
            "entries": [
                {
                    "uid": 1,
                    "comment": "常驻底色",
                    "keys": [],
                    "constant": True,
                    "enabled": True,
                    "content": "这是常驻世界观说明。",
                    "priority": 100,
                },
                {
                    "uid": 2,
                    "comment": "龙脉秘闻",
                    "keys": ["龙脉"],
                    "constant": False,
                    "enabled": True,
                    "sticky": 4,
                    "content": "龙脉深藏于北境冰川之下，每隔百年潮汐涌动一次。" * 6,
                    "priority": 90,
                },
                {
                    "uid": 3,
                    "comment": "星塔暗门",
                    "keys": ["星塔暗门"],
                    "constant": False,
                    "enabled": True,
                    "sticky": 3,
                    "content": "星塔三层书架后藏有一道仅在月食开启的青铜暗门。",
                    "priority": 80,
                },
            ],
        }
        (self.store.data_dir / "lorebooks" / "lb_dedup_test.json").write_text(
            json.dumps(lb, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        cfg = self.store.get_config()
        cfg["preload_all_lore"] = False
        self.store.save_config(cfg)
        sess = self.store.start_session(
            char_id="su_xingci",
            lorebook_ids=["lb_dedup_test"],
            session_id="dedup_precise_sess",
        )

        # Turn 1 triggers "龙脉秘闻"
        p1 = self.store.prepare_turn("我们去调查龙脉的异动吧。", session_id=sess["id"], recent_turns=16)
        self.assertFalse(p1.get("preload_all_lore"))
        sp1, m1 = build_chat_messages(p1, "我们去调查龙脉的异动吧。", enable_meta_sync=True)
        self.assertIn("- [龙脉秘闻] ", m1[-1]["content"])
        self.assertNotIn("- [星塔暗门] ", m1[-1]["content"])

        raw_a1 = '苏星辞展开地图指向北境。\n<tavern_meta>{"choices":["A. 前往冰川","B. 查资料","C. 休整"]}</tavern_meta>'
        self.store.commit_turn(
            user_input="我们去调查龙脉的异动吧。",
            assistant_reply="苏星辞展开地图指向北境。",
            session_id=sess["id"],
            prep=p1,
            user_api_content=m1[-1]["content"],
            assistant_api_content=raw_a1,
        )

        # Turn 2: "龙脉秘闻" is still sticky/re-matched in prep["triggered_lore"], while "星塔暗门" newly triggers
        p2 = self.store.prepare_turn("先去确认星塔暗门的机关。", session_id=sess["id"], recent_turns=16)
        trig_comments = {e["comment"] for e in (p2.get("triggered_lore") or [])}
        self.assertIn("龙脉秘闻", trig_comments)
        self.assertIn("星塔暗门", trig_comments)

        sp2, m2 = build_chat_messages(p2, "先去确认星塔暗门的机关。", enable_meta_sync=True)
        self.assertEqual(sp1, sp2)
        self.assertEqual(m2[: len(m1)], m1)
        # Turn 2 <turn_context> MUST deduplicate already-injected "龙脉秘闻", while still injecting new "星塔暗门"
        self.assertNotIn("- [龙脉秘闻] ", m2[-1]["content"])
        self.assertIn("- [星塔暗门] ", m2[-1]["content"])

        # Turn 3: neither is new -> no duplicate lore section at all
        raw_a2 = '我们在书架后摸到了青铜锁孔。\n<tavern_meta>{"choices":["A. 转动","B. 观察","C. 撤退"]}</tavern_meta>'
        self.store.commit_turn(
            user_input="先去确认星塔暗门的机关。",
            assistant_reply="我们在书架后摸到了青铜锁孔。",
            session_id=sess["id"],
            prep=p2,
            user_api_content=m2[-1]["content"],
            assistant_api_content=raw_a2,
        )
        p3 = self.store.prepare_turn("我凑近观察锁孔上的星纹。", session_id=sess["id"], recent_turns=16)
        _, m3 = build_chat_messages(p3, "我凑近观察锁孔上的星纹。", enable_meta_sync=True)
        self.assertNotIn("- [龙脉秘闻] ", m3[-1]["content"])
        self.assertNotIn("- [星塔暗门] ", m3[-1]["content"])
        self.assertNotIn("本轮命中的世界书词条", m3[-1]["content"])

    def test_community_trial_profile_zero_key_and_client_header(self) -> None:
        import os
        from unittest import mock
        from core.llm_api import (
            COMMUNITY_TRIAL_PROFILE_ID,
            LLMApiManager,
            is_community_trial_profile,
            stream_llm_events,
        )

        # 1. Env override injects trial profile automatically for fresh users
        with mock.patch.dict(os.environ, {"AGY_TRIAL_BASE_URL": "https://trial.example.workers.dev/v1"}):
            mgr = LLMApiManager(self.store)
            pub = mgr.get_public_config()
            self.assertTrue(pub["trial_proxy_configured"])
            self.assertEqual(pub["active_profile"], COMMUNITY_TRIAL_PROFILE_ID)
            trial_p = next(p for p in pub["profiles"] if p["id"] == COMMUNITY_TRIAL_PROFILE_ID)
            self.assertTrue(trial_p["is_trial"])
            self.assertTrue(trial_p["has_key"])

        # 2. Local mock Worker verifies X-AGY-Client header & max_tokens <= 2048 clamp
        captured: dict = {}

        class _MockWorkerHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                captured["client_hdr"] = self.headers.get("X-AGY-Client")
                captured["auth_hdr"] = self.headers.get("Authorization")
                captured["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"OK_TRIAL"}}]}\n\n')
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, format: str, *args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockWorkerHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            mgr2 = LLMApiManager(self.store)
            pub2 = mgr2.save_profile(
                {
                    "id": COMMUNITY_TRIAL_PROFILE_ID,
                    "name": "公益体验线",
                    "provider": "openai_compat",
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "api_key": "",
                    "model": "agy-free-trial",
                    "max_tokens": 8192,
                    "is_trial": True,
                },
                activate=True,
            )
            prof = mgr2.get_active_profile()
            self.assertTrue(is_community_trial_profile(prof))
            self.assertTrue(any(p["id"] == COMMUNITY_TRIAL_PROFILE_ID and p["is_trial"] for p in pub2["profiles"]))
            chunks = [v for k, v in stream_llm_events(prof, "sys", [{"role": "user", "content": "hi"}]) if k == "content"]
            self.assertEqual("".join(chunks), "OK_TRIAL")
            self.assertTrue(str(captured.get("client_hdr") or "").startswith("AGY-Tavern"))
            self.assertLessEqual(int(captured["body"]["max_tokens"]), 2048)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
