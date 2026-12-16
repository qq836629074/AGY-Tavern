"""Unit & integration tests for direct `agy` CLI bridge and LAN/Tailscale companion manager."""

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

from core.agy_cli import (
    AgyCliManager,
    _parse_models_tsv,
    _parse_usage_tsv,
    build_agy_cli_prompt,
    stream_agy_cli_events,
)
from core.companion import CompanionManager, is_allowed_companion_host
from core.session import TavernStore


class TestAgyCliAndCompanion(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.store = TavernStore(self.root)
        self.mgr = AgyCliManager(self.store)

    def tearDown(self) -> None:
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_parse_models_and_usage_tsv(self) -> None:
        models_raw = (
            "Fetching available models...\n"
            "gemini-4-hydrogen-medium\tGemini 4 Hydrogen (Medium)\n"
            "claude-sonnet-5-5-high\tClaude Sonnet 5.5 (High)\n"
            "gemini-4-hydrogen-medium\tDuplicate Ignored\n"
        )
        models = _parse_models_tsv(models_raw)
        self.assertEqual(len(models), 2)
        self.assertEqual(models[0]["id"], "gemini-4-hydrogen-medium")
        self.assertEqual(models[0]["group"], "Gemini 4 Hydrogen")
        self.assertEqual(models[1]["group"], "Claude Sonnet")

        usage_raw = (
            "Gemini Models\tWeekly Limit Remaining\t72%\t2026-12-20T02:35:18Z\n"
            "Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n"
        )
        usage = _parse_usage_tsv(usage_raw)
        self.assertEqual(len(usage), 2)
        self.assertEqual(usage[0]["remaining_pct"], 72)
        self.assertEqual(usage[0]["reset_at"], "2026-12-20T02:35:18Z")
        self.assertEqual(usage[1]["remaining_pct"], 100)

    def test_settings_and_thread_lifecycle(self) -> None:
        cfg = self.mgr.update_settings({
            "direct_mode": True,
            "model": "gemini-4-hydrogen-high",
            "effort": "high",
            "context_turns": 20,
        })
        self.assertEqual(cfg["model"], "gemini-4-hydrogen-high")
        self.assertEqual(cfg["effort"], "high")
        self.assertEqual(cfg["context_turns"], 20)

        with self.assertRaises(ValueError):
            self.mgr.update_settings({"effort": "invalid_level"})

        self.mgr.save_thread(
            "sess_1",
            "main",
            conv_id="conv-abc-123",
            last_node_id="node_465",
            floor=465,
            model="gemini-4-hydrogen-high",
            effort="high",
            turns=3,
        )
        rec = self.mgr.get_thread("sess_1", "main")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec["conv_id"], "conv-abc-123")
        self.assertEqual(rec["last_node_id"], "node_465")

        res = self.mgr.reset_thread("sess_1", "main")
        self.assertTrue(res["cleared"])
        self.assertIsNone(self.mgr.get_thread("sess_1", "main"))

    def test_build_prompt_seed_vs_resume(self) -> None:
        msgs = [
            {"role": "user", "content": "上一轮行动"},
            {"role": "assistant", "content": "上一轮剧情正文"},
            {"role": "user", "content": "本轮最新行动与动态状态"},
        ]
        seed = build_agy_cli_prompt(
            system_prompt="角色设定：林晚香",
            messages=msgs,
            resume_thread=False,
            enable_meta_sync=True,
        )
        self.assertIn("角色设定：林晚香", seed)
        self.assertIn("上一轮剧情正文", seed)
        self.assertIn("本轮最新行动与动态状态", seed)
        self.assertIn("严禁调用任何本地文件", seed)

        resumed = build_agy_cli_prompt(
            system_prompt="角色设定：林晚香",
            messages=msgs,
            resume_thread=True,
            enable_meta_sync=True,
        )
        self.assertNotIn("角色设定：林晚香", resumed)
        self.assertNotIn("上一轮剧情正文", resumed)
        self.assertIn("本轮最新行动与动态状态", resumed)
        self.assertIn("<tavern_meta>", resumed)

    def test_stream_agy_cli_events_mocked_ndjson(self) -> None:
        fake_bin = self.root / "fake_agy.exe"
        fake_bin.write_text("stub", encoding="utf-8")

        ndjson_lines = [
            json.dumps({"event": "init", "conversation_id": "cid-999", "init": {"model": "gemini-4-hydrogen-medium"}}),
            json.dumps({
                "event": "step_update",
                "step_update": {
                    "conversation_id": "cid-999",
                    "step_type": "agent_response",
                    "thinking_delta": "先构思一下场景",
                    "text_delta": "夜风拂过窗帘。",
                },
            }),
            json.dumps({
                "event": "result",
                "result": {
                    "conversation_id": "cid-999",
                    "status": "SUCCESS",
                    "response": "夜风拂过窗帘。\n<tavern_meta>{\"choices\":[\"A. 1\",\"B. 2\",\"C. 3\"]}</tavern_meta>",
                    "usage": {
                        "input_tokens": 2000,
                        "cache_read_tokens": 10000,
                        "output_tokens": 120,
                        "thinking_tokens": 45,
                        "total_tokens": 12120,
                    },
                },
            }),
        ]

        class _FakeProc:
            def __init__(self) -> None:
                self.stdin = mock.MagicMock()
                self.stdout = iter([(ln + "\n").encode("utf-8") for ln in ndjson_lines])
                self.stderr = iter([])
                self.returncode = 0

            def wait(self, timeout: int | None = None) -> int:
                return 0

            def poll(self) -> int:
                return 0

            def terminate(self) -> None:
                pass

            def kill(self) -> None:
                pass

        # Provide readline() on stdout iterator
        class _FakeStream:
            def __init__(self, items: list[bytes]) -> None:
                self._items = list(items)
                self._idx = 0

            def readline(self) -> bytes:
                if self._idx >= len(self._items):
                    return b""
                out = self._items[self._idx]
                self._idx += 1
                return out

            def __iter__(self):
                return iter(self._items)

        fake_proc = _FakeProc()
        fake_proc.stdout = _FakeStream([(ln + "\n").encode("utf-8") for ln in ndjson_lines])

        usage_out: dict = {}
        meta_out: dict = {}
        with mock.patch("core.agy_cli.subprocess.Popen", return_value=fake_proc) as popen_mock:
            events = list(
                stream_agy_cli_events(
                    bin_path=str(fake_bin),
                    prompt_text="你好",
                    model="gemini-4-hydrogen-medium",
                    effort="high",
                    conversation_id="",
                    usage_out=usage_out,
                    meta_out=meta_out,
                )
            )
            called_cmd = popen_mock.call_args[0][0]
            self.assertIn("--effort", called_cmd)
            self.assertIn("high", called_cmd)
            self.assertIn("--input-format", called_cmd)
            self.assertIn("text", called_cmd)

        self.assertEqual(meta_out["conversation_id"], "cid-999")
        self.assertEqual(events[0], ("thinking", "先构思一下场景"))
        combined_text = "".join(d for k, d in events if k == "text")
        self.assertIn("夜风拂过窗帘。", combined_text)
        self.assertIn("<tavern_meta>", combined_text)
        self.assertEqual(usage_out["prompt_tokens"], 12000)
        self.assertEqual(usage_out["cached_tokens"], 10000)
        self.assertEqual(usage_out["thinking_tokens"], 45)

    def test_companion_host_allowlist_and_hot_toggle(self) -> None:
        self.assertTrue(is_allowed_companion_host("127.0.0.1"))
        self.assertTrue(is_allowed_companion_host("192.168.1.25"))
        self.assertTrue(is_allowed_companion_host("10.0.0.8"))
        self.assertTrue(is_allowed_companion_host("172.16.5.2"))
        self.assertTrue(is_allowed_companion_host("100.100.10.2"))  # Tailscale CGNAT
        self.assertFalse(is_allowed_companion_host("198.18.0.1"))   # Clash/Mihomo TUN virtual range
        self.assertFalse(is_allowed_companion_host("8.8.8.8"))
        self.assertFalse(is_allowed_companion_host("evil.example.com"))

        from http.server import BaseHTTPRequestHandler

        class _NoopHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

        cm = CompanionManager()
        cm.configure_main(host="127.0.0.1", port=18800, handler_cls=_NoopHandler, lan_mode=False)
        self.assertFalse(cm.enabled)

        st = cm.enable(preferred_port=18801)
        try:
            self.assertTrue(st["enabled"])
            self.assertGreater(st["port"], 0)
            pin1 = st["pin"]
            self.assertEqual(len(pin1), 6)
            self.assertTrue(cm.verify_pin(pin1))
            self.assertFalse(cm.verify_pin("000000"))

            tok1 = cm.auth_token
            self.assertTrue(cm.verify_cookie_token(tok1))

            pair_code = cm.issue_pair_code()
            self.assertTrue(cm.verify_pair_code(pair_code))
            self.assertFalse(cm.verify_pair_code("wrong_code"))

            st2 = cm.rotate_pin("654321")
            self.assertEqual(st2["pin"], "654321")
            self.assertFalse(cm.verify_cookie_token(tok1))
            self.assertTrue(cm.verify_pin("654321"))
        finally:
            st_off = cm.disable()
            self.assertFalse(st_off["enabled"])

    def test_agy_cli_head_node_branch_sync_and_arg_hardening(self) -> None:
        from core.agy_cli import find_agy_binary
        from core.tavern_agent import run_tavern_agent_stream

        mgr = AgyCliManager(self.store)

        # P1 #12: reject leading '-' model / conv_id and non-agy custom_bin_path
        with self.assertRaises(ValueError):
            mgr.update_settings({"model": "--evil-flag"})
        with self.assertRaises(ValueError):
            mgr.update_settings({"custom_bin_path": "C:\\Windows\\System32\\cmd.exe"}, allow_bin_path=True)
        evil_bin = self.root / "not_agy.exe"
        evil_bin.write_text("stub", encoding="utf-8")
        with mock.patch("core.agy_cli.shutil.which", return_value=None):
            res_bin = find_agy_binary(str(evil_bin))
            self.assertNotEqual(res_bin, str(evil_bin))

        good_bin = self.root / "agy.exe"
        good_bin.write_text("stub", encoding="utf-8")
        with self.assertRaises(ValueError):
            list(stream_agy_cli_events(bin_path=str(good_bin), prompt_text="hi", model="-x"))
        with self.assertRaises(ValueError):
            list(stream_agy_cli_events(bin_path=str(good_bin), prompt_text="hi", conversation_id="--bad"))

        # P0 #2: session branches[active_branch] head node drives synced=True thread resumption
        from core.models import normalize_character_card

        self.store._write_json(
            self.store.chars_dir / "demo_amiya.json",
            normalize_character_card(
                {"name": "阿米娅", "description": "罗德岛领袖", "first_mes": "博士，早上好。"},
                card_id="demo_amiya",
            ),
        )
        sess = self.store.start_session(char_id="demo_amiya")
        commit_res = self.store.commit_turn(
            user_input="你好阿米娅",
            assistant_reply="博士，欢迎回来。",
            session_id=sess["id"],
        )
        updated_sess = self.store.get_session(session_id=sess["id"])
        br = str(updated_sess.get("active_branch") or "main")
        head_id = str(commit_res.get("node_id") or (updated_sess.get("branches") or {}).get(br) or "")
        self.assertTrue(head_id)
        self.assertEqual(head_id, (updated_sess.get("branches") or {}).get(br))

        mgr.save_thread(sess["id"], br, conv_id="cid-sync-1", last_node_id=head_id, floor=2, model="gemini-4-hydrogen-medium", effort="", turns=1)
        with mock.patch.object(mgr, "get_status", return_value={"installed": True, "logged_in": True, "version": "1.5", "account": "a@b", "error": ""}):
            pub = mgr.get_public_payload(active_session=updated_sess, include_models=False)
        self.assertIsNotNone(pub["active_thread"])
        self.assertTrue(pub["active_thread"]["synced"])

        # Antigravity Copilot stream_fn integration: runs Tavern agent tools through injected CLI stream
        calls = {"n": 0}

        def _fake_agy_stream(_prof, _sys, _msgs):
            calls["n"] += 1
            if calls["n"] == 1:
                yield ("thinking", "检查概览")
                yield ("content", '<agent_action>{"tool":"get_overview","args":{}}</agent_action>')
            else:
                yield ("content", "已通过反重力直连帮你检查完酒馆概览！")

        evs = list(
            run_tavern_agent_stream(
                store=self.store,
                profile={"id": "agy_cli", "model": "gemini-4-hydrogen-medium"},
                history=[],
                user_message="帮我看看酒馆概览",
                max_steps=4,
                stream_fn=_fake_agy_stream,
            )
        )
        self.assertTrue(any(e.get("type") == "tool_result" and e.get("tool") == "get_overview" and e.get("ok") for e in evs))
        done_ev = next(e for e in evs if e.get("type") == "done")
        self.assertIn("反重力直连", done_ev["reply"])

    def test_v070_security_guards_and_sandbox_vision(self) -> None:
        import base64
        import ipaddress
        import socket
        import time as _time
        import web_ui
        from core.image_sources import _is_blocked_ip, _validate_public_http_url, save_image_sources

        # 1. CGNAT 100.64.0.0/10 blocked; FakeIP allowed ONLY with allow_dns_fakeip=True
        self.assertTrue(_is_blocked_ip(ipaddress.ip_address("100.64.0.1"), allow_dns_fakeip=False))
        self.assertTrue(_is_blocked_ip(ipaddress.ip_address("100.64.0.1"), allow_dns_fakeip=True))
        self.assertTrue(_is_blocked_ip(ipaddress.ip_address("198.18.0.5"), allow_dns_fakeip=False))
        self.assertFalse(_is_blocked_ip(ipaddress.ip_address("198.18.0.5"), allow_dns_fakeip=True))
        self.assertFalse(_is_blocked_ip(ipaddress.ip_address("fc00::1234"), allow_dns_fakeip=True))

        # 2. save_image_sources uses static validation (works offline even when DNS raises gaierror)
        with mock.patch("core.image_sources.socket.getaddrinfo", side_effect=socket.gaierror("offline")):
            saved = save_image_sources(
                self.store,
                [
                    {
                        "id": "custom_offline_ok",
                        "name": "Offline Test Source",
                        "type": "custom_json",
                        "base_url": "https://example.org/api?q={query}",
                        "test_url": "https://example.org/ping",
                        "enabled": True,
                    }
                ],
            )
            self.assertTrue(any(s["id"] == "custom_offline_ok" for s in saved))
            # Live DNS check still fails closed
            with self.assertRaises(ValueError):
                _validate_public_http_url("https://example.org/api")
            # Static check still blocks literal CGNAT / private IP
            with self.assertRaises(ValueError):
                save_image_sources(
                    self.store,
                    [{"id": "bad_cgnat", "name": "Bad", "type": "custom_json", "base_url": "http://100.64.0.2/api"}],
                )

        # 3. Non-loopback CLI auth enforced regardless of LAN_MODE_ENABLED + allow_lan_cli exposed
        mgr = AgyCliManager(self.store)
        with mock.patch.object(mgr, "get_status", return_value={"installed": True, "logged_in": True, "version": "1.5", "account": "a@b", "error": ""}):
            pub0 = mgr.get_public_payload(include_models=False)
        self.assertIn("allow_lan_cli", pub0)
        self.assertFalse(pub0["allow_lan_cli"])

        fake_handler = object.__new__(web_ui.TavernRequestHandler)
        fake_handler.client_address = ("192.168.1.88", 55000)
        orig_lan_mode = web_ui.LAN_MODE_ENABLED
        try:
            web_ui.LAN_MODE_ENABLED = False
            self.assertFalse(fake_handler._is_agy_cli_allowed_for_client(mgr))
            mgr.update_settings({"allow_lan_cli": True}, allow_bin_path=True)
            self.assertTrue(fake_handler._is_agy_cli_allowed_for_client(mgr))
        finally:
            web_ui.LAN_MODE_ENABLED = orig_lan_mode

        # 4. LAN auth rate-limit clears counter once 180s lockout expires
        ip_k = "192.168.99.201"
        web_ui._lan_auth_clear_failure(ip_k)
        try:
            for _ in range(web_ui._LAN_AUTH_MAX_ATTEMPTS - 1):
                self.assertEqual(web_ui._lan_auth_record_failure(ip_k), 0)
            self.assertGreater(web_ui._lan_auth_record_failure(ip_k), 0)
            self.assertGreater(web_ui._lan_auth_check_rate_limit(ip_k), 0)
            # Simulate lockout expiry
            with web_ui._LAN_AUTH_FAIL_LOCK:
                web_ui._LAN_AUTH_FAILS[ip_k]["locked_until"] = _time.monotonic() - 1.0
            self.assertEqual(web_ui._lan_auth_check_rate_limit(ip_k), 0)
            # First failure after expiry should NOT immediately re-lock
            self.assertEqual(web_ui._lan_auth_record_failure(ip_k), 0)
        finally:
            web_ui._lan_auth_clear_failure(ip_k)

        # 5. Copilot CLI sandbox image staging + cleanup + resilient max_steps
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        b64_png = base64.b64encode(tiny_png).decode("ascii")
        observed: dict = {}

        def _spy_stream_agy(**kwargs):
            cwd_p = Path(kwargs["cwd"])
            observed["cwd"] = cwd_p
            observed["prompt"] = kwargs["prompt_text"]
            observed["files_during"] = sorted(p.name for p in cwd_p.iterdir()) if cwd_p.exists() else []
            yield ("text", "已看清你上传的图片内容！")

        h = object.__new__(web_ui.TavernRequestHandler)
        h.store = self.store
        sent_events: list[dict] = []
        h._begin_sse_response = lambda: None
        h._send_sse_event = lambda ev: sent_events.append(ev)

        fake_agy_bin = self.root / "agy.exe"
        fake_agy_bin.write_text("stub", encoding="utf-8")
        with mock.patch("web_ui.find_agy_binary", return_value=str(fake_agy_bin)), mock.patch(
            "web_ui.stream_agy_cli_events", side_effect=_spy_stream_agy
        ):
            h._handle_agy_cli_agent_stream(
                {
                    "message": "帮我看下这张图",
                    "max_steps": "not_an_int",
                    "attachments": [{"kind": "image", "name": "test.png", "mime": "image/png", "data": b64_png}],
                }
            )

        self.assertEqual(observed.get("files_during"), ["upload_01.png"])
        self.assertIn("read_file", observed.get("prompt", ""))
        self.assertIn("upload_01.png", observed.get("prompt", ""))
        self.assertFalse(observed["cwd"].exists())  # Temporary image sandbox cleaned up
        self.assertTrue(any(e.get("type") == "done" and "已看清" in str(e.get("reply", "")) for e in sent_events))

    def test_copilot_stream_prose_action_tag_no_truncation(self):
        from core.tavern_agent import _extract_actions_with_errors, _stream_filtered_step, sanitize_copilot_text

        def _run_chunks(chunks):
            deltas = []
            res = ("", "")
            def _fake_stream(_prof, _sys, _msgs):
                for c in chunks:
                    yield ("text", c)
            for tag, payload in _stream_filtered_step({}, "", [], 1, stream_fn=_fake_stream):
                if tag == "event" and payload.get("type") == "delta":
                    deltas.append(payload.get("text", ""))
                elif tag == "result":
                    res = payload
            return "".join(deltas), res

        # 1. Inline-code `<agent_action>` in normal prose must NOT truncate trailing reply or raise parse_errors
        prose1 = "角色卡、剧本、世界书、导演规则还有全套 `<agent_action>` 工具标签都能用，随时可以点单开局！"
        streamed1, (raw1, clean1) = _run_chunks([prose1[i : i + 5] for i in range(0, len(prose1), 5)])
        self.assertIn("工具标签都能用", streamed1)
        self.assertIn("随时可以点单开局", clean1)
        acts1, errs1 = _extract_actions_with_errors(raw1)
        self.assertEqual(acts1, [])
        self.assertEqual(errs1, [])

        # 2. Unquoted prose mentioning <agent_action> followed by Chinese text must NOT truncate
        prose2 = "系统内置的 <agent_action> 工具调用协议很丝滑，后面这段彩虹屁不会被吞掉！"
        streamed2, (raw2, clean2) = _run_chunks([prose2[i : i + 4] for i in range(0, len(prose2), 4)])
        self.assertIn("不会被吞掉", streamed2)
        self.assertIn("不会被吞掉", clean2)
        acts2, errs2 = _extract_actions_with_errors(raw2)
        self.assertEqual(acts2, [])
        self.assertEqual(errs2, [])

        # 3. Real JSON tool call <agent_action>{...}</agent_action> is still hidden and parsed
        real_tool = '先帮主人查一下~<agent_action>{"tool":"get_overview","args":{}}</agent_action>查好啦！'
        streamed3, (raw3, clean3) = _run_chunks([real_tool[i : i + 6] for i in range(0, len(real_tool), 6)])
        self.assertEqual(streamed3, "先帮主人查一下~查好啦！")
        self.assertEqual(clean3, "先帮主人查一下~查好啦！")
        acts3, errs3 = _extract_actions_with_errors(raw3)
        self.assertEqual(len(acts3), 1)
        self.assertEqual(acts3[0]["tool"], "get_overview")
        self.assertEqual(errs3, [])

        # 4. Unclosed real JSON tool call is still hidden and recovered
        unclosed = '正在执行：<agent_action>{"tool":"get_overview","args":{}}'
        streamed4, (raw4, clean4) = _run_chunks([unclosed[i : i + 7] for i in range(0, len(unclosed), 7)])
        self.assertEqual(streamed4, "正在执行：")
        acts4, errs4 = _extract_actions_with_errors(raw4)
        self.assertEqual(len(acts4), 1)
        self.assertEqual(acts4[0]["tool"], "get_overview")
        self.assertEqual(errs4, [])
        self.assertEqual(sanitize_copilot_text("例子：`<agent_action>` 很好用"), "例子：`<agent_action>` 很好用")

        # 5. Regression P1 #6: closing </agent_action> split right across the confirmation chunk boundary
        split_chunks = [
            "开场白~<agent_action>",
            '{"tool":"get_overview","args":{}}</agent_',
            "action>后续正文完整保留！",
        ]
        streamed5, (raw5, clean5) = _run_chunks(split_chunks)
        self.assertEqual(streamed5, "开场白~后续正文完整保留！")
        self.assertEqual(clean5, "开场白~后续正文完整保留！")
        acts5, errs5 = _extract_actions_with_errors(raw5)
        self.assertEqual(len(acts5), 1)
        self.assertEqual(errs5, [])

    def test_agy_cli_save_disk_cache_concurrent_atomic(self) -> None:
        import threading
        from core.agy_cli import AgyCliManager

        mgr = AgyCliManager(self.store)
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                for step in range(8):
                    mgr._save_disk_cache(
                        bin_path="/fake/agy",
                        status={"installed": True, "logged_in": True, "version": f"1.{idx}.{step}"},
                        models=[{"id": f"m-{idx}-{step}", "label": "M"}],
                    )
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])
        loaded = mgr._load_disk_cache()
        self.assertEqual(loaded.get("bin"), "/fake/agy")
        self.assertTrue(loaded.get("status", {}).get("installed"))


if __name__ == "__main__":
    unittest.main()
