"""Unit tests for AGY-Tavern Decentralized Creative Workshop engine."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import pack as pack_mod
from core import workshop
from core.session import TavernStore


def _make_sample_pack_zip(extra_files: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"format": pack_mod.PACK_FORMAT, "version": 1, "name": "测试工坊包"}, ensure_ascii=False),
        )
        zf.writestr(
            "characters/ws_test_hero.json",
            json.dumps({
                "id": "ws_test_hero",
                "name": "测试勇者",
                "description": "工坊测试角色",
                "first_mes": "你好！",
            }, ensure_ascii=False),
        )
        for k, v in (extra_files or {}).items():
            zf.writestr(k, v)
    return buf.getvalue()


class TestWorkshop(unittest.TestCase):
    def setUp(self) -> None:
        workshop._CATALOG_CACHE.clear()

    def test_security_audit_blocks_executable_scripts_and_sha_mismatch(self):
        bad_zip = _make_sample_pack_zip({"characters/evil.js": b"alert(1);"})
        with self.assertRaises(ValueError) as ctx:
            workshop._audit_downloaded_pack_bytes(bad_zip)
        self.assertIn("安全拦截", str(ctx.exception))

        good_zip = _make_sample_pack_zip()
        with self.assertRaises(ValueError) as ctx2:
            workshop._audit_downloaded_pack_bytes(good_zip, expected_sha256="0" * 64)
        self.assertIn("SHA-256", str(ctx2.exception))

        novel_dir_zip = _make_sample_pack_zip({"novels/book1/ch1.txt": b"chapter 1"})
        with self.assertRaises(ValueError) as ctx3:
            workshop._audit_downloaded_pack_bytes(novel_dir_zip)
        self.assertTrue("未授权目录" in str(ctx3.exception) or "原著小说" in str(ctx3.exception))

        epub_zip = _make_sample_pack_zip({"lorebooks/book.epub": b"PK\x03\x04"})
        with self.assertRaises(ValueError) as ctx4:
            workshop._audit_downloaded_pack_bytes(epub_zip)
        self.assertIn("电子书", str(ctx4.exception))

    def test_byob_export_strips_novel_id_and_binds_local_novel(self):
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            novel_dir = store.data_dir / "novels" / "my_book_01"
            novel_dir.mkdir(parents=True, exist_ok=True)
            (novel_dir / "manifest.json").write_text(
                json.dumps({"id": "my_book_01", "title": "测试轻小说原著"}, ensure_ascii=False),
                encoding="utf-8",
            )
            sc_path = store.scenarios_dir / "dr_demo.json"
            sc_path.write_text(
                json.dumps(
                    {
                        "id": "dr_demo",
                        "name": "测试蒸馏剧本",
                        "direct_read_mode": True,
                        "source_novel_id": "my_book_01",
                        "acts": [{"id": "act1", "title": "第一幕"}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            _, raw_zip, _ = workshop.export_workshop_submission(
                store,
                pack_id="dr_demo_pack",
                name="测试蒸馏骨架包",
                category="scenario",
                author="Tester",
                description="仅含骨架",
                scenario_ids=["dr_demo"],
            )
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as ozf:
                inner = ozf.read("packs/dr_demo_pack/dr_demo_pack.agypack.zip")
            with zipfile.ZipFile(io.BytesIO(inner), "r") as izf:
                exported_sc = json.loads(izf.read("scenarios/dr_demo.json").decode("utf-8"))
            self.assertNotIn("source_novel_id", exported_sc)
            self.assertEqual(exported_sc["book_binding"]["recommended_book_title"], "测试轻小说原著")

            # Unbind then re-bind via BYOB API
            res_un = workshop.bind_local_novel_to_scenario(store, scenario_id="dr_demo", novel_id="")
            self.assertEqual(res_un["source_novel_id"], "")
            res_re = workshop.bind_local_novel_to_scenario(store, scenario_id="dr_demo", novel_id="my_book_01")
            self.assertEqual(res_re["source_novel_id"], "my_book_01")
            self.assertEqual(res_re["bound_title"], "测试轻小说原著")

    def test_catalog_install_and_update_detection(self):
        good_zip = _make_sample_pack_zip()
        sha = hashlib.sha256(good_zip).hexdigest()
        index_json = json.dumps({
            "schema_version": 1,
            "items": [{
                "id": "demo_hero_pack",
                "name": "测试勇者包",
                "category": "character",
                "author": "Tester",
                "version": "1.0.0",
                "description": "这是一个单元测试工坊包",
                "tags": ["测试"],
                "download_url": "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/packs/demo/demo.agypack.zip",
                "sha256": sha,
                "size_bytes": len(good_zip),
            }],
        }, ensure_ascii=False).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with mock.patch("core.workshop._fetch_bytes_with_mirrors", return_value=(index_json, "mock://index")):
                cat1 = workshop.fetch_workshop_catalog(store, force_refresh=True)
            self.assertEqual(len(cat1["items"]), 1)
            self.assertFalse(cat1["items"][0]["installed"])

            with mock.patch("core.workshop._fetch_bytes_with_mirrors", return_value=(good_zip, "mock://zip")):
                res = workshop.install_workshop_item(
                    store,
                    pack_id="demo_hero_pack",
                    download_url=cat1["items"][0]["download_url"],
                    name="测试勇者包",
                    version="1.0.0",
                    expected_sha256=sha,
                )
            self.assertTrue(res["ok"])
            self.assertTrue((store.chars_dir / "ws_test_hero.json").is_file())

            # Bump remote version to 1.2.0 and confirm update_available flips True
            index_v2 = index_json.replace(b'"1.0.0"', b'"1.2.0"')
            with mock.patch("core.workshop._fetch_bytes_with_mirrors", return_value=(index_v2, "mock://index2")):
                cat2 = workshop.fetch_workshop_catalog(store, force_refresh=True)
            self.assertTrue(cat2["items"][0]["installed"])
            self.assertTrue(cat2["items"][0]["update_available"])

    def test_export_workshop_submission_produces_valid_pr_archive(self):
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            (store.chars_dir / "sub_hero.json").write_text(
                json.dumps(
                    {
                        "id": "sub_hero",
                        "name": "投稿主角",
                        "description": "用于测试一键打包投稿",
                        "personality": "开朗",
                        "scenario": "酒馆大厅",
                        "first_mes": "欢迎来到创意工坊！",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            fname, raw_zip, info = workshop.export_workshop_submission(
                store,
                pack_id="my_first_pack",
                name="我的首个工坊作品",
                category="character",
                author="主人",
                version="1.0.0",
                description="自动化测试生成",
                tags=["原创", "测试"],
                character_ids=["sub_hero"],
            )
            self.assertEqual(fname, "my_first_pack_workshop_submit.zip")
            self.assertEqual(info["counts"]["characters"], 1)
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as ozf:
                names = set(ozf.namelist())
                self.assertIn("packs/my_first_pack/my_first_pack.agypack.zip", names)
                self.assertIn("packs/my_first_pack/meta.json", names)
                inner_bytes = ozf.read("packs/my_first_pack/my_first_pack.agypack.zip")
                workshop._audit_downloaded_pack_bytes(inner_bytes)

    def test_selective_directives_and_cover_image_export(self):
        # Minimal valid 1x1 PNG bytes
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            d1 = store.upsert_directive(title="规则A", content="内容A", scope="global")
            d2 = store.upsert_directive(title="规则B", content="内容B", scope="global")
            (store.chars_dir / "cov_char.json").write_text(
                json.dumps({"id": "cov_char", "name": "封面角色", "description": "desc", "first_mes": "hi"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (store.avatars_dir / "cov_char.png").write_bytes(png_bytes)
            (store.personas_dir / "detective_me.json").write_text(
                json.dumps({"id": "detective_me", "name": "雨夜侦探", "description": "玩家人设"}, ensure_ascii=False),
                encoding="utf-8",
            )

            # 1) Selective directive_ids exports ONLY d2, persona_ids exports persona, and auto-cover falls back to character avatar
            _, raw_zip, info = workshop.export_workshop_submission(
                store,
                pack_id="sel_dir_pack",
                name="精准规则与封面测试",
                category="character",
                author="Tester",
                description="测试按需规则与自动封面",
                character_ids=["cov_char"],
                persona_ids=["detective_me"],
                directive_ids=[d2["id"]],
            )
            self.assertEqual(info["counts"].get("directives"), 1)
            self.assertEqual(info["counts"].get("personas"), 1)
            self.assertTrue(info["has_cover"])
            with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as ozf:
                names = set(ozf.namelist())
                self.assertIn("packs/sel_dir_pack/cover.png", names)
                inner_bytes = ozf.read("packs/sel_dir_pack/sel_dir_pack.agypack.zip")
            with zipfile.ZipFile(io.BytesIO(inner_bytes), "r") as izf:
                self.assertIn("personas/detective_me.json", izf.namelist())
                exported_dirs = json.loads(izf.read("directives/directives.json").decode("utf-8"))
            self.assertEqual([d["id"] for d in exported_dirs], [d2["id"]])
            self.assertNotIn(d1["id"], [d["id"] for d in exported_dirs])

            # 2) Invalid cover bytes rejected
            with self.assertRaises(ValueError):
                workshop.export_workshop_submission(
                    store,
                    pack_id="bad_cov_pack",
                    name="非法封面测试",
                    description="测试拦截非图片封面",
                    character_ids=["cov_char"],
                    cover_bytes=b"<svg onload=alert(1)></svg>",
                )

    def test_novel_binding_unification_and_chapter_range_parsing(self):
        from core.chapter_grounding import (
            parse_act_chapter_range,
            parse_chapter_range_text,
            resolve_source_novel_id,
        )
        from core.pack import export_world_pack
        from core.tree_scenario_ops import update_scenario

        # 1) Flexible chapter parsing
        self.assertEqual(parse_chapter_range_text("1-3, 5"), [1, 2, 3, 5])
        self.assertEqual(parse_act_chapter_range({"id": "act1", "title": "序章", "source_chapters": [2, 3, 4]}), (2, 4))
        self.assertEqual(parse_act_chapter_range({"id": "act1", "title": "第3-6回 · 风起"}), (3, 6))
        self.assertEqual(parse_act_chapter_range({"id": "ch07_09", "title": "无编号标题"}), (7, 9))
        self.assertIsNone(parse_act_chapter_range({"id": "act1", "title": "纯原创无章号"}))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = TavernStore(root)
            novel_dir = store.data_dir / "novels" / "demo_book"
            (novel_dir / "chapters").mkdir(parents=True, exist_ok=True)
            (novel_dir / "manifest.json").write_text(
                json.dumps({"id": "demo_book", "title": "测试原著书"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (novel_dir / "chapters" / "0001.txt").write_text("第一章 测试内容", encoding="utf-8")

            sc_path = store.scenarios_dir / "custom_sc.json"
            sc_path.write_text(
                json.dumps(
                    {
                        "id": "custom_sc",
                        "name": "普通手写剧本",
                        "acts": [
                            {"id": "act1", "title": "开篇", "goal": "登场", "source_chapters": [1, 2]},
                            {"id": "act2", "title": "发展", "goal": "冲突"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            # 2) BYOB bind writes BOTH source_novel_id and source_novel, reports mapped_acts_count=1/2
            res = workshop.bind_local_novel_to_scenario(store, scenario_id="custom_sc", novel_id="demo_book")
            self.assertEqual(res["source_novel_id"], "demo_book")
            self.assertEqual(res["source_novel"], "demo_book")
            self.assertEqual(res["mapped_acts_count"], 1)
            self.assertEqual(res["total_acts_count"], 2)

            saved_sc = store.get_scenario("custom_sc")
            self.assertEqual(resolve_source_novel_id(root, {"source_novel_id": "demo_book"}), "demo_book")
            self.assertEqual(resolve_source_novel_id(root, {"source_novel": "demo_book"}), "demo_book")
            self.assertEqual(saved_sc["source_novel"], "demo_book")

            # 3) Scenario Editor update preserves source_chapters & updates chapter_range_text cleanly
            updated = update_scenario(
                store,
                "custom_sc",
                {
                    "name": "普通手写剧本·已标注",
                    "source_novel_id": "demo_book",
                    "acts": [
                        {"id": "act1", "title": "开篇", "goal": "登场", "chapter_range_text": "1-2"},
                        {"id": "act2", "title": "发展", "goal": "冲突", "chapter_range_text": "3-5"},
                    ],
                },
            )
            self.assertEqual(updated["acts"][0]["source_chapters"], [1, 2])
            self.assertEqual(updated["acts"][1]["source_chapters"], [3, 4, 5])
            self.assertEqual(updated["source_novel"], "demo_book")
            self.assertEqual(updated["source_novel_id"], "demo_book")

            # 4) Both export_workshop_submission & export_world_pack strip BOTH fields & emit book_binding
            _, sub_zip, _ = workshop.export_workshop_submission(
                store,
                pack_id="byob_pack",
                name="原著挂载包",
                category="scenario",
                description="脱敏测试",
                scenario_ids=["custom_sc"],
            )
            with zipfile.ZipFile(io.BytesIO(sub_zip), "r") as ozf:
                inner = ozf.read("packs/byob_pack/byob_pack.agypack.zip")
            with zipfile.ZipFile(io.BytesIO(inner), "r") as izf:
                exp_sc = json.loads(izf.read("scenarios/custom_sc.json").decode("utf-8"))
            self.assertNotIn("source_novel_id", exp_sc)
            self.assertNotIn("source_novel", exp_sc)
            self.assertEqual(exp_sc["book_binding"]["recommended_book_title"], "测试原著书")

            _, wp_bytes = export_world_pack(store, "custom_sc")
            with zipfile.ZipFile(io.BytesIO(wp_bytes), "r") as wzf:
                wp_sc = json.loads(wzf.read("scenarios/custom_sc.json").decode("utf-8"))
            self.assertNotIn("source_novel_id", wp_sc)
            self.assertNotIn("source_novel", wp_sc)
            self.assertEqual(wp_sc["book_binding"]["recommended_book_title"], "测试原著书")

    def test_workshop_cover_proxy_mirrors_and_cache(self):
        from core.workshop import _build_cover_download_candidates, fetch_workshop_cover

        raw_url = "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/packs/demo/cover.jpg"
        cands = _build_cover_download_candidates(raw_url)
        self.assertTrue(cands[0].startswith("https://cdn.jsdelivr.net/gh/qq836629074/AGY-Tavern-Workshop@main/packs/demo/cover.jpg"))
        self.assertIn("https://fastly.jsdelivr.net/gh/qq836629074/AGY-Tavern-Workshop@main/packs/demo/cover.jpg", cands)
        self.assertIn(raw_url, cands)

        fake_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        calls: list[str] = []

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload

            def read(self, n: int = -1) -> bytes:
                return self._payload if n < 0 else self._payload[:n]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_open(req, timeout=8.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            calls.append(url)
            # First mirror returns HTML 200 error page -> must be rejected and skipped!
            if len(calls) == 1:
                return _FakeResp(b"<!DOCTYPE html><html><body>Rate limited</body></html>")
            return _FakeResp(fake_jpg)

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with mock.patch("core.workshop._open_public_url", side_effect=_fake_open):
                img_bytes, mime = fetch_workshop_cover(store, raw_url)
                self.assertEqual(mime, "image/jpeg")
                self.assertEqual(img_bytes, fake_jpg)
                self.assertEqual(len(calls), 2)

                # Second fetch must hit local disk cache without any network call
                img_bytes2, mime2 = fetch_workshop_cover(store, raw_url)
                self.assertEqual(mime2, "image/jpeg")
                self.assertEqual(img_bytes2, fake_jpg)
                self.assertEqual(len(calls), 2)

            # SSRF guard: private/loopback URL must be rejected
            with self.assertRaises(ValueError):
                fetch_workshop_cover(store, "http://127.0.0.1:8080/secret.png")

    def test_mirror_candidates_racing_and_fake_200_rejection(self):
        import time as _time

        raw_idx = "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/index.json"
        cands = workshop._build_workshop_download_candidates(raw_idx)
        self.assertTrue(cands[0].startswith("https://cdn.jsdelivr.net/gh/qq836629074/AGY-Tavern-Workshop@main/index.json"))
        self.assertIn("https://fastly.jsdelivr.net/gh/qq836629074/AGY-Tavern-Workshop@main/index.json", cands)
        self.assertIn(raw_idx, cands)

        valid_index = json.dumps({"items": [{"id": "ok_pack", "name": "正常包", "download_url": "https://example.com/a.zip"}]}).encode("utf-8")
        valid_zip = _make_sample_pack_zip()

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload

            def read(self, n: int = -1) -> bytes:
                return self._payload if n < 0 else self._payload[:n]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _race_open_index(req, timeout=6.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "cdn.jsdelivr.net" in u:
                # Fake 200 HTML intercept page -> must be rejected
                return _FakeResp(b"<!DOCTYPE html><html>blocked</html>")
            if "fastly.jsdelivr.net" in u:
                _time.sleep(0.05)
                return _FakeResp(valid_index)
            _time.sleep(0.4)
            return _FakeResp(b'{"bad": true}')

        with mock.patch("core.workshop._open_public_url", side_effect=_race_open_index):
            raw, used = workshop._fetch_bytes_with_mirrors(
                raw_idx,
                timeout=3.0,
                validator=workshop._validate_catalog_index_bytes,
            )
        self.assertEqual(raw, valid_index)
        self.assertIn("fastly.jsdelivr.net", used)

        def _race_open_zip(req, timeout=6.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "cdn.jsdelivr.net" in u:
                return _FakeResp(b"<html>fake zip</html>")
            if "fastly.jsdelivr.net" in u:
                return _FakeResp(valid_zip)
            _time.sleep(0.4)
            raise TimeoutError("slow node")

        with mock.patch("core.workshop._open_public_url", side_effect=_race_open_zip):
            zraw, zused = workshop._fetch_bytes_with_mirrors(
                "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/packs/a/a.agypack.zip",
                timeout=3.0,
                validator=workshop._validate_zip_magic_bytes,
            )
        self.assertEqual(zraw, valid_zip)
        self.assertIn("fastly.jsdelivr.net", zused)

    def test_prefer_fresh_avoids_stale_jsdelivr_and_install_rejects_stale_sha(self):
        import time as _time

        raw_idx = "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/index.json"
        stale_index = json.dumps({"updated_at": "2026-12-17", "items": [{"id": "old_only", "download_url": "https://example.com/old.zip"}]}).encode("utf-8")
        fresh_index = json.dumps({"updated_at": "2026-12-25", "items": [{"id": "new_pack", "download_url": "https://example.com/new.zip"}]}).encode("utf-8")

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload

            def read(self, n: int = -1) -> bytes:
                return self._payload if n < 0 else self._payload[:n]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 1) prefer_fresh=True must skip fast stale jsDelivr and pick fresh real-time mirror
        def _open_prefer_fresh(req, timeout=6.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "jsdelivr.net" in u:
                return _FakeResp(stale_index)
            if "gh-proxy.com" in u:
                _time.sleep(0.05)
                return _FakeResp(fresh_index)
            _time.sleep(0.3)
            raise TimeoutError("slow node")

        with mock.patch("core.workshop._validate_public_http_url", side_effect=lambda u: u), \
             mock.patch("core.workshop._open_public_url", side_effect=_open_prefer_fresh):
            raw, used = workshop._fetch_bytes_with_mirrors(
                raw_idx,
                timeout=3.0,
                validator=workshop._validate_catalog_index_bytes,
                prefer_fresh=True,
                no_cache=True,
            )
        self.assertEqual(raw, fresh_index)
        self.assertNotIn("jsdelivr.net", used)

        # 2) If all real-time mirrors fail, prefer_fresh=True falls back to jsDelivr tier
        def _open_cdn_fallback(req, timeout=6.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "jsdelivr.net" in u:
                return _FakeResp(stale_index)
            raise TimeoutError("realtime blocked")

        with mock.patch("core.workshop._validate_public_http_url", side_effect=lambda u: u), \
             mock.patch("core.workshop._open_public_url", side_effect=_open_cdn_fallback):
            raw2, used2 = workshop._fetch_bytes_with_mirrors(
                raw_idx,
                timeout=2.0,
                validator=workshop._validate_catalog_index_bytes,
                prefer_fresh=True,
            )
        self.assertEqual(raw2, stale_index)
        self.assertIn("jsdelivr.net", used2)

        # 3) install_workshop_item must reject fast stale jsDelivr ZIP with mismatched SHA-256 in-race
        stale_zip = _make_sample_pack_zip({"characters/old.json": b'{"id":"old","name":"old","first_mes":"hi"}'})
        fresh_zip = _make_sample_pack_zip()
        fresh_sha = hashlib.sha256(fresh_zip).hexdigest()

        def _open_zip_stale_cdn(req, timeout=6.0):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "jsdelivr.net" in u:
                return _FakeResp(stale_zip)
            if "gh-proxy.com" in u:
                _time.sleep(0.05)
                return _FakeResp(fresh_zip)
            _time.sleep(0.3)
            raise TimeoutError("slow node")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with mock.patch("core.workshop._validate_public_http_url", side_effect=lambda u: u), \
                 mock.patch("core.workshop._open_public_url", side_effect=_open_zip_stale_cdn):
                res = workshop.install_workshop_item(
                    store,
                    pack_id="fresh_sha_pack",
                    download_url="https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/packs/fresh_sha_pack/fresh_sha_pack.agypack.zip",
                    name="更新包",
                    version="1.1.0",
                    expected_sha256=fresh_sha,
                    timeout=3.0,
                )
            self.assertTrue(res["ok"])
            self.assertNotIn("jsdelivr.net", res["used_url"])
            self.assertTrue((store.chars_dir / "ws_test_hero.json").is_file())

    def test_persistent_catalog_cache_offline_fallback(self):
        index_bytes = json.dumps({
            "schema_version": 1,
            "items": [{
                "id": "cached_pack",
                "name": "离线缓存作品",
                "category": "character",
                "author": "Tester",
                "version": "1.0.0",
                "description": "断网也要能看到",
                "download_url": "https://raw.githubusercontent.com/qq836629074/AGY-Tavern-Workshop/main/packs/cached/cached.agypack.zip",
            }],
        }, ensure_ascii=False).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with mock.patch("core.workshop._fetch_bytes_with_mirrors", return_value=(index_bytes, "mock://cdn")):
                cat1 = workshop.fetch_workshop_catalog(store, force_refresh=True)
            self.assertFalse(cat1["from_cache"])
            self.assertTrue((store.data_dir / "workshop_catalog_cache.json").is_file())

            workshop._CATALOG_CACHE.clear()
            with mock.patch("core.workshop._fetch_bytes_with_mirrors", side_effect=RuntimeError("network down")):
                cat2 = workshop.fetch_workshop_catalog(store, force_refresh=True)
            self.assertTrue(cat2["from_cache"])
            self.assertEqual(len(cat2["items"]), 1)
            self.assertEqual(cat2["items"][0]["id"], "cached_pack")
            self.assertTrue(cat2["cache_notice"])

    def test_uninstall_removes_only_pack_assets_and_preserves_sessions_and_shared(self):
        from core.codex_schema import load_codex_templates_config, save_codex_templates_config

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            # Create a user session save that must NEVER be touched
            sess_file = store.sessions_dir / "my_save.json"
            sess_file.parent.mkdir(parents=True, exist_ok=True)
            sess_file.write_text('{"id": "my_save", "messages": []}', encoding="utf-8")

            # Add a custom codex template and export it with a pack
            tpl_cfg = load_codex_templates_config(store.root)
            tpl_cfg["templates"]["custom_ws_tpl"] = {
                "id": "custom_ws_tpl",
                "name": "工坊自定义图鉴",
                "blocks": [],
                "custom_sections": [{"id": "gear", "title": "装备", "type": "tags", "enabled": True, "slots": [], "ai_sync": False}],
            }
            tpl_cfg["active_template_id"] = "custom_ws_tpl"
            save_codex_templates_config(store.root, tpl_cfg)

            (store.chars_dir / "u_hero.json").write_text(
                json.dumps({"id": "u_hero", "name": "卸载测试主角", "first_mes": "hi"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (store.chars_dir / "shared_hero.json").write_text(
                json.dumps({"id": "shared_hero", "name": "共用角色", "first_mes": "yo"}, ensure_ascii=False),
                encoding="utf-8",
            )

            _, outer_zip, info = workshop.export_workshop_submission(
                store,
                pack_id="uninst_demo",
                name="卸载测试包",
                category="character",
                author="Tester",
                description="含自定义图鉴模板",
                character_ids=["u_hero", "shared_hero"],
                include_codex_template=True,
            )
            self.assertEqual(info["counts"].get("codex_templates"), 1)
            self.assertEqual(info["index_entry"]["sha256"], info["inner_sha256"])
            self.assertEqual(info["index_entry"]["size_bytes"], info["inner_size_bytes"])
            self.assertEqual(info["index_entry"]["counts"]["codex_templates"], 1)

            # Reset target store to verify clean import of codex_templates + local unwrap
            (store.chars_dir / "u_hero.json").unlink()
            (store.chars_dir / "shared_hero.json").unlink()
            tpl_cfg2 = load_codex_templates_config(store.root)
            tpl_cfg2["templates"].pop("custom_ws_tpl", None)
            tpl_cfg2["active_template_id"] = "general_trpg"
            save_codex_templates_config(store.root, tpl_cfg2)

            # Inspect & import outer submission zip directly
            insp = workshop.inspect_local_workshop_pack(store, outer_zip)
            self.assertTrue(insp["security_passed"])
            self.assertEqual(insp["preview"]["counts"]["codex_templates"], 1)

            imp = workshop.import_local_workshop_pack(store, outer_zip, conflict_policy="overwrite")
            self.assertTrue(imp["ok"])
            self.assertTrue((store.chars_dir / "u_hero.json").is_file())
            self.assertIn("custom_ws_tpl", load_codex_templates_config(store.root)["templates"])

            # Pretend another pack also references shared_hero
            recs = workshop.load_installed_records(store)
            recs["other_pack"] = {
                "id": "other_pack",
                "name": "另一个包",
                "version": "1.0.0",
                "installed_assets": ["characters:shared_hero"],
            }
            workshop._save_installed_records(store, recs)

            # Uninstall uninst_demo
            un = workshop.uninstall_workshop_item(store, imp["pack_id"])
            self.assertTrue(un["ok"])
            self.assertFalse((store.chars_dir / "u_hero.json").is_file())
            self.assertTrue((store.chars_dir / "shared_hero.json").is_file())
            self.assertNotIn("custom_ws_tpl", load_codex_templates_config(store.root)["templates"])
            self.assertTrue(sess_file.is_file())
            self.assertIn("characters:shared_hero", un["kept_shared"])

            # Malicious local zip must be blocked by inspect
            evil_zip = _make_sample_pack_zip({"characters/bad.py": b"print(1)"})
            with self.assertRaises(ValueError):
                workshop.inspect_local_workshop_pack(store, evil_zip)


if __name__ == "__main__":
    unittest.main()
