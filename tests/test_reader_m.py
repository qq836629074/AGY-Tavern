from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import web_ui
from core.direct_read import load_single_novel_chapter
from core.session import TavernStore


def _seed_sample_novel(root: Path, novel_id: str = "demo_book", chapters_count: int = 5) -> None:
    ndir = root / "data" / "novels" / novel_id
    cdir = ndir / "chapters"
    cdir.mkdir(parents=True, exist_ok=True)
    items = []
    for i in range(1, chapters_count + 1):
        fname = f"ch_{i:04d}.txt"
        text = f"这是第{i}章的正文内容。\n林清晏望向远方的灯塔，低声说道：“第{i}章的故事开始了。”"
        (cdir / fname).write_text(text, encoding="utf-8")
        items.append(
            {
                "index": i,
                "title": f"第{i}章 雾海初遇({i})",
                "file": fname,
                "chars": len(text),
            }
        )
    manifest = {
        "id": novel_id,
        "title": "雾海编年史",
        "chapters_count": chapters_count,
        "chapters": items,
    }
    (ndir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def _invoke_handler(
    store: TavernStore,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    client_ip: str = "127.0.0.1",
) -> tuple[int, dict[str, str], bytes]:
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    hdrs = {"Host": "127.0.0.1:8765"}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(raw_body))
    if headers:
        hdrs.update(headers)

    captured_status = {"code": 0}
    captured_headers: dict[str, str] = {}
    out_buf = io.BytesIO()

    handler = web_ui.TavernRequestHandler.__new__(web_ui.TavernRequestHandler)
    handler.store = store
    handler.path = path
    handler.command = method
    handler.client_address = (client_ip, 54321)
    handler.headers = hdrs  # type: ignore[assignment]
    handler.rfile = io.BytesIO(raw_body)
    handler.wfile = out_buf
    handler.send_response = lambda code, msg=None: captured_status.__setitem__("code", int(code))  # type: ignore[assignment]
    handler.send_header = lambda k, v: captured_headers.__setitem__(k.lower(), str(v))  # type: ignore[assignment]
    handler.end_headers = lambda: None  # type: ignore[assignment]

    if method == "GET":
        handler.do_GET()
    else:
        handler.do_POST()
    return captured_status["code"], captured_headers, out_buf.getvalue()


class ReaderMinimalModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = TavernStore(self.root)
        _seed_sample_novel(self.root, "demo_book", chapters_count=5)

    def tearDown(self) -> None:
        try:
            from core.reader_db import close_reader_db
            close_reader_db(self.root)
        except Exception:
            pass
        self.tmp.cleanup()

    def test_reader_static_routes_and_lan_pin_gate(self) -> None:
        for route in ("/m", "/m/", "/m/legacy", "/m/legacy/", "/reader", "/reader/"):
            code, hdrs, raw = _invoke_handler(self.store, "GET", route)
            self.assertEqual(code, 200, route)
            html_text = raw.decode("utf-8")
            self.assertIn("agy_tavern_theme_v1", html_text)
            self.assertIn("reader.js", html_text)
            self.assertIn("reader_tools_ui.js", html_text)
            self.assertIn("reader_legado.js", html_text)
            self.assertIn("reader_legado.css", html_text)
            self.assertNotIn("/m/app.js", html_text)
            self.assertIn("content-security-policy", hdrs)

        # Verify JS MIME type registration avoids broken Windows registry defaults
        code_js, hdrs_js, _ = _invoke_handler(self.store, "GET", "/reader_legado.js")
        self.assertEqual(code_js, 200)
        self.assertIn("application/javascript", hdrs_js.get("content-type", "").lower())

        # Under --lan / companion mode, remote client without PIN cookie must be rejected with 401
        with (
            patch.object(web_ui, "LAN_MODE_ENABLED", True),
            patch.object(web_ui, "LAN_AUTH_TOKEN", "secret_tok_test"),
        ):
            code_m, _, _ = _invoke_handler(
                self.store,
                "GET",
                "/m",
                headers={"Host": "192.168.1.10:8765"},
                client_ip="192.168.1.99",
            )
            self.assertEqual(code_m, 401)

            code_api, _, _ = _invoke_handler(
                self.store,
                "GET",
                "/api/novel/chapter?novel_id=demo_book&index=1",
                headers={"Host": "192.168.1.10:8765"},
                client_ip="192.168.1.99",
            )
            self.assertEqual(code_api, 401)

            code_ok, _, raw_ok = _invoke_handler(
                self.store,
                "GET",
                "/m",
                headers={"Host": "192.168.1.10:8765", "Cookie": "agy_lan_token=secret_tok_test"},
                client_ip="192.168.1.99",
            )
            self.assertEqual(code_ok, 200)
            body_m = raw_ok.decode("utf-8")
            self.assertIn("reader.js", body_m)
            self.assertIn("reader_legado.js", body_m)

            code_leg, _, raw_leg = _invoke_handler(
                self.store,
                "GET",
                "/m/legacy",
                headers={"Host": "192.168.1.10:8765", "Cookie": "agy_lan_token=secret_tok_test"},
                client_ip="192.168.1.99",
            )
            self.assertEqual(code_leg, 200)
            self.assertIn("reader.js", raw_leg.decode("utf-8"))

    def test_novel_chapter_endpoint_and_path_traversal_block(self) -> None:
        code, _, raw = _invoke_handler(
            self.store, "GET", "/api/novel/chapter?novel_id=demo_book&index=2&include_toc=1"
        )
        self.assertEqual(code, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertEqual(data["title"], "雾海编年史")
        self.assertEqual(data["total_chapters"], 5)
        self.assertEqual(data["index"], 2)
        self.assertEqual(data["prev_index"], 1)
        self.assertEqual(data["next_index"], 3)
        self.assertIn("第2章的正文内容", data["content"])
        self.assertEqual(len(data["toc"]), 5)

        # Path traversal must be blocked with 400
        for bad_id in ("../sessions", "..\\..\\windows", "demo_book/../../secret", "../"):
            code_bad, _, _ = _invoke_handler(
                self.store, "GET", f"/api/novel/chapter?novel_id={bad_id}&index=1"
            )
            self.assertIn(code_bad, (400, 403), f"Expected 400/403 for {bad_id}, got {code_bad}")

        # Missing novel returns 404
        code_404, _, _ = _invoke_handler(
            self.store, "GET", "/api/novel/chapter?novel_id=nonexistent_book&index=1"
        )
        self.assertEqual(code_404, 404)

        # Direct helper sanity check
        ch1 = load_single_novel_chapter(self.root, "demo_book", 1, include_toc=False)
        self.assertIsNone(ch1["prev_index"])
        self.assertEqual(ch1["next_index"], 2)
        self.assertNotIn("toc", ch1)

    def test_novel_progress_roundtrip_and_validation(self) -> None:
        code_p, _, raw_p = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/progress",
            body={"novel_id": "demo_book", "chapter_index": 3, "scroll_ratio": 0.42},
        )
        self.assertEqual(code_p, 200)
        self.assertTrue((self.root / "data" / "reader_progress.json").is_file())

        code_g, _, raw_g = _invoke_handler(self.store, "GET", "/api/novel/progress")
        self.assertEqual(code_g, 200)
        prog = json.loads(raw_g.decode("utf-8"))["progress"]
        self.assertEqual(prog["demo_book"]["chapter_index"], 3)
        self.assertAlmostEqual(prog["demo_book"]["scroll_ratio"], 0.42, places=3)

        # Path traversal in progress POST must fail
        code_bad, _, _ = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/progress",
            body={"novel_id": "../evil", "chapter_index": 1, "scroll_ratio": 0.1},
        )
        self.assertIn(code_bad, (400, 403))

    def test_direct_read_create_from_specific_chapter_and_auto_start(self) -> None:
        code, _, raw = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/direct_read_create",
            body={
                "novel_id": "demo_book",
                "start_chapter": 4,
                "protagonist_name": "沈知秋",
                "auto_start": True,
            },
        )
        self.assertEqual(code, 200)
        res = json.loads(raw.decode("utf-8"))
        self.assertTrue(res["ok"])
        self.assertEqual(res["start_chapter"], 4)
        self.assertTrue(res.get("session_id"))

        sess = self.store.get_session(res["session_id"])
        persona = self.store.get_persona(sess["persona_id"])
        self.assertEqual(persona["name"], "沈知秋")
        self.assertEqual(sess["scenario_id"], res["scenario_id"])

    def test_reader_meta_rename_cover_isolated_and_delete_synced(self) -> None:
        # 1. Rename only affects /m reader meta, NOT manifest.json used by Novel Workshop
        code_r, _, raw_r = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/reader_meta",
            body={"novel_id": "demo_book", "custom_title": "雾海·精装典藏版"},
        )
        self.assertEqual(code_r, 200)
        meta = json.loads(raw_r.decode("utf-8"))["meta"]
        self.assertEqual(meta["demo_book"]["custom_title"], "雾海·精装典藏版")

        manifest = json.loads((self.root / "data" / "novels" / "demo_book" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["title"], "雾海编年史")

        # 2. Upload PNG cover (base64 JSON) & fetch it; reject non-image payload
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        import base64

        code_c, _, raw_c = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/reader_cover",
            body={"novel_id": "demo_book", "data_base64": base64.b64encode(tiny_png).decode("ascii")},
        )
        self.assertEqual(code_c, 200)
        meta_c = json.loads(raw_c.decode("utf-8"))["meta"]
        self.assertIn("/api/novel/reader_cover/demo_book", meta_c["demo_book"]["cover_url"])

        code_img, hdrs_img, raw_img = _invoke_handler(self.store, "GET", "/api/novel/reader_cover/demo_book")
        self.assertEqual(code_img, 200)
        self.assertEqual(hdrs_img.get("content-type"), "image/png")
        self.assertEqual(raw_img, tiny_png)

        code_bad_img, _, _ = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/reader_cover",
            body={"novel_id": "demo_book", "data_base64": base64.b64encode(b"not-an-image").decode("ascii")},
        )
        self.assertEqual(code_bad_img, 400)

        # 2b. Apply remote cover from image search engine via image_url (including fallback retry)
        with patch.object(
            web_ui,
            "fetch_remote_image_for_proxy",
            side_effect=[RuntimeError("primary timeout"), (tiny_png, "image/png")],
        ) as mock_fetch:
            code_url, _, raw_url = _invoke_handler(
                self.store,
                "POST",
                "/api/novel/reader_cover",
                body={
                    "novel_id": "demo_book",
                    "image_url": "https://example.com/cover.png",
                    "fallback_url": "https://example.com/thumb.png",
                },
            )
            self.assertEqual(code_url, 200)
            self.assertEqual(mock_fetch.call_count, 2)
            self.assertIn("/api/novel/reader_cover/demo_book", json.loads(raw_url.decode("utf-8"))["meta"]["demo_book"]["cover_url"])

        # 3. Save progress, then delete via /api/novel/delete -> removes both workshop novel and reader records
        _invoke_handler(
            self.store,
            "POST",
            "/api/novel/progress",
            body={"novel_id": "demo_book", "chapter_index": 2, "scroll_ratio": 0.5},
        )
        code_del, _, _ = _invoke_handler(
            self.store,
            "POST",
            "/api/novel/delete",
            body={"novel_id": "demo_book"},
        )
        self.assertEqual(code_del, 200)
        self.assertFalse((self.root / "data" / "novels" / "demo_book").exists())
        code_m2, _, raw_m2 = _invoke_handler(self.store, "GET", "/api/novel/reader_meta")
        self.assertEqual(code_m2, 200)
        self.assertNotIn("demo_book", json.loads(raw_m2.decode("utf-8"))["meta"])
        code_p2, _, raw_p2 = _invoke_handler(self.store, "GET", "/api/novel/progress")
        self.assertEqual(code_p2, 200)
        self.assertNotIn("demo_book", json.loads(raw_p2.decode("utf-8"))["progress"])
        code_img2, _, _ = _invoke_handler(self.store, "GET", "/api/novel/reader_cover/demo_book")
        self.assertEqual(code_img2, 404)

    def test_reader_p0_p1_contracts_and_cover_missing_404(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        reader_js = (repo_root / "web" / "reader.js").read_text(encoding="utf-8")
        reader_api_js = (repo_root / "web" / "reader_api.js").read_text(encoding="utf-8")
        reader_html = (repo_root / "web" / "reader.html").read_text(encoding="utf-8")
        self.assertLess(len(reader_js.splitlines()), 2300)
        self.assertNotIn("user_input:", reader_js)
        self.assertIn("message: asSwipe ? \"\" : text", reader_js)
        self.assertIn("finishStreaming();\n      renderTheaterMessages(true);", reader_js)
        self.assertIn("if (curUrl !== nextUrl)", reader_api_js)
        self.assertIn("interactive-widget=resizes-content", reader_html)
        self.assertIn("--kb-offset", reader_js)

        # Simulate cover vanishing between is_file() and read_bytes() -> must return 404 not 500
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00"
            b"\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        web_ui._save_reader_cover_bytes(self.store, "demo_book", tiny_png)
        orig_read_bytes = Path.read_bytes

        def _vanish_cover(p: Path) -> bytes:
            if p.name.startswith("demo_book."):
                raise FileNotFoundError("vanished")
            return orig_read_bytes(p)

        with patch.object(Path, "read_bytes", _vanish_cover):
            code_404, _, _ = _invoke_handler(self.store, "GET", "/api/novel/reader_cover/demo_book")
        self.assertEqual(code_404, 404)

    def test_legado_xpath_axes_smart_inspect_cookie_optimize_and_purify(self) -> None:
        from core.legado_rules import AnalyzeRule, inspect_book_source

        # 1. XPath following-sibling / preceding-sibling / ancestor axes
        sample_html = (
            "<dl>"
            "<dt>最新章节</dt><dd><a href='/c99'>第99章</a></dd>"
            "<dt>正文卷</dt><dd><a href='/c1'>第1章 初遇</a></dd><dd><a href='/c2'>第2章 启程</a></dd>"
            "</dl>"
        )
        ar = AnalyzeRule(sample_html, base_url="https://book.example")
        ch_links = ar.get_string_list("//dt[2]/following-sibling::dd/a@href", is_url=True)
        # Note: standard XPath attribute extraction
        ch_hrefs = ar.get_string_list("//dt[2]/following-sibling::dd/a/@href", is_url=True)
        ch_titles = ar.get_string_list("//dt[2]/following-sibling::dd/a/text()")
        self.assertEqual(ch_hrefs, ["https://book.example/c1", "https://book.example/c2"])
        self.assertEqual(ch_titles, ["第1章 初遇", "第2章 启程"])
        self.assertEqual(ar.get_string("//dt[contains(text(),'正文')]/following-sibling::dd[1]/a/text()"), "第1章 初遇")
        self.assertEqual(ar.get_string("//a[@href='/c2']/ancestor::dl/dt[1]/text()"), "最新章节")
        self.assertIsInstance(ch_links, list)

        # 2. Smart inspect_book_source: no false-positive red on android.jjwxc.net or decorative loginUrl
        jjwxc_src = {
            "bookSourceName": "晋江测试源",
            "bookSourceUrl": "https://android.jjwxc.net",
            "bookSourceType": 0,
            "ruleToc": {"chapterList": "//dt[2]/following-sibling::dd/a"},
            "loginUrl": '{"url": "null"}',
        }
        rep_jj = inspect_book_source(jjwxc_src)
        self.assertEqual(rep_jj["level"], "green")

        info_login_src = {
            "bookSourceName": "整理包源",
            "bookSourceUrl": "https://info.example",
            "bookSourceType": 0,
            "loginUrl": "https://space.bilibili.com/501149848",
        }
        self.assertEqual(inspect_book_source(info_login_src)["level"], "green")

        real_login_src = {
            "bookSourceName": "登录源",
            "bookSourceUrl": "https://vip.example",
            "bookSourceType": 0,
            "loginUrl": "https://vip.example/login.php",
        }
        self.assertEqual(inspect_book_source(real_login_src)["level"], "yellow")

        # 3. Source cookie GET/POST & optimize API
        code_imp, _, _ = _invoke_handler(
            self.store,
            "POST",
            "/api/legado/sources/import",
            body={"sources": [jjwxc_src, real_login_src]},
        )
        self.assertEqual(code_imp, 200)

        code_ck_set, _, raw_ck_set = _invoke_handler(
            self.store,
            "POST",
            "/api/legado/sources/cookie",
            body={"source_url": "https://vip.example", "cookie": "sid=abc123; uid=42"},
        )
        self.assertEqual(code_ck_set, 200)
        self.assertTrue(json.loads(raw_ck_set.decode("utf-8"))["has_cookie"])

        code_ck_get, _, raw_ck_get = _invoke_handler(
            self.store,
            "GET",
            "/api/legado/sources/cookie?source_url=https%3A%2F%2Fvip.example",
        )
        self.assertEqual(code_ck_get, 200)
        self.assertIn("sid=abc123", json.loads(raw_ck_get.decode("utf-8"))["cookie"])

        code_opt, _, raw_opt = _invoke_handler(
            self.store,
            "POST",
            "/api/legado/sources/optimize",
            body={"reinspect": True, "disable_red": True},
        )
        self.assertEqual(code_opt, 200)
        self.assertTrue(json.loads(raw_opt.decode("utf-8"))["ok"])

        # 4. Chapter endpoint applies enabled replace_rules (and respects raw=1 opt-out)
        code_r, _, _ = _invoke_handler(
            self.store,
            "POST",
            "/api/reader/replace_rules/upsert",
            body={"name": "去灯塔", "pattern": "灯塔", "replacement": "星塔", "is_regex": False, "enabled": True},
        )
        self.assertEqual(code_r, 200)
        code_sh, _, raw_sh = _invoke_handler(self.store, "GET", "/api/reader/shelf")
        self.assertEqual(code_sh, 200)
        books = json.loads(raw_sh.decode("utf-8")).get("books") or []
        local_bk = next((b for b in books if b.get("local_novel_id") == "demo_book"), None)
        self.assertIsNotNone(local_bk)
        code_ch, _, raw_ch = _invoke_handler(
            self.store, "GET", f"/api/reader/chapter?book_id={local_bk['book_id']}&index=0"
        )
        self.assertEqual(code_ch, 200)
        ch_data = json.loads(raw_ch.decode("utf-8"))
        self.assertTrue(ch_data.get("purified"))
        self.assertIn("星塔", ch_data.get("content", ""))
        code_ch_raw, _, raw_ch_raw = _invoke_handler(
            self.store, "GET", f"/api/reader/chapter?book_id={local_bk['book_id']}&index=0&raw=1"
        )
        self.assertEqual(code_ch_raw, 200)
        self.assertIn("灯塔", json.loads(raw_ch_raw.decode("utf-8")).get("content", ""))

    def test_legado_real_community_source_compat_fixes(self) -> None:
        from core.legado_js_runtime import LegadoJsRuntime, quickjs_available
        from core.legado_net import AnalyzeUrl
        from core.legado_rules import AnalyzeRule

        html_doc = (
            "<div class='search_list'>"
            "<a href='/book/1'>《斗破苍穹》</a>"
            "<a href='/cat/1'>玄幻</a>"
            "<a href='/author/1'>天蚕土豆</a>"
            "<span class='meta-item'>第一项</span><span class='meta-item'>第二项</span>"
            "<div class='pager'><a href='/page/2'>下一页</a></div>"
            "</div>"
        )
        ar = AnalyzeRule(html_doc, base_url="https://novel.example")
        # 1. Single ##regex delete + shorthand a.0 / a.2 / .meta-item.1
        self.assertEqual(ar.get_string("a.0@text##《|》"), "斗破苍穹")
        self.assertEqual(ar.get_string("a.2@text"), "天蚕土豆")
        self.assertEqual(ar.get_string(".meta-item.1@text"), "第二项")
        # 2. text.<keyword> selector
        self.assertEqual(ar.get_string("text.下一页@href", is_url=True), "https://novel.example/page/2")
        # 3. Jsoup :contains() and :eq()
        self.assertEqual(ar.get_string("@css:a:contains(玄幻)@text"), "玄幻")
        self.assertEqual(ar.get_string("@css:span.meta-item:eq(1)@text"), "第二项")
        # 4. Single-brace {$.bookid} JSONPath interpolation
        jar = AnalyzeRule('{"bookid": 9527, "title": "测试书"}', base_url="https://api.example")
        self.assertEqual(
            jar.get_string("https://api.example/info?id={$.bookid}", is_url=True),
            "https://api.example/info?id=9527",
        )
        # 5. Built-in AnalyzeUrl {{java.encodeURI(key, 'gb2312')}} without requiring JS
        au = AnalyzeUrl(
            "/pserchs.php,{\"body\": \"s={{java.encodeURI(key, 'gb2312')}}&type=articlename\", \"method\": \"POST\"}",
            key="斗破",
            base_url="https://gbk.example",
        )
        self.assertIn("s=%B6%B7%C6%C6&type=articlename", au.body or "")
        # 6. Rhino destructuring arrow normalization `[a, b] =>` + Array.toArray() + java.toNumChapter()
        if quickjs_available():
            rt = LegadoJsRuntime(timeout_ms=1000)
            out = rt.eval_js(
                "var res=[]; [['男频','0'],['女频','1']].map([t,g]=>res.push(t+':'+g)); res.toArray().join(',');"
            )
            self.assertEqual(out, "男频:0,女频:1")
            self.assertEqual(rt.eval_js("java.toNumChapter('第一百二十章 初遇')"), "第120章 初遇")
            # 7. Trailing @js: after extraction rule
            self.assertEqual(ar.get_string("a.2@text@js:result + ' 著'"), "天蚕土豆 著")


if __name__ == "__main__":
    unittest.main()
