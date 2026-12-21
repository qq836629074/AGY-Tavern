from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

from core import legado_js_runtime, legado_net, tts_edge
from core.legado_engine import LegadoEngine
from core.legado_net import FetchResult
from routes import reader_tools


class TestV080PerfAndTts(unittest.TestCase):
    def test_edge_voices_expanded(self) -> None:
        voices = tts_edge.list_voices()
        self.assertGreaterEqual(len(voices), 28)
        names = {v["name"] for v in voices}
        self.assertIn("zh-CN-XiaoxiaoNeural", names)
        self.assertIn("zh-CN-XiaomoNeural", names)
        self.assertIn("zh-CN-sichuan-YunxiNeural", names)
        for v in voices:
            for k in ("name", "short_name", "label", "locale", "gender", "style"):
                self.assertTrue(v.get(k), f"missing field {k} in {v}")

    def test_fetch_url_retries_on_transient_reset(self) -> None:
        calls = {"n": 0}

        class _FakeHeaders(dict):
            def get_all(self, key, failobj=None):
                val = self.get(key)
                if val is None:
                    return [] if failobj is None else failobj
                return [val] if isinstance(val, str) else list(val)

        class _FakeResp:
            status = 200
            headers = _FakeHeaders({"Content-Type": "text/html; charset=utf-8"})

            def __init__(self):
                self._buf = [b"<html><body>ok</body></html>", b""]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return "https://example.com/book/1"

            def getcode(self):
                return 200

            def read(self, n=-1):
                return self._buf.pop(0) if self._buf else b""

        class _FakeOpener:
            def open(self, req, timeout=15.0):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise ConnectionResetError("transient reset")
                return _FakeResp()

        with mock.patch.object(legado_net, "validate_public_url", side_effect=lambda u, **kw: u), \
             mock.patch.object(legado_net.urllib.request, "build_opener", return_value=_FakeOpener()), \
             mock.patch.object(legado_net.time, "sleep", return_value=None):
            res = legado_net.fetch_url("https://example.com/book/1", timeout=5.0)
            self.assertEqual(res.status, 200)
            self.assertEqual(calls["n"], 2)
            self.assertIn("ok", res.text)

    def test_get_toc_reuses_book_info_response_without_refetch(self) -> None:
        engine = LegadoEngine(db=None)
        source = {
            "bookSourceUrl": "https://book.example.com",
            "bookSourceName": "TestSource",
            "ruleBookInfo": {
                "name": "h1@text",
                "author": ".author@text",
            },
            "ruleToc": {
                "chapterList": "ul.chs li a",
                "chapterName": "text",
                "chapterUrl": "href",
            },
        }
        html_doc = (
            "<html><body><h1>星海奇缘</h1><span class='author'>猫猫</span>"
            "<ul class='chs'><li><a href='/c1'>第一章 初遇</a></li><li><a href='/c2'>第二章 重逢</a></li></ul>"
            "</body></html>"
        )
        fake_res = FetchResult(
            url="https://book.example.com/b/1",
            status=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            raw_bytes=html_doc.encode("utf-8"),
            text=html_doc,
            encoding="utf-8",
        )
        fetch_calls = {"n": 0}

        def _fake_fetch(*args, **kwargs):
            fetch_calls["n"] += 1
            return fake_res

        with mock.patch.object(engine, "_fetch", side_effect=_fake_fetch):
            info = engine.get_book_info(source, "https://book.example.com/b/1")
            chs = engine.get_toc(source, info["tocUrl"], book_ctx=info, max_pages=5)
        self.assertEqual(fetch_calls["n"], 1)
        self.assertEqual(len(chs), 2)
        self.assertEqual(chs[0]["title"], "第一章 初遇")

    def test_android_webview_js_handler_fallback(self) -> None:
        rt = legado_js_runtime.LegadoJsRuntime(timeout_ms=500)

        def _fake_android_js(wrapped: str, timeout_sec: float = 4.0):
            inner = json.dumps({"ok": True, "value": "https://m.example.com/toc/42", "stateVars": {"k": "v"}})
            return {"ok": True, "raw": json.dumps(inner)}

        legado_js_runtime.register_android_js_handler(_fake_android_js)
        try:
            with mock.patch.object(legado_js_runtime, "quickjs", None), \
                 mock.patch.object(legado_js_runtime, "_NODE_BIN", None):
                self.assertTrue(legado_js_runtime.quickjs_available())
                vars_box: dict[str, object] = {}
                val = rt.eval_js("result + '/42'", result="https://m.example.com/toc", variables=vars_box)
                self.assertEqual(val, "https://m.example.com/toc/42")
                self.assertEqual(vars_box.get("k"), "v")
        finally:
            legado_js_runtime.register_android_js_handler(None)

    def test_tts_prefetch_chapters_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            novel_dir = root / "data" / "novels" / "nv_test_pf"
            novel_dir.mkdir(parents=True, exist_ok=True)
            (novel_dir / "chapters.json").write_text(
                json.dumps([{"title": "第一章 测试", "file": "ch_0000.txt"}], ensure_ascii=False),
                encoding="utf-8",
            )
            (novel_dir / "ch_0000.txt").write_text("第一段正文内容。\n第二段正文内容。", encoding="utf-8")

            responses: list[tuple[int, dict]] = []

            class _FakeHandler:
                store = SimpleNamespace(root=root)

                def _send_json(self, payload, status=200):
                    responses.append((status, payload))

            h = _FakeHandler()
            synth_calls: list[str] = []

            def _fake_synth(seg_text, voice=None, rate=1.0):
                synth_calls.append(seg_text)
                return b"ID3fake"

            with mock.patch.object(reader_tools, "edge_synthesize_bytes", side_effect=_fake_synth):
                handled = reader_tools.handle_post(
                    h,
                    "/api/reader/tts/prefetch_chapters",
                    urlparse("/api/reader/tts/prefetch_chapters"),
                    {"book_id": "nv_test_pf", "chapter_index": 0, "count": 1},
                )
                self.assertTrue(handled)
                self.assertEqual(responses[-1][0], 200)
                self.assertTrue(responses[-1][1]["ok"])

                # Wait briefly for background daemon thread to complete
                deadline = time.time() + 3.0
                final_status = {}
                while time.time() < deadline:
                    responses.clear()
                    reader_tools.handle_get(
                        h,
                        "/api/reader/tts/prefetch_status",
                        urlparse("/api/reader/tts/prefetch_status?book_id=nv_test_pf"),
                    )
                    final_status = responses[-1][1]
                    if final_status.get("done"):
                        break
                    time.sleep(0.05)

                self.assertTrue(final_status.get("done"))
                self.assertGreaterEqual(final_status.get("cached_segments", 0), 2)
                self.assertGreaterEqual(len(synth_calls), 2)


