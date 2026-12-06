"""Unit tests for Module 4 dual-track time sense, Prefix Cache isolation & Module 0 hardening."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import time_sense
from core.llm_api import build_chat_messages
from core.pack import export_character_png
from core.session import TavernStore


class _FakeResp:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args) -> None:
        return None


class TestTimeSenseAndHardening(unittest.TestCase):
    def setUp(self) -> None:
        time_sense.clear_weather_cache()

    def test_holidays_lunar_2025_2035_solar_and_birthday(self) -> None:
        self.assertIn("春节", time_sense.get_holidays_for_date(date(2026, 2, 17)))
        self.assertIn("中秋节", time_sense.get_holidays_for_date(date(2026, 9, 25)))
        self.assertIn("圣诞节", time_sense.get_holidays_for_date(date(2026, 12, 25)))
        self.assertEqual(time_sense.get_solar_term(date(2026, 4, 5)), "清明")
        self.assertTrue(time_sense.is_player_birthday("2001-05-20", date(2026, 5, 20)))
        self.assertFalse(time_sense.is_player_birthday("05-20", date(2026, 5, 21)))

    def test_absence_duration_and_story_vs_realtime_modes(self) -> None:
        now = datetime(2026, 2, 17, 21, 30, 0)
        # Default story mode -> empty block (no fantasy immersion break)
        self.assertEqual(
            time_sense.build_tail_time_sense_block({"mode": "story"}, persona={"name": "博士", "birthday": "02-17"}, last_node_ts="2026-02-10 10:00:00", now=now, fetch_weather=False),
            "",
        )

        # Realtime mode -> holidays + birthday + 7-day absence hint
        block = time_sense.build_tail_time_sense_block(
            {"mode": "realtime"},
            persona={"name": "博士", "birthday": "02-17"},
            last_node_ts="2026-02-10 10:00:00",
            now=now,
            fetch_weather=False,
        )
        self.assertTrue(block.startswith("[TIME_SENSE:"))
        self.assertIn("春节", block)
        self.assertIn("生日", block)
        self.assertIn("7 天", block)

    def test_weather_fetch_3h_cache_and_offline_fallback(self) -> None:
        payload = json.dumps(
            {
                "current_condition": [
                    {
                        "temp_C": "-2",
                        "FeelsLikeC": "-5",
                        "weatherDesc": [{"value": "Light snow"}],
                        "lang_zh-cn": [{"value": "小雪"}],
                    }
                ]
            }
        ).encode("utf-8")

        calls = 0

        def fake_open(req, timeout=5.0):
            nonlocal calls
            calls += 1
            return _FakeResp(payload)

        with mock.patch("urllib.request.urlopen", side_effect=fake_open):
            w1 = time_sense.fetch_real_weather("Harbin", now_ts=1000.0)
            w2 = time_sense.fetch_real_weather("Harbin", now_ts=2000.0)  # within 3h cache
        self.assertIsNotNone(w1)
        self.assertEqual(calls, 1)
        self.assertEqual(w1["ambiance"], "snow")
        self.assertEqual(w2["condition"], "小雪")

        # Offline fallback degrades silently to None
        time_sense.clear_weather_cache()
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIsNone(time_sense.fetch_real_weather("Harbin"))

    def test_prefix_cache_invariant_system_prompt_unchanged(self) -> None:
        base_prep = {
            "character": {"id": "c1", "name": "阿米娅", "description": "罗德岛领袖", "personality": "温柔坚定"},
            "persona": {"id": "p1", "name": "博士", "description": "指挥官"},
            "preset": {"id": "pr1", "name": "默认", "system_instructions": "保持细腻文风"},
            "current_state": {"time": "第1天 清晨", "location": "舰桥", "affection": 70},
            "recent_history": [],
        }
        prep_a = dict(base_prep, time_sense_tail="", available_sprites=["normal"])
        prep_b = dict(
            base_prep,
            time_sense_tail="[TIME_SENSE: 现实同步时间=2026-12-25 21:00 | 今日节日/节气=圣诞节 | 现实天气(北京)=小雪 -2°C]",
            available_sprites=["normal", "happy", "shy"],
        )
        sys_a, msgs_a = build_chat_messages(prep_a, "你好")
        sys_b, msgs_b = build_chat_messages(prep_b, "你好")

        # Static system prompt MUST be 100% identical to protect 97.7%~98.1% Prefix Caching!
        self.assertEqual(sys_a, sys_b)
        self.assertNotIn("TIME_SENSE", sys_b)
        self.assertNotIn("STAGE_SPRITES", sys_b)
        # Dynamic hints MUST live strictly in the latest user turn tail
        self.assertIn("[TIME_SENSE:", msgs_b[-1]["content"])
        self.assertIn("[STAGE_SPRITES:", msgs_b[-1]["content"])
        self.assertNotIn("[TIME_SENSE:", msgs_a[-1]["content"])

    def test_module0_list_items_prefers_json_id_and_png_cover_extract(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = TavernStore(Path(td))
            # JSON internal id differs from filename stem
            (store.chars_dir / "file_alias.json").write_text(
                json.dumps({"id": "canonical_id", "name": "规范角色"}),
                encoding="utf-8",
            )
            items = store.list_items(store.chars_dir)
            self.assertEqual(items[0]["id"], "canonical_id")

            # Export a PNG card, remove its avatar, re-import -> auto-extracts cover PNG
            _fname, png_bytes = export_character_png(store, "file_alias")
            png_src = Path(td) / "card_import.png"
            png_src.write_bytes(png_bytes)
            imported = store.import_character(png_src, card_id="imported_png_hero")
            avatar_file = store.avatars_dir / "imported_png_hero.png"
            self.assertTrue(avatar_file.is_file())
            self.assertIn("imported_png_hero.png", imported.get("avatar", ""))

            # Existing local avatar must NOT be overwritten on re-import
            avatar_file.write_bytes(b"CUSTOM_USER_AVATAR_BYTES")
            store.import_character(png_src, card_id="imported_png_hero")
            self.assertEqual(avatar_file.read_bytes(), b"CUSTOM_USER_AVATAR_BYTES")


if __name__ == "__main__":
    unittest.main()
