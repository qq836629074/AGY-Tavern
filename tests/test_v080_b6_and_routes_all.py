"""v0.8.0 B6 听书引擎 + reader_tools + reader_ai_sync 全量后端路由回归测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

from core.reader_db import close_reader_db, get_reader_db
from core.tts_edge import EdgeTtsError
from core.tts_reader import (
    HttpTtsConfigManager,
    estimate_sentence_boundaries,
    is_edge_circuit_open,
    record_edge_failure,
    reset_edge_circuit,
    synthesize_chunk_with_boundaries,
    synthesize_smart,
)
import routes


class _FakeStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.data_dir = root / "data"


class _FakeHandler:
    def __init__(self, store: _FakeStore, *, loopback: bool = True) -> None:
        self.store = store
        self._loopback = loopback
        self.status: int | None = None
        self.content_type: str | None = None
        self.body_bytes: bytes = b""
        self.json_data: dict | list | None = None
        self.extra_headers: dict[str, str] = {}

    def _is_loopback_client(self) -> bool:
        return self._loopback

    def _send_json(self, payload: object, status: int = 200) -> None:
        self.status = status
        self.content_type = "application/json; charset=utf-8"
        self.json_data = payload  # type: ignore[assignment]
        self.body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.content_type = content_type
        self.body_bytes = data
        self.extra_headers = dict(extra_headers or {})


def _get(store: _FakeStore, url: str, *, loopback: bool = True) -> _FakeHandler:
    h = _FakeHandler(store, loopback=loopback)
    parsed = urlparse(url)
    for fn in routes.GET_DISPATCHERS:
        if fn(h, parsed.path, parsed):
            return h
    raise AssertionError(f"GET not matched: {url}")


def _post(store: _FakeStore, path: str, body: dict, *, loopback: bool = True) -> _FakeHandler:
    h = _FakeHandler(store, loopback=loopback)
    parsed = urlparse(path)
    for fn in routes.POST_DISPATCHERS:
        if fn(h, parsed.path, parsed, body):
            return h
    raise AssertionError(f"POST not matched: {path}")


class TestV080B6AndAllRoutes(unittest.TestCase):
    def setUp(self) -> None:
        reset_edge_circuit()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "data" / "lorebooks").mkdir(parents=True, exist_ok=True)
        (self.root / "data" / "characters").mkdir(parents=True, exist_ok=True)
        self.store = _FakeStore(self.root)
        self.db = get_reader_db(self.root)

    def tearDown(self) -> None:
        reset_edge_circuit()
        close_reader_db(self.root)
        self._tmp.cleanup()

    def test_tts_reader_cache_boundaries_circuit_and_http_fallback(self) -> None:
        # 1. 句级时间戳兜底估算
        bnds = estimate_sentence_boundaries("第一句话。第二句话！第三句？", 3000.0)
        self.assertEqual(len(bnds), 3)
        self.assertAlmostEqual(bnds[-1]["offset_ms"] + bnds[-1]["duration_ms"], 3000.0, delta=5.0)

        # 2. 合成 + 磁盘缓存命中
        calls = {"n": 0}

        def fake_synth(text: str, **kwargs):
            calls["n"] += 1
            return b"ID3-FAKE-MP3-DATA", [{"text": text, "offset_ms": 0.0, "duration_ms": 1200.0, "char_start": 0, "char_end": len(text)}]

        cache_dir = self.root / "data" / "reader" / "tts_cache"
        r1 = synthesize_chunk_with_boundaries("测试朗读句子。", cache_dir=cache_dir, synthesize_fn=fake_synth)
        self.assertFalse(r1["cached"])
        self.assertEqual(calls["n"], 1)

        r2 = synthesize_chunk_with_boundaries("测试朗读句子。", cache_dir=cache_dir, synthesize_fn=fake_synth)
        self.assertTrue(r2["cached"])
        self.assertEqual(calls["n"], 1)

        # 3. 403 立即熔断 5 分钟 + synthesize_smart 无感降级 HttpTTS
        record_edge_failure(status_code=403, reason="HTTP 403")
        is_open, rem = is_edge_circuit_open()
        self.assertTrue(is_open)
        self.assertGreater(rem, 200)

        http_cfg = {"id": "openai_1", "kind": "openai_speech", "url": "https://tts.example.com/v1/audio/speech", "api_key": "sk-secret", "enabled": True}
        with mock.patch(
            "core.tts_reader.synthesize_http_tts",
            return_value={"audio_bytes": b"HTTP-MP3", "mime": "audio/mpeg", "boundaries": bnds, "duration_ms": 3000.0, "cached": False, "engine": "http_tts"},
        ):
            r_fb = synthesize_smart("降级测试。", engine="edge", http_config=http_cfg, cache_dir=cache_dir)
        self.assertEqual(r_fb["engine"], "http_tts")
        self.assertEqual(r_fb.get("fallback_from"), "edge")

        # 4. HttpTtsConfigManager 脱敏不露 api_key
        mgr = HttpTtsConfigManager(self.root)
        if hasattr(mgr, "save_config"):
            mgr.save_config(http_cfg)
        elif hasattr(mgr, "upsert_config"):
            mgr.upsert_config(http_cfg)
        pub = mgr.get_public_configs()
        self.assertNotIn("sk-secret", json.dumps(pub, ensure_ascii=False))

    def test_reader_tools_routes_and_loopback_guard(self) -> None:
        # 净化规则增查预演
        r_up = _post(
            self.store,
            "/api/reader/replace_rules/upsert",
            {"name": "去水", "pattern": "广告", "replacement": "", "isRegex": False, "isEnabled": True},
        )
        self.assertEqual(r_up.status, 200)
        r_pv = _post(self.store, "/api/reader/purify_preview", {"text": "这是广告正文"})
        self.assertEqual(r_pv.status, 200)
        self.assertNotIn("广告", json.dumps(r_pv.json_data, ensure_ascii=False))

        # TXT 目录规则默认播种
        r_toc = _get(self.store, "/api/reader/txt_toc_rules")
        self.assertEqual(r_toc.status, 200)
        self.assertGreaterEqual(len(r_toc.json_data["rules"]), 4)

        # TTS 音色查询
        r_v = _get(self.store, "/api/reader/tts/voices")
        self.assertEqual(r_v.status, 200)
        self.assertGreaterEqual(len(r_v.json_data["edge_voices"]), 4)

        # 非本机修改 HttpTTS 必须 403
        r_403 = _post(
            self.store,
            "/api/reader/tts/http_config",
            {"action": "save", "config": {"name": "hack", "url": "https://x.com", "api_key": "k"}},
            loopback=False,
        )
        self.assertEqual(r_403.status, 403)

    def test_reader_ai_sync_routes_and_loopback_guard(self) -> None:
        # 准备书籍与章节
        self.db.upsert_book({"book_id": "bk_r_1", "name": "星海录", "author": "测试", "origin": "local"})
        self.db.upsert_chapters("bk_r_1", [{"chapter_index": 0, "title": "第一章"}, {"chapter_index": 1, "title": "第二章"}])
        self.db.put_chapter_content("bk_r_1", 0, "林风在港口遇见了苏晴。", title="第一章")
        self.db.put_chapter_content("bk_r_1", 1, "剧透：苏晴真实身份是星海女王。", title="第二章")

        # 零剧透速查路由
        r_lk = _post(
            self.store,
            "/api/reader/ai/lookup",
            {"book_id": "bk_r_1", "entity_name": "苏晴", "current_chapter_index": 0},
        )
        self.assertEqual(r_lk.status, 200)
        self.assertNotIn("星海女王", json.dumps(r_lk.json_data, ensure_ascii=False))

        # 保存阅读世界书强制 constant=False
        r_lore = _post(
            self.store,
            "/api/reader/ai/lore/save",
            {"book_id": "bk_r_1", "book_name": "星海录", "entry_name": "苏晴", "summary": "港口少女", "chapter_index": 0},
        )
        self.assertEqual(r_lore.status, 200)

        # AI 虚拟章保存与查询
        r_vc = _post(
            self.store,
            "/api/reader/continue/generate",
            {"book_id": "bk_r_1", "after_chapter_index": 1, "title": "IF番外", "content": "新的星际旅程开始了。"},
        )
        self.assertEqual(r_vc.status, 200)
        r_vl = _get(self.store, "/api/reader/ai/virtual_chapters?book_id=bk_r_1")
        self.assertEqual(r_vl.status, 200)
        self.assertGreaterEqual(len(r_vl.json_data["chapters"]), 1)

        # WebDAV 配置：非本机 403，本机保存 HTTPS 后 GET 不露明文密码
        r_s403 = _post(
            self.store,
            "/api/reader/sync/config",
            {"url": "https://dav.jianguoyun.com/dav/AGY/", "username": "u", "password": "pw"},
            loopback=False,
        )
        self.assertEqual(r_s403.status, 403)

        r_sok = _post(
            self.store,
            "/api/reader/sync/config",
            {"enabled": True, "url": "https://dav.jianguoyun.com/dav/AGY/", "username": "u", "password": "my-dav-secret"},
            loopback=True,
        )
        self.assertEqual(r_sok.status, 200)
        r_sget = _get(self.store, "/api/reader/sync/config")
        self.assertEqual(r_sget.status, 200)
        self.assertNotIn("my-dav-secret", json.dumps(r_sget.json_data, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
