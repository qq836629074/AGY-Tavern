"""Unit tests for Module 3 auto_sprite engine & Copilot visual populator (mocked HTTP)."""

from __future__ import annotations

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

from core import auto_sprite
from core.agent_tools import execute_agent_tool
from core.session import TavernStore

FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 120
FAKE_JPG = b"\xff\xd8\xff\xe0" + b"1" * 120


class _FakeResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, n: int = -1) -> bytes:
        return self._data if n < 0 else self._data[:n]

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args) -> None:
        return None


class TestAutoSprite(unittest.TestCase):
    def setUp(self) -> None:
        auto_sprite.reset_source_cooldowns()

    def test_emotion_slot_matching(self) -> None:
        self.assertEqual(auto_sprite.match_emotion_slot("害羞_脸红"), "shy")
        self.assertEqual(auto_sprite.match_emotion_slot("joy_smile"), "happy")
        self.assertEqual(auto_sprite.match_emotion_slot("生气怒视"), "angry")
        self.assertEqual(auto_sprite.match_emotion_slot("surprised_01"), "surprised")
        self.assertEqual(auto_sprite.match_emotion_slot("得意坏笑"), "smug")
        self.assertEqual(auto_sprite.match_emotion_slot("严肃战斗"), "serious")
        self.assertEqual(auto_sprite.match_emotion_slot("unknown_pose"), "normal")

    def test_visual_and_scene_tag_extraction(self) -> None:
        tags = auto_sprite.extract_visual_tags(
            name="林婉秋",
            description="黑发长发御姐，佩戴金丝眼镜，身穿职场西装",
            personality="外冷内热",
        )
        self.assertIn("1girl", tags)
        self.assertIn("solo", tags)
        self.assertIn("long_hair", tags)
        self.assertIn("black_hair", tags)

        stags = auto_sprite.extract_scene_tags("江城大学天台", time_str="黄昏 18:10")
        self.assertIn("scenery", stags)
        self.assertIn("rooftop", stags)
        self.assertIn("sunset", stags)
        self.assertEqual(auto_sprite.classify_scene_category("罗德岛舰桥"), "scifi")
        self.assertEqual(auto_sprite.classify_scene_category("雪原遗迹"), "nature")

    def test_import_sprite_pack_zip(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("sprites/平静.png", FAKE_PNG)
            zf.writestr("sprites/happy_01.png", FAKE_PNG)
            zf.writestr("sprites/脸红害羞.gif", b"GIF89a" + b"2" * 80)

        with tempfile.TemporaryDirectory() as td:
            av_dir = Path(td) / "avatars"
            info = auto_sprite.import_sprite_pack_zip(av_dir, "ami", buf.getvalue())
            self.assertEqual(info["imported_count"], 3)
            self.assertIn("normal", info["slots"])
            self.assertIn("happy", info["slots"])
            self.assertIn("shy", info["slots"])
            self.assertTrue((av_dir / "ami" / "sprites" / "normal.png").is_file())
            # Strictly decoupled: importing sprite pack must NOT overwrite square avatar file
            self.assertFalse((av_dir / "ami.png").exists())

    def test_auto_fetch_and_cycle_character_sprite_mocked(self) -> None:
        def fake_urlopen(req, timeout=6.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "safebooru.org" in url and "amiya_" in url:
                payload = [
                    {"width": 700, "height": 1200, "tags": "amiya_(arknights) solo transparent_background", "file_url": "https://cdn.example.com/amiya_1.png"},
                    {"width": 700, "height": 1100, "tags": "amiya_(arknights) solo white_background", "sample_url": "https://cdn.example.com/amiya_2.jpg"},
                ]
                return _FakeResp(json.dumps(payload).encode("utf-8"))
            if "amiya_1.png" in url:
                return _FakeResp(FAKE_PNG)
            if "amiya_2.jpg" in url:
                return _FakeResp(FAKE_JPG)
            return _FakeResp(b"[]")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            self.assertEqual(auto_sprite._lookup_acg_booru_tag("阿米娅"), "amiya_(arknights)")
            self.assertEqual(auto_sprite._lookup_acg_booru_tag("杜宾"), "dobermann_(arknights)")
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                r1 = auto_sprite.auto_fetch_character_sprite(store, "amiya", "阿米娅")
                self.assertTrue(r1["ok"])
                self.assertTrue(r1["has_dedicated_sprite"])
                self.assertTrue((store.avatars_dir / "amiya" / "sprites" / "normal.png").is_file())
                # Square avatar stays untouched
                self.assertFalse((store.avatars_dir / "amiya.png").exists())

                r2 = auto_sprite.cycle_character_sprite(store, "amiya", "阿米娅")
                self.assertTrue(r2["ok"])
                self.assertTrue((store.avatars_dir / "amiya" / "sprites" / "normal.jpg").is_file())

                # Dedicated avatar search writes ONLY to data/avatars/amiya.png without touching sprites/
                av1 = auto_sprite.auto_fetch_character_avatar(store, "amiya", "阿米娅")
                self.assertTrue(av1["ok"])
                self.assertTrue((store.avatars_dir / "amiya.png").is_file())
                self.assertTrue((store.avatars_dir / "amiya" / "sprites" / "normal.jpg").is_file())

    def test_scene_bg_fetch_cache_and_agent_tool(self) -> None:
        def fake_urlopen(req, timeout=6.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "safebooru.org" in url:
                payload = [{"width": 1920, "height": 1080, "sample_url": "https://cdn.example.com/cafe_bg.jpg"}]
                return _FakeResp(json.dumps(payload).encode("utf-8"))
            if "cafe_bg.jpg" in url:
                return _FakeResp(FAKE_JPG)
            return _FakeResp(b"{}")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            execute_agent_tool(store, "save_character", {"id": "c1", "name": "露西亚", "first_mes": "你好"})
            store.start_session(char_id="c1")

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                s1 = auto_sprite.find_or_fetch_scene_bg(store, "猫耳咖啡馆", time_str="傍晚")
                self.assertTrue(s1["ok"])
                self.assertEqual(s1["source"], "online")
                self.assertIsNotNone(s1["url"])

                # Second call must hit local cache (source == "local")
                s2 = auto_sprite.find_or_fetch_scene_bg(store, "猫耳咖啡馆", allow_online=False)
                self.assertEqual(s2["source"], "local")

                # Agent tool dispatch
                res = execute_agent_tool(store, "auto_populate_visuals", {"allow_online": True})
                self.assertTrue(res["ok"])

    def test_safebooru_progressive_relaxation_and_custom_scene(self) -> None:
        seen_queries: list[str] = []

        def fake_urlopen(req, timeout=6.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_queries.append(url)
            if "bedroom" in url and "sunset" in url:
                return _FakeResp(b"[]")
            if "safebooru.org" in url:
                payload = [{"width": 1600, "height": 900, "sample_url": "https://cdn.example.com/relaxed_room.jpg"}]
                return _FakeResp(json.dumps(payload).encode("utf-8"))
            if "relaxed_room.jpg" in url:
                return _FakeResp(FAKE_JPG)
            return _FakeResp(b"{}")

        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                s = auto_sprite.find_or_fetch_scene_bg(store, "寝室", time_str="傍晚")
                self.assertTrue(s["ok"])
                self.assertEqual(s["source"], "online")
                self.assertTrue(len(seen_queries) >= 2)

            up = auto_sprite.save_custom_scene_bg(store, "寝室", FAKE_PNG, fallback_ext=".png")
            self.assertTrue(up["ok"])
            self.assertEqual(up["source"], "custom")
            self.assertIn("/api/scenes/", up["url"])

    def test_auto_populate_skips_world_card(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            execute_agent_tool(
                store,
                "save_character",
                {"id": "w1", "name": "世界模拟", "tags": ["世界卡"], "first_mes": "开场"},
            )
            store.start_session(char_id="w1")
            res = auto_sprite.auto_populate_visuals(store, allow_online=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["filled_characters"], [])
            self.assertTrue(any("世界卡" in x for x in res["skipped_existing"]))


if __name__ == "__main__":
    unittest.main()
