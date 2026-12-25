"""Unit tests for AGY-Tavern v0.3.0: Worldline Packs (.agypack.zip), SillyTavern V2 PNG export,
Act Clear snapshots, and Offline HTML/Markdown story export."""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import web_ui
from core.avatar_gen import (
    delete_target_avatar,
    generate_avatar_image,
    get_public_image_api_config,
    save_image_api_config,
    save_target_avatar,
)
from core.exporter import export_session_html, export_session_markdown
from core.models import PNG_SIGNATURE, extract_png_character_json, normalize_character_card
from core.pack import (
    PACK_FORMAT,
    export_character_png,
    export_world_pack,
    generate_fallback_png,
    import_world_pack,
    inject_chara_into_png,
    inspect_world_pack,
)
from core.session import TavernStore


def _seed_sandbox(sb: Path) -> TavernStore:
    store = TavernStore(sb)
    # Character 1 (with embedded book + avatar)
    c1 = normalize_character_card(
        {
            "name": "霜华",
            "description": "银发剑客，守护北境星塔。",
            "personality": "清冷、重诺",
            "first_mes": "雪落无声，{{user}}，你终于来了。",
            "tags": ["奇幻", "伴侣"],
            "character_book": {
                "name": "霜华私密设定",
                "entries": [
                    {"uid": "cb1", "keys": ["星塔"], "comment": "北境星塔", "content": "星塔下封印着旧日回响。", "enabled": True}
                ],
            },
        },
        card_id="char_shuanghua",
    )
    store._write_json(store.chars_dir / "char_shuanghua.json", c1)
    (store.avatars_dir / "char_shuanghua.png").write_bytes(generate_fallback_png("char_shuanghua", 64, 64))

    # Character 2 (no avatar)
    c2 = normalize_character_card(
        {
            "name": "陆离",
            "description": "星轨机械师。",
            "personality": "嘴毒心软",
            "first_mes": "齿轮卡死了，过来搭把手。",
        },
        card_id="char_luli",
    )
    store._write_json(store.chars_dir / "char_luli.json", c2)

    # Lorebook
    store._write_json(
        store.lore_dir / "lore_north.json",
        {
            "id": "lore_north",
            "name": "北境纪事",
            "entries": [
                {"uid": "e1", "comment": "永夜历", "keys": ["永夜"], "content": "三百年前永夜降临。", "enabled": True}
            ],
        },
    )

    # Persona & Preset
    store._write_json(
        store.personas_dir / "p_traveler.json",
        {
            "id": "p_traveler",
            "name": "巡星客",
            "world": "北境星环",
            "description": "来自外域的记录者。",
            "default_lorebooks": ["lore_north"],
            "default_preset": "preset_north",
        },
    )
    store._write_json(
        store.presets_dir / "preset_north.json",
        {
            "id": "preset_north",
            "name": "冰原史诗文风",
            "system_instructions": "冷静克制的史诗叙述。",
            "style_guidelines": "多写风雪光影。",
            "custom": True,
        },
    )

    # Scenario + pretend raw novel exists locally (must NEVER be exported into .agypack.zip)
    (sb / "data" / "novels").mkdir(parents=True, exist_ok=True)
    (sb / "data" / "novels" / "secret_novel.txt").write_text("PRIVATE NOVEL BODY", encoding="utf-8")
    store._write_json(
        store.scenarios_dir / "sc_north.json",
        {
            "id": "sc_north",
            "name": "星塔守望者",
            "world": "北境星环",
            "summary": "在永夜寒冬守住最后一座星塔。",
            "recommended_char": "char_shuanghua",
            "recommended_cast": ["char_shuanghua", "char_luli"],
            "recommended_lorebooks": ["lore_north"],
            "recommended_persona": "p_traveler",
            "recommended_preset": "preset_north",
            "source_novel_id": "secret_novel",
            "opening": "风雪拍打着北境星塔的琉璃窗。",
            "acts": [
                {"id": "act1", "title": "第一幕 · 霜降警报", "goal": "查明信号中断原因", "status": "active"},
                {"id": "act2", "title": "第二幕 · 钟塔回响", "goal": "重启星轨炉心", "status": "pending"},
            ],
        },
    )

    # World directive linked to sc_north + unrelated global directive
    store.upsert_directive(
        title="北境寒意描写准则",
        content="室外场景始终保持凛冬氛围。",
        scope="world",
        target="sc_north",
        dir_id="dir_north_cold",
    )
    store.upsert_directive(
        title="全局通用规则",
        content="不替玩家做决定。",
        scope="global",
        dir_id="dir_global_only",
    )
    return store


