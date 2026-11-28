"""End-to-end sandboxed tests for Direct LLM API Mode (Mock OpenAI SSE, Gemini/Anthropic parsers, Meta sync, Swipe)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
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
        self.assertEqual(pub0["engine_mode"], "antigravity")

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
        # Author note inserted at depth=1 (previous assistant turn), not breaking system_prompt
        self.assertIn("节奏放慢", msgs1[-2]["content"])

        # Security P1-3: /api/llm/test without profile id MUST NOT send active profile's secret key to a new URL
        received_auth: list[str | None] = []

        class _AuthSpyHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
