"""Verification test suite for AGY-Tavern v0.7.5 features (QA1 - QA7).

Pure Python unittest; all tests operate exclusively inside isolated
`tempfile.TemporaryDirectory` instances so real `data/` is never touched.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.direct_read import (
    _is_pending_act_valid,
    _pending_act_file_path,
    _read_pending_act_payload,
    commit_pending_act_if_ready,
    create_direct_read_world,
    make_distill_task_key,
    micro_distill_act,
    pre_distill_act_to_pending,
    trigger_act_prefetch,
)
from core.llm_api import LLMApiManager, build_chat_messages
from core.lorebook import evaluate_lorebooks
from core.memory import build_memoirs_from_evicted_facts, prune_key_facts_with_evicted
from core.session import TavernStore
from core.task_manager import TASK_MANAGER
from core.worldline import (
    add_character_memoirs,
    add_pending_diffs,
    list_worldline_snapshots,
    load_worldline_overlay,
    resolve_pending_diff,
    rollback_worldline_snapshot,
    upsert_worldline_entry,
)


def _create_two_act_novel(root: Path, novel_id: str) -> None:
    """Create a minimal two-chapter novel fixture whose chapters split into 2 acts."""
    novel_dir = root / "data" / "novels" / novel_id
    ch_dir = novel_dir / "chapters"
    ch_dir.mkdir(parents=True, exist_ok=True)
    ch1 = (
        "第一章 夜雨客栈。Act1_Trigger 线索初现，林渊在青石镇客栈饮茶听风，观察江湖动静。"
        + "夜雨敲窗，客栈灯火摇曳，林渊静观其变，尚未踏出青石镇半步。" * 80
    )
    ch2 = (
        "第二章 断桥暗涌。林渊离开客栈赶往断桥，与暗桩接头并揭开城主府密函背后的真正主谋。"
        + "长夜未央，断桥雾气浓重，林渊仔细查验沿途痕迹。" * 80
    )
    (ch_dir / "0001.txt").write_text(ch1, encoding="utf-8")
    (ch_dir / "0002.txt").write_text(ch2, encoding="utf-8")
    (novel_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": novel_id,
                "title": "夜雨测试录",
                "chapters": [
                    {"index": 1, "title": "第1章 夜雨客栈", "chars": len(ch1)},
                    {"index": 2, "title": "第2章 断桥暗涌", "chars": len(ch2)},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _configure_primary_api_profile(store: TavernStore, profile_id: str = "primary_test") -> dict:
    mgr = LLMApiManager(store)
    return mgr.save_profile(
        {
            "id": profile_id,
            "name": "Primary Test",
            "provider": "openai_compat",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test-primary",
            "model": "test-model-v1",
        },
        activate=True,
    )


def _seed_basic_character(store: TavernStore, char_id: str = "hero_a", name: str = "测试角色A") -> None:
    (store.chars_dir / f"{char_id}.json").write_text(
        json.dumps(
            {
                "id": char_id,
                "name": name,
                "description": "测试角色设定",
                "personality": "冷静",
                "scenario": "测试舞台",
                "mes_example": "",
                "system_prompt": "",
                "post_history_instructions": "",
                "first_mes": "故事开始了。",
                "initial_state": {"location": "青石镇", "mood": "平静"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


class TestV075Features(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.store = TavernStore(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_qa1_pre_distill_spoiler_guard_and_zero_llm_commit(self) -> None:
        """QA1: Pre-distilled Act 2 spoiler stays isolated in pending_acts until Act 2 commit."""
        novel_id = f"novel_qa1_{id(self)}"
        _create_two_act_novel(self.root, novel_id)
        _configure_primary_api_profile(self.store)

        created = create_direct_read_world(
            self.store,
            novel_id,
            target_chars_per_act=4000,
            use_light_llm=False,
            auto_start=True,
        )
        self.assertEqual(created["acts_count"], 2)
        sid = created["session_id"]
        lb_id = created["lorebook_id"]

        spoiler = "SPOILER_ACT2_SECRET_XYZ"
        distill_json = json.dumps(
            {
                "act_patch": {
                    "title": f"第二幕·{spoiler}",
                    "goal": f"揭开核心秘密：{spoiler}",
                    "key_beats": [f"节拍：{spoiler}"],
                    "ending_condition": f"完成{spoiler}后进入下一幕",
                    "butterfly_notes": "无",
                },
                "lore_ops": [
                    {
                        "op": "add",
                        "comment": "第二幕隐藏真相",
                        "keys": ["Act1_Trigger", "断桥密函"],
                        "content": f"绝对机密设定：{spoiler}",
                        "category": "world",
                    }
                ],
            },
            ensure_ascii=False,
        )

        with mock.patch("core.llm_api.stream_llm_completion", return_value=iter([distill_json])):
            res = pre_distill_act_to_pending(self.store, sid, act_idx=1)

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ready")

        pending_path = self.root / "data" / "novels" / novel_id / "pending_acts" / sid / "act_1.json"
        self.assertTrue(pending_path.is_file())
        self.assertIn(spoiler, pending_path.read_text(encoding="utf-8"))

        # Still on Act 1: prepare_turn + build_chat_messages must NEVER see Act 2 spoiler
        prep = self.store.prepare_turn("Act1_Trigger 看看第一幕发生了什么", session_id=sid)
        system_prompt, messages = build_chat_messages(prep, "Act1_Trigger 看看第一幕发生了什么")
        self.assertNotIn(spoiler, system_prompt)
        self.assertNotIn(spoiler, json.dumps(messages, ensure_ascii=False))
        live_lb = self.store.get_lorebook(lb_id)
        self.assertNotIn(spoiler, json.dumps(live_lb, ensure_ascii=False))

        # Simulate transitioning to Act 2 and committing pending act with ZERO LLM calls
        sess = self.store.get_session(sid)
        sess["scenario"]["acts"][0]["status"] = "done"
        sess["scenario"]["acts"][1]["status"] = "active"

        with mock.patch(
            "core.llm_api.stream_llm_completion",
            side_effect=AssertionError("commit_pending_act_if_ready must not call LLM"),
        ) as llm_mock:
            committed = commit_pending_act_if_ready(self.store, sess, 1)

        self.assertIsNotNone(committed)
        self.assertTrue(committed["committed"])
        self.assertTrue(committed["from_pending"])
        self.assertEqual(llm_mock.call_count, 0)

        self.assertTrue(sess["scenario"]["acts"][1]["micro_distilled"])
        self.assertIn(spoiler, sess["scenario"]["acts"][1]["goal"])
        updated_lb = self.store.get_lorebook(lb_id)
        self.assertIn(spoiler, json.dumps(updated_lb, ensure_ascii=False))
        self.assertFalse(pending_path.exists())

    def test_qa2_task_dedup_and_fast_switch_attach(self) -> None:
        """QA2: Prefetch dedup & micro_distill_act fast-switch attach share exact task_id and 1 LLM call."""
        novel_id = f"novel_qa2_{id(self)}"
        _create_two_act_novel(self.root, novel_id)
        _configure_primary_api_profile(self.store)

        created = create_direct_read_world(
            self.store,
            novel_id,
            target_chars_per_act=4000,
            use_light_llm=False,
            auto_start=True,
        )
        sid = created["session_id"]
        sess = self.store.get_session(sid)
        act2_id = sess["scenario"]["acts"][1]["id"]
        expected_key = make_distill_task_key(novel_id, sid, 1)
        self.assertEqual(expected_key, f"distill:{novel_id}:{sid}:1")

        started_ev = threading.Event()
        release_ev = threading.Event()
        call_lock = threading.Lock()
        llm_calls = {"count": 0}

        distill_json = json.dumps(
            {
                "act_patch": {
                    "title": "第二幕·断桥暗涌",
                    "goal": "追踪密函源头",
                    "key_beats": ["断桥接头", "揭开线索"],
                    "ending_condition": "找到主谋证据",
                    "butterfly_notes": "无",
                },
                "lore_ops": [
                    {
                        "op": "add",
                        "comment": "断桥暗桩",
                        "keys": ["断桥"],
                        "content": "断桥处驻守的秘密暗桩。",
                        "category": "place",
                    }
                ],
            },
            ensure_ascii=False,
        )

        def slow_stream(*_args, **_kwargs):
            with call_lock:
                llm_calls["count"] += 1
            started_ev.set()
            release_ev.wait(timeout=5.0)
            yield distill_json

        with mock.patch("core.llm_api.stream_llm_completion", side_effect=slow_stream):
            pf1 = trigger_act_prefetch(self.store, sid)
            self.assertTrue(pf1["ok"])
            self.assertEqual(len(pf1["items"]), 1)
            item1 = pf1["items"][0]
            self.assertEqual(item1["task_key"], expected_key)
            self.assertTrue(item1["started"])
            task_id = item1["task_id"]
            self.assertTrue(task_id)

            # Wait until background worker enters slow_stream
            self.assertTrue(started_ev.wait(timeout=3.0))

            # Duplicate prefetch AND micro_distill_act while still running
            pf2 = trigger_act_prefetch(self.store, sid)
            self.assertEqual(len(pf2["items"]), 1)
            self.assertFalse(pf2["items"][0]["started"])
            self.assertEqual(pf2["items"][0]["task_id"], task_id)

            md = micro_distill_act(self.store, session_id=sid, act_id=act2_id)
            self.assertTrue(md["ok"])
            self.assertTrue(md["attached"])
            self.assertEqual(md["task_id"], task_id)
            self.assertEqual(md["task_key"], expected_key)
            self.assertEqual(llm_calls["count"], 1)

            # Release slow LLM and wait for task completion
            release_ev.set()
            for _ in TASK_MANAGER.iter_events(task_id, after_seq=-1, heartbeat_sec=0.5):
                pass

        self.assertEqual(llm_calls["count"], 1)
        snap = TASK_MANAGER.get_status(task_id)
        self.assertEqual(snap["status"], "done")
        pending_payload = _read_pending_act_payload(self.root, novel_id, 1, session_id=sid)
        self.assertTrue(_is_pending_act_valid(pending_payload, act_id=act2_id))
        self.assertTrue(_pending_act_file_path(self.root, novel_id, 1, session_id=sid).is_file())

    def test_qa3_worldline_branch_isolation_suppress_and_snapshot_rollback(self) -> None:
        """QA3: Branch isolation, override/suppress canon entries, and snapshot rollback."""
        _seed_basic_character(self.store)
        canon_book = {
            "id": "canon_book",
            "name": "原著基准世界书",
            "entries": [
                {
                    "uid": "canon_plot_012",
                    "comment": "角色A宿命",
                    "keys": ["角色A"],
                    "content": "角色A在第三章战死",
                    "constant": False,
                    "enabled": True,
                    "order": 100,
                }
            ],
        }
        (self.store.lore_dir / "canon_book.json").write_text(
            json.dumps(canon_book, ensure_ascii=False), encoding="utf-8"
        )

        sess = self.store.start_session(char_id="hero_a", lorebook_ids=["canon_book"])
        sid = sess["id"]

        # Create branch B from main, then switch back to main
        self.store.create_branch("branch_b", session_id=sid)
        self.store.checkout_branch("main", session_id=sid)

        # On main, add pending diff overriding canon_plot_012 and accept it (creates pre-accept snapshot)
        added_diffs = add_pending_diffs(
            self.store,
            sid,
            "main",
            [
                {
                    "mode": "override",
                    "target_base_uid": "canon_plot_012",
                    "keys": ["角色A"],
                    "title": "角色A改命",
                    "content": "角色A存活并结盟",
                    "source_floor": 2,
                }
            ],
        )
        self.assertEqual(len(added_diffs), 1)
        diff_id = added_diffs[0]["diff_id"]

        res_acc = resolve_pending_diff(self.store, sid, "main", diff_id, action="accept", current_floor=2)
        self.assertTrue(res_acc["ok"])

        overlay_main = load_worldline_overlay(self.store, sid, "main")
        overlay_b = load_worldline_overlay(self.store, sid, "branch_b")

        trig_main, _ = evaluate_lorebooks(
            [canon_book], ["提起角色A的近况"], current_floor=3, worldline_overlay=overlay_main
        )
        main_txt = "\n".join(e["content"] for e in trig_main)
        self.assertIn("角色A存活并结盟", main_txt)
        self.assertNotIn("角色A在第三章战死", main_txt)

        trig_b, _ = evaluate_lorebooks(
            [canon_book], ["提起角色A的近况"], current_floor=3, worldline_overlay=overlay_b
        )
        b_txt = "\n".join(e["content"] for e in trig_b)
        self.assertIn("角色A在第三章战死", b_txt)
        self.assertNotIn("角色A存活并结盟", b_txt)

        # Verify mode="suppress" completely suppresses the base canon entry
        suppress_overlay = {
            "entries": [
                {
                    "uid": "sup_canon_012",
                    "mode": "suppress",
                    "target_base_uid": "canon_plot_012",
                    "enabled": True,
                }
            ],
            "memoirs": [],
        }
        trig_sup, _ = evaluate_lorebooks(
            [canon_book], ["提起角色A的近况"], current_floor=3, worldline_overlay=suppress_overlay
        )
        self.assertEqual(trig_sup, [])

        # Also verify suppress via upsert replacing the override entry on main, then rollback
        override_uid = res_acc["entry"]["uid"]
        upsert_worldline_entry(
            self.store,
            sid,
            "main",
            {"uid": override_uid, "mode": "suppress", "target_base_uid": "canon_plot_012"},
            current_floor=3,
        )
        trig_sup_live, _ = evaluate_lorebooks(
            [canon_book],
            ["提起角色A的近况"],
            current_floor=3,
            worldline_overlay=load_worldline_overlay(self.store, sid, "main"),
        )
        self.assertEqual(trig_sup_live, [])

        snaps = list_worldline_snapshots(self.store, sid, "main")
        self.assertGreaterEqual(len(snaps), 2)
        pre_accept_snap = next((s for s in snaps if s["entry_count"] == 0), snaps[-1])
        self.assertEqual(pre_accept_snap["entry_count"], 0)

        rollback_worldline_snapshot(self.store, sid, "main", pre_accept_snap["name"], current_floor=3)
        restored_overlay = load_worldline_overlay(self.store, sid, "main")
        self.assertEqual(restored_overlay["entries"], [])

        trig_restored, _ = evaluate_lorebooks(
            [canon_book], ["提起角色A的近况"], current_floor=3, worldline_overlay=restored_overlay
        )
        restored_txt = "\n".join(e["content"] for e in trig_restored)
        self.assertIn("角色A在第三章战死", restored_txt)
        self.assertNotIn("角色A存活并结盟", restored_txt)

    def test_qa4_character_memoirs_archive_and_recall(self) -> None:
        """QA4: Evicted early character facts archive into memoirs and recall only on keyword match."""
        _seed_basic_character(self.store)
        sess = self.store.start_session(char_id="hero_a")
        sid = sess["id"]

        facts = [
            {
                "text": "林雾在风雪夜将半枚断玉佩交给主角作为日后相认的信物。",
                "importance": 1,
                "pinned": False,
                "aliases": ["断玉佩"],
                "floor": 1,
            },
            {
                "text": "林雾临别时提醒主角切勿轻信城南药铺掌柜。",
                "importance": 1,
                "pinned": False,
                "aliases": [],
                "floor": 2,
            },
        ]
        for i in range(1, 130):
            facts.append(
                {
                    "text": f"后续常规事件记录编号_{i}",
                    "importance": 3,
                    "pinned": False,
                    "aliases": [],
                    "floor": 10 + i,
                }
            )

        kept, evicted = prune_key_facts_with_evicted(facts, max_total=120)
        self.assertEqual(len(kept), 120)
        self.assertGreater(len(evicted), 5)
        self.assertTrue(any("断玉佩" in f["text"] for f in evicted))

        entities = {
            "林雾": {
                "name": "林雾",
                "aliases": ["断玉佩"],
                "summary": "神秘故人",
            }
        }
        memoirs = build_memoirs_from_evicted_facts(evicted, entities=entities)
        self.assertEqual(len(memoirs), 1)
        self.assertIn("断玉佩", memoirs[0]["keys"])
        self.assertIn("林雾", memoirs[0]["keys"])

        added_cnt = add_character_memoirs(self.store, sid, "main", memoirs)
        self.assertEqual(added_cnt, 1)

        overlay = load_worldline_overlay(self.store, sid, "main")

        # Unrelated message -> memoir must NOT trigger
        trig_miss, _ = evaluate_lorebooks(
            [], ["今天集市很热闹，先去买两份热包子。"], current_floor=150, worldline_overlay=overlay
        )
        self.assertEqual(trig_miss, [])

        # Mentioning keepsake "断玉佩" -> memoir triggers accurately
        trig_keepsake, _ = evaluate_lorebooks(
            [], ["你从袖中摸出那枚残缺的断玉佩细细端详。"], current_floor=150, worldline_overlay=overlay
        )
        self.assertEqual(len(trig_keepsake), 1)
        self.assertIn("断玉佩", trig_keepsake[0]["content"])
        self.assertIn("林雾", trig_keepsake[0]["content"])

        # Mentioning character name "林雾" -> memoir also triggers
        trig_name, _ = evaluate_lorebooks(
            [], ["你忽然想起了当年在风雪夜离去的林雾。"], current_floor=150, worldline_overlay=overlay
        )
        self.assertEqual(len(trig_name), 1)
        self.assertIn("断玉佩", trig_name[0]["content"])

    def test_qa5_single_key_zero_config_compatibility_and_prefix_cache(self) -> None:
        """QA5: Single primary key keeps director off, routes extractor/copilot to primary, and preserves prefix cache."""
        mgr = LLMApiManager(self.store)
        _configure_primary_api_profile(self.store, profile_id="only_primary")
        primary = mgr.get_active_profile()

        self.assertFalse(mgr.is_role_enabled("director"))
        self.assertEqual(mgr.resolve_role_client("extractor")["id"], primary["id"])
        self.assertEqual(mgr.resolve_role_client("copilot")["id"], primary["id"])

        prep = {
            "character": {"name": "阿米娅", "description": "罗德岛领袖"},
            "persona": {"name": "博士", "description": "指挥官"},
            "preset": {"name": "Default", "system_instructions": "保持稳定文风"},
            "current_state": {"location": "舰桥", "mood": "专注"},
            "recent_history": [
                {"role": "user", "content": "查看航线图", "api_content": "查看航线图"},
                {"role": "assistant", "content": "航线正常。", "api_content": "航线正常。"},
            ],
        }
        sys_base, msgs_base = build_chat_messages(prep, "继续前进", enable_meta_sync=False)
        sys_dir, msgs_dir = build_chat_messages(
            prep, "继续前进", enable_meta_sync=False, director_outline="节拍测试"
        )

        # Prefix Cache byte-identical on system_prompt
        self.assertEqual(sys_dir, sys_base)
        self.assertNotIn("节拍测试", sys_dir)
        self.assertNotIn("节拍测试", msgs_base[-1]["content"])
        self.assertIn("节拍测试", msgs_dir[-1]["content"])
        self.assertIn("<turn_context>", msgs_dir[-1]["content"])

    def test_qa6_swipe_stale_async_extractor_rejection(self) -> None:
        """QA6: Stale Reply A extractor meta is rejected after Swipe Reply B; Reply B meta applies cleanly."""
        _seed_basic_character(self.store)
        sess = self.store.start_session(char_id="hero_a")
        sid = sess["id"]

        res_a = self.store.commit_turn("推开大门", "回复A：门后是一片漆黑。", session_id=sid)
        self.assertEqual(res_a["swipe_idx"], 0)
        node_id = res_a["node_id"]
        branch = res_a["branch"]
        gen_token_a = res_a["generation_token"]
        self.assertTrue(gen_token_a)

        res_b = self.store.commit_turn(
            "推开大门", "回复B：门后灯火通明。", session_id=sid, as_swipe=True
        )
        self.assertEqual(res_b["node_id"], node_id)
        self.assertEqual(res_b["branch"], branch)
        self.assertEqual(res_b["swipe_idx"], 1)
        gen_token_b = res_b["generation_token"]
        self.assertTrue(gen_token_b)
        self.assertNotEqual(gen_token_a, gen_token_b)

        # Stale Reply A extractor finishes late -> MUST be rejected cleanly
        stale_res = self.store.apply_extracted_turn_meta(
            sid,
            expected_branch=branch,
            expected_node_id=node_id,
            expected_swipe_idx=0,
            expected_generation_token=gen_token_a,
            meta={"mood": "错误污染情绪", "location": "污染地点"},
        )
        self.assertFalse(stale_res["applied"])
        self.assertTrue(stale_res["stale"])

        sess_after_stale = self.store.get_session(sid)
        node_state = sess_after_stale["nodes"][node_id]["state"]
        self.assertNotEqual(node_state.get("mood"), "错误污染情绪")
        self.assertNotEqual(node_state.get("location"), "污染地点")

        # Valid Reply B extractor finishes -> applies cleanly
        valid_res = self.store.apply_extracted_turn_meta(
            sid,
            expected_branch=branch,
            expected_node_id=node_id,
            expected_swipe_idx=1,
            expected_generation_token=gen_token_b,
            meta={"mood": "正确情绪B"},
        )
        self.assertTrue(valid_res["applied"])
        sess_after_valid = self.store.get_session(sid)
        self.assertEqual(sess_after_valid["nodes"][node_id]["state"]["mood"], "正确情绪B")

    def test_qa7_theater_mode_paging_guard_in_reader_assets(self) -> None:
        """QA7: Minimal theater mode gates paging setting to novel view and enforces vertical scroll CSS."""
        js_text = (ROOT / "web" / "reader.js").read_text(encoding="utf-8")
        css_text = (ROOT / "web" / "reader.css").read_text(encoding="utf-8")

        # Extract openSettingsSheet body
        settings_m = re.search(
            r"function openSettingsSheet\(\)\s*\{([\s\S]*?)\n  \}\n\n  function openStatusSheet",
            js_text,
        )
        self.assertIsNotNone(settings_m, "openSettingsSheet definition not found in web/reader.js")
        settings_body = settings_m.group(1)
        self.assertIn('if (S.view === "novel")', settings_body)
        self.assertIn("翻页模式", settings_body)
        # Ensure 翻页模式 row is pushed inside the S.view === "novel" block
        self.assertRegex(
            settings_body,
            r'if\s*\(\s*S\.view\s*===\s*"novel"\s*\)\s*\{\s*\n\s*rows\.push\([^\n]*翻页模式',
        )

        # Extract enterTheaterView body
        theater_m = re.search(
            r"function enterTheaterView\(\)\s*\{([\s\S]*?)\n  \}\n",
            js_text,
        )
        self.assertIsNotNone(theater_m, "enterTheaterView definition not found in web/reader.js")
        theater_body = theater_m.group(1)
        self.assertIn('classList.remove("paged-active")', theater_body)
        self.assertIn('classList.remove("paged-mode"', theater_body)
        for prop in ("transform", "columnWidth", "columnGap", "columnFill"):
            self.assertRegex(theater_body, rf"_art\.style\.{prop}\s*=\s*\"\"")
        self.assertNotIn("S.prefs.pageMode", theater_body)

        # CSS checks for .reader-scroll.theater-mode and .reader-scroll.theater-mode .reader-article
        scroll_m = re.search(r"\.reader-scroll\.theater-mode\s*\{([^}]*)\}", css_text)
        self.assertIsNotNone(scroll_m)
        self.assertRegex(scroll_m.group(1), r"overflow-y\s*:\s*auto\s*;")

        art_m = re.search(r"\.reader-scroll\.theater-mode\s+\.reader-article\s*\{([^}]*)\}", css_text)
        self.assertIsNotNone(art_m)
        art_css = art_m.group(1)
        self.assertRegex(art_css, r"column-width\s*:\s*auto\s*;")
        self.assertRegex(art_css, r"column-gap\s*:\s*normal\s*;")
        self.assertRegex(art_css, r"transform\s*:\s*none\s*;")

    def test_qa8_prefetch_config_api_and_persistence(self) -> None:
        """QA8: GET/POST /api/novel/prefetch_config validates bounds, persists to config.json, and keeps disabled state across reload."""
        from urllib.parse import urlparse
        from routes import novel as novel_routes
        from core.direct_read import get_act_prefetch_status

        class _FakeHandler:
            def __init__(self, store: TavernStore) -> None:
                self.store = store
                self.last_status = 200
                self.last_payload: dict | None = None

            def _send_json(self, payload: dict, status: int = 200) -> None:
                self.last_status = status
                self.last_payload = payload

        h = _FakeHandler(self.store)
        self.assertTrue(novel_routes.handle_get(h, "/api/novel/prefetch_config", urlparse("/api/novel/prefetch_config")))
        self.assertEqual(h.last_status, 200)
        assert h.last_payload is not None
        self.assertEqual(h.last_payload["enabled"], True)
        self.assertEqual(h.last_payload["lookahead_steps"], 1)
        self.assertEqual(h.last_payload["workshop_initial_acts"], 3)
        self.assertEqual(h.last_payload["cooldown_sec_on_rate_limit"], 30)

        # Out-of-range inputs must be rejected with HTTP 400
        for bad_body in (
            {"lookahead_steps": 0},
            {"lookahead_steps": 4},
            {"workshop_initial_acts": 0},
            {"workshop_initial_acts": 6},
            {"cooldown_sec_on_rate_limit": 5},
            {"cooldown_sec_on_rate_limit": 301},
        ):
            self.assertTrue(
                novel_routes.handle_post(h, "/api/novel/prefetch_config", urlparse("/api/novel/prefetch_config"), bad_body)
            )
            self.assertEqual(h.last_status, 400, f"Expected 400 for {bad_body}")

        # Persist disabled state + valid custom bounds
        self.assertTrue(
            novel_routes.handle_post(
                h,
                "/api/novel/prefetch_config",
                urlparse("/api/novel/prefetch_config"),
                {
                    "enabled": False,
                    "lookahead_steps": 3,
                    "workshop_initial_acts": 5,
                    "cooldown_sec_on_rate_limit": 120,
                },
            )
        )
        self.assertEqual(h.last_status, 200)
        assert h.last_payload is not None
        self.assertFalse(h.last_payload["enabled"])
        self.assertEqual(h.last_payload["lookahead_steps"], 3)
        self.assertEqual(h.last_payload["workshop_initial_acts"], 5)
        self.assertEqual(h.last_payload["cooldown_sec_on_rate_limit"], 120)

        # Reload fresh TavernStore from disk (simulates page/server reload)
        reloaded = TavernStore(self.root)
        h2 = _FakeHandler(reloaded)
        self.assertTrue(novel_routes.handle_get(h2, "/api/novel/prefetch_config", urlparse("/api/novel/prefetch_config")))
        self.assertEqual(h2.last_status, 200)
        assert h2.last_payload is not None
        self.assertFalse(h2.last_payload["enabled"])
        self.assertEqual(h2.last_payload["lookahead_steps"], 3)
        self.assertEqual(h2.last_payload["workshop_initial_acts"], 5)
        self.assertEqual(h2.last_payload["cooldown_sec_on_rate_limit"], 120)

        # Verify status & trigger respect persisted disabled switch
        novel_id = "nv_cfg_disabled"
        _create_two_act_novel(self.root, novel_id)
        created = create_direct_read_world(reloaded, novel_id=novel_id, target_chars_per_act=4000, auto_start=True)
        sid = created["session_id"]
        st = get_act_prefetch_status(reloaded, session_id=sid)
        self.assertFalse(st["enabled"])
        self.assertTrue(st["applicable"])
        self.assertFalse(st["all_distilled"])
        pf = trigger_act_prefetch(reloaded, sid)
        self.assertFalse(pf["enabled"])
        self.assertTrue(pf["applicable"])
        self.assertEqual(pf["items"], [])

    def test_qa9_prefetch_direct_read_guard_and_all_distilled(self) -> None:
        """QA9: Full-distilled scenarios (no direct_read_mode) return applicable=False and never trigger; all-distilled direct-read scenarios return all_distilled=True."""
        from core.direct_read import get_act_prefetch_status

        novel_id = f"nv_qa9_{id(self)}"
        _create_two_act_novel(self.root, novel_id)
        _configure_primary_api_profile(self.store)
        _seed_basic_character(self.store, char_id="qa9_hero", name="全量测试角色")

        # 1) Traditional full-distilled scenario: has source_novel, NO direct_read_mode, NO micro_distilled
        full_sc = {
            "id": "sc_full_distilled_qa9",
            "name": "传统全量蒸馏剧本",
            "source_novel": novel_id,
            "recommended_char": "qa9_hero",
            "acts": [
                {"id": "act_1", "title": "第一幕", "status": "active", "source_chapters": [1]},
                {"id": "act_2", "title": "第二幕", "status": "pending", "source_chapters": [2]},
            ],
        }
        self.store.save_scenario(full_sc)
        full_sess = self.store.start_session(char_id="qa9_hero", scenario_id=full_sc["id"])
        full_sid = full_sess["id"]

        with mock.patch(
            "core.llm_api.stream_llm_completion",
            side_effect=AssertionError("full-distilled scenario must never invoke LLM prefetch"),
        ):
            st_full = get_act_prefetch_status(self.store, session_id=full_sid)
            self.assertTrue(st_full["ok"])
            self.assertFalse(st_full["applicable"])
            self.assertFalse(st_full["all_distilled"])
            self.assertEqual(st_full["items"], [])

            pf_full = trigger_act_prefetch(self.store, full_sid)
            self.assertTrue(pf_full["ok"])
            self.assertFalse(pf_full["applicable"])
            self.assertEqual(pf_full["items"], [])

        # 2) Direct-read scenario: Act 2 not yet micro_distilled -> applicable=True, all_distilled=False
        created = create_direct_read_world(
            self.store,
            novel_id=novel_id,
            target_chars_per_act=4000,
            use_light_llm=False,
            auto_start=True,
        )
        dr_sid = created["session_id"]
        st_dr = get_act_prefetch_status(self.store, session_id=dr_sid)
        self.assertTrue(st_dr["applicable"])
        self.assertFalse(st_dr["all_distilled"])

        # 3) Direct-read scenario where all remaining acts are micro_distilled=True -> all_distilled=True
        sess = self.store.get_session(dr_sid)
        assert isinstance(sess, dict)
        sess["scenario"]["acts"][1]["micro_distilled"] = True
        sess["scenario"]["has_more_acts"] = False
        self.store.save_session(sess)

        st_done = get_act_prefetch_status(self.store, session_id=dr_sid)
        self.assertTrue(st_done["applicable"])
        self.assertTrue(st_done["all_distilled"])
        with mock.patch(
            "core.llm_api.stream_llm_completion",
            side_effect=AssertionError("all-distilled acts must not call LLM"),
        ):
            pf_done = trigger_act_prefetch(self.store, dr_sid)
            self.assertTrue(pf_done["applicable"])
            self.assertTrue(pf_done["all_distilled"])

        # 4) Ultra-long direct-read scenario with has_more_acts=True -> NOT all_distilled yet
        sess["scenario"]["has_more_acts"] = True
        self.store.save_session(sess)
        st_more = get_act_prefetch_status(self.store, session_id=dr_sid)
        self.assertTrue(st_more["applicable"])
        self.assertFalse(st_more["all_distilled"])

        # 5) Frontend pill guard contracts
        novel_api_js = (ROOT / "web" / "novel_api.js").read_text(encoding="utf-8")
        reader_api_js = (ROOT / "web" / "reader_api.js").read_text(encoding="utf-8")
        self.assertIn("statusObj.applicable === false", novel_api_js)
        self.assertIn("statusObj.all_distilled", novel_api_js)
        self.assertIn("_isSessionAllFutureActsDistilled", novel_api_js)
        self.assertIn("statusObj.applicable === false", reader_api_js)
        self.assertIn("statusObj.all_distilled", reader_api_js)
        self.assertIn("_isAllFutureActsDistilled", reader_api_js)


if __name__ == "__main__":
    unittest.main()