class TestLegadoRuleFixes(unittest.TestCase):
    def test_js_tag_followed_by_url_template(self) -> None:
        from core.legado_rules import AnalyzeRule

        ar = AnalyzeRule({"bid": "59544055"}, "https://newopensearch.reader.qq.com/wechat")
        rule = (
            "$.bid\n"
            "<js>1100000000+parseInt(result)</js>\n"
            "https://bookshelf.html5.qq.com/qbread/api/novel/intro-info?bookid={{result}}"
        )
        self.assertEqual(
            ar.get_string(rule, is_url=True),
            "https://bookshelf.html5.qq.com/qbread/api/novel/intro-info?bookid=1159544055",
        )

    def test_jsonpath_array_auto_flatten_in_get_elements(self) -> None:
        from core.legado_rules import AnalyzeRule

        payload = json.dumps({"ret": 0, "rows": [{"serialName": "第1章"}, {"serialName": "第2章"}]})
        ar = AnalyzeRule(payload, "https://bookshelf.html5.qq.com/")
        els = ar.get_elements("$.rows")
        self.assertEqual(len(els), 2)
        self.assertEqual(els[0]["serialName"], "第1章")

    def test_discrete_multi_colon_exclusion(self) -> None:
        from core.legado_rules import AnalyzeRule

        html = "<div class='listmain'>" + "".join(f"<dd><a>Ch {i}</a></dd>" for i in range(15)) + "</div>"
        ar = AnalyzeRule(html, "https://example.com/")
        els = ar.get_elements("class.listmain@tag.dd!0:1:2:3:4:5:6:7:8:9:10:11")
        self.assertEqual(len(els), 3)
        self.assertEqual(AnalyzeRule(els[0]).get_string("tag.a@text"), "Ch 12")

    def test_tag_selector_includes_self_like_jsoup(self) -> None:
        from core.legado_rules import AnalyzeRule

        html = (
            '<div id="nr" class="nr_nr">'
            '<div id="nr1"><div id="center_tip"><b>广告</b></div>正文第一段<br/>正文第二段</div>'
            "</div>"
        )
        ar = AnalyzeRule(html, "https://example.com/")
        txt = ar.get_string("class.nr_nr@tag.div.1@textNodes")
        self.assertIn("正文第一段", txt)
        self.assertIn("正文第二段", txt)


