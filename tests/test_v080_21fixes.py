"""Regression unit tests covering all 21 v0.8.0 bug fixes and limit relaxations."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.direct_read import (
    _pending_act_file_path,
    _read_pending_act_payload,
    _atomic_write_json,
    create_direct_read_world,
)
from core.legado_engine import LegadoEngine
from core.legado_js_runtime import LegadoJsRuntime
from core.llm_api import format_empty_response_reason, _update_usage_from_chunk
from core.lorebook import evaluate_lorebooks
from core.memory import merge_summary_safely, recall_older_floors
from core.reader_bridge import (
    ensure_chapter_window,
    extend_online_bridge_novel,
    materialize_window_as_novel,
)
from core.reader_db import ReaderDB
from core.session import TavernStore
from core.tavern_agent import _looks_like_unexecuted_write_claim, run_tavern_agent_stream
from core.tts_reader import (
    HttpTtsConfigManager,
    _default_edge_synthesize_with_boundaries,
    reset_edge_circuit,
)
from core.webdav_sync import (
    _merge_ai_chapters_into_db,
    _merge_progress_into_db,
    _upsert_row,
)
from routes import legado_sources, reader_tools


class _DummyHandler:
    def __init__(self, store: TavernStore) -> None:
        self.store = store
        self.status: int | None = None
        self.payload: dict | None = None
        self.raw_bytes: bytes | None = None
        self.content_type: str | None = None

    def _is_loopback_client(self) -> bool:
        return True

    def _send_json(self, data: dict, status: int = 200) -> None:
        self.status = status
        self.payload = data

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        extra_headers: dict | None = None,
    ) -> None:
        self.status = status
        self.raw_bytes = data
        self.content_type = content_type


class TestV080TwentyOneFixes(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1-3. TTS Fixes
    # ------------------------------------------------------------------

    def test_01_02_tts_route_signature_mime_and_http_config_crud(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            handler = _DummyHandler(store)

            # Item 2: save_config & delete_config via route
            handled = reader_tools.handle_post(
                handler,
                "/api/reader/tts/http_config",
                urllib.parse.urlparse("/api/reader/tts/http_config"),
                {
                    "action": "save",
                    "config": {
                        "id": "cfg_demo",
                        "name": "My OpenAI TTS",
                        "kind": "openai_speech",
                        "url": "https://tts.example.com/v1/audio/speech",
                        "api_key": "sk-secret-123",
                    },
                },
            )
            self.assertTrue(handled)
            self.assertEqual(handler.status, 200)
            self.assertTrue(handler.payload["ok"])
            self.assertEqual(len(handler.payload["configs"]), 1)
            self.assertTrue(handler.payload["configs"][0]["has_api_key"])
            self.assertNotIn("api_key", handler.payload["configs"][0])

            # Item 1: synthesize_smart receives http_config & root and returns mime -> content_type
            captured: dict = {}

            def _fake_smart(text, **kwargs):
                captured["text"] = text
                captured["kwargs"] = kwargs
                return {
                    "audio_bytes": b"FAKE_OGG_DATA",
                    "mime": "audio/ogg",
                    "boundaries": [],
                    "duration_ms": 1200,
                    "engine": "http_tts",
                }

            with mock.patch.object(reader_tools, "synthesize_smart", side_effect=_fake_smart):
                reader_tools.handle_post(
                    handler,
                    "/api/reader/tts/speak",
                    urllib.parse.urlparse("/api/reader/tts/speak"),
                    {
                        "text": "你好世界",
                        "engine": "http_tts",
                        "http_config_id": "cfg_demo",
                        "format": "json",
                    },
                )
            self.assertEqual(handler.status, 200)
            self.assertEqual(handler.payload["content_type"], "audio/ogg")
            self.assertIn("http_config", captured["kwargs"])
            self.assertEqual(captured["kwargs"]["http_config"]["id"], "cfg_demo")
            self.assertEqual(captured["kwargs"]["root"], root)
            self.assertNotIn("http_config_id", captured["kwargs"])
            self.assertNotIn("data_dir", captured["kwargs"])

            # Delete config
            reader_tools.handle_post(
                handler,
                "/api/reader/tts/http_config",
                urllib.parse.urlparse("/api/reader/tts/http_config"),
                {"action": "delete", "id": "cfg_demo"},
            )
            self.assertEqual(handler.status, 200)
            self.assertEqual(handler.payload["configs"], [])
            self.assertIsNone(HttpTtsConfigManager(root).get_config("cfg_demo"))

    def test_03_edge_tts_calls_synthesize_bytes(self) -> None:
        reset_edge_circuit()
        with mock.patch("core.tts_reader._tts_edge") as fake_mod:
            fake_mod._EdgeWebSocketClient = object  # no .synthesize method
            fake_mod.synthesize = None
            fake_mod.synthesize_edge = None
            fake_mod.synthesize_bytes = mock.Mock(return_value=b"\xff\xfb\x90\x00" * 100)
            audio, boundaries, dur = _default_edge_synthesize_with_boundaries(
                "测试朗读文本",
                voice="zh-CN-XiaoxiaoNeural",
                rate="+0%",
                pitch="+0Hz",
            )
            fake_mod.synthesize_bytes.assert_called_once()
            self.assertGreater(len(audio), 0)
            self.assertEqual(boundaries, [])
            self.assertGreater(dur, 0)

    # ------------------------------------------------------------------
    # 4-5. Source check_alive & switch_source data safety
    # ------------------------------------------------------------------

    def test_04_check_alive_never_kills_timed_out_or_skipped_sources(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            db = ReaderDB(root)
            try:
                for i in range(1, 4):
                    url = f"https://src{i}.example.com"
                    legado_sources._upsert_source(
                        db,
                        {
                            "bookSourceUrl": url,
                            "bookSourceName": f"源{i}",
                            "enabled": True,
                            "searchUrl": f"{url}/s?q={{{{key}}}}",
                        },
                    )

                def _fake_multi(self_eng, sources, keyword, **kwargs):
                    st = kwargs.get("stats_out")
                    if isinstance(st, dict):
                        st["submitted"] = 3
                        st["checked"] = 2
                        st["hit_sources"] = ["https://src1.example.com"]
                        st["failed_sources"] = ["https://src2.example.com"]
                        st["timed_out_sources"] = ["https://src3.example.com"]
                        st["timed_out"] = True
                    return []

                handler = _DummyHandler(store)
                with (
                    mock.patch.object(legado_sources, "_get_db", return_value=db),
                    mock.patch.object(LegadoEngine, "search_multi_sources", _fake_multi),
                ):
                    legado_sources.handle_post(
                        handler,
                        "/api/legado/sources/check_alive",
                        urllib.parse.urlparse("/api/legado/sources/check_alive"),
                        {"disable_dead": True, "delete_dead": True},
                    )
                self.assertEqual(handler.status, 200)
                self.assertEqual(handler.payload["alive_count"], 1)
                self.assertEqual(handler.payload["dead_count"], 1)
                self.assertEqual(handler.payload["skipped_count"], 1)
                self.assertEqual(handler.payload["skipped_urls"], ["https://src3.example.com"])

                # src3 was timed out -> MUST remain enabled and not deleted
                row3 = db.execute(
                    "SELECT enabled, deleted_at FROM book_sources WHERE source_url = ?",
                    ("https://src3.example.com",),
                ).fetchone()
                self.assertEqual(row3["enabled"], 1)
                self.assertIsNone(row3["deleted_at"])
                # src2 genuinely failed -> deleted
                row2 = db.execute(
                    "SELECT deleted_at FROM book_sources WHERE source_url = ?",
                    ("https://src2.example.com",),
                ).fetchone()
                self.assertIsNotNone(row2["deleted_at"])
            finally:
                db.close_thread_connection()

    def test_05_switch_source_aborts_on_empty_toc_preserving_chapters(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            db = ReaderDB(root)
            try:
                legado_sources._upsert_source(
                    db,
                    {
                        "bookSourceUrl": "https://new.example.com",
                        "bookSourceName": "新源",
                        "enabled": True,
                    },
                )
                db.upsert_book(
                    {
                        "book_id": "bk_safe",
                        "name": "安全测试书",
                        "origin": "https://old.example.com",
                        "origin_name": "旧源",
                        "book_url": "https://old.example.com/b/1",
                        "total_chapters": 2,
                        "dur_chapter_index": 1,
                        "dur_chapter_title": "第二章",
                    }
                )
                db.upsert_chapters(
                    "bk_safe",
                    [
                        {"chapter_index": 0, "title": "第一章", "chapter_url": "https://old.example.com/c/1"},
                        {"chapter_index": 1, "title": "第二章", "chapter_url": "https://old.example.com/c/2"},
                    ],
                )
                handler = _DummyHandler(store)
                with (
                    mock.patch.object(legado_sources, "_get_db", return_value=db),
                    mock.patch.object(LegadoEngine, "get_toc", return_value=[]),
                ):
                    legado_sources.handle_post(
                        handler,
                        "/api/legado/switch_source",
                        urllib.parse.urlparse("/api/legado/switch_source"),
                        {
                            "book_id": "bk_safe",
                            "target_source_url": "https://new.example.com",
                            "target_book_url": "https://new.example.com/b/1",
                        },
                    )
                self.assertEqual(handler.status, 422)
                self.assertFalse(handler.payload["ok"])
                # Original chapters and total_chapters MUST remain intact
                bk_after = db.get_book("bk_safe")
                self.assertEqual(bk_after["total_chapters"], 2)
                self.assertEqual(bk_after["origin"], "https://old.example.com")
                self.assertEqual(len(db.list_chapters("bk_safe")), 2)
            finally:
                db.close_thread_connection()

    # ------------------------------------------------------------------
    # 6-10. Direct Read, Bridge Indexing, Lock-Free Fetch, Pending Acts, Dual-Channel
    # ------------------------------------------------------------------

    def test_06_reader_db_0_based_default_and_1_based_bridge_compatibility(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            db = ReaderDB(root)
            try:
                # Default upsert_chapters without explicit chapter_index should now be 0-based
                db.upsert_book({"book_id": "bk_def", "name": "默认基准书", "origin": "https://a.com"})
                db.upsert_chapters("bk_def", [{"title": "第一章"}, {"title": "第二章"}])
                rows_def = db.list_chapters("bk_def")
                self.assertEqual([r["chapter_index"] for r in rows_def], [0, 1])

                # Legacy 1-based DB chapters (1..15): materialize 1..10 then extend 11..15 without duplicating 10 or dropping 15
                db.upsert_book({"book_id": "bk_one", "name": "旧一基书", "origin": "https://b.com", "total_chapters": 15})
                db.upsert_chapters(
                    "bk_one",
                    [{"chapter_index": i, "title": f"第{i}章"} for i in range(1, 16)],
                )
                for i in range(1, 16):
                    db.put_chapter_content("bk_one", i, f"正文内容第{i}章" * 20, title=f"第{i}章")

                win = ensure_chapter_window(root, db, "bk_one", center_index=14, back=1, forward=2)
                self.assertEqual([c["title"] for c in win["chapters"]], ["第14章", "第15章"])

                mat = materialize_window_as_novel(root, db, "bk_one", center_index=0, back=0, forward=9)
                self.assertEqual(mat["chapter_count"], 10)
                nid = mat["novel_id"]

                ext = extend_online_bridge_novel(root, db, nid, after_one_based_index=10, batch_chapters=10, fetch_online=False)
                self.assertTrue(ext["ok"])
                self.assertEqual(ext["added_chapters"], 5)
                self.assertEqual(ext["ready_chapters"], 15)
                manifest = json.loads((root / "data" / "novels" / nid / "manifest.json").read_text(encoding="utf-8"))
                indices = [c["index"] for c in manifest["chapters"]]
                titles = [c["title"] for c in manifest["chapters"]]
                self.assertEqual(indices, list(range(1, 16)))
                self.assertEqual(titles[-1], "第15章")
            finally:
                db.close_thread_connection()

    def test_07_commit_turn_fetches_online_chapters_outside_store_lock(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            nid = "rdr_locktest"
            ndir = root / "data" / "novels" / nid
            (ndir / "chapters").mkdir(parents=True, exist_ok=True)
            (ndir / "chapters" / "ch_0001.txt").write_text("第一章正文内容" * 30, encoding="utf-8")
            (ndir / "manifest.json").write_text(
                json.dumps(
                    {
                        "id": nid,
                        "book_id": "bk_lock",
                        "title": "无锁测试书",
                        "source_format": "online_bridge",
                        "total_book_chapters": 5,
                        "chapters": [{"index": 1, "chapter_index": 0, "title": "第一章", "file": "ch_0001.txt", "chars": 210}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res = create_direct_read_world(store, nid, use_light_llm=False, auto_start=True)
            sid = res["session_id"]
            sess = store.get_session(sid)
            sess["scenario"]["has_more_acts"] = True
            store.save_session(sess)

            lock_free_during_fetch: list[bool] = []

            def _fake_bridge_extend(*args, **kwargs):
                if kwargs.get("fetch_online"):
                    # Verify another thread can acquire _store_lock() while online fetch runs!
                    acquired = []

                    def _probe():
                        with store._store_lock():
                            acquired.append(True)

                    t = threading.Thread(target=_probe)
                    t.start()
                    t.join(timeout=1.5)
                    lock_free_during_fetch.append(bool(acquired))
                return {"ok": True, "added_chapters": 0, "ready_chapters": 1, "total_book_chapters": 5, "source": "none", "warning": ""}

            with mock.patch("core.reader_bridge.extend_online_bridge_novel", side_effect=_fake_bridge_extend):
                store.commit_turn(
                    user_input="继续推进",
                    assistant_reply="剧情进入下一阶段。",
                    act_next=True,
                    session_id=sid,
                )
            self.assertEqual(lock_free_during_fetch, [True])

    def test_08_pending_acts_isolated_by_session_id(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            p1 = _pending_act_file_path(root, "nv_iso", 2, session_id="sess_a")
            p2 = _pending_act_file_path(root, "nv_iso", 2, session_id="sess_b")
            self.assertNotEqual(p1, p2)
            self.assertIn("sess_a", str(p1))
            self.assertIn("sess_b", str(p2))
            _atomic_write_json(p1, {"status": "ready", "session_id": "sess_a", "act_patch": {"title": "A幕"}})
            _atomic_write_json(p2, {"status": "ready", "session_id": "sess_b", "act_patch": {"title": "B幕"}})
            self.assertEqual(_read_pending_act_payload(root, "nv_iso", 2, session_id="sess_a")["act_patch"]["title"], "A幕")
            self.assertEqual(_read_pending_act_payload(root, "nv_iso", 2, session_id="sess_b")["act_patch"]["title"], "B幕")

    def test_09_dual_channel_apply_extracted_turn_meta_runs_full_post_chain(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            nid = "nv_dual"
            ndir = root / "data" / "novels" / nid
            (ndir / "chapters").mkdir(parents=True, exist_ok=True)
            (ndir / "chapters" / "ch_0001.txt").write_text("第一章正文" * 30, encoding="utf-8")
            (ndir / "manifest.json").write_text(
                json.dumps(
                    {
                        "id": nid,
                        "title": "双通道测试",
                        "chapters": [{"index": 1, "title": "第一章", "file": "ch_0001.txt", "chars": 150}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res = create_direct_read_world(store, nid, use_light_llm=False, auto_start=True)
            sid = res["session_id"]
            commit_res = store.commit_turn(user_input="行动", assistant_reply="第一幕结束了", session_id=sid)
            node_id = commit_res["node_id"]
            gen_tok = commit_res["generation_token"]

            with (
                mock.patch.object(store, "maybe_trigger_worldline_diff_check") as mock_wl,
                mock.patch("core.direct_read.trigger_act_prefetch") as mock_pf,
                mock.patch("core.direct_read.commit_pending_act_if_ready") as mock_commit_pending,
            ):
                applied = store.apply_extracted_turn_meta(
                    session_id=sid,
                    expected_branch="main",
                    expected_node_id=node_id,
                    expected_swipe_idx=0,
                    expected_generation_token=gen_tok,
                    meta={"act_next": True, "summary_update": "第一幕圆满收尾"},
                )
            self.assertTrue(applied["applied"])
            mock_wl.assert_called_once()
            mock_pf.assert_called_once()
            mock_commit_pending.assert_called_once()
            # Since only 1 act existed, AI free-continue act should have been auto-appended & activated
            sess = store.get_session(sid)
            acts = sess["scenario"]["acts"]
            self.assertEqual(len(acts), 2)
            self.assertEqual(acts[1].get("source"), "ai_continue")
            self.assertEqual(acts[1].get("status"), "active")

    # ------------------------------------------------------------------
    # 11-14. Legado Engine, Semaphore, CDP PUT, Node VM AES + Rule Bridge
    # ------------------------------------------------------------------

    def test_11_12_legado_engine_thread_local_and_semaphore_cleanup(self) -> None:
        eng = LegadoEngine()
        seen: dict[str, str] = {}

        def _worker(tag: str, url: str) -> None:
            eng._active_source_url = url
            time.sleep(0.03)
            seen[tag] = eng._active_source_url

        t1 = threading.Thread(target=_worker, args=("t1", "https://alpha.example.com"))
        t2 = threading.Thread(target=_worker, args=("t2", "https://beta.example.com"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(seen["t1"], "https://alpha.example.com")
        self.assertEqual(seen["t2"], "https://beta.example.com")

        # Timeout in search_multi_sources completes cleanly without hanging
        def _slow_search(src, kw, page=1, timeout=5.0):
            if "slow" in src["bookSourceUrl"]:
                time.sleep(0.4)
                return []
            return [{"name": "测试书", "author": "作者", "sourceUrl": src["bookSourceUrl"], "bookUrl": "https://ok/1"}]

        stats: dict = {}
        with mock.patch.object(eng, "search_books", side_effect=_slow_search):
            res = eng.search_multi_sources(
                [
                    {"bookSourceUrl": "https://fast.example.com", "searchUrl": "https://fast.example.com/s"},
                    {"bookSourceUrl": "https://slow.example.com", "searchUrl": "https://slow.example.com/s"},
                ],
                "测试",
                timeout_sec=0.15,
                per_source_timeout=0.1,
                stats_out=stats,
            )
        self.assertEqual(len(res), 1)
        self.assertIn("https://slow.example.com", stats.get("timed_out_sources") or [])

    def test_13_cdp_uses_put_json_new(self) -> None:
        from core import legado_webview_bridge as wb_mod

        methods_seen: list[str] = []

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"webSocketDebuggerUrl": ""}).encode("utf-8")

        def _fake_urlopen(req, timeout=1.0):
            if hasattr(req, "get_method"):
                methods_seen.append(req.get_method())
            else:
                methods_seen.append("GET")
            return _FakeResp()

        class _FakeProc:
            def terminate(self):
                pass

            def wait(self, timeout=None):
                pass

            def kill(self):
                pass

        bridge = wb_mod.WebViewBridge()
        with (
            mock.patch.object(wb_mod, "detect_local_browser", return_value="fake-chrome"),
            mock.patch.object(wb_mod.subprocess, "Popen", return_value=_FakeProc()),
            mock.patch.object(wb_mod.urllib.request, "urlopen", side_effect=_fake_urlopen),
        ):
            with self.assertRaises(wb_mod.WebViewUnavailableError):
                bridge._fetch_via_cdp(
                    browser="fake-chrome",
                    target_url="https://example.com",
                    headers={},
                    web_js="",
                    source_regex="",
                    deadline=time.monotonic() + 0.25,
                    cookie_jar=None,
                    source_url="",
                )
        self.assertTrue(methods_seen)
        self.assertEqual(methods_seen[0], "PUT")

    def test_14_node_vm_aes_and_rule_callbacks(self) -> None:
        rt = LegadoJsRuntime()
        # Force Node VM fallback path
        set_calls: list[tuple] = []
        with mock.patch("core.legado_js_runtime.quickjs", None):
            out = rt.eval_js(
                """
                const enc = java.aesEncodeToString("hello-legado", "1234567890123456", "AES/CBC/PKCS5Padding", "abcdef1234567890");
                const dec = java.aesDecodeToString(enc, "1234567890123456", "AES/CBC/PKCS5Padding", "abcdef1234567890");
                const sc = java.createSymmetricCrypto("AES/ECB/PKCS5Padding", "1234567890123456", "");
                const dec2 = sc.decryptStr(sc.encryptBase64("ecb-ok"));
                const s = java.getString(".title@text");
                const lst = java.getStringList(".item@text");
                java.setContent("<p>new</p>", "https://x.test");
                JSON.stringify({ dec, dec2, s, lst });
                """,
                rule_eval=lambda r, is_url: f"VAL:{r}",
                string_list_eval=lambda r, is_url: ["a", "b"],
                content_setter=lambda c, b: set_calls.append((c, b)),
            )
        parsed = json.loads(out)
        self.assertEqual(parsed["dec"], "hello-legado")
        self.assertEqual(parsed["dec2"], "ecb-ok")
        self.assertEqual(parsed["s"], "VAL:.title@text")
        self.assertEqual(parsed["lst"], ["a", "b"])
        self.assertEqual(set_calls, [("<p>new</p>", "https://x.test")])

    # ------------------------------------------------------------------
    # 15-17. WebDAV Security & Limit Relaxations
    # ------------------------------------------------------------------

    def test_15_webdav_blocks_path_traversal_and_sql_column_injection(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            db = ReaderDB(root)
            try:
                # SQL column whitelist in _upsert_row & _merge_progress_into_db
                with db.transaction() as conn:
                    _upsert_row(
                        conn,
                        "books",
                        {
                            "book_id": "bk_wl",
                            "name": "白名单测试",
                            "origin": "local",
                            "evil_col; DROP TABLE books; --": "boom",
                            "created_at": 1000,
                            "updated_at": 1000,
                        },
                        ("book_id",),
                    )
                    raw_prog = json.dumps(
                        {
                            "schema": 1,
                            "books": [
                                {
                                    "book_id": "bk_wl",
                                    "dur_chapter_index": 3,
                                    "updated_at": 2000,
                                    "injected_col = 1 --": "bad",
                                }
                            ],
                        }
                    ).encode("utf-8")
                    _merge_progress_into_db(conn, raw_prog)
                bk = db.get_book("bk_wl")
                self.assertEqual(bk["dur_chapter_index"], 3)

                # Path traversal blocked in ai_chapters.zip
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as zf:
                    zf.writestr(
                        "index.json",
                        json.dumps(
                            {
                                "ai_virtual_chapters": [
                                    {
                                        "vchap_id": "vc_evil",
                                        "book_id": "bk_wl",
                                        "after_chapter_index": 1,
                                        "title": "恶意章节",
                                        "content_path": "../../escaped_evil.txt",
                                        "created_at": 1000,
                                        "updated_at": 2000,
                                        "deleted_at": None,
                                    }
                                ]
                            }
                        ),
                    )
                    zf.writestr("chapters/vc_evil.txt", "SHOULD NOT BE WRITTEN OUTSIDE ROOT")
                with db.transaction() as conn:
                    _merge_ai_chapters_into_db(conn, root, buf.getvalue())
                escaped = (root / "../../escaped_evil.txt").resolve()
                self.assertFalse(escaped.exists())
            finally:
                db.close_thread_connection()

    def test_16_17_relaxed_limits_and_no_max_tokens_downward_clamp(self) -> None:
        self.assertEqual(legado_sources.MAX_IMPORT_SOURCES, 20000)
        # Check memory defaults
        long_txt = "甲" * 5000
        self.assertEqual(len(merge_summary_safely("", long_txt)), 5000)
        # Check lorebook budget ceiling > 40000
        big_entries = [
            {"uid": i, "comment": f"词条{i}", "keys": ["魔法"], "content": "x" * 20000, "enabled": True}
            for i in range(3)
        ]
        triggered, _ = evaluate_lorebooks(
            [{"id": "lb_big", "token_budget": 60000, "entries": big_entries}],
            ["魔法"],
            current_floor=1,
        )
        total_chars = sum(len(e["content"]) for e in triggered)
        self.assertGreater(total_chars, 40000)

        # quick_gen respects user max_tokens=16384 without clamping down to 3600
        from core import quick_gen

        captured_prof: dict = {}

        def _fake_stream(prof, sys_p, msgs):
            captured_prof.update(prof)
            yield '{"ok": true}'

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = TavernStore(Path(td))
            with (
                mock.patch("core.llm_api.LLMApiManager.get_active_profile", return_value={"model": "m1", "max_tokens": 16384}),
                mock.patch("core.llm_api.stream_llm_completion", side_effect=_fake_stream),
            ):
                quick_gen._call_quick_llm(store, "sys", "usr", max_tokens=3600)
        self.assertEqual(captured_prof["max_tokens"], 16384)

    # ------------------------------------------------------------------
    # 10, 18-20. Frontend Static Contract Checks
    # ------------------------------------------------------------------

    def test_10_18_19_20_frontend_contracts(self) -> None:
        tools_js = (ROOT / "web" / "reader_tools_ui.js").read_text(encoding="utf-8")
        self.assertIn('(cacheRes.skipped || preCacheSkipped) ? "all_cached" : "full"', tools_js)

        reader_js = (ROOT / "web" / "reader.js").read_text(encoding="utf-8")
        self.assertIn("window.ReaderOnlineBridge.isActive()", reader_js)

        legado_js = (ROOT / "web" / "reader_legado.js").read_text(encoding="utf-8")
        self.assertIn("clearBookMemCache(bk.book_id)", legado_js)
        self.assertIn("createFilterableSourcePicker", legado_js)
        self.assertIn("const MAX_OPTS = 80;", legado_js)

        legado_css = (ROOT / "web" / "reader_legado.css").read_text(encoding="utf-8")
        self.assertIn(".reader-sel-bar {\n  position: fixed;\n  z-index: 50;", legado_css.replace("\r\n", "\n"))

        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("use_llm: true", app_js)

    # ------------------------------------------------------------------
    # 21. Agent Write-Hallucination Guard & Unified LENGTH Finish Reason
    # ------------------------------------------------------------------

    def test_21_agent_write_hallucination_guard_and_unified_length_finish_reason(self) -> None:
        self.assertTrue(_looks_like_unexecuted_write_claim("已为您修改好角色卡设定并保存生效。"))
        self.assertFalse(_looks_like_unexecuted_write_claim("我可以帮你修改角色卡，是否需要我现在执行？"))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = TavernStore(Path(td))
            calls = {"n": 0}

            def _hallucinating_stream(prof, sys_p, msgs, usage_out=None):
                calls["n"] += 1
                yield ("content", "已为您修改角色卡并保存完成！")

            events = list(
                run_tavern_agent_stream(
                    store,
                    {"model": "test-model", "max_tokens": 4096},
                    [],
                    "把主角名字改一下",
                    max_steps=4,
                    stream_fn=_hallucinating_stream,
                )
            )
            done = [e for e in events if e.get("type") == "done"][-1]
            self.assertEqual(calls["n"], 2)  # initial + 1 self-repair retry
            self.assertFalse(done["mutated"])
            self.assertTrue(done.get("unexecuted_write_warning"))
            self.assertIn("系统防幻觉提示", done["reply"])

        # Unified finish_reason -> "LENGTH" across OpenAI, Anthropic, Gemini
        u_oai: dict = {}
        _update_usage_from_chunk("openai_compat", {"choices": [{"finish_reason": "length"}]}, u_oai)
        self.assertEqual(u_oai["finish_reason"], "LENGTH")

        u_ant: dict = {}
        _update_usage_from_chunk("anthropic", {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}}, u_ant)
        self.assertEqual(u_ant["finish_reason"], "LENGTH")

        u_gem: dict = {}
        _update_usage_from_chunk("gemini", {"candidates": [{"finishReason": "MAX_TOKENS"}]}, u_gem)
        self.assertEqual(u_gem["finish_reason"], "LENGTH")

        msg = format_empty_response_reason({"finish_reason": "LENGTH"}, thinking_chars=500)
        self.assertIn("max_tokens", msg)
        self.assertIn("LENGTH", msg)

    def test_22_all_windows_subprocesses_hide_console_window(self) -> None:
        import os
        import subprocess
        from core.win_subproc import hidden_subprocess_kwargs

        kw = hidden_subprocess_kwargs()
        if os.name == "nt":
            self.assertEqual(kw.get("creationflags"), getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            self.assertIn("startupinfo", kw)
            self.assertEqual(kw["startupinfo"].wShowWindow, getattr(subprocess, "SW_HIDE", 0))

        # Static audit: every production subprocess.run / subprocess.Popen must pass hidden_subprocess_kwargs()
        for rel in (
            "core/agy_cli.py",
            "core/avatar_gen.py",
            "core/legado_js_runtime.py",
            "core/legado_webview_bridge.py",
            "core/updater.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("hidden_subprocess_kwargs()", src, f"{rel} missing hidden_subprocess_kwargs()")
            if rel == "core/legado_js_runtime.py":
                self.assertIn("windowsHide: true", src)

    def test_23_preload_all_lore_inherit_and_footer_display(self) -> None:
        from core.session import TavernStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = TavernStore(root)

            lb = {
                "id": "lb_preload_test",
                "name": "全量预载测试世界书",
                "entries": [
                    {
                        "uid": "const_1",
                        "comment": "常驻世界观",
                        "keys": [],
                        "content": "这是常驻世界观设定。",
                        "constant": True,
                        "enabled": True,
                        "order": 100,
                    },
                    {
                        "uid": "kw_big_1",
                        "comment": "超大百科词条一",
                        "keys": ["绝不会输入的关键词甲"],
                        "content": "甲" * 20000,
                        "constant": False,
                        "enabled": True,
                        "order": 90,
                    },
                    {
                        "uid": "kw_big_2",
                        "comment": "超大百科词条二",
                        "keys": ["绝不会输入的关键词乙"],
                        "content": "乙" * 20000,
                        "constant": False,
                        "enabled": True,
                        "order": 80,
                    },
                ],
            }
            (store.lore_dir / "lb_preload_test.json").write_text(
                json.dumps(lb, ensure_ascii=False), encoding="utf-8"
            )

            # Global preload_all_lore = True, session explicitly stores None (inherit global)
            cfg = store.get_config()
            cfg["preload_all_lore"] = True
            store.save_config(cfg)

            (store.chars_dir / "char_pl.json").write_text(
                json.dumps(
                    {
                        "id": "char_pl",
                        "name": "预载测试角色",
                        "description": "测试角色设定",
                        "personality": "开朗可靠",
                        "scenario": "",
                        "first_mes": "你好！",
                        "mes_example": "",
                        "system_prompt": "",
                        "post_history_instructions": "",
                        "creator_notes": "",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            sess = store.start_session(
                char_id="char_pl",
                lorebook_ids=["lb_preload_test"],
                session_id="sess_pl_none",
            )
            sess["preload_all_lore"] = None
            store.save_session(sess)

            prep = store.prepare_turn("今天天气真好，我们随便聊聊。", session_id=sess["id"])
            self.assertTrue(prep.get("preload_all_lore"))
            static_names = [e["comment"] for e in prep.get("static_lore") or []]
            # 40,000+ chars must both fit inside STATIC_LORE_CHAR_BUDGET=64000
            self.assertIn("常驻世界观", static_names)
            self.assertIn("超大百科词条一", static_names)
            self.assertIn("超大百科词条二", static_names)

            # commit_turn must merge preloaded static_lore comments into triggered_lore without duplicates
            res = store.commit_turn(
                user_input="今天天气真好，我们随便聊聊。",
                assistant_reply="嗯，微风吹过广场。",
                session_id=sess["id"],
                prep=prep,
            )
            trig = res.get("triggered_lore") or []
            self.assertIn("常驻世界观", trig)
            self.assertIn("超大百科词条一", trig)
            self.assertIn("超大百科词条二", trig)
            self.assertEqual(len(trig), len(set(trig)))

            saved = store.get_session(sess["id"])
            head_node = saved["nodes"][saved["branches"][saved["active_branch"]]]
            self.assertEqual(head_node.get("triggered_lore"), trig)

            # Session explicit False must still override global True
            saved["preload_all_lore"] = False
            store.save_session(saved)
            prep_false = store.prepare_turn("普通闲聊", session_id=sess["id"])
            self.assertFalse(prep_false.get("preload_all_lore"))
            static_false = [e["comment"] for e in prep_false.get("static_lore") or []]
            self.assertIn("常驻世界观", static_false)
            self.assertNotIn("超大百科词条一", static_false)

            # direct_read_mode must always force preload_all_lore=False even when session/global is True
            saved["preload_all_lore"] = True
            saved["scenario"] = {"id": "sc_dr", "name": "直读测试", "direct_read_mode": True, "acts": []}
            store.save_session(saved)
            prep_dr = store.prepare_turn("直读闲聊", session_id=sess["id"])
            self.assertFalse(prep_dr.get("preload_all_lore"))
            static_dr = [e["comment"] for e in prep_dr.get("static_lore") or []]
            self.assertNotIn("超大百科词条一", static_dr)

    def test_24_temp_online_read_never_pollutes_shelf_and_promotes_cleanly(self) -> None:
        from routes import reader_shelf

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            db = ReaderDB(root)
            try:
                handler = _DummyHandler(root)
                # 1) Add temporary online-read book -> must NOT appear on GET /api/reader/shelf
                reader_shelf._handle_post_shelf_add(
                    handler,
                    db,
                    {
                        "name": "在线阅读临时测试书",
                        "author": "测试作者",
                        "origin": "https://src1.example.com",
                        "origin_name": "测试源1",
                        "book_url": "https://src1.example.com/book/1",
                        "fetch_toc": False,
                        "temp_online": True,
                    },
                )
                self.assertEqual(handler.status, 200)
                self.assertTrue(handler.payload.get("ok"))
                self.assertTrue(handler.payload.get("temp_online"))
                bid = handler.payload["book"]["book_id"]

                reader_shelf._handle_get_shelf(handler, db, {})
                self.assertEqual(handler.status, 200)
                self.assertEqual(handler.payload["books"], [])

                # 2) Promote to real shelf via shelf/update -> now appears on GET /api/reader/shelf
                reader_shelf._handle_post_shelf_update(
                    handler,
                    db,
                    {"book_id": bid, "promote_to_shelf": True},
                )
                self.assertEqual(handler.status, 200)
                reader_shelf._handle_get_shelf(handler, db, {})
                self.assertEqual(len(handler.payload["books"]), 1)
                self.assertEqual(handler.payload["books"][0]["book_id"], bid)

                # 3) Re-calling shelf/add with temp_online=True on a real shelf book must NEVER hide it
                reader_shelf._handle_post_shelf_add(
                    handler,
                    db,
                    {
                        "name": "在线阅读临时测试书",
                        "origin": "https://src1.example.com",
                        "book_url": "https://src1.example.com/book/1",
                        "fetch_toc": False,
                        "temp_online": True,
                    },
                )
                self.assertFalse(handler.payload.get("temp_online"))
                reader_shelf._handle_get_shelf(handler, db, {})
                self.assertEqual(len(handler.payload["books"]), 1)

                # 4) Frontend contract: renamed from 试读 to 在线阅读 and uses temp_online + fallback
                js_src = (ROOT / "web" / "reader_legado.js").read_text(encoding="utf-8")
                self.assertNotIn("试读", js_src)
                self.assertIn("在线阅读", js_src)
                self.assertIn("startOnlineReadWithFallback", js_src)
                self.assertIn("temp_online: true", js_src)
            finally:
                db.close_thread_connection()

    def test_25_legado_toc_book_ctx_parenthesized_regex_cookies_and_node_pool(self) -> None:
        from core.legado_rules import AnalyzeRule
        from core.legado_js_runtime import LegadoJsRuntime
        from core.legado_engine import LegadoEngine
        from core.legado_net import FetchResult
        from routes import reader_shelf

        # 1) Parenthesized || inside ##(...) must not destroy literal URL templates (Midu pattern)
        rt = LegadoJsRuntime()
        el = {"book_id": "998877", "title": "斗破苍穹"}
        ar = AnalyzeRule(el, "https://api.midureader.com/", js_runtime=rt)
        url_rule = 'https://api.midureader.com/fiction/book/getDetail,{"method":"POST","body":"book_id={{$..book_id}}"}\n##(getBrief||getDetail)选用其中之一'
        parsed_url = ar.get_string(url_rule, is_url=True)
        self.assertIn("book_id=998877", parsed_url)
        self.assertNotIn("选用其中之一", parsed_url)

        # 2) Nested JSON array content joins cleanly instead of repr(['...'])
        ar_list = AnalyzeRule({"data": {"Content": [{"Content": ["第一段正文", "第二段正文"]}]}}, "", js_runtime=rt)
        self.assertEqual(ar_list.get_string("$.data.Content[0].Content"), "第一段正文\n第二段正文")

        # 3) {{book.kind}} in ruleSearch.bookUrl / ruleBookInfo.tocUrl / ruleToc.chapterUrl (QQ Browser pattern)
        src = {
            "bookSourceUrl": "https://so.example.com/",
            "bookSourceName": "示例聚合源",
            "searchUrl": "https://so.example.com/search?q={{key}}",
            "ruleSearch": {
                "bookList": "$.items[*]",
                "name": "$.title",
                "author": "$.author",
                "kind": "$.groupId##.*_##",
                "bookUrl": "https://so.example.com/info?rid={{book.kind}}",
            },
            "ruleBookInfo": {
                "name": "$.name",
                "kind": "$.rid",
                "tocUrl": "https://so.example.com/toc?bookId={{book.kind}}",
            },
            "ruleToc": {
                "chapterList": "$.rows[*]",
                "chapterName": "$.title",
                "chapterUrl": "$.seq\n@js:'https://so.example.com/ch/' + book.kind + '/' + result",
            },
        }
        eng = LegadoEngine()

        def _fake_fetch(url_rule, **kwargs):
            u = str(url_rule)
            if "/search" in u:
                body = json.dumps({"items": [{"title": "测试小说", "author": "作者甲", "groupId": "900_776655"}]})
            elif "/info?rid=776655" in u:
                body = json.dumps({"name": "测试小说", "rid": "776655"})
            elif "/toc?bookId=776655" in u:
                body = json.dumps({"rows": [{"title": "第一章", "seq": 1}, {"title": "第二章", "seq": 2}]})
            else:
                body = "{}"
            return FetchResult(url=u, status=200, headers={}, raw_bytes=body.encode("utf-8"), text=body, encoding="utf-8")

        with mock.patch.object(eng, "_fetch", side_effect=_fake_fetch):
            books = eng.search_books(src, "测试")
            self.assertEqual(len(books), 1)
            self.assertEqual(books[0]["kind"], "776655")
            self.assertEqual(books[0]["bookUrl"], "https://so.example.com/info?rid=776655")

            info = eng.get_book_info(src, books[0]["bookUrl"], book_ctx=books[0])
            self.assertEqual(info["tocUrl"], "https://so.example.com/toc?bookId=776655")

            toc = eng.get_toc(src, info["tocUrl"], book_ctx=info)
            self.assertEqual(len(toc), 2)
            self.assertEqual(toc[0]["url"], "https://so.example.com/ch/776655/1")
            self.assertEqual(toc[1]["url"], "https://so.example.com/ch/776655/2")

        # 4) java.head(...).cookies() returns parsed Set-Cookie map
        rt_http = LegadoJsRuntime(
            http_request=lambda u, method="GET", body="", headers=None: {
                "body": "",
                "url": u,
                "status": 200,
                "headers": {"Set-Cookie": "hm=abc123; Path=/; HttpOnly"},
                "cookies": {"hm": "abc123"},
            }
        )
        hm_val = rt_http.eval_js("java.head('https://m.example.com/hm', {}).cookies().hm")
        self.assertEqual(hm_val, "abc123")

        # 5) _refresh_online_toc resolves tocUrl via get_book_info when extra.toc_url is missing
        from routes import legado_sources
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = ReaderDB(Path(td))
            try:
                legado_sources._upsert_source(db, src)
                bk = db.upsert_book(
                    {
                        "book_id": "bk_auto_toc",
                        "name": "测试小说",
                        "origin": src["bookSourceUrl"],
                        "origin_name": src["bookSourceName"],
                        "book_url": "https://so.example.com/info?rid=776655",
                        "extra_json": "{}",
                    }
                )
                with mock.patch("core.legado_engine.LegadoEngine._fetch", side_effect=_fake_fetch):
                    chs = reader_shelf._refresh_online_toc(db, bk)
                self.assertEqual(len(chs), 2)
                refreshed = db.get_book("bk_auto_toc")
                self.assertIn("https://so.example.com/toc?bookId=776655", refreshed["extra_json"])
            finally:
                db.close_thread_connection()


if __name__ == "__main__":
    unittest.main()