class PackAndExportTests(unittest.TestCase):
    def test_world_pack_export_inspect_import_and_conflict_policies(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td1, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td2:
            src_store = _seed_sandbox(Path(td1))
            fname, zbytes = export_world_pack(src_store, "sc_north")
            self.assertTrue(fname.endswith(".agypack.zip"))

            # Verify archive structure excludes raw novels & unrelated global directives
            with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("scenarios/sc_north.json", names)
                self.assertIn("characters/char_shuanghua.json", names)
                self.assertIn("characters/char_luli.json", names)
                self.assertIn("avatars/char_shuanghua.png", names)
                self.assertIn("lorebooks/lore_north.json", names)
                self.assertIn("personas/p_traveler.json", names)
                self.assertIn("presets/preset_north.json", names)
                self.assertIn("directives/world_directives.json", names)
                self.assertFalse(any("novel" in n.lower() for n in names))
                sc_in_zip = json.loads(zf.read("scenarios/sc_north.json").decode("utf-8"))
                self.assertNotIn("source_novel_id", sc_in_zip)
                dirs_in_zip = json.loads(zf.read("directives/world_directives.json").decode("utf-8"))
                self.assertEqual([d["id"] for d in dirs_in_zip], ["dir_north_cold"])

            # Clean destination import
            dst_store = TavernStore(Path(td2))
            prev = inspect_world_pack(dst_store, zbytes)
            self.assertFalse(prev["has_conflicts"])
            self.assertEqual(prev["counts"]["characters"], 2)
            self.assertEqual(prev["counts"]["scenarios"], 1)

            rep = import_world_pack(dst_store, zbytes, conflict_policy="skip")
            self.assertEqual(rep["scenario_id"], "sc_north")
            self.assertTrue((dst_store.scenarios_dir / "sc_north.json").exists())
            self.assertTrue((dst_store.avatars_dir / "char_shuanghua.png").exists())

            # Second inspect should report conflicts
            prev2 = inspect_world_pack(dst_store, zbytes)
            self.assertTrue(prev2["has_conflicts"])

            # Import again with "rename" -> creates suffixed IDs and rewrites scenario & persona references
            rep_rename = import_world_pack(dst_store, zbytes, conflict_policy="rename")
            new_sc_id = rep_rename["scenario_id"]
            self.assertNotEqual(new_sc_id, "sc_north")
            new_sc = dst_store.get_scenario(new_sc_id)
            self.assertNotEqual(new_sc["recommended_char"], "char_shuanghua")
            self.assertTrue((dst_store.chars_dir / f"{new_sc['recommended_char']}.json").exists())
            new_persona_id = rep_rename["renamed"]["personas:p_traveler"]
            new_preset_id = rep_rename["renamed"]["presets:preset_north"]
            new_persona = dst_store.get_persona(new_persona_id)
            self.assertEqual(new_persona["default_preset"], new_preset_id)

            # Import with "skip" skips everything cleanly
            rep_skip = import_world_pack(dst_store, zbytes, conflict_policy="skip")
            self.assertEqual(len(rep_skip["installed"]), 0)
            self.assertGreater(len(rep_skip["skipped"]), 0)

    def test_world_pack_security_blocks_zip_slip_and_zip_bomb(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))

            # 1. Path traversal (Zip-Slip)
            buf1 = io.BytesIO()
            with zipfile.ZipFile(buf1, "w") as zf:
                zf.writestr("manifest.json", json.dumps({"format": PACK_FORMAT}))
                zf.writestr("../evil.json", "{}")
            with self.assertRaises(ValueError):
                inspect_world_pack(store, buf1.getvalue())

            # 2. Unauthorized directory
            buf2 = io.BytesIO()
            with zipfile.ZipFile(buf2, "w") as zf:
                zf.writestr("manifest.json", json.dumps({"format": PACK_FORMAT}))
                zf.writestr("novels/raw.txt", "forbidden")
            with self.assertRaises(ValueError):
                inspect_world_pack(store, buf2.getvalue())

            # 3. Single-file bomb (> 12 MB decompressed)
            buf3 = io.BytesIO()
            with zipfile.ZipFile(buf3, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", json.dumps({"format": PACK_FORMAT}))
                zf.writestr("characters/huge.json", b"A" * (13 * 1024 * 1024))
            with self.assertRaises(ValueError):
                inspect_world_pack(store, buf3.getvalue())

    def test_sillytavern_png_export_roundtrip_and_strips_old_ccv3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = _seed_sandbox(Path(td))

            # Export avatarless character -> uses pure-stdlib fallback PNG
            fname2, png2 = export_character_png(store, "char_luli")
            self.assertTrue(fname2.endswith(".png"))
            self.assertTrue(png2.startswith(PNG_SIGNATURE))
            parsed2 = extract_png_character_json(png2)
            card2 = normalize_character_card(parsed2)
            self.assertEqual(card2["name"], "陆离")
            self.assertIn("机械师", card2["description"])

            # Export character with avatar + character_book -> round-trip preserves book
            fname1, png1 = export_character_png(store, "char_shuanghua")
            parsed1 = extract_png_character_json(png1)
            card1 = normalize_character_card(parsed1)
            self.assertEqual(card1["name"], "霜华")
            self.assertIsNotNone(card1.get("character_book"))
            self.assertEqual(len(card1["character_book"]["entries"]), 1)

            # Inject stale ccv3 chunk manually, then re-export -> old ccv3 must be stripped
            import struct, zlib

            stale_payload = base64.b64encode(json.dumps({"data": {"name": "STALE_OLD_CARD"}}).encode("utf-8"))
            stale_data = b"ccv3\x00" + stale_payload
            stale_crc = zlib.crc32(b"tEXt" + stale_data) & 0xFFFFFFFF
            stale_chunk = struct.pack(">I", len(stale_data)) + b"tEXt" + stale_data + struct.pack(">I", stale_crc)
            iend_pos = png2.rfind(b"IEND") - 4
            tainted_png = png2[:iend_pos] + stale_chunk + png2[iend_pos:]
            self.assertEqual(extract_png_character_json(tainted_png)["data"]["name"], "STALE_OLD_CARD")

            cleaned_png = inject_chara_into_png(tainted_png, store.get_character("char_shuanghua"))
            self.assertEqual(extract_png_character_json(cleaned_png)["data"]["name"], "霜华")

    def test_act_clear_snapshot_and_offline_html_md_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = _seed_sandbox(Path(td))
            sess = store.start_session(scenario_id="sc_north")
            res = store.commit_turn(
                user_input="我启动了备用信标 <script>alert(1)</script>",
                assistant_reply="雪幕裂开一道微光，**星塔警报解除**。\n\n霜华微微颔首。",
                act_next=True,
                npcs_spec=["阿宁|守望兵|星塔哨所|友善|好感=30"],
                session_id=sess["id"],
            )
            ac = res["scenario_progress"]["act_clear"]
            self.assertIsNotNone(ac)
            self.assertEqual(ac["cleared_id"], "act1")
            self.assertEqual(ac["next_id"], "act2")
            self.assertEqual(ac["done_count"], 1)
            self.assertEqual(ac["total_acts"], 2)

            # Verify build_state_payload exposes act_clear on assistant message
            state_payload = web_ui.build_state_payload(store)
            last_msg = state_payload["active_session"]["messages"][-1]
            self.assertEqual(last_msg["act_clear"]["cleared_id"], "act1")

            # Export Markdown
            md_name, md_text = export_session_markdown(store, session_id=sess["id"])
            self.assertTrue(md_name.endswith(".md"))
            self.assertIn("星塔守望者", md_text)
            self.assertIn("章节通关", md_text)
            self.assertIn("第一幕 · 霜降警报", md_text)

            # Export offline single-file HTML (XSS escaped, zero external URLs; char_shuanghua has seeded avatar -> embedded as Base64 Data URL)
            html_name, html_text = export_session_html(store, session_id=sess["id"])
            self.assertTrue(html_name.endswith(".html"))
            self.assertIn("ACT CLEAR", html_text)
            self.assertIn("data:image/png;base64,", html_text)
            self.assertIn("cover-avatar-img", html_text)
            self.assertNotIn("<script>alert(1)</script>", html_text)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)
            self.assertNotIn("https://", html_text)
            self.assertNotIn("http://", html_text)

            # Removing the local avatar falls back cleanly to the default crystal ball badge
            delete_target_avatar(store, "character", "char_shuanghua")
            _, html_no_avatar = export_session_html(store, session_id=sess["id"])
            self.assertIn("🔮", html_no_avatar)
            self.assertNotIn("data:image/png;base64,", html_no_avatar)
            self.assertNotIn("https://", html_no_avatar)
            self.assertNotIn("http://", html_no_avatar)

    def test_http_pack_png_and_book_export_routes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = _seed_sandbox(Path(td))
            store.start_session(scenario_id="sc_north")
            web_ui.TavernRequestHandler.store = store
            srv = web_ui.ThreadingHTTPServer(("127.0.0.1", 0), web_ui.TavernRequestHandler)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                # 1. GET /api/pack/export
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/pack/export?scenario_id=sc_north", timeout=5) as r:
                    zbytes = r.read()
                    self.assertEqual(r.status, 200)
                    self.assertIn("application/zip", r.headers.get("Content-Type", ""))

                # 2. POST /api/pack/inspect
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/pack/inspect",
                    data=json.dumps({"data_base64": base64.b64encode(zbytes).decode("ascii")}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    prev = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(prev["ok"])
                    self.assertTrue(prev["preview"]["has_conflicts"])

                # 3. GET /api/character/export_png
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/character/export_png?id=char_luli", timeout=5) as r:
                    pbytes = r.read()
                    self.assertTrue(pbytes.startswith(PNG_SIGNATURE))

                # 4. GET /api/session/export?format=html and format=md
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/session/export?format=html", timeout=5) as r:
                    htxt = r.read().decode("utf-8")
                    self.assertIn("<!DOCTYPE html>", htxt)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/session/export?format=md", timeout=5) as r:
                    mtxt = r.read().decode("utf-8")
                    self.assertIn("# 星塔守望者", mtxt)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_universal_avatar_upload_delete_and_multi_provider_ai_generation(self) -> None:
        from http.server import BaseHTTPRequestHandler, HTTPServer

        sample_png = generate_fallback_png("avatar_test_seed", 64, 64)
        sample_b64 = base64.b64encode(sample_png).decode("ascii")

        class _MockImgHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/generated.png":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.end_headers()
                    self.wfile.write(sample_png)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path.endswith("/images/generations"):
                    req_model = str(body.get("model") or "")
                    if req_model.startswith("gpt-image") and "response_format" in body:
                        err = json.dumps({"error": {"message": "Unknown parameter: 'response_format'"}}).encode("utf-8")
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return
                    if req_model == "strict-flux-relay" and "response_format" in body:
                        err = json.dumps({"error": {"message": "Unsupported field response_format"}}).encode("utf-8")
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return
                    if "use_url" in body.get("prompt", ""):
                        host, port = self.server.server_address
                        resp = {"data": [{"url": f"http://{host}:{port}/generated.png"}]}
                    else:
                        resp = {"data": [{"b64_json": sample_b64}]}
                elif ":generateContent" in self.path:
                    resp = {
                        "candidates": [
                            {"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": sample_b64}}]}}
                        ]
                    }
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with tempfile.TemporaryDirectory() as td:
            store = _seed_sandbox(Path(td))
            sess = store.start_session(scenario_id="sc_north")
            store.commit_turn(
                user_input="我望向哨兵阿宁。",
                assistant_reply="阿宁敬了个礼。",
                npcs_spec=["阿宁|守望兵|北境星塔|友善|好感=35"],
                session_id=sess["id"],
            )
            sess_now = store.get_session(session_id=sess["id"])
            ent_id = next(iter(sess_now["entities"].keys()))

            # 1. Invalid bytes must be rejected
            with self.assertRaises(ValueError):
                save_target_avatar(store, "character", "char_luli", b"NOT_A_PNG")

            # 2. Upload avatars for character, entity, and persona
            etag_before = web_ui.compute_data_etag(store)
            r_char = save_target_avatar(store, "character", "char_luli", sample_png)
            r_ent = save_target_avatar(store, "entity", ent_id, sample_png, session_id=sess["id"])
            r_per = save_target_avatar(store, "persona", "p_traveler", sample_png)
            self.assertIn("/api/avatars/char_luli.png", r_char["avatar_url"])
            self.assertIn("/api/avatars/ent_", r_ent["avatar_url"])
            self.assertIn("/api/avatars/persona_p_traveler.png", r_per["avatar_url"])
            self.assertNotEqual(etag_before, web_ui.compute_data_etag(store))

            # Verify build_state_payload exposes all avatars cleanly
            state = web_ui.build_state_payload(store)
            luli = next(c for c in state["characters"] if c["id"] == "char_luli")
            self.assertIsNotNone(luli["avatar"])
            self.assertIsNotNone(state["active_session"]["persona_avatar"])
            ent_pub = next(e for e in state["active_session"]["entities"] if e["id"] == ent_id)
            self.assertIsNotNone(ent_pub["avatar"])

            # 3. Image API config masking & persistence
            pub_cfg = save_image_api_config(
                store,
                {
                    "provider": "openai_compat",
                    "base_url": "https://api.example.com/v1",
                    "api_key": "sk-secret-image-key-9999",
                    "model": "Kwai-Kolors/Kolors",
                },
            )
            self.assertTrue(pub_cfg["has_key"])
            self.assertNotIn("api_key", pub_cfg)
            self.assertIn("****", pub_cfg["api_key_masked"])
            self.assertTrue(get_public_image_api_config(store)["has_key"])

            # 4. Mock multi-provider AI generation (OpenAI b64_json, OpenAI url, Gemini native)
            mock_srv = HTTPServer(("127.0.0.1", 0), _MockImgHandler)
            mport = mock_srv.server_address[1]
            mth = threading.Thread(target=mock_srv.serve_forever, daemon=True)
            mth.start()
            try:
                g1 = generate_avatar_image(
                    store,
                    prompt="银发剑客少女",
                    style="anime",
                    overrides={"provider": "openai_compat", "base_url": f"http://127.0.0.1:{mport}/v1", "model": "kolors"},
                )
                self.assertEqual(g1["mime"], "image/png")
                self.assertTrue(base64.b64decode(g1["data_base64"]).startswith(PNG_SIGNATURE))

                g2 = generate_avatar_image(
                    store,
                    prompt="use_url 银发剑客",
                    style="cyber",
                    overrides={"provider": "openai_compat", "base_url": f"http://127.0.0.1:{mport}/v1", "model": "flux"},
                )
                self.assertEqual(g2["mime"], "image/png")

                g3 = generate_avatar_image(
                    store,
                    prompt="星塔守望者",
                    style="watercolor",
                    overrides={"provider": "gemini", "base_url": f"http://127.0.0.1:{mport}/v1beta", "model": "gemini-2.5-flash-image"},
                )
                self.assertEqual(g3["mime"], "image/png")

                # gpt-image-1 must NOT send response_format at all
                g4 = generate_avatar_image(
                    store,
                    prompt="星穹剑士",
                    style="anime",
                    overrides={"provider": "openai_compat", "base_url": f"http://127.0.0.1:{mport}/v1", "model": "gpt-image-1"},
                )
                self.assertEqual(g4["mime"], "image/png")

                # Strict third-party relay rejecting response_format must auto-retry without it
                g5 = generate_avatar_image(
                    store,
                    prompt="星穹剑士",
                    style="anime",
                    overrides={"provider": "openai_compat", "base_url": f"http://127.0.0.1:{mport}/v1", "model": "strict-flux-relay"},
                )
                self.assertEqual(g5["mime"], "image/png")

                # use_active_profile=True must prefer active chat profile's base_url/key/provider
                # even when default SiliconFlow form values are passed in overrides, and style="" keeps raw prompt
                from core.llm_api import LLMApiManager

                llm_mgr = LLMApiManager(store)
                llm_mgr.save_profile(
                    {
                        "id": "active_gemini_prof",
                        "name": "Active Gemini",
                        "provider": "gemini",
                        "base_url": f"http://127.0.0.1:{mport}/v1beta",
                        "api_key": "test-active-gemini-key",
                        "model": "gemini-2.5-flash",
                    },
                    activate=True,
                )
                g6 = generate_avatar_image(
                    store,
                    prompt="纯自定义原画描述",
                    style="",
                    overrides={
                        "use_active_profile": True,
                        "provider": "openai_compat",
                        "base_url": "https://api.siliconflow.cn/v1",
                        "model": "gemini-2.5-flash-image",
                    },
                )
                self.assertEqual(g6["mime"], "image/png")
                self.assertEqual(g6["provider"], "gemini")
                self.assertEqual(g6["prompt_used"], "纯自定义原画描述")
            finally:
                mock_srv.shutdown()
                mock_srv.server_close()

            # 5. CLI-compatible save_avatar_from_file (Antigravity workflow) + tavern_cli_path exposure
            from core.avatar_gen import save_avatar_from_file

            tmp_src = Path(td) / "agy_gen_out.png"
            tmp_src.write_bytes(sample_png)
            r_file = save_avatar_from_file(store, "entity", ent_id, tmp_src, session_id=sess["id"])
            self.assertIn("/api/avatars/ent_", r_file["avatar_url"])
            self.assertTrue(state.get("tavern_cli_path", "").endswith("tavern.py"))

            # 6. Delete entity & persona avatar cleanly
            self.assertTrue(delete_target_avatar(store, "entity", ent_id, session_id=sess["id"]))
            self.assertTrue(delete_target_avatar(store, "persona", "p_traveler"))
            state2 = web_ui.build_state_payload(store)
            self.assertIsNone(state2["active_session"]["persona_avatar"])
            ent_pub2 = next(e for e in state2["active_session"]["entities"] if e["id"] == ent_id)
            self.assertIsNone(ent_pub2["avatar"])

    def test_antigravity_summary_only_export_recovery_and_isolation(self) -> None:
        from core.exporter import inspect_session_export

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "app"
            brain = Path(td) / "brain"
            store = _seed_sandbox(root)
            conv_id = "conv-agy-test-001"
            sess = store.start_session(scenario_id="sc_north", conv_id=conv_id)

            # Commit two Antigravity fast-play summary_only turns
            r1 = store.commit_turn(
                user_input="1. 检查雪原信标",
                assistant_reply="雪原信标闪光，霜华低声预警。",
                state_patch={"location": "北境星塔外廊", "time": "第1日 21:00"},
                summary_only=True,
                conv_id=conv_id,
            )
            r2 = store.commit_turn(
                user_input="2. 迎战风暴",
                assistant_reply="风暴来袭，两人合力稳住阵脚。",
                state_patch={"location": "星塔核心室", "time": "第1日 21:30"},
                summary_only=True,
                conv_id=conv_id,
            )
            fl1, fl2 = int(r1["floor"]), int(r2["floor"])

            # 1) Create a distractor transcript from ANOTHER session with same floor numbers (must NOT leak!)
            other_logs = brain / "conv-other-999" / ".system_generated" / "logs"
            other_logs.mkdir(parents=True, exist_ok=True)
            other_lines = [
                json.dumps(
                    {
                        "type": "GENERIC",
                        "content": 'Command exited with code 0.\n\nCommand output:\n{"ok":true,"session_id":"unrelated_session","branch":"main","floor":'
                        + str(fl1)
                        + "}",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "content": "串台污染正文绝不应该出现在导出书中。" * 10,
                    },
                    ensure_ascii=False,
                ),
            ]
            (other_logs / "transcript_full.jsonl").write_text("\n".join(other_lines), encoding="utf-8")

            # 2) Create the matching Antigravity transcript for conv_id (both legacy multi-line JSON & slim JSON)
            prose1 = (
                "### 风雪夜归\n\n"
                "凛冽的霜风拍打着星塔外廊的琉璃窗，每一道冰裂都在月光下折射出冷冽银辉。霜华抬手拂去肩头积雪，银白长发在风中微微扬起。\n\n"
                "> 「备用信标的共鸣频率不对——有人在三分钟前手动改写过坐标。」\n\n"
                "---\n\n"
                "终端屏幕跳出一行 `SIGNAL_LOCK: NORTH_03` 的淡蓝提示，你顺着她的视线望向黑暗深处。\n\n"
                "**接下来你可以：**\n"
                "- **A.** 立刻切断备用信标电源\n"
                "- **B.** 顺着坐标信号反向追踪\n"
                "*(直接回复 A/B，或自由输入你的行动)*\n\n"
                "<details>\n<summary>✦ 霜华 · main F2</summary>\n\n- **心情**：警惕\n</details>\n\n"
                "*(小提示：可输入 /compact 压缩上下文省额度)*"
            )
            prose2 = (
                "星塔核心室的穹顶在狂风中发出低沉的金属鸣响。霜华反手将星晶扣入主控制台，整座哨所的符文回路瞬间亮起温暖的淡金微光，"
                "像是在极夜中骤然绽放的星海，稳稳顶住了第一波风暴冲击。\n\n"
                "---\n\n"
                "> 📍 **星塔核心室** | 🕒 **第1日 21:30**\n\n"
                "**面对稳住阵脚的核心室，你接下来打算怎么做？**\n\n"
                "1. 趁风暴间隙审讯俘虏\n"
                "2. 检查核心室暗门"
            )

            logs_dir = brain / conv_id / ".system_generated" / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            entries = [
                {
                    "type": "GENERIC",
                    "content": "Completed At: 2026-12-04T12:00:00+08:00\nCommand output:\n"
                    + json.dumps(
                        {
                            "session_id": sess["id"],
                            "branch": "main",
                            "floor": fl1,
                            "time": "第1日 21:00",
                            "loc": "北境星塔外廊",
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                },
                {"type": "PLANNER_RESPONSE", "content": prose1},
                {"type": "USER_INPUT", "content": "2"},
                {
                    "type": "GENERIC",
                    "content": "Completed At: 2026-12-04T12:05:00+08:00\nCommand output:\n"
                    + json.dumps(
                        {
                            "ok": True,
                            "branch": "main",
                            "floor": fl2,
                            "time": "第1日 21:30",
                            "loc": "星塔核心室",
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
                {"type": "PLANNER_RESPONSE", "content": prose2},
            ]
            (logs_dir / "transcript_full.jsonl").write_text(
                "\n".join(json.dumps(x, ensure_ascii=False) for x in entries),
                encoding="utf-8",
            )

            # Inspect metrics
            info = inspect_session_export(store, session_id=sess["id"], brain_dir=brain)
            self.assertEqual(info["summary_only_total"], 2)
            self.assertEqual(info["recovered_count"], 2)
            self.assertEqual(info["missing_count"], 0)

            # Export HTML with recovery enabled (default)
            _, html_full = export_session_html(store, session_id=sess["id"], brain_dir=brain)
            self.assertIn("凛冽的霜风拍打着星塔外廊的琉璃窗", html_full)
            self.assertIn("整座哨所的符文回路瞬间亮起温暖的淡金微光", html_full)
            self.assertIn("<blockquote>", html_full)
            self.assertIn('<hr class="scene-sep" />', html_full)
            self.assertIn('<h3 class="prose-h3">风雪夜归</h3>', html_full)
            self.assertIn("<code>SIGNAL_LOCK: NORTH_03</code>", html_full)
            # Chat-only noise & cross-session distractor must be completely absent
            self.assertNotIn("串台污染正文", html_full)
            self.assertNotIn("<details>", html_full)
            self.assertNotIn("接下来你可以", html_full)
            self.assertNotIn("/compact", html_full)
            self.assertNotIn("你接下来打算怎么做", html_full)
            self.assertNotIn("极速速记节选", html_full)

            # Export pure novel mode (include_player_turns=False)
            _, html_pure = export_session_html(
                store, session_id=sess["id"], include_player_turns=False, brain_dir=brain
            )
            self.assertNotIn('<div class="player-turn">', html_pure)

            # Export with recovery disabled falls back cleanly to summary_only badge
            _, html_brief = export_session_html(
                store, session_id=sess["id"], recover_antigravity=False, brain_dir=brain
            )
            self.assertIn("雪原信标闪光，霜华低声预警。", html_brief)
            self.assertIn("极速速记节选", html_brief)

            # Markdown export also includes recovered prose cleanly
            _, md_full = export_session_markdown(store, session_id=sess["id"], brain_dir=brain)
            self.assertIn("反重力正文还原", md_full)
            self.assertIn("凛冽的霜风拍打着星塔外廊的琉璃窗", md_full)
            self.assertNotIn("接下来你可以", md_full)

            # HTTP route mode isolation: API mode must NEVER invoke Antigravity transcript recovery
            import os
            from core.llm_api import LLMApiManager

            prev_env = os.environ.get("AGY_BRAIN_DIR")
            os.environ["AGY_BRAIN_DIR"] = str(brain)
            web_ui.TavernRequestHandler.store = store
            srv = web_ui.ThreadingHTTPServer(("127.0.0.1", 0), web_ui.TavernRequestHandler)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                mgr = LLMApiManager(store)
                mgr.set_engine_mode("api")
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/session/export_info?session_id={sess['id']}&recover_agy=1",
                    timeout=5,
                ) as r:
                    info_api = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(info_api["engine_mode"], "api")
                    self.assertEqual(info_api["recovered_count"], 0)
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/session/export?format=html&session_id={sess['id']}&recover_agy=1",
                    timeout=5,
                ) as r:
                    html_api = r.read().decode("utf-8")
                    self.assertNotIn("凛冽的霜风拍打着星塔外廊的琉璃窗", html_api)

                mgr.set_engine_mode("antigravity")
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/session/export_info?session_id={sess['id']}",
                    timeout=5,
                ) as r:
                    info_agy = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(info_agy["engine_mode"], "antigravity")
                    self.assertEqual(info_agy["recovered_count"], 2)
            finally:
                srv.shutdown()
                srv.server_close()
                if prev_env is None:
                    os.environ.pop("AGY_BRAIN_DIR", None)
                else:
                    os.environ["AGY_BRAIN_DIR"] = prev_env

    def test_entity_avatar_persists_across_turn_commit_and_rewind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = _seed_sandbox(root)
            sess = store.start_session(scenario_id="sc_north")

            # 1. Discover an NPC on floor 2, then assign a custom avatar
            r1 = store.commit_turn(
                user_input="偶遇赵可唯",
                assistant_reply="赵可唯微微颔首。",
                npcs_spec=["赵可唯|企业女高管|干练冷静|友善|在咖啡馆|65"],
                session_id=sess["id"],
            )
            fl1 = int(r1["floor"])
            sample_png = generate_fallback_png("zhao_kewei_seed", 64, 64)
            saved = save_target_avatar(store, "entity", "赵可唯", sample_png, session_id=sess["id"])
            av_key = saved["avatar_key"]
            self.assertTrue((store.avatars_dir / f"{av_key}.png").exists())

            # 2. Run another turn updating the same NPC via --npc (merge_entity_record)
            store.commit_turn(
                user_input="继续和她聊聊画展",
                assistant_reply="她轻笑着接过咖啡。",
                npcs_spec=["赵可唯|企业女高管|柔和欣赏|倾心|陪同观展|好感=78"],
                session_id=sess["id"],
            )
            sess_after = store.get_session(session_id=sess["id"])
            ent_after = sess_after["entities"]["赵可唯"]
            self.assertEqual(ent_after.get("avatar_key"), av_key)
            self.assertEqual(ent_after.get("status"), "陪同观展")
            self.assertEqual(ent_after.get("affection"), 78)

            # 3. Rewind to floor fl1: avatar_key preserved
            store.rewind(fl1, session_id=sess["id"])
            sess_rewound = store.get_session(session_id=sess["id"])
            self.assertEqual(sess_rewound["entities"]["赵可唯"].get("avatar_key"), av_key)

            # 4. Also verify web_ui.build_state_payload auto-recovers avatar even if legacy session lacked avatar_key
            sess_rewound["entities"]["赵可唯"].pop("avatar_key", None)
            store.save_session(sess_rewound)
            state_payload = web_ui.build_state_payload(store)
            ents_ui = {e["id"]: e for e in state_payload["active_session"]["entities"]}
            self.assertIsNotNone(ents_ui["赵可唯"]["avatar"])
            self.assertIn(av_key, ents_ui["赵可唯"]["avatar"])

            # 5. Explicitly deleting the avatar removes disk file and never resurrects via fallback
            self.assertTrue(delete_target_avatar(store, "entity", "赵可唯", session_id=sess["id"]))
            self.assertFalse((store.avatars_dir / f"{av_key}.png").exists())
            state_after_del = web_ui.build_state_payload(store)
            ents_after_del = {e["id"]: e for e in state_after_del["active_session"]["entities"]}
            self.assertIsNone(ents_after_del["赵可唯"]["avatar"])

    def test_large_txt_raw_stream_import_over_20mb(self) -> None:
        import base64
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        from urllib.parse import quote
        import web_ui

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = TavernStore(root)

            class _BoundHandler(web_ui.TavernRequestHandler):
                def log_message(self, format: str, *args: object) -> None:
                    return

            _BoundHandler.store = store
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _BoundHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Build a >22 MB UTF-8 Chinese TXT novel and stream as raw octet-stream
                para = ("夜色深沉，古城钟声回荡在石板街巷之间，少年握紧手中长剑望向远方星海。\n" * 12000)
                chapters_raw = []
                for idx in range(1, 21):
                    chapters_raw.append(f"第{idx}章 风起青萍之末\n\n{para}\n")
                big_bytes = "".join(chapters_raw).encode("utf-8")
                self.assertGreater(len(big_bytes), 22 * 1024 * 1024)

                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
                fname_q = quote("超长网文测试22MB.txt")
                conn.request(
                    "POST",
                    f"/api/import/novel?filename={fname_q}",
                    body=big_bytes,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Origin": f"http://127.0.0.1:{port}",
                    },
                )
                resp = conn.getresponse()
                payload = json.loads(resp.read().decode("utf-8"))
                conn.close()

                self.assertEqual(resp.status, 200)
                self.assertTrue(payload.get("ok"))
                nv = payload["novel"]
                self.assertEqual(nv["title"], "超长网文测试22MB")
                self.assertEqual(nv["chapter_count"], 20)
                self.assertGreater(nv["total_chars"], 7_000_000)

                # 2. Legacy JSON+base64 path remains backward-compatible
                small_txt = "第一章 初遇\n\n" + ("微风拂过樱花树下，星辰闪烁。" * 10)
                jbody = json.dumps(
                    {
                        "filename": "旧接口兼容.txt",
                        "data_base64": base64.b64encode(small_txt.encode("utf-8")).decode("ascii"),
                    }
                ).encode("utf-8")
                conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn2.request(
                    "POST",
                    "/api/import/novel",
                    body=jbody,
                    headers={
                        "Content-Type": "application/json",
                        "Origin": f"http://127.0.0.1:{port}",
                    },
                )
                resp2 = conn2.getresponse()
                payload2 = json.loads(resp2.read().decode("utf-8"))
                conn2.close()
                self.assertEqual(resp2.status, 200)
                self.assertTrue(payload2.get("ok"))
                self.assertEqual(payload2["novel"]["title"], "旧接口兼容")

                # 3. Over-limit Content-Length (>200MB) rejected cleanly with 413
                conn3 = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn3.putrequest("POST", "/api/import/novel?filename=huge.txt")
                conn3.putheader("Content-Type", "application/octet-stream")
                conn3.putheader("Origin", f"http://127.0.0.1:{port}")
                conn3.putheader("Content-Length", str(web_ui.MAX_NOVEL_UPLOAD_BYTES + 1024))
                conn3.endheaders()
                resp3 = conn3.getresponse()
                payload3 = json.loads(resp3.read().decode("utf-8"))
                conn3.close()
                self.assertEqual(resp3.status, 413)
                self.assertIn("200MB", payload3.get("error", ""))
            finally:
                srv.shutdown()
                srv.server_close()

    def test_custom_background_upload_replace_reject_and_clear(self) -> None:
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        import web_ui

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = TavernStore(root)

            class _BoundHandler(web_ui.TavernRequestHandler):
                def log_message(self, format: str, *args: object) -> None:
                    return

            _BoundHandler.store = store
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _BoundHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                def _req(method: str, path: str, body: bytes | None = None, ctype: str = "application/json"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    headers = {"Origin": f"http://127.0.0.1:{port}"}
                    if body is not None:
                        headers["Content-Type"] = ctype
                    conn.request(method, path, body=body, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    ct = resp.getheader("Content-Type", "")
                    conn.close()
                    return resp.status, ct, raw

                # 1. Initially empty
                st, _, raw = _req("GET", "/api/bg/info")
                self.assertEqual(st, 200)
                self.assertFalse(json.loads(raw.decode("utf-8"))["has_bg"])
                st404, _, _ = _req("GET", "/api/bg/current")
                self.assertEqual(st404, 404)

                # 2. Reject invalid non-image bytes
                st_bad, _, raw_bad = _req("POST", "/api/bg/upload", b"not-an-image-file-1234", "application/octet-stream")
                self.assertEqual(st_bad, 400)
                self.assertIn("不支持的图片格式", json.loads(raw_bad.decode("utf-8")).get("error", ""))

                # 3. Upload valid PNG via raw binary stream
                png_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 64)
                st_png, _, raw_png = _req("POST", "/api/bg/upload", png_bytes, "image/png")
                self.assertEqual(st_png, 200)
                info_png = json.loads(raw_png.decode("utf-8"))
                self.assertTrue(info_png["has_bg"])
                self.assertEqual(info_png["mime"], "image/png")

                st_get, ct_get, got_bytes = _req("GET", "/api/bg/current")
                self.assertEqual(st_get, 200)
                self.assertEqual(ct_get, "image/png")
                self.assertEqual(got_bytes, png_bytes)

                # 4. Replace with JPEG: old PNG cleaned up automatically
                jpg_bytes = b"\xff\xd8\xff\xe0" + (b"\x11" * 64)
                st_jpg, _, raw_jpg = _req("POST", "/api/bg/upload", jpg_bytes, "image/jpeg")
                self.assertEqual(st_jpg, 200)
                self.assertEqual(json.loads(raw_jpg.decode("utf-8"))["mime"], "image/jpeg")
                self.assertFalse((store.data_dir / "backgrounds" / "custom_bg.png").exists())
                self.assertTrue((store.data_dir / "backgrounds" / "custom_bg.jpg").exists())

                # 5. Clear custom background
                st_clr, _, raw_clr = _req("POST", "/api/bg/clear", b"{}", "application/json")
                self.assertEqual(st_clr, 200)
                self.assertFalse(json.loads(raw_clr.decode("utf-8"))["has_bg"])
                st_after, _, _ = _req("GET", "/api/bg/current")
                self.assertEqual(st_after, 404)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_empty_assistant_node_recovers_antigravity_prose(self) -> None:
        from core.agy_transcript import needs_prose_recovery, recover_antigravity_prose

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            store = _seed_sandbox(td_path / "repo")
            sess = store.start_session(scenario_id="sc_north", conv_id="conv_empty_prose")
            # Simulate an Antigravity turn-commit where both --brief and --reply were omitted
            store.commit_turn(
                user_input="推开塔门",
                assistant_reply="",
                summary_only=False,
                session_id=sess["id"],
            )
            sess_loaded = store.get_session(sess["id"])
            chain = store.get_branch_chain(sess_loaded)
            last_node = chain[-1]
            self.assertEqual(last_node["role"], "assistant")
            self.assertEqual(last_node["swipes"], [""])
            self.assertTrue(needs_prose_recovery(last_node))

            # Seed fake Antigravity transcript matching floor 2
            brain_root = td_path / "brain"
            log_dir = brain_root / "conv_empty_prose" / ".system_generated" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            commit_stdout = (
                "Command exited with code 0.\n\nCommand output:\n"
                + json.dumps(
                    {
                        "ok": True,
                        "session_id": sess["id"],
                        "branch": "main",
                        "floor": last_node["floor"],
                    },
                    ensure_ascii=False,
                )
            )
            full_prose = (
                "厚重的铁门在风雪中缓缓洞开，星塔深处传来清越钟鸣，穹顶折射出细碎的银白微光。"
                "霜华停在长廊尽头回眸望向你，指尖轻轻拂过腰间星晶，声音在寒风里却格外沉稳清晰。\n\n"
                "“你终于来了，风暴比预计提早了半小时，我们得立刻检查信标回路。”"
            )
            records = [
                {"step_index": 1, "type": "GENERIC", "content": commit_stdout},
                {
                    "step_index": 2,
                    "type": "PLANNER_RESPONSE",
                    "content": full_prose + "\n\n**接下来你可以：**\n- **A.** 走上前去",
                },
            ]
            (log_dir / "transcript_full.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                encoding="utf-8",
            )

            rec = recover_antigravity_prose(store, sess_loaded, chain, brain_dir=brain_root)
            self.assertEqual(rec["recovered_count"], 1)
            self.assertIn("星塔深处传来清越钟鸣", rec["prose_by_floor"][last_node["floor"]])

            # Also verify exporter recovers the empty floor seamlessly
            _, md_text = export_session_markdown(
                store, session_id=sess["id"], recover_antigravity=True, brain_dir=brain_root
            )
            self.assertIn("星塔深处传来清越钟鸣", md_text)

    def test_export_session_epub_valid_structure_ooc_clean_and_roundtrip(self) -> None:
        import xml.etree.ElementTree as ET
        from core.exporter import export_session_epub
        from core.novel_parsers import parse_novel_bytes

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            store = _seed_sandbox(root)
            sample_png = generate_fallback_png("epub_cover_seed", 64, 64)
            (store.avatars_dir / "char_frost.png").write_bytes(sample_png)
            sess = store.start_session(scenario_id="sc_north")
            store.commit_turn(
                user_input="踏入星塔正门",
                assistant_reply=(
                    "风雪顺着门缝卷进星塔大厅，石柱上的符文依次亮起。\n\n"
                    "(OOC: 本段调试信息不应出现在电子书中)\n\n"
                    "霜华抬起手，替你挡住了迎面扑来的寒气。\n\n"
                    "接下来你可以：\n"
                    "A. 走近祭坛\n"
                    "B. 询问塔顶情况"
                ),
                session_id=sess["id"],
            )
            fname, epub_bytes = export_session_epub(
                store,
                session_id=sess["id"],
                recover_antigravity=False,
                strip_ooc=True,
            )
            self.assertTrue(fname.endswith(".epub"))
            with zipfile.ZipFile(io.BytesIO(epub_bytes), "r") as zf:
                infos = zf.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("mimetype"), b"application/epub+zip")
                names = set(zf.namelist())
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/toc.ncx", names)
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/cover.png", names)
                # Validate XML well-formedness for OPF/NCX/nav/chapters
                for xml_name in ("OEBPS/content.opf", "OEBPS/toc.ncx", "OEBPS/nav.xhtml", "OEBPS/title.xhtml", "OEBPS/ch_0001.xhtml"):
                    ET.fromstring(zf.read(xml_name))
                ch_xml = "".join(zf.read(n).decode("utf-8") for n in names if n.startswith("OEBPS/ch_"))
                self.assertIn("风雪顺着门缝卷进星塔大厅", ch_xml)
                self.assertNotIn("本段调试信息不应出现在电子书中", ch_xml)
                self.assertNotIn("接下来你可以", ch_xml)

            # Verify our own EPUB parser reads the exported EPUB back cleanly
            parsed = parse_novel_bytes(fname, epub_bytes)
            self.assertEqual(parsed.get("format"), "epub")
            self.assertGreaterEqual(len(parsed.get("chapters") or []), 1)
            self.assertIn("风雪顺着门缝卷进星塔大厅", str(parsed.get("full_text") or ""))

    def test_publish_session_to_bookshelf_and_http_routes(self) -> None:
        from core.exporter import publish_session_to_bookshelf

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            store = _seed_sandbox(root)
            sample_png = generate_fallback_png("shelf_cover_seed", 64, 64)
            (store.avatars_dir / "char_frost.png").write_bytes(sample_png)
            sess = store.start_session(scenario_id="sc_north")
            store.commit_turn(
                user_input="点亮第一盏灯",
                assistant_reply="青色微光驱散了大厅里的寒意。\n\n（OOC：测试清理）\n\n霜华轻轻呼出一口气。",
                session_id=sess["id"],
            )

            res1 = publish_session_to_bookshelf(store, session_id=sess["id"], recover_antigravity=False, strip_ooc=True)
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["novel_id"].startswith("story_"))
            self.assertIn(f"/m?novel={res1['novel_id']}", res1["reader_url"])
            novel_dir = store.data_dir / "novels" / res1["novel_id"]
            self.assertTrue((novel_dir / "manifest.json").is_file())
            self.assertTrue((novel_dir / "cover.png").is_file())
            ch_txt = "\n".join(
                p.read_text(encoding="utf-8")
                for p in sorted((novel_dir / "chapters").glob("ch_*.txt"))
            )
            self.assertIn("青色微光驱散了大厅里的寒意", ch_txt)
            self.assertNotIn("测试清理", ch_txt)

            # Re-publishing the same session+branch updates in place (idempotent novel_id)
            res2 = publish_session_to_bookshelf(store, session_id=sess["id"], recover_antigravity=False, strip_ooc=True)
            self.assertEqual(res1["novel_id"], res2["novel_id"])

            # Verify HTTP GET /api/session/export?format=epub and POST /api/session/publish_to_shelf
            web_ui.TavernRequestHandler.store = store
            srv = web_ui.ThreadingHTTPServer(("127.0.0.1", 0), web_ui.TavernRequestHandler)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/session/export?format=epub&session_id={sess['id']}&recover_agy=0&strip_ooc=1",
                    timeout=5,
                ) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("application/epub+zip", r.headers.get("Content-Type", ""))
                    body_epub = r.read()
                    self.assertTrue(body_epub.startswith(b"PK\x03\x04"))

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/session/publish_to_shelf",
                    data=json.dumps({"session_id": sess["id"], "recover_agy": False, "strip_ooc": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r2:
                    self.assertEqual(r2.status, 200)
                    payload = json.loads(r2.read().decode("utf-8"))
                    self.assertTrue(payload["ok"])
                    self.assertEqual(payload["novel_id"], res1["novel_id"])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