class TestAndroidNativeParity(unittest.TestCase):
    def test_android_webview_js_eval_completion_value_and_bridge(self) -> None:
        import shutil
        import subprocess
        from core import legado_js_runtime as ljs

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node required to simulate Android V8 WebView evaluateJavascript")

        def _fake_android_eval(
            wrapped_expr: str,
            timeout_sec: float = 4.0,
            bridge_port: int = 0,
            bridge_token: str = "",
        ):
            # Simulate Android WebView + @JavascriptInterface AgyNativeBridge
            mock_bridge = (
                "const cp = require('child_process');\n"
                "globalThis.AgyNativeBridge = {\n"
                "  hash: (algo, s) => require('crypto').createHash(algo.toLowerCase().replace('-', '')).update(String(s)).digest('hex'),\n"
                "  bridgePost: (port, tok, reqJson) => {\n"
                "    const h = \"const http=require('http');const b=process.env._B;const r=http.request({hostname:'127.0.0.1',port:Number(process.env._P),path:'/',method:'POST',headers:{'Content-Type':'application/json','Content-Length':Buffer.byteLength(b),'X-Bridge-Token':process.env._T}},s=>{const a=[];s.on('data',c=>a.push(c));s.on('end',()=>process.stdout.write(Buffer.concat(a).toString('utf8')));});r.write(b);r.end();\";\n"
                "    return cp.execFileSync(process.execPath, ['-e', h], {env: Object.assign({}, process.env, {_P: String(port), _T: String(tok), _B: String(reqJson)}), encoding: 'utf8'});\n"
                "  }\n"
                "};\n"
                f"const res = ({wrapped_expr});\n"
                "process.stdout.write(JSON.stringify(res));\n"
            )
            proc = subprocess.run([node_bin], input=mock_bridge, capture_output=True, text=True, timeout=8)
            return {"ok": proc.returncode == 0, "raw": proc.stdout, "error": proc.stderr}

        old_handler = ljs._ANDROID_JS_HANDLER
        old_node = ljs._NODE_BIN
        old_qjs = ljs.quickjs
        try:
            ljs.quickjs = None
            ljs._NODE_BIN = None
            ljs.register_android_js_handler(_fake_android_eval)
            rt = ljs.LegadoJsRuntime(net_fetcher=lambda u: f"FETCHED:{u}")
            # 1) Legado expression without `return` (e.g. QQ reader bid transform)
            out1 = rt.eval_js("1100000000 + parseInt(result)", result="12345")
            self.assertEqual(out1, 1100012345)
            # 2) Multi-statement script without `return`
            out2 = rt.eval_js("var u = baseUrl + '/search?q=' + key; u;", base_url="https://demo.test", key="作家手册")
            self.assertEqual(out2, "https://demo.test/search?q=作家手册")
            # 3) Script WITH top-level `return`
            out3 = rt.eval_js("return baseUrl + '/ok';", base_url="https://demo.test")
            self.assertEqual(out3, "https://demo.test/ok")
            # 4) Native MD5 + synchronous java.ajax bridge
            out4 = rt.eval_js("java.md5Encode('abc') + '|' + java.ajax('https://demo.test/a')")
            self.assertEqual(out4, "900150983cd24fb0d6963f7d28e17f72|FETCHED:https://demo.test/a")
        finally:
            ljs.quickjs = old_qjs
            ljs._NODE_BIN = old_node
            ljs.register_android_js_handler(old_handler)

    def test_ipv6_fake_ip_allowed_when_allow_fake_ip_true(self) -> None:
        from core.legado_net import is_blocked_ip

        self.assertFalse(is_blocked_ip("fc00::1234", allow_fake_ip=True))
        self.assertTrue(is_blocked_ip("fc00::1234", allow_fake_ip=False))
        self.assertTrue(is_blocked_ip("127.0.0.1", allow_fake_ip=True))


if __name__ == "__main__":
    unittest.main()
