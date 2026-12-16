"""Unit tests for AGY-Tavern v0.5.0 Pillar 1 (Copilot Large-Card Tools) & Pillar 2 (Lorebook Manager)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.agent_tools import (
    MAX_MEDIA_DOWNLOAD_BYTES,
    TOOL_CATALOG_PROMPT,
    _detect_real_image_ext,
    _validate_media_url_ssrf,
    execute_agent_tool,
)
from core.lore_manager import (
    analyze_lorebook_conflicts,
    batch_toggle_lorebook,
    extract_embedded_character_book,
    get_lore_manager_overview,
    search_lore_entries,
)
from core.lorebook import detect_lorebook_conflicts, evaluate_lorebooks
from core.models import safe_id_path
from core.session import TavernStore
from core.tavern_agent import TOOL_CN_LABELS, _build_agent_system_prompt

VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VALID_JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
VALID_WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24
VALID_GIF_BYTES = b"GIF89a" + b"\x00" * 24


class _FakeHTTPResponse:
    def __init__(self, body: bytes, url: str = "https://cdn.example.com/img.png", headers: dict | None = None):
        self._buf = io.BytesIO(body)
        self._url = url
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _make_store(tmp_dir: str) -> TavernStore:
    root = Path(tmp_dir)
    store = TavernStore(root)
    # Seed a default persona
    store._write_json(
        safe_id_path(store.personas_dir, "default_user", ".json"),
        {"id": "default_user", "name": "旅人", "description": "普通旅行者"},
    )
    # Seed a large character card with embedded character_book, URLs, regex_scripts, MVU & status bar
    large_desc = (
        "角色立绘参考：\n"
        "微笑表情 ![星野微笑](https://cdn.example.com/sprites/hoshino_happy.png) 开心时触发\n"
        "生气表情 <img src=\"https://cdn.example.com/sprites/hoshino_angry.webp\" alt=\"星野生气\" />\n"
        "教室背景 background: url('https://cdn.example.com/bg/classroom_sunset.jpg'); 傍晚触发\n"
        "普通立绘链接 https://cdn.example.com/sprites/hoshino_normal.png 默认姿态\n"
        + ("填充世界观设定文本。" * 120)
    )
    card = {
        "id": "hoshino_big",
        "spec": "chara_card_v3",
        "name": "小鸟游星野",
        "description": large_desc,
        "personality": "慵懒、大叔口癖、暗中守护后辈",
        "scenario": "阿拜多斯对策委员会教室",
        "first_mes": "<status>\nHP: 100/100\n体力: 85\n金币: 1200\n</status>\n「唔呣，老师来得正好呀~」",
        "system_prompt": "严格遵守角色性格；使用 _.set('stat_data.affection', 60) 与 {{setvar::mood::happy}} 更新状态。",
        "post_history_instructions": "<UpdateVariable>_.set('stat_data.san', 90)</UpdateVariable>",
        "creator_notes": "包含自定义前端脚本 <script>console.log('hud')</script>",
        "tags": ["阿拜多斯", "大型卡"],
        "assets": [
            {"type": "emotion", "name": "shy", "uri": "https://cdn.example.com/sprites/hoshino_shy.png", "ext": "png"}
        ],
        "regex_scripts": [
            {"scriptName": "HideStatusXML", "findRegex": "/<UpdateVariable>[\\s\\S]*?<\\/UpdateVariable>/g", "disabled": False}
        ],
        "character_book": {
            "id": "hoshino_book",
            "name": "阿拜多斯内嵌世界书",
            "entries": [
                {
                    "uid": "cb1",
                    "comment": "【地点】阿拜多斯教室",
                    "keys": ["阿拜多斯", "教室"],
                    "content": "黄沙环绕的旧校舍，立绘见 https://cdn.example.com/bg/abydos_hall.png 走廊。",
                    "enabled": True,
                    "constant": False,
                    "order": 100,
                },
                {
                    "uid": "cb2",
                    "comment": "【常驻】战术规则",
                    "keys": [],
                    "content": "战斗检定遵循战术掩体规则。",
                    "enabled": True,
                    "constant": True,
                    "order": 90,
                },
            ],
        },
    }
    store._write_json(safe_id_path(store.chars_dir, "hoshino_big", ".json"), card)
    return store


class TestCopilotLargeCardTools(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = _make_store(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_tools_registered_in_prompt_and_labels(self):
        sys_prompt = _build_agent_system_prompt()
        for tname in (
            "grep_assets",
            "extract_asset_image_urls",
            "apply_media_from_url",
            "inspect_card_internals",
        ):
            self.assertIn(tname, TOOL_CATALOG_PROMPT)
            self.assertIn(tname, TOOL_CN_LABELS)
            self.assertIn(tname, sys_prompt)

    def test_grep_assets_keyword_and_regex_bounded(self):
        res = execute_agent_tool(
            self.store,
            "grep_assets",
            {"query": "阿拜多斯", "scope": "all", "context_chars": 40, "max_matches": 10},
        )
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["total_matches"], 2)
        scopes = {m["scope"] for m in res["matches"]}
        self.assertIn("characters", scopes)
        self.assertIn("character_book", scopes)
        for m in res["matches"]:
            self.assertGreaterEqual(m["line"], 1)
            self.assertLessEqual(len(m["snippet"]), 220)

        # Regex search
        res_rx = execute_agent_tool(
            self.store,
            "grep_assets",
            {"query": r"HP:\s*\d+/\d+", "scope": "characters", "regex": True},
        )
        self.assertTrue(res_rx["ok"])
        self.assertEqual(res_rx["total_matches"], 1)
        self.assertEqual(res_rx["matches"][0]["field"], "first_mes")

    def test_extract_asset_image_urls_all_formats_and_context(self):
        res = execute_agent_tool(
            self.store,
            "extract_asset_image_urls",
            {"kind": "character", "id": "hoshino_big", "include_character_book": True},
        )
        self.assertTrue(res["ok"])
        by_url = {u["url"]: u for u in res["urls"]}
        self.assertIn("https://cdn.example.com/sprites/hoshino_happy.png", by_url)
        self.assertIn("https://cdn.example.com/sprites/hoshino_angry.webp", by_url)
        self.assertIn("https://cdn.example.com/bg/classroom_sunset.jpg", by_url)
        self.assertIn("https://cdn.example.com/sprites/hoshino_normal.png", by_url)
        self.assertIn("https://cdn.example.com/sprites/hoshino_shy.png", by_url)
        self.assertIn("https://cdn.example.com/bg/abydos_hall.png", by_url)

        self.assertEqual(by_url["https://cdn.example.com/sprites/hoshino_happy.png"]["syntax"], "markdown")
        self.assertEqual(by_url["https://cdn.example.com/sprites/hoshino_happy.png"]["alt"], "星野微笑")
        self.assertIn("开心时触发", by_url["https://cdn.example.com/sprites/hoshino_happy.png"]["context"])
        self.assertEqual(by_url["https://cdn.example.com/sprites/hoshino_angry.webp"]["syntax"], "html_img")
        self.assertEqual(by_url["https://cdn.example.com/bg/classroom_sunset.jpg"]["syntax"], "css_url")
        self.assertEqual(by_url["https://cdn.example.com/sprites/hoshino_shy.png"]["syntax"], "st_v3_asset")
        self.assertEqual(by_url["https://cdn.example.com/bg/abydos_hall.png"]["source_kind"], "character_book")

    def test_ssrf_and_scheme_protection(self):
        blocked_urls = [
            "file:///C:/Windows/System32/drivers/etc/hosts",
            "ftp://example.com/a.png",
            "data:image/png;base64,AAAA",
            "javascript:alert(1)",
            "http://localhost/secret.png",
            "http://127.0.0.1:8080/a.png",
            "http://10.0.0.1/a.png",
            "http://172.16.0.5/a.png",
            "http://192.168.1.10/a.png",
            "http://169.254.169.254/latest/meta-data/",
            "http://100.100.100.200/latest/meta-data/",
            "http://[::1]/a.png",
            "http://internal.local/a.png",
        ]
        for u in blocked_urls:
            with self.subTest(url=u):
                with self.assertRaises(ValueError):
                    _validate_media_url_ssrf(u)

        # DNS resolving to private IP must also be rejected
        with mock.patch(
            "core.agent_tools.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("127.0.0.1", 443))],
        ):
            with self.assertRaises(ValueError):
                _validate_media_url_ssrf("https://rebind.evil.test/img.png")

    def test_magic_bytes_and_fake_html_rejection(self):
        self.assertEqual(_detect_real_image_ext(VALID_PNG_BYTES), ".png")
        self.assertEqual(_detect_real_image_ext(VALID_JPG_BYTES), ".jpg")
        self.assertEqual(_detect_real_image_ext(VALID_WEBP_BYTES), ".webp")
        self.assertEqual(_detect_real_image_ext(VALID_GIF_BYTES), ".gif")
        self.assertIsNone(_detect_real_image_ext(b"<!DOCTYPE html><html><body>403 Forbidden</body></html>"))
        self.assertIsNone(_detect_real_image_ext(b"<html><head><title>Error</title></head></html>"))
        self.assertIsNone(_detect_real_image_ext(b'{"error": "hotlink blocked"}'))
        self.assertIsNone(_detect_real_image_ext(b"tiny"))

    def test_apply_media_from_url_saves_locally_and_never_overwrites_on_failure(self):
        public_dns = [(2, 1, 6, "", ("93.184.216.34", 443))]

        # 1. Valid PNG sprite download -> saves under data/avatars/hoshino_big/sprites/happy.png
        with mock.patch("core.agent_tools.socket.getaddrinfo", return_value=public_dns), mock.patch(
            "core.agent_tools.urllib.request.OpenerDirector.open",
            return_value=_FakeHTTPResponse(VALID_PNG_BYTES, "https://cdn.example.com/hoshino_happy.png"),
        ):
            res = execute_agent_tool(
                self.store,
                "apply_media_from_url",
                {
                    "url": "https://cdn.example.com/hoshino_happy.png",
                    "target_type": "character",
                    "target_id": "hoshino_big",
                    "media_type": "sprite",
                    "emotion": "happy",
                },
            )
        self.assertTrue(res["ok"])
        self.assertTrue(res["local_url"].startswith("/api/avatars/hoshino_big/sprites/happy.png"))
        saved_file = self.store.root / res["local_path"]
        self.assertTrue(saved_file.is_file())
        self.assertEqual(saved_file.read_bytes(), VALID_PNG_BYTES)

        # 2. Subsequent failed download (fake HTML error page) MUST NOT overwrite existing happy.png!
        fake_html = b"<!DOCTYPE html><html><body><h1>403 Cloudflare</h1></body></html>"
        with mock.patch("core.agent_tools.socket.getaddrinfo", return_value=public_dns), mock.patch(
            "core.agent_tools.urllib.request.OpenerDirector.open",
            return_value=_FakeHTTPResponse(fake_html, "https://cdn.example.com/hoshino_happy.png"),
        ):
            with self.assertRaises(ValueError):
                execute_agent_tool(
                    self.store,
                    "apply_media_from_url",
                    {
                        "url": "https://cdn.example.com/hoshino_happy.png",
                        "target_type": "character",
                        "target_id": "hoshino_big",
                        "media_type": "sprite",
                        "emotion": "happy",
                    },
                )
        self.assertEqual(saved_file.read_bytes(), VALID_PNG_BYTES)

        # 3. Oversized (>10MB) response must be rejected cleanly
        with mock.patch("core.agent_tools.socket.getaddrinfo", return_value=public_dns), mock.patch(
            "core.agent_tools.urllib.request.OpenerDirector.open",
            return_value=_FakeHTTPResponse(
                VALID_PNG_BYTES,
                "https://cdn.example.com/huge.png",
                headers={"Content-Length": str(MAX_MEDIA_DOWNLOAD_BYTES + 1024)},
            ),
        ):
            with self.assertRaises(ValueError):
                execute_agent_tool(
                    self.store,
                    "apply_media_from_url",
                    {
                        "url": "https://cdn.example.com/huge.png",
                        "target_type": "character",
                        "target_id": "hoshino_big",
                        "media_type": "avatar",
                    },
                )

    def test_inspect_card_internals_structured_summary(self):
        res = execute_agent_tool(
            self.store,
            "inspect_card_internals",
            {"id": "hoshino_big"},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["card_id"], "hoshino_big")
        # Never raw dump full description
        self.assertNotIn("description", res)
        self.assertTrue(res["character_book"]["present"])
        self.assertEqual(res["character_book"]["total_entries"], 2)
        self.assertEqual(res["character_book"]["constant_entries"], 1)
        self.assertEqual(res["detected_scripts"]["regex_scripts_count"], 1)
        self.assertIn("stat_data.affection", res["detected_scripts"]["mvu_variables"])
        self.assertIn("mood", res["detected_scripts"]["mvu_variables"])
        self.assertGreaterEqual(len(res["detected_scripts"]["mvu_blocks"]), 1)
        self.assertGreaterEqual(len(res["detected_scripts"]["status_blocks"]), 1)
        self.assertGreaterEqual(len(res["detected_scripts"]["html_script_blocks"]), 1)
        self.assertTrue(res["suggested_conversions"]["recommended_extract_lorebook"])
        self.assertTrue(len(res["suggested_conversions"]["inferred_inspector_fields"]) >= 2)
        self.assertTrue(len(res["suggested_conversions"]["inferred_director_rules"]) >= 1)


class TestLorebookManager(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = _make_store(self._tmp.name)
        self.store._write_json(
            safe_id_path(self.store.lore_dir, "world_a", ".json"),
            {
                "id": "world_a",
                "name": "世界观 A",
                "entries": [
                    {"uid": "a1", "comment": "阿拜多斯学院", "keys": ["阿拜多斯", "学院"], "content": "沙漠中的学院", "enabled": True, "constant": False, "order": 100},
                    {"uid": "a2", "comment": "对策委员会", "keys": ["阿拜多斯", "对策"], "content": "五人小队", "enabled": True, "constant": False, "order": 90},
                    {"uid": "a3", "comment": "隐藏设定", "keys": ["秘密"], "content": "未启用词条", "enabled": False, "constant": False, "order": 80},
                ],
            },
        )
        self.store._write_json(
            safe_id_path(self.store.lore_dir, "world_b", ".json"),
            {
                "id": "world_b",
                "name": "世界观 B",
                "entries": [
                    {"uid": "b1", "comment": "阿拜多斯学院", "keys": ["学院", "阿拜多斯"], "content": "重复导入的词条", "enabled": True, "constant": False, "order": 100},
                    {"uid": "b2", "comment": "沙漠风俗", "keys": ["阿拜多斯", "沙漠"], "content": "风沙很大", "enabled": True, "constant": False, "order": 95},
                ],
            },
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_overview_batch_toggle_and_search(self):
        ov = get_lore_manager_overview(self.store)
        self.assertTrue(ov["ok"])
        by_id = {b["id"]: b for b in ov["lorebooks"]}
        self.assertEqual(by_id["world_a"]["count_label"], "2/3 已启用")
        self.assertEqual(len(ov["embedded_cards"]), 1)
        self.assertEqual(ov["embedded_cards"][0]["char_id"], "hoshino_big")

        # One-click disable-all
        res_off = batch_toggle_lorebook(self.store, "world_a", False)
        self.assertEqual(res_off["enabled_entries"], 0)
        self.assertEqual(res_off["count_label"], "0/3 已启用")

        # One-click enable-all
        res_on = batch_toggle_lorebook(self.store, "world_a", True)
        self.assertEqual(res_on["enabled_entries"], 3)
        self.assertEqual(res_on["count_label"], "3/3 已启用")

        # Search across title/keys/content
        sr = search_lore_entries(self.store, "沙漠")
        self.assertTrue(sr["ok"])
        self.assertEqual(sr["total_matches"], 2)

    def test_two_tier_conflict_detector(self):
        report = analyze_lorebook_conflicts(self.store, include_embedded=False)
        self.assertTrue(report["ok"])
        high_types = {c["type"] for c in report["high"]}
        self.assertIn("duplicate_entry_name", high_types)
        self.assertIn("identical_key_set", high_types)

        warn_kws = {c["keyword"] for c in report["warn"]}
        self.assertIn("阿拜多斯", warn_kws)  # Shared by 4 enabled entries across world_a & world_b
        self.assertNotIn("学院", warn_kws)    # Only 2 enabled entries (< 3)

        # Disabling world_b removes both high conflicts and drops '阿拜多斯' below threshold 3
        batch_toggle_lorebook(self.store, "world_b", False)
        report2 = analyze_lorebook_conflicts(self.store, include_embedded=False)
        self.assertEqual(report2["summary"]["high_count"], 0)
        self.assertEqual(report2["summary"]["warn_count"], 0)

    def test_extract_embedded_character_book_prevents_double_injection(self):
        sess = self.store.start_session(char_id="hoshino_big", persona_id="default_user")
        res = extract_embedded_character_book(
            self.store,
            "hoshino_big",
            disable_embedded=True,
            clear_embedded=False,
            mount_to_session=True,
            session_id=sess["id"],
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["entries_count"], 2)
        self.assertEqual(res["embedded_action"], "disabled")
        self.assertEqual(res["mounted_session_id"], sess["id"])

        new_bid = res["book_id"]
        standalone = self.store.get_lorebook(new_bid)
        self.assertEqual(len(standalone["entries"]), 2)
        self.assertTrue(all(e["enabled"] for e in standalone["entries"]))

        updated_card = self.store.get_character("hoshino_big")
        self.assertIn(new_bid, updated_card["linked_lorebooks"])
        self.assertTrue(all(not e["enabled"] for e in updated_card["character_book"]["entries"]))

        updated_sess = self.store.get_session(sess["id"])
        self.assertIn(new_bid, updated_sess["lorebook_ids"])

        # Evaluate both character_book + extracted standalone book together -> MUST trigger each entry ONCE!
        triggered, _ = evaluate_lorebooks(
            lorebooks=[updated_card["character_book"], standalone],
            recent_messages=["我们去阿拜多斯教室看看吧"],
            current_floor=1,
            freeze_probability=True,
        )
        comments = [e["comment"] for e in triggered]
        self.assertEqual(len(comments), 2)
        self.assertEqual(len(set(comments)), 2)

        # Also test clear_embedded=True mode
        # Re-enable card's embedded book on a second card and clear it
        card2 = self.store.get_character("hoshino_big")
        card2["id"] = "hoshino_clear"
        for e in card2["character_book"]["entries"]:
            e["enabled"] = True
        self.store._write_json(safe_id_path(self.store.chars_dir, "hoshino_clear", ".json"), card2)
        res_clear = extract_embedded_character_book(
            self.store,
            "hoshino_clear",
            clear_embedded=True,
            mount_to_session=False,
        )
        self.assertEqual(res_clear["embedded_action"], "cleared")
        self.assertIsNone(self.store.get_character("hoshino_clear")["character_book"])




    def test_lorebook_create_rename_and_entry_edit(self) -> None:
        from core.lore_manager import create_lorebook, rename_lorebook, update_lore_entry

        created = create_lorebook(self.store, name="自由测试世界书", description="初始描述")
        self.assertTrue(created["ok"])
        bid = created["book_id"]

        renamed = rename_lorebook(self.store, bid, name="自由测试世界书·改")
        self.assertEqual(renamed["name"], "自由测试世界书·改")
        self.assertEqual(self.store.get_lorebook(bid)["name"], "自由测试世界书·改")

        # Add an entry then update it in-place
        book = self.store.get_lorebook(bid)
        book["entries"].append({
            "uid": "e1_init",
            "comment": "旧标题",
            "keys": ["旧词"],
            "secondary_keys": [],
            "selective": False,
            "selective_logic": "AND_ANY",
            "constant": False,
            "enabled": True,
            "order": 100,
            "sticky": 0,
            "cooldown": 0,
            "content": "旧内容",
            "custom_keep": "preserved_value",
        })
        self.store._write_json(self.store.lore_dir / f"{bid}.json", book)

        upd = update_lore_entry(
            self.store,
            bid,
            "e1_init",
            {
                "comment": "新标题",
                "keys": "罗德岛，凯尔希\n阿米娅",
                "secondary_keys": ["医疗部"],
                "selective_logic": "AND_ALL",
                "constant": True,
                "sticky": 3,
                "cooldown": 2,
                "order": 250,
                "content": "更新后的详细设定正文",
            },
        )
        entry = upd["entry"]
        self.assertEqual(entry["comment"], "新标题")
        self.assertEqual(entry["keys"], ["罗德岛", "凯尔希", "阿米娅"])
        self.assertEqual(entry["secondary_keys"], ["医疗部"])
        self.assertTrue(entry["selective"])
        self.assertEqual(entry["selective_logic"], "AND_ALL")
        self.assertTrue(entry["constant"])
        self.assertEqual(entry["sticky"], 3)
        self.assertEqual(entry["cooldown"], 2)
        self.assertEqual(entry["order"], 250)
        self.assertEqual(entry["content"], "更新后的详细设定正文")
        self.assertEqual(entry["custom_keep"], "preserved_value")

    def test_ssrf_allows_dns_fakeip_but_blocks_literal_fakeip(self) -> None:
        from unittest import mock
        from core.agent_tools import _validate_media_url_ssrf

        # Literal FakeIP MUST still be blocked
        with self.assertRaises(ValueError):
            _validate_media_url_ssrf("https://198.18.0.55/pic.png")

        # DNS-resolved Clash TUN FakeIP for a public hostname MUST be allowed
        fake_addrinfo = [(2, 1, 6, "", ("198.18.0.55", 443))]
        with mock.patch("socket.getaddrinfo", return_value=fake_addrinfo):
            res = _validate_media_url_ssrf("https://files.catbox.moe/demo.png")
            self.assertEqual(res, "https://files.catbox.moe/demo.png")




    def test_lorebook_split_budget_and_state_condition(self) -> None:
        from core.lorebook import evaluate_lorebooks

        books = [
            {
                "id": "mega_book",
                "entries": [
                    {
                        "uid": "c1",
                        "comment": "巨型常驻年表",
                        "keys": [],
                        "constant": True,
                        "enabled": True,
                        "order": 100,
                        "content": "年" * 10000,
                    },
                    {
                        "uid": "d1",
                        "comment": "妖怪之山设定",
                        "keys": ["妖怪之山"],
                        "constant": False,
                        "enabled": True,
                        "order": 200,
                        "state_condition": "location contains 妖怪之山 && affection.稗田阿求 >= 10",
                        "content": "妖怪之山详细信息" * 10,
                    },
                    {
                        "uid": "d2",
                        "comment": "超预算动态条",
                        "keys": ["妖怪之山"],
                        "constant": False,
                        "enabled": True,
                        "order": 50,
                        "content": "长" * 2000,
                    },
                ],
            }
        ]

        diag1 = {}
        hits1, _ = evaluate_lorebooks(
            books,
            ["听说妖怪之山出事了"],
            current_floor=1,
            budget_chars=500,
            state={"location": "人类村落", "entities": [{"name": "稗田阿求", "affection": 5}]},
            diagnostics=diag1,
        )
        hit_uids1 = [h["uid"] for h in hits1]
        self.assertIn("c1", hit_uids1)
        self.assertNotIn("d1", hit_uids1)
        self.assertEqual([d["uid"] for d in diag1["dropped_entries"]], ["d2"])

        diag2 = {}
        hits2, _ = evaluate_lorebooks(
            books,
            ["踏入妖怪之山"],
            current_floor=2,
            budget_chars=500,
            state={"location": "妖怪之山·山脚", "entities": [{"name": "稗田阿求", "affection": 12}]},
            diagnostics=diag2,
        )
        hit_uids2 = [h["uid"] for h in hits2]
        self.assertIn("c1", hit_uids2)
        self.assertIn("d1", hit_uids2)
        self.assertGreaterEqual(diag2["constant_chars"], 10000)
        self.assertEqual([d["uid"] for d in diag2["dropped_entries"]], ["d2"])

    def test_lan_private_host_helper(self) -> None:
        import web_ui

        self.assertTrue(web_ui._is_private_lan_host("192.168.1.25"))
        self.assertTrue(web_ui._is_private_lan_host("10.0.0.8"))
        self.assertTrue(web_ui._is_private_lan_host("127.0.0.1"))
        self.assertFalse(web_ui._is_private_lan_host("8.8.8.8"))
        self.assertFalse(web_ui._is_private_lan_host("evil.example.com"))

    def test_create_lorebook_mounts_into_session_lorebook_ids(self) -> None:
        from core.lore_manager import create_lorebook

        self.store._write_json(
            self.store.chars_dir / "demo_amiya.json",
            {"id": "demo_amiya", "name": "阿米娅", "description": "罗德岛领袖", "first_mes": "博士，早上好。"},
        )
        sess = self.store.start_session(char_id="demo_amiya")
        res = create_lorebook(
            self.store,
            name="测试挂载设定集",
            description="用于验证 lorebook_ids 挂载修复",
            mount_to_session=True,
            session_id=sess["id"],
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["mounted"])
        reloaded = self.store.get_session(session_id=sess["id"])
        self.assertIn(res["book_id"], reloaded.get("lorebook_ids") or [])


if __name__ == "__main__":
    unittest.main()
