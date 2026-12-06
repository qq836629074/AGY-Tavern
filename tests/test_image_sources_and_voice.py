"""Unit tests for core.image_sources (multi-source + health probe + cropper) and core.voice_pack."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from core.image_sources import (
    DEFAULT_IMAGE_SOURCES,
    apply_media_selection,
    decode_data_url_image,
    fetch_remote_image_for_proxy,
    load_image_sources,
    save_image_sources,
    search_media_candidates,
    test_image_sources,
)
from core.session import TavernStore
from core.voice_pack import (
    download_and_install_voice_pack,
    get_voice_pack_manifest,
    install_voice_pack_from_zip_bytes,
    uninstall_voice_pack,
    upload_custom_voice_clip,
)

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0bIDATx\x9cc`\x00"
    b"\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/octet-stream"):
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ImageSourcesAndVoicePackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = TavernStore(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_save_custom_image_sources(self) -> None:
        defaults = load_image_sources(self.store)
        ids = {s["id"] for s in defaults}
        self.assertIn("prts_wiki", ids)
        self.assertIn("biligame_wiki", ids)
        self.assertIn("moegirl_uk", ids)
        self.assertIn("wallhaven", ids)
        self.assertIn("konachan", ids)
        self.assertIn("yandere", ids)

        custom_list = list(defaults) + [{
            "id": "my_wiki",
            "name": "自建 Wiki",
            "type": "custom_json",
            "base_url": "https://example.org/search?q={query}",
            "roles": ["sprite", "avatar"],
            "enabled": True,
            "priority": 5,
        }]
        saved = save_image_sources(self.store, custom_list)
        self.assertTrue(any(s["id"] == "my_wiki" and not s["builtin"] for s in saved))
        self.assertEqual(saved[0]["id"], "my_wiki")

    def test_health_probe_success_and_timeout(self) -> None:
        def fake_open(req, timeout=5.0):
            if "prts.wiki" in req.full_url:
                return _FakeResp(b'{"query":{}}', 200)
            raise TimeoutError("timed out")

        with mock.patch("core.image_sources._open_public_url", side_effect=fake_open), \
             mock.patch("core.image_sources._validate_public_http_url", side_effect=lambda u: u):
            res = test_image_sources(self.store, source_ids=["prts_wiki", "moegirl_uk"], timeout=2.0)
        by_id = {r["id"]: r for r in res}
        self.assertTrue(by_id["prts_wiki"]["ok"])
        self.assertFalse(by_id["moegirl_uk"]["ok"])
        self.assertIn("超时", by_id["moegirl_uk"]["message"])

    def test_search_media_candidates_prts_and_wallhaven(self) -> None:
        def fake_urlopen(req, timeout=5.0):
            u = req.full_url
            if "prts.wiki" in u:
                return _FakeResp(json.dumps({
                    "query": {"allimages": [{"name": "立绘_凯尔希_1.png", "url": "https://media.prts.wiki/k1.png", "width": 1024, "height": 1024}]}
                }).encode("utf-8"))
            if "wallhaven.cc" in u:
                return _FakeResp(json.dumps({
                    "data": [{"id": "wh1", "path": "https://w.wallhaven.cc/full/wh1.jpg", "thumbs": {"large": "https://th.wallhaven.cc/wh1.jpg"}, "dimension_x": 1920, "dimension_y": 1080}]
                }).encode("utf-8"))
            return _FakeResp(b"{}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            sp = search_media_candidates(self.store, kind="sprite", query="凯尔希", source_ids=["prts_wiki"])
            self.assertEqual(len(sp["candidates"]), 1)
            self.assertEqual(sp["candidates"][0]["source_id"], "prts_wiki")

            sc = search_media_candidates(self.store, kind="scene", location="罗德岛舰桥", source_ids=["wallhaven"])
            self.assertEqual(len(sc["candidates"]), 1)
            self.assertEqual(sc["candidates"][0]["source_id"], "wallhaven")

    def test_crop_data_url_and_proxy_ssrf_guard(self) -> None:
        b64_url = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode("ascii")
        raw, ext = decode_data_url_image(b64_url)
        self.assertEqual(ext, ".png")
        self.assertEqual(raw, TINY_PNG)

        res_av = apply_media_selection(self.store, kind="avatar", target_key="kaltsit", image_b64=b64_url)
        self.assertTrue(res_av["ok"])
        self.assertIn("/api/avatars/kaltsit.png", res_av["avatar_url"])

        res_sp = apply_media_selection(self.store, kind="sprite", target_key="kaltsit", slot="normal", image_b64=b64_url)
        self.assertTrue(res_sp["ok"])
        self.assertTrue(res_sp["has_dedicated_sprite"])

        with self.assertRaises(ValueError):
            fetch_remote_image_for_proxy("http://127.0.0.1:8765/api/state")
        # RFC1918 private LAN & non-HTTP schemes must be blocked across proxy & apply_media_selection
        for bad_url in (
            "http://10.0.0.1/secret.png",
            "http://172.16.0.9/secret.png",
            "http://192.168.1.10/secret.png",
            "file:///C:/Windows/win.ini",
        ):
            with self.assertRaises(ValueError):
                fetch_remote_image_for_proxy(bad_url)
            with self.assertRaises(ValueError):
                apply_media_selection(self.store, kind="sprite", target_key="kaltsit", image_url=bad_url)

        # Redirect to loopback must be blocked by _PublicOnlyRedirectHandler
        import urllib.request
        from core.image_sources import _PublicOnlyRedirectHandler
        redir = _PublicOnlyRedirectHandler()
        dummy_req = urllib.request.Request("https://example.com/start.png")
        with self.assertRaises(ValueError):
            redir.redirect_request(dummy_req, None, 302, "Found", {}, "http://127.0.0.1:8765/secret.png")

    def test_multiformat_avatar_cleanup_worldpack_and_sprite_etag_invalidation(self) -> None:
        from core.avatar_gen import avatar_url_if_exists, delete_target_avatar, save_target_avatar
        from core.pack import export_world_pack, import_world_pack, inspect_world_pack
        import web_ui

        self.store._write_json(
            self.store.chars_dir / "ghost_hero.json",
            {"id": "ghost_hero", "name": "幻影测试", "description": "test"},
        )
        jpg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 128
        (self.store.avatars_dir / "ghost_hero.jpg").write_bytes(jpg_bytes)
        self.assertIn("ghost_hero.jpg", avatar_url_if_exists(self.store.avatars_dir, "ghost_hero") or "")

        # Export & inspect world pack must include non-PNG .jpg avatar
        self.store.save_scenario({
            "id": "sc_jpg_av",
            "name": "多格式头像剧本",
            "recommended_char": "ghost_hero",
            "recommended_cast": ["ghost_hero"],
        })
        _fname, pack_bytes = export_world_pack(self.store, "sc_jpg_av")
        insp = inspect_world_pack(self.store, pack_bytes)
        self.assertEqual(len(insp["items"]["avatars"]), 1)
        self.assertEqual(insp["items"]["avatars"][0]["name"], "ghost_hero.jpg")

        # Re-importing into a clean store preserves .jpg avatar
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td2:
            s2 = TavernStore(Path(td2))
            import_world_pack(s2, pack_bytes, conflict_policy="overwrite")
            self.assertTrue((s2.avatars_dir / "ghost_hero.jpg").is_file())

        # Saving PNG avatar must clean up old .jpg so no ghost avatar resurrects
        save_target_avatar(self.store, "character", "ghost_hero", TINY_PNG)
        self.assertTrue((self.store.avatars_dir / "ghost_hero.png").is_file())
        self.assertFalse((self.store.avatars_dir / "ghost_hero.jpg").exists())

        # Deleting avatar must remove .webp/.jpg/.png altogether
        (self.store.avatars_dir / "ghost_hero.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64)
        delete_target_avatar(self.store, "character", "ghost_hero")
        self.assertIsNone(avatar_url_if_exists(self.store.avatars_dir, "ghost_hero"))

        # ETag MUST change when a nested sprite under data/avatars/<key>/sprites/ is written or updated
        etag_before = web_ui.compute_data_etag(self.store)
        b64_url = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode("ascii")
        apply_media_selection(self.store, kind="sprite", target_key="ghost_hero", slot="normal", image_b64=b64_url)
        etag_after_create = web_ui.compute_data_etag(self.store)
        self.assertNotEqual(etag_before, etag_after_create)

        # Overwriting the same normal.png with different size MUST also change ETag
        bigger_png = TINY_PNG + b"\x00" * 40
        b64_big = "data:image/png;base64," + base64.b64encode(bigger_png).decode("ascii")
        apply_media_selection(self.store, kind="sprite", target_key="ghost_hero", slot="normal", image_b64=b64_big)
        etag_after_crop = web_ui.compute_data_etag(self.store)
        self.assertNotEqual(etag_after_create, etag_after_crop)

    def test_optional_voice_pack_lifecycle(self) -> None:
        # Initially uninstalled -> Scheme B
        m0 = get_voice_pack_manifest(self.store)
        self.assertFalse(m0["installed"])
        self.assertEqual(m0["clip_count"], 0)

        # Install from zip bytes (supports nested archetypes + actors)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("pack/archetypes/cool_f/serious/01.mp3", b"ID3" + b"\x00" * 128)
            zf.writestr("pack/actors/凯尔希/normal/hmm.ogg", b"OggS" + b"\x00" * 128)
            zf.writestr("pack/manifest.json", json.dumps({"name": "test-pack", "version": "1.0"}))
        m1 = install_voice_pack_from_zip_bytes(self.store, buf.getvalue(), source_label="unit-test")
        self.assertTrue(m1["installed"])
        self.assertEqual(m1["clip_count"], 2)
        self.assertIn("cool_f", m1["archetypes"])
        self.assertIn("凯尔希", m1["actors"])

        # Upload custom single clip
        m2 = upload_custom_voice_clip(
            self.store,
            scope="archetypes",
            bucket="sweet_f",
            mood="happy",
            filename="yay.mp3",
            raw=b"ID3" + b"\x11" * 128,
        )
        self.assertEqual(m2["clip_count"], 3)
        self.assertIn("sweet_f", m2["archetypes"])

        # Mirror-fallback online install mock
        zip_payload = buf.getvalue()
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(zip_payload)):
            m3 = download_and_install_voice_pack(self.store, custom_url="https://github.com/test/repo/releases/download/v1/vp.zip")
            self.assertTrue(m3["installed"])

        # Uninstall cleanly returns to Scheme B
        m4 = uninstall_voice_pack(self.store)
        self.assertFalse(m4["installed"])
        self.assertEqual(m4["clip_count"], 0)

    def test_acg_doctor_parsing_and_oc_visual_search(self) -> None:
        from core import auto_sprite

        ip, core = auto_sprite.parse_acg_query("明日方舟博士")
        self.assertEqual(ip, "arknights")
        self.assertEqual(core, "博士")
        self.assertEqual(auto_sprite._lookup_acg_booru_tag("明日方舟博士"), "doctor_(arknights)")
        self.assertFalse(auto_sprite.is_likely_original_character("明日方舟博士"))

        # Original Character (OC) with visual description should route to visual mode & exclude OC name
        self.assertTrue(
            auto_sprite.is_likely_original_character(
                "林晚舟",
                description="银发蓝瞳，身穿黑风衣的高冷少年侦探",
            )
        )
        vq = auto_sprite.build_oc_visual_query(
            "林晚舟",
            description="银发蓝瞳，身穿黑风衣的高冷少年侦探",
            kind="sprite",
        )
        self.assertNotIn("林晚舟", vq)
        self.assertIn("银发", vq)
        self.assertIn("蓝瞳", vq)

        # Original Character without concrete visual traits SHOULD allow general anime bystander pool (1girl/solo)
        called_urls: list[str] = []

        def spy_urlopen(req, timeout=5.0):
            called_urls.append(req.full_url)
            return _FakeResp(b"[]", 200)

        with mock.patch("urllib.request.urlopen", side_effect=spy_urlopen):
            res_oc = search_media_candidates(
                self.store,
                kind="sprite",
                query="林小羽",
                name="林小羽",
                description="一个普通的路人少女",
                source_ids=["safebooru"],
            )
        self.assertIn("1girl", res_oc["effective_tags"])
        self.assertTrue(len(called_urls) >= 1)

        # Explicit random bystander mode also works cleanly
        with mock.patch("urllib.request.urlopen", side_effect=spy_urlopen):
            res_rand = search_media_candidates(
                self.store,
                kind="avatar",
                name="林小羽",
                search_mode="random",
                source_ids=["safebooru"],
            )
        self.assertEqual(res_rand["search_mode_used"], "random")
        self.assertIn("1girl", res_rand["effective_tags"])

        # Built-in sources include Bing CN and Baidu Images
        ids = {s["id"] for s in load_image_sources(self.store)}
        self.assertIn("bing_cn", ids)
        self.assertIn("baidu_img", ids)

    def test_ba_universal_voice_dir_mount_and_aliases(self) -> None:
        from core.voice_pack import (
            mount_local_voice_dir,
            resolve_mounted_voice_file,
            unmount_local_voice_dir,
        )

        ba_root = Path(self._tmp.name) / "BA_Full_Voice"
        (ba_root / "JP" / "Hina").mkdir(parents=True, exist_ok=True)
        (ba_root / "JP" / "Shiroko").mkdir(parents=True, exist_ok=True)
        hina_file = ba_root / "JP" / "Hina" / "Hina_Battle_In_1.ogg"
        shiroko_file = ba_root / "JP" / "Shiroko" / "JP_Shiroko_MemorialLobby_2.ogg"
        flat_arona = ba_root / "Arona_Cafe_Act_1.ogg"
        hina_file.write_bytes(b"OggS" + b"\x01" * 128)
        shiroko_file.write_bytes(b"OggS" + b"\x02" * 128)
        flat_arona.write_bytes(b"OggS" + b"\x03" * 128)

        m = mount_local_voice_dir(self.store, str(ba_root))
        self.assertTrue(m["installed"])
        self.assertEqual(m["clip_count"], 3)
        self.assertIn("hina", m["actors"])
        self.assertIn("serious", m["actors"]["hina"])
        self.assertIn("shiroko", m["actors"])
        self.assertIn("shy", m["actors"]["shiroko"])
        self.assertIn("arona", m["actors"])
        self.assertIn("happy", m["actors"]["arona"])
        self.assertIn("日奈", m["actor_aliases"].get("hina", []))
        self.assertIn("白子", m["actor_aliases"].get("shiroko", []))

        # Safe streaming resolution + path traversal rejection
        resolved = resolve_mounted_voice_file(self.store, 0, "JP/Hina/Hina_Battle_In_1.ogg")
        self.assertEqual(resolved, hina_file.resolve())
        self.assertIsNone(resolve_mounted_voice_file(self.store, 0, "../../secret.txt"))

        # Unmounting removes config link without deleting original files
        m2 = unmount_local_voice_dir(self.store, str(ba_root))
        self.assertFalse(m2["installed"])
        self.assertTrue(hina_file.is_file())

    def test_online_dual_voice_libraries_cache_and_binding(self) -> None:
        from core.online_voices import (
            fetch_or_cache_ak_clip,
            fetch_or_cache_ba_clip,
            sync_ba_schaledb_index,
        )
        from core.voice_pack import bind_character_voice

        # Out-of-the-box online dual libraries (BA female + Arknights female + Arknights male) are ready without local files
        m = get_voice_pack_manifest(self.store)
        self.assertTrue(m["online_ready"])
        self.assertTrue(m["has_any_voice"])
        self.assertIn("ba:hina", m["online_actors"])
        self.assertIn("ak:char_002_amiya", m["online_actors"])
        self.assertIn("ak:char_172_svrash", m["online_actors"])
        self.assertGreaterEqual(m["ak_female_count"], 50)
        self.assertGreaterEqual(m["ak_male_count"], 35)
        genders = {x["gender"] for x in m["online_actor_meta"]}
        self.assertEqual(genders, {"female", "male"})

        # Verify multi-tier task planner scales up from curated -> standard -> full
        from core.online_voices import _build_offline_download_tasks
        t_cur = _build_offline_download_tasks(self.store, tier="curated", scope="ak_all", ak_lang="jp")
        t_std = _build_offline_download_tasks(self.store, tier="standard", scope="ak_all", ak_lang="jp")
        t_full = _build_offline_download_tasks(self.store, tier="full", scope="ak_all", ak_lang="jp")
        self.assertLess(len(t_cur), len(t_std))
        self.assertLess(len(t_std), len(t_full))

        # Bind & unbind character voice actor
        mb = bind_character_voice(self.store, "博士", "ak:char_172_svrash")
        self.assertEqual(mb["actor_bindings"].get("博士"), "ak:char_172_svrash")
        mu = bind_character_voice(self.store, "博士", "")
        self.assertNotIn("博士", mu["actor_bindings"])

        # On-demand fetch + atomic local cache (second call must hit local disk without HTTP)
        fake_mp3 = b"ID3" + b"\x04" * 512
        calls = {"n": 0}

        def spy_fetch(req, timeout=12.0):
            calls["n"] += 1
            return _FakeResp(fake_mp3, 200, "audio/mpeg")

        with mock.patch("urllib.request.urlopen", side_effect=spy_fetch):
            b1, mime1 = fetch_or_cache_ba_clip(self.store, "jp_hina/hina_title.mp3")
            b2, _ = fetch_or_cache_ba_clip(self.store, "jp_hina/hina_title.mp3")
            a1, mime2 = fetch_or_cache_ak_clip(self.store, "cn", "char_172_svrash", "cn_034.mp3")
            a2, _ = fetch_or_cache_ak_clip(self.store, "cn", "char_172_svrash", "cn_034.mp3")

        self.assertEqual(b1, fake_mp3)
        self.assertEqual(b2, fake_mp3)
        self.assertEqual(a1, fake_mp3)
        self.assertEqual(a2, fake_mp3)
        self.assertEqual(mime1, "audio/mpeg")
        self.assertEqual(mime2, "audio/mpeg")
        self.assertEqual(calls["n"], 2)  # Only 2 network fetches total; 2 cache hits!

        # Path traversal rejection
        with self.assertRaises(ValueError):
            fetch_or_cache_ba_clip(self.store, "../secret.mp3")
        with self.assertRaises(ValueError):
            fetch_or_cache_ak_clip(self.store, "jp", "../../etc", "cn_001.mp3")

        # Sync SchaleDB index with mocked payload
        stu_json = json.dumps({
            "10004": {"Id": 10004, "PathName": "Hina", "Name": "日奈", "School": "Gehenna"}
        }).encode("utf-8")
        voi_json = json.dumps({
            "10004": {
                "Battle": [{"Group": "BattleDefense1", "AudioClip": "jp_hina/hina_battle_defense_1.mp3", "Transcription": "嗯"}],
                "Normal": [{"Group": "UITitleIdle1", "AudioClip": "jp_hina/hina_title.mp3", "Transcription": "蔚蓝档案"}],
            }
        }).encode("utf-8")

        def mock_sync(req, timeout=20.0):
            return _FakeResp(stu_json if "students" in req.full_url else voi_json, 200, "application/json")

        with mock.patch("urllib.request.urlopen", side_effect=mock_sync):
            sr = sync_ba_schaledb_index(self.store)
        self.assertTrue(sr["ok"])
        self.assertEqual(sr["count"], 1)

    def test_image_search_pagination_and_random_rotation(self) -> None:
        seen_urls: list[str] = []

        def spy_urlopen(req, timeout=5.5):
            seen_urls.append(req.full_url)
            return _FakeResp(b"[]", 200)

        with mock.patch("urllib.request.urlopen", side_effect=spy_urlopen):
            r0 = search_media_candidates(
                self.store, kind="sprite", name="林小羽", search_mode="random",
                page=0, source_ids=["safebooru"],
            )
            r1 = search_media_candidates(
                self.store, kind="sprite", name="林小羽", search_mode="random",
                page=1, source_ids=["safebooru"],
            )
        self.assertEqual(r0["page"], 0)
        self.assertEqual(r1["page"], 1)
        self.assertNotEqual(r0["effective_query"], r1["effective_query"])
        self.assertTrue(any("pid=0" in u for u in seen_urls))
        self.assertTrue(any("pid=2" in u for u in seen_urls))

    def test_antigravity_live_prose_hydration_in_state(self) -> None:
        from core.agy_transcript import recover_antigravity_prose_cached

        # Create a mock Antigravity brain transcript matching a summary_only floor
        brain = Path(self._tmp.name) / "mock_brain"
        conv_logs = brain / "conv-live-001" / ".system_generated" / "logs"
        conv_logs.mkdir(parents=True, exist_ok=True)
        sess = {"id": "sess-live-1", "active_branch": "main", "bound_conv_id": "conv-live-001"}
        chain = [{
            "id": "n1", "floor": 2, "role": "assistant", "summary_only": True,
            "swipes": ["简短速记摘要"], "active_swipe": 0,
            "state": {"location": "罗德岛舰桥", "time": "21:00"},
            "timestamp": "2026-12-06T20:00:00",
        }]
        full_prose = (
            "深夜的罗德岛舰桥灯光柔和，全息战术沙盘在空气中泛起微弱的淡蓝涟漪。\n\n"
            "「博士，这么晚还在看作战报告吗？」银灰靠在舷窗旁，微微侧过头来，声音低沉而克制，"
            "「喀兰贸易的最新补给已经清点完毕，今晚就先到此为止吧。」\n\n"
            "---\n**接下来你可以：**\nA. 放下报告和他聊两句\nB. 继续复盘明天的行动"
        )
        lines = [
            json.dumps({
                "type": "GENERIC",
                "content": (
                    "Created At: 2026-12-06T20:00:00+08:00\nCompleted At: 2026-12-06T20:00:02+08:00\n"
                    "Command output:\n"
                    "Failed to find real location of C:\\Python\\python.exe\n"
                    '{"ok": true, "session_id": "sess-live-1", "branch": "main", "floor": 2, "loc": "罗德岛舰桥"}'
                ),
            }),
            json.dumps({"type": "PLANNER_RESPONSE", "content": full_prose}),
        ]
        (conv_logs / "transcript.jsonl").write_text("\n".join(lines), encoding="utf-8")

        rec = recover_antigravity_prose_cached(self.store, sess, chain, brain_dir=brain)
        self.assertEqual(rec["recovered_count"], 1)
        recovered = rec["prose_by_floor"][2]
        self.assertIn("罗德岛舰桥灯光柔和", recovered)
        self.assertNotIn("接下来你可以", recovered)

    def test_ssrf_allows_tun_fakeip_dns_while_blocking_private_and_literal_fakeip(self) -> None:
        from core.image_sources import _validate_public_http_url

        # Literal 198.18.x.x / RFC1918 / loopback URLs remain strictly blocked
        for bad in (
            "http://198.18.0.45/pic.png",
            "https://[fc00::1]/pic.png",
            "http://192.168.1.10/pic.png",
            "http://10.0.0.1/pic.png",
            "http://127.0.0.1:8765/pic.png",
        ):
            with self.assertRaises(ValueError):
                _validate_public_http_url(bad)

        # Public hostname resolving to Clash/Mihomo TUN FakeIP (198.18.0.0/15 or fc00::/18) MUST pass
        fake_v4 = [(2, 1, 0, "", ("198.18.0.45", 0))]
        with mock.patch("socket.getaddrinfo", return_value=fake_v4):
            self.assertEqual(
                _validate_public_http_url("https://media.prts.wiki/test.png"),
                "https://media.prts.wiki/test.png",
            )
        fake_v6 = [(23, 1, 0, "", ("fc00::1234", 0, 0, 0))]
        with mock.patch("socket.getaddrinfo", return_value=fake_v6):
            self.assertEqual(
                _validate_public_http_url("https://lain.bgm.tv/test.jpg"),
                "https://lain.bgm.tv/test.jpg",
            )

        # Public hostname DNS-rebinding to real RFC1918 / loopback / metadata MUST still be blocked
        for bad_ip in ("127.0.0.1", "10.0.0.5", "172.16.0.2", "192.168.31.1", "169.254.169.254", "fd00::1"):
            fam = 23 if ":" in bad_ip else 2
            addr = (bad_ip, 0, 0, 0) if ":" in bad_ip else (bad_ip, 0)
            with mock.patch("socket.getaddrinfo", return_value=[(fam, 1, 0, "", addr)]):
                with self.assertRaises(ValueError):
                    _validate_public_http_url("https://evil.example.com/pic.png")


if __name__ == "__main__":
    unittest.main()
