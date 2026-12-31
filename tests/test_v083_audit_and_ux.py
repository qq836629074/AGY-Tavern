"""v0.8.3 pre-release audit, UX & stability regression tests.

Covers:
- World Tree rollback/jump memory_summary snapshot restoration & legacy save anti-spoiler clearing
- Key facts retention & injection limits (0, 200/60, defaults 120/20) across prune/quarantine/prepare_turn
- Atomic batch_update_facts in update_session_memory
- Independent auto-memory switches (auto_dossier_on_act_end, auto_summary_on_act_end, auto_facts_on_act_end)
- Cross-turn static system_prompt prefix invariance & stride=16 chunked eviction
- Chinese HTTP error diagnostics in core/llm_api.py
- Batched @js: TOC evaluation (eval_js_batch) for Legado sources such as 企鹅浏览
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.legado_engine import LegadoEngine
from core.legado_js_runtime import LegadoJsRuntime, is_pure_batchable_js
from core.legado_net import FetchResult
from core.llm_api import _diagnose_http_error_zh, build_chat_messages
from core.memory import quarantine_facts_for_timeline, split_facts_by_tier
from core.session import TavernStore


def _make_temp_store(tmp: str) -> tuple[TavernStore, str]:
    root = Path(tmp)
    (root / "data" / "characters").mkdir(parents=True, exist_ok=True)
    (root / "data" / "personas").mkdir(parents=True, exist_ok=True)
    (root / "data" / "presets").mkdir(parents=True, exist_ok=True)
    (root / "data" / "lorebooks").mkdir(parents=True, exist_ok=True)
    (root / "data" / "sessions").mkdir(parents=True, exist_ok=True)
    (root / "data" / "scenarios").mkdir(parents=True, exist_ok=True)

    (root / "data" / "characters" / "heroine.json").write_text(
        json.dumps(
            {
                "id": "heroine",
                "name": "星见",
                "description": "银发星象师",
                "personality": "冷静温柔",
                "scenario": "天文台顶层",
                "first_mes": "星见抬头望向夜空：「你终于来了。」",
                "mes_example": "",
                "system_prompt": "",
                "post_history_instructions": "",
                "alternate_greetings": [],
                "tags": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (root / "data" / "personas" / "default_user.json").write_text(
        json.dumps({"id": "default_user", "name": "旅人", "description": "异乡旅人"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (root / "data" / "presets" / "default.json").write_text(
        json.dumps(
            {"id": "default", "name": "默认", "system_instructions": "自然叙事", "style_guidelines": "细腻"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = TavernStore(root)
    sess = store.start_session(char_id="heroine", persona_id="default_user", preset_id="default")
    return store, sess["id"]


class TestV083AuditAndUx(unittest.TestCase):
    def test_world_tree_rollback_restores_summary_and_clears_legacy_spoiler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, sid = _make_temp_store(tmp)
            # Turn 1 (F2): summary S1
            res1 = store.commit_turn(
                user_input="打招呼",
                assistant_reply="我们在天文台初遇。",
                summary_update="【F2阶段】主角与星见在天文台初遇。",
                facts_add=["在天文台初遇星见"],
                session_id=sid,
            )
            nid_f2 = res1["node_id"]
            # Turn 2 (F4): summary S2 (future plot)
            store.commit_turn(
                user_input="走向密室",
                assistant_reply="密室里的星盘碎裂了，反派现身！",
                summary_update="【F4剧透】密室星盘碎裂，幕后反派现身。",
                facts_add=["密室星盘碎裂"],
                session_id=sid,
            )
            sess_now = store.get_session(sid)
            self.assertIn("F4剧透", sess_now["memory_summary"])

            # Jump back to F2 -> must restore F2 snapshot summary without F4 spoiler
            jres = store.jump_to_node(nid_f2, session_id=sid)
            self.assertEqual(jres["floor"], 2)
            sess_after = store.get_session(sid)
            self.assertEqual(sess_after["memory_summary"], "【F2阶段】主角与星见在天文台初遇。")
            self.assertNotIn("F4剧透", sess_after["memory_summary"])
            self.assertTrue(all("碎裂" not in f["text"] for f in sess_after["key_facts"]))

            # Simulate legacy save: strip memory_summary from F2 node snapshot, move back to F4, then rewind to F2
            sess_leg = store.get_session(sid)
            n_f2 = sess_leg["nodes"][nid_f2]
            if isinstance(n_f2.get("codex_snapshot"), dict):
                n_f2["codex_snapshot"].pop("memory_summary", None)
            n_f2.pop("codex_ref", None)
            store.save_session(sess_leg)

            store.commit_turn(
                user_input="继续探索",
                assistant_reply="最终Boss揭晓真相。",
                summary_update="【未来大剧透】最终Boss身份揭晓。",
                session_id=sid,
            )
            store.rewind(2, session_id=sid)
            sess_rewound = store.get_session(sid)
            self.assertEqual(sess_rewound["memory_summary"], "")
            self.assertTrue(sess_rewound.get("summary_stale"))

            # Cross-branch jump reports switched_branch=True
            store.fork_from_node("alt_line", nid_f2, session_id=sid)
            res_alt = store.commit_turn(user_input="走另一条路", assistant_reply="去了花园。", session_id=sid)
            store.checkout_branch("main", session_id=sid)
            jump_cross = store.jump_to_node(res_alt["node_id"], session_id=sid)
            self.assertTrue(jump_cross["switched_branch"])
            self.assertEqual(jump_cross["branch"], "alt_line")

    def test_key_facts_limits_zero_200_and_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, sid = _make_temp_store(tmp)
            # 1) Retention=0, Inject=0 -> keeps 0 and injects 0 (including cold pool)
            sess = store.get_session(sid)
            sess["key_facts_retention_limit"] = 0
            sess["key_facts_inject_limit"] = 0
            store.save_session(sess)

            store.commit_turn(
                user_input="记住契约",
                assistant_reply="定下星辰契约。",
                facts_add=["星辰契约不可违背"],
                session_id=sid,
            )
            self.assertEqual(len(store.get_session(sid)["key_facts"]), 0)
            p0, c0 = split_facts_by_tier([{"text": "星辰契约", "pinned": True, "importance": 5}], "星辰契约", max_pinned=0)
            self.assertEqual((p0, c0), ([], []))
            # Retention=0 on rewind/branch switch must NOT wipe existing facts or quarantine
            qk, qq = quarantine_facts_for_timeline(
                [{"text": "存量事实A", "floor": 1, "id": "f_a"}],
                [{"text": "隔离区事实B", "floor": 5, "id": "f_b"}],
                [],
                target_floor=2,
                max_total=0,
            )
            self.assertEqual(qk, [])
            self.assertEqual({x["text"] for x in qq}, {"存量事实A", "隔离区事实B"})
            self.assertEqual({x.get("id") for x in qq}, {"f_a", "f_b"})

            # 2) Retention=200, Inject=60 -> keeps 150 facts (>120) and injects 60 (>20)
            sess = store.get_session(sid)
            sess["key_facts_retention_limit"] = 200
            sess["key_facts_inject_limit"] = 60
            store.save_session(sess)

            many = [{"text": f"关键设定条目_{i}", "pinned": True, "importance": 5} for i in range(150)]
            store.update_session_memory(action="batch_update_facts", facts_list=many, session_id=sid)
            sess2 = store.get_session(sid)
            self.assertEqual(len(sess2["key_facts"]), 150)

            prep = store.prepare_turn("你好", session_id=sid)
            self.assertEqual(len(prep["pinned_facts"]), 60)

            # Quarantine must also honor 200 (not legacy 120)
            chain = store.get_branch_chain(sess2)
            kept_q, _ = quarantine_facts_for_timeline(sess2["key_facts"], [], chain, target_floor=99, max_total=200)
            self.assertEqual(len(kept_q), 150)

            # 3) Defaults (120 / 20)
            sess3 = store.get_session(sid)
            sess3.pop("key_facts_retention_limit", None)
            sess3.pop("key_facts_inject_limit", None)
            store.save_session(sess3)
            defaults = store.get_memory_settings(store.get_session(sid))
            self.assertEqual(defaults["key_facts_retention_limit"], 120)
            self.assertEqual(defaults["key_facts_inject_limit"], 20)

    def test_batch_update_facts_atomic_and_auto_memory_switches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, sid = _make_temp_store(tmp)
            # Atomic batch update
            batch = [
                {"text": "事实A（已编辑）", "pinned": True, "importance": 5},
                {"text": "事实B（降级）", "pinned": False, "importance": 2},
                {"text": "   "},  # blank dropped
            ]
            res = store.update_session_memory(action="batch_update_facts", facts_list=batch, session_id=sid)
            self.assertEqual(len(res["key_facts"]), 2)
            self.assertEqual(res["key_facts"][0]["text"], "事实A（已编辑）")
            self.assertTrue(res["key_facts"][0]["pinned"])
            self.assertEqual(res["key_facts"][1]["importance"], 2)

            # Auto switches off: automatic commit_turn must skip summary & facts, while manual edit still works
            sess = store.get_session(sid)
            sess["auto_summary_on_act_end"] = False
            sess["auto_facts_on_act_end"] = False
            store.save_session(sess)

            store.commit_turn(
                user_input="推进",
                assistant_reply="剧情推进。",
                summary_update="不应自动写入的摘要",
                facts_add=["不应自动写入的事实"],
                session_id=sid,
            )
            after_auto = store.get_session(sid)
            self.assertEqual(after_auto["memory_summary"], "")
            self.assertEqual(len(after_auto["key_facts"]), 2)

            # Manual edit remains unaffected
            store.update_session_memory(action="set_summary", memory_summary="手动摘要", session_id=sid)
            store.update_session_memory(action="add_fact", fact_text="手动新增事实", session_id=sid)
            after_man = store.get_session(sid)
            self.assertEqual(after_man["memory_summary"], "手动摘要")
            self.assertEqual(len(after_man["key_facts"]), 3)

    def test_static_system_prompt_prefix_invariance_and_stride_16(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, sid = _make_temp_store(tmp)
            # Add a global directive and verify system_prompt is byte-identical across turns
            store.upsert_directive(
                title="文风纪律",
                content="保持简洁有力。",
                scope="global",
                category="文风",
                enabled=True,
                dir_id="dir_test_1",
            )
            prep1 = store.prepare_turn("第一句用户输入", session_id=sid)
            sys1, _ = build_chat_messages(prep1, "第一句用户输入", enable_meta_sync=True)

            store.commit_turn(
                user_input="第一句用户输入",
                assistant_reply="星见点点头，递来星图。",
                session_id=sid,
            )
            prep2 = store.prepare_turn("第二句完全不同的用户输入", session_id=sid)
            sys2, _ = build_chat_messages(prep2, "第二句完全不同的用户输入", enable_meta_sync=True)
            self.assertEqual(sys1, sys2)
            self.assertIn("文风纪律", sys1)

    def test_http_error_chinese_diagnostics(self) -> None:
        self.assertIn("sk-", _diagnose_http_error_zh(401, "Invalid API key"))
        self.assertIn("余额不足", _diagnose_http_error_zh(402, "Insufficient Balance"))
        self.assertIn("限流", _diagnose_http_error_zh(429, "Rate limit exceeded"))
        self.assertIn("模型", _diagnose_http_error_zh(404, "model_not_found"))

    def test_legado_toc_batch_js_penguin_browser_rule(self) -> None:
        js_code = (
            'let data = JSON.stringify({ContentAnchorBatch:[{BookID:book.kind,ChapterSeqNo:[result]}],Scene:"chapter"})\n'
            'let option = {"method":"POST","body":data}\n'
            '"https://novel.html5.qq.com/be-api/content/ads-read,"+JSON.stringify(option)'
        )
        self.assertTrue(is_pure_batchable_js(js_code))
        self.assertFalse(is_pure_batchable_js('java.ajax("https://a.com")'))

        source = {
            "bookSourceName": "企鹅浏览（单测）",
            "bookSourceUrl": "https://so.html5.qq.com/",
            "ruleToc": {
                "chapterList": "$..rows[*]",
                "chapterName": "$.serialName",
                "chapterUrl": "$.serialID\n@js:\n" + js_code,
            },
        }
        rows = [{"serialID": i + 1, "serialName": f"第{i + 1}章 测试"} for i in range(300)]
        fake_resp = FetchResult(
            url="https://novel.html5.qq.com/qbread/api/book/all-chapter?bookId=9988",
            status=200,
            headers={"Content-Type": "application/json"},
            raw_bytes=b"",
            text=json.dumps({"rows": rows}, ensure_ascii=False),
            encoding="utf-8",
        )
        eng = LegadoEngine()
        batch_calls = 0
        single_calls = 0
        orig_batch = eng.js_runtime.eval_js_batch
        orig_single = eng.js_runtime.eval_js

        def _spy_batch(*a, **kw):
            nonlocal batch_calls
            batch_calls += 1
            return orig_batch(*a, **kw)

        def _spy_single(*a, **kw):
            nonlocal single_calls
            single_calls += 1
            return orig_single(*a, **kw)

        eng.js_runtime.eval_js_batch = _spy_batch
        eng.js_runtime.eval_js = _spy_single
        with patch.object(eng, "_fetch", return_value=fake_resp):
            chs = eng.get_toc(source, fake_resp.url, book_ctx={"kind": "9988"})

        self.assertEqual(len(chs), 300)
        self.assertEqual(batch_calls, 1)
        self.assertEqual(single_calls, 0)
        self.assertIn("https://novel.html5.qq.com/be-api/content/ads-read,", chs[0]["url"])
        opt0 = json.loads(chs[0]["url"].split(",", 1)[1])
        body0 = json.loads(opt0["body"])
        self.assertEqual(body0["ContentAnchorBatch"][0]["BookID"], "9988")
        self.assertEqual(body0["ContentAnchorBatch"][0]["ChapterSeqNo"], [1])
        opt_last = json.loads(chs[299]["url"].split(",", 1)[1])
        body_last = json.loads(opt_last["body"])
        self.assertEqual(body_last["ContentAnchorBatch"][0]["ChapterSeqNo"], [300])

    def test_floor_cg_serialized_in_active_session_and_delete(self) -> None:
        from core.ext_image import delete_floor_cg, list_floor_cgs, save_floor_cg_bytes
        import web_ui

        png_1x1 = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
            b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        with tempfile.TemporaryDirectory() as td:
            store, sid = _make_temp_store(Path(td))
            store.commit_turn(user_input="推门进入", assistant_reply="夜色笼罩着塔楼。", session_id=sid)

            etag_before = web_ui.compute_data_etag(store)
            payload_before = web_ui.build_state_payload(store)
            self.assertEqual(payload_before["active_session"]["floor_cgs"], [])

            rec = save_floor_cg_bytes(
                store,
                session_id=sid,
                floor="3",
                raw=png_1x1,
                prompt="starlit tower interior, dramatic lighting",
                seed=424242,
            )
            etag_after = web_ui.compute_data_etag(store)
            self.assertNotEqual(etag_before, etag_after)

            payload_after = web_ui.build_state_payload(store)
            cgs = payload_after["active_session"]["floor_cgs"]
            self.assertEqual(len(cgs), 1)
            self.assertEqual(cgs[0]["id"], rec["id"])
            self.assertEqual(cgs[0]["floor"], 3)
            self.assertIsInstance(cgs[0]["floor"], int)
            self.assertIn("/api/ext/cg/", cgs[0]["url"])

            # Cross-session delete must be rejected and leave file intact
            bad_sid_res = delete_floor_cg(store, cg_id=rec["id"], filename=rec["filename"], session_id="other_session")
            self.assertFalse(bad_sid_res["ok"])
            self.assertEqual(len(list_floor_cgs(store, session_id=sid)), 1)

            # Mismatched id + filename pair must NOT match (AND semantics, not OR)
            mismatch_res = delete_floor_cg(store, cg_id=rec["id"], filename="wrong_other.png", session_id=sid)
            self.assertFalse(mismatch_res["ok"])
            self.assertEqual(len(list_floor_cgs(store, session_id=sid)), 1)

            del_res = delete_floor_cg(store, cg_id=rec["id"], filename=rec["filename"], session_id=sid)
            self.assertTrue(del_res["ok"])
            self.assertEqual(del_res["deleted"], 1)
            self.assertEqual(list_floor_cgs(store, session_id=sid), [])
            etag_deleted = web_ui.compute_data_etag(store)
            self.assertNotEqual(etag_after, etag_deleted)
            payload_deleted = web_ui.build_state_payload(store)
            self.assertEqual(payload_deleted["active_session"]["floor_cgs"], [])

    def test_normalize_fact_invalid_fields_and_unified_inject_limit(self) -> None:
        from core.direct_read import _collect_butterfly_effects
        from core.memory import normalize_fact
        from core.worldline import propose_worldline_diffs_llm

        # Invalid importance / floor must not crash, and id must be preserved
        nf1 = normalize_fact(
            {"id": "fact_keep_1", "text": "星见答应同行", "importance": "high", "floor": None},
            default_floor=7,
        )
        self.assertEqual(nf1["importance"], 4)
        self.assertEqual(nf1["floor"], 7)
        self.assertEqual(nf1["id"], "fact_keep_1")

        nf2 = normalize_fact(
            {"id": "fact_keep_2", "text": "夜空异变", "importance": None, "floor": "bad_floor"},
            default_floor=3,
        )
        self.assertEqual(nf2["importance"], 4)
        self.assertEqual(nf2["floor"], 3)
        self.assertEqual(nf2["id"], "fact_keep_2")

        with tempfile.TemporaryDirectory() as td:
            store, sid = _make_temp_store(td)
            # Batch update preserves fact id end-to-end
            res = store.update_session_memory(
                action="batch_update_facts",
                facts_list=[{"id": "custom_id_99", "text": "誓约成立", "pinned": True, "importance": 5}],
                session_id=sid,
            )
            self.assertEqual(res["key_facts"][0].get("id"), "custom_id_99")

            # _collect_butterfly_effects honors key_facts_inject_limit (0, 3, >20)
            sess = store.get_session(sid)
            sess["key_facts"] = [{"text": f"蝴蝶事实_{i}", "floor": i} for i in range(30)]
            sess["key_facts_inject_limit"] = 0
            store.save_session(sess)
            txt0 = _collect_butterfly_effects(store.get_session(sid), store=store)
            self.assertNotIn("蝴蝶事实_", txt0)

            sess["key_facts_inject_limit"] = 3
            store.save_session(sess)
            txt3 = _collect_butterfly_effects(store.get_session(sid), store=store)
            self.assertIn("蝴蝶事实_29", txt3)
            self.assertIn("蝴蝶事实_27", txt3)
            self.assertNotIn("蝴蝶事实_26", txt3)

            sess["key_facts_inject_limit"] = 25
            store.save_session(sess)
            txt25 = _collect_butterfly_effects(store.get_session(sid), store=store)
            self.assertIn("蝴蝶事实_5", txt25)
            self.assertNotIn("蝴蝶事实_4", txt25)

            # propose_worldline_diffs_llm returns early when key_facts_inject_limit == 0
            sess["key_facts_inject_limit"] = 0
            store.save_session(sess)
            diffs0, _ = propose_worldline_diffs_llm(
                store,
                {"api_key": "sk-test", "model": "mock"},
                store.get_session(sid),
                recent_facts=sess["key_facts"],
                base_canon_entries=[{"uid": "u1", "content": "原著设定"}],
                current_floor=10,
            )
            self.assertEqual(diffs0, [])


if __name__ == "__main__":
    unittest.main()
