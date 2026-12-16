"""Unit tests for MadeInMagius / PixEz multi-site tag search & co-occurrence engine."""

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

from core import image_sources, magius_search
from core.session import TavernStore


class FakeHTTPResp:
    def __init__(self, body: str, status: int = 200):
        self._bytes = body.encode("utf-8")
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._bytes if n < 0 else self._bytes[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestMagiusSearch(unittest.TestCase):
    def test_convert_pixiv_urls_upgrades_square_to_master1200_and_uses_pixivre(self):
        raw_thumb = (
            "https://i.pximg.net/c/360x360_70/img-master/img/2026/12/14/01/05/05/"
            "153212339_p0_square1200.jpg"
        )
        hi, th, fb = magius_search.convert_pixiv_urls(raw_thumb)
        self.assertEqual(
            hi,
            "https://i.pixiv.re/img-master/img/2026/12/14/01/05/05/153212339_p0_master1200.jpg",
        )
        self.assertTrue(th.startswith("https://i.pixiv.re/"))
        self.assertIn("/api/pixiv/image?url=", fb)
        self.assertIn("master1200.jpg", fb)

    def test_compose_query_with_include_and_exclude_tags(self):
        q = magius_search.compose_magius_query(
            "阿米娅",
            include_tags=["立ち絵", "1000users入り"],
            exclude_tags=["R-18", "-漫画"],
            sub_source="pixiv",
        )
        self.assertEqual(q, "阿米娅 立ち絵 1000users入り -R-18 -漫画")

        q_booru = magius_search.compose_magius_query(
            "amiya",
            include_tags=["white background"],
            exclude_tags=["comic strip"],
            sub_source="danbooru",
        )
        self.assertEqual(q_booru, "amiya white_background -comic_strip")

    def test_classify_tag_semantic_categories(self):
        self.assertEqual(magius_search.classify_tag_semantic("1000users入り"), "bookmark_milestone")
        self.assertEqual(magius_search.classify_tag_semantic("AIイラスト"), "ai_meta")
        self.assertEqual(magius_search.classify_tag_semantic("明日方舟"), "series_ip")
        self.assertEqual(magius_search.classify_tag_semantic("立ち絵"), "attribute_xp")
        self.assertEqual(magius_search.classify_tag_semantic("アーミヤ(アークナイツ)"), "character")

    def test_magius_search_filters_r18_ai_min_bookmarks_and_aggregates_cooccurrence(self):
        complete_payload = {
            "source": "pixiv",
            "engine": "HIBI-APP-API",
            "hasMore": True,
            "nextPage": 2,
            "artworks": [
                {
                    "id": "1001",
                    "source": "pixiv",
                    "title": "Amiya portrait",
                    "userName": "ArtistA",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/1001_p0_square1200.jpg",
                    "tags": ["アーミヤ(アークナイツ)", "立ち絵", "明日方舟", "1000users入り"],
                    "bookmarkCount": 1800,
                    "xRestrict": 0,
                    "isAi": False,
                },
                {
                    "id": "1002",
                    "source": "pixiv",
                    "title": "AI work",
                    "userName": "ArtistB",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/1002_p0_square1200.jpg",
                    "tags": ["アーミヤ(アークナイツ)", "AIイラスト", "立ち絵"],
                    "bookmarkCount": 2500,
                    "xRestrict": 0,
                    "isAi": True,
                },
                {
                    "id": "1003",
                    "source": "pixiv",
                    "title": "R18 work",
                    "userName": "ArtistC",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/1003_p0_square1200.jpg",
                    "tags": ["アーミヤ(アークナイツ)", "R-18"],
                    "bookmarkCount": 3000,
                    "xRestrict": 1,
                    "isAi": False,
                },
                {
                    "id": "1004",
                    "source": "pixiv",
                    "title": "Low bookmark",
                    "userName": "ArtistD",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/1004_p0_square1200.jpg",
                    "tags": ["アーミヤ(アークナイツ)", "立ち絵", "笑顔"],
                    "bookmarkCount": 20,
                    "xRestrict": 0,
                    "isAi": False,
                },
                {
                    "id": "1005",
                    "source": "pixiv",
                    "title": "Second good work",
                    "userName": "ArtistE",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/1005_p0_square1200.jpg",
                    "tags": ["アーミヤ(アークナイツ)", "立ち絵", "笑顔", "明日方舟"],
                    "bookmarkCount": 600,
                    "xRestrict": 0,
                    "isAi": False,
                },
            ],
        }
        sse = (
            "event: progress\n"
            'data: {"message":"loading"}\n\n'
            "event: complete\n"
            f"data: {json.dumps(complete_payload, ensure_ascii=False)}\n\n"
        )

        with mock.patch("core.image_sources._open_public_url", return_value=FakeHTTPResp(sse)):
            res = magius_search.magius_search_artworks(
                "阿米娅",
                kind="sprite",
                sub_source="pixiv",
                mode="safe",
                ai_filter="exclude",
                min_bookmarks=500,
                order="popular_d",
            )

        self.assertTrue(res["ok"])
        self.assertEqual([c["id"] for c in res["candidates"]], ["1001", "1005"])
        co_map = {t["tag"]: t for t in res["cooccurrence_tags"]}
        self.assertEqual(co_map["立ち絵"]["count"], 2)
        self.assertEqual(co_map["立ち絵"]["category"], "attribute_xp")
        self.assertEqual(co_map["明日方舟"]["category"], "series_ip")
        self.assertTrue(res["has_more"])
        self.assertEqual(res["next_page"], 2)

    def test_nsfw_passphrase_lock_enforces_safe_without_secret(self):
        complete_payload = {
            "source": "pixiv",
            "engine": "HIBI-APP-API",
            "artworks": [
                {
                    "id": "2001",
                    "source": "pixiv",
                    "title": "Safe art",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/2001_p0_square1200.jpg",
                    "tags": ["立ち絵"],
                    "bookmarkCount": 100,
                    "xRestrict": 0,
                },
                {
                    "id": "2002",
                    "source": "pixiv",
                    "title": "R18 art",
                    "thumbUrl": "https://i.pximg.net/c/360x360_70/img-master/img/2002_p0_square1200.jpg",
                    "tags": ["R-18"],
                    "bookmarkCount": 500,
                    "xRestrict": 1,
                },
            ],
        }
        sse = f"event: complete\ndata: {json.dumps(complete_payload, ensure_ascii=False)}\n\n"

        with mock.patch("core.image_sources._open_public_url", return_value=FakeHTTPResp(sse)):
            locked = magius_search.magius_search_artworks(
                "amiya", sub_source="rule34", mode="r18", nsfw_passphrase="错误暗号"
            )
            self.assertFalse(locked["nsfw_unlocked"])
            self.assertEqual(locked["mode"], "safe")
            self.assertEqual(locked["source"], "safebooru")
            self.assertEqual([c["id"] for c in locked["candidates"]], ["2001"])

            unlocked = magius_search.magius_search_artworks(
                "amiya", sub_source="pixiv", mode="r18", nsfw_passphrase="暗号"
            )
            self.assertTrue(unlocked["nsfw_unlocked"])
            self.assertEqual(unlocked["mode"], "r18")
            self.assertEqual([c["id"] for c in unlocked["candidates"]], ["2002"])

    def test_image_sources_registers_magius_builtin_and_resolves_base(self):
        with tempfile.TemporaryDirectory() as td:
            store = TavernStore(Path(td))
            sources = image_sources.load_image_sources(store)
            mag = next((s for s in sources if s["id"] == "magius_pixez"), None)
            self.assertIsNotNone(mag)
            self.assertEqual(mag["type"], "magius_pixez")
            self.assertTrue(mag["enabled"])
            self.assertEqual(
                image_sources.get_magius_api_base(store),
                magius_search.DEFAULT_MAGIUS_API_BASE,
            )


if __name__ == "__main__":
    unittest.main()
