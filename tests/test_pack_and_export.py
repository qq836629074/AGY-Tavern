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
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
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


if __name__ == "__main__":
    unittest.main()
