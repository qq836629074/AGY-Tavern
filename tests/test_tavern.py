"""End-to-end verification tests for AGY-Tavern."""

from __future__ import annotations

import base64
import json
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.lorebook import evaluate_lorebooks
from core.models import extract_png_character_json
from core.renderer import build_hud_html, format_turn_brief
from core.session import TavernStore


def _make_sandbox_root(tmp_dir: str) -> Path:
    """Copy static seed data into an isolated temporary root so tests NEVER touch real user data/."""
    sb = Path(tmp_dir) / "sandbox_tavern"
    data_dst = sb / "data"
    for sub in ("characters", "lorebooks", "personas", "presets", "scenarios"):
        src = ROOT / "data" / sub
        if src.exists():
            shutil.copytree(src, data_dst / sub)
    (data_dst / "sessions").mkdir(parents=True, exist_ok=True)
    (data_dst / "avatars").mkdir(parents=True, exist_ok=True)
    return sb


def _make_test_st_png(dest: Path, card_dict: dict) -> None:
    """Create a valid minimal 1x1 PNG with a SillyTavern V2 `chara` tEXt chunk."""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    b64 = base64.b64encode(json.dumps(card_dict, ensure_ascii=False).encode("utf-8"))
    text = b"chara\x00" + b64
    dest.write_bytes(
        sig + chunk(b"IHDR", ihdr) + chunk(b"tEXt", text) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    )


def run_tests() -> None:
    with tempfile.TemporaryDirectory() as td:
        _run_in_sandbox(td)


def _run_in_sandbox(td: str) -> None:
    # 1. Verify PNG V2 character card parser
    png_path = Path(td) / "sample_st.png"
    sample_card = {
        "spec": "chara_card_v2",
        "data": {
            "name": "测试角色",
            "description": "这是从 PNG 导入的 SillyTavern 角色卡。",
            "first_mes": "你好，{{user}}！",
            "alternate_greetings": ["第二个开场白"],
        },
    }
    _make_test_st_png(png_path, sample_card)
    extracted = extract_png_character_json(png_path)
    assert extracted["data"]["name"] == "测试角色"

    # 2. Verify Store inside isolated sandbox (ZERO writes to real data/!)
    sb_root = _make_sandbox_root(td)
    store = TavernStore(sb_root)
    prev_cfg = store.get_config()
    char = store.get_character("su_xingci")
    world = store.get_lorebook("mistport_world")
    books = [char["character_book"], world]

    # Floor 1: mention "记忆" -> triggers constant + 记忆残页 + recursive 钟楼观测所;
    # mention "电车" alone without "午夜" -> selective secondary MUST NOT trigger!
    hits1, eff1 = evaluate_lorebooks(books, ["我想打听记忆里的电车"], current_floor=1)
    names1 = [h["comment"] for h in hits1]
    assert "星幕旧书馆核心规则" in names1, f"Missing constant: {names1}"
    assert "记忆残页（触发递归）" in names1, f"Missing primary key hit: {names1}"
    assert "钟楼观测所（递归词条）" in names1, f"Missing recursive hit: {names1}"
    assert "午夜电车（限定次级关键词）" not in names1, f"Selective secondary leaked: {names1}"

    # Floor 2: unrelated text -> sticky(2) keeps 记忆残页 & 钟楼观测所 active!
    hits2, eff2 = evaluate_lorebooks(books, ["今天茶很香"], current_floor=2, timed_effects=eff1, scan_depth_override=1)
    names2 = [h["comment"] for h in hits2]
    assert "记忆残页（触发递归）" in names2, f"Sticky failed at floor 2: {names2}"

    # Floor 4: sticky expired (until F3), cooldown=1 active (until F4) -> keyword "记忆" MUST be blocked by cooldown!
    hits4, _ = evaluate_lorebooks(books, ["再问一次记忆的事"], current_floor=4, timed_effects=eff2, scan_depth_override=1)
    names4 = [h["comment"] for h in hits4]
    assert "记忆残页（触发递归）" not in names4, f"Cooldown failed at floor 4: {names4}"

    # Selective secondary positive test: both "午夜" and "电车" present
    hits_sel, _ = evaluate_lorebooks(books, ["听说午夜有一班电车"], current_floor=5, scan_depth_override=1)
    assert "午夜电车（限定次级关键词）" in [h["comment"] for h in hits_sel]

    # 3. End-to-end session tree: start -> turn-prep -> turn-commit -> save -> branch -> swipe -> load -> cleanup
    test_sid = "_verify_tmp_session"
    sess = store.start_session("su_xingci", greeting_index=0, lorebook_ids=["mistport_world"], session_id=test_sid)
    assert sess["active_branch"] == "main"

    prep = store.prepare_turn("听说这里藏着记忆残页？", session_id=test_sid)
    brief = format_turn_brief(prep)
    assert "钟楼观测所（递归词条）" in brief

    res1 = store.commit_turn(
        user_input="听说这里藏着记忆残页？",
        assistant_reply="苏星辞指尖微顿，抬眼深深看了你一眼。",
        state_patch={"mood": "微怔", "affection_delta": 5, "inventory_add": "残页线索", "inner_thought": "他怎么会知道残页的事？"},
        session_id=test_sid,
    )
    assert res1["floor"] == 2
    assert res1["state"]["affection"] == 40
    assert "残页线索" in res1["state"]["inventory"]

    # Save SL slot
    store.save_slot("before_fork", note="刚提残页", session_id=test_sid)

    # Swipe alternate reply on floor 2
    sw = store.commit_turn(
        user_input="听说这里藏着记忆残页？",
        assistant_reply="苏星辞轻轻笑了一声，替你斟上一杯热红茶。",
        state_patch={"mood": "含笑"},
        session_id=test_sid,
        as_swipe=True,
    )
    assert sw["swipe_count"] == 2
    store.select_swipe(0, session_id=test_sid)

    # Fork branch from floor 0
    br = store.create_branch("rainy_alt", from_floor=0, session_id=test_sid)
    assert br["branch"] == "rainy_alt" and br["floor"] == 0
    store.checkout_branch("main", session_id=test_sid)

    # Load SL slot
    loaded = store.load_slot("before_fork", session_id=test_sid)
    assert loaded["floor"] == 2 and loaded["state"]["affection"] == 40

    # Render HUD HTML
    hud_html = build_hud_html(
        char_name="苏星辞",
        branch="main",
        floor=2,
        state=loaded["state"],
        affection_delta=5,
        triggered_lore=res1["triggered_lore"],
    )
    assert "tailwindcss.min.js" in hud_html and "var(--foreground)" in hud_html

    # 4. Verify strict per-conversation isolation (conv_A active RP, conv_B untouched daily chat)
    sid_a = "_verify_conv_a"
    store.start_session("su_xingci", session_id=sid_a, conv_id="conv-aaa")
    assert store.get_binding("conv-aaa")["tavern_mode"] is True
    assert store.get_binding("conv-aaa")["session_id"] == sid_a
    assert store.get_binding("conv-bbb")["tavern_mode"] is False
    assert store.resolve_session_id(conv_id="conv-bbb") is None
    # Exiting conv-aaa must keep other bindings cleanly isolated
    store.set_binding("conv-aaa", sid_a, tavern_mode=False)
    assert store.get_binding("conv-aaa")["tavern_mode"] is False

    # 5. Verify ALL 4 Zero-Conflict Memory Upgrades:
    #    (a) Delta Lorebook Dedup, (b) Dynamic Entity Cards, (c) Importance/Pin Split, (d) Alias-Aware Recall
    sid_mem = "_verify_mem_recall"
    store.start_session("su_xingci", session_id=sid_mem, conv_id="conv-mem")
    # Floor 1-2: plant rare item "银月怀表", pinned core fact (importance=5), cold trivia (importance=2), and NPC entity
    store.commit_turn(
        user_input="我把一枚银月怀表放在柜台上，咱们定个暗号叫星尘落雨。",
        assistant_reply="苏星辞收起银月怀表，轻声记下了星尘落雨这个暗号。",
        facts_add=[
            {"text": "与旅人定下暗号「星尘落雨」", "importance": 5, "pinned": True, "aliases": ["暗号", "口令"]},
            {"text": "旅人昨晚偏爱微糖桂花乌龙茶", "importance": 2, "pinned": False, "aliases": ["桂花茶", "乌龙", "喝什么茶"]},
        ],
        entities_upsert=[
            {
                "name": "老钟表匠",
                "kind": "NPC",
                "aliases": ["修表老头", "钟表匠"],
                "summary": "雾港南街老匠人，曾修复过钟楼观测所的主星钟。",
                "attitude": "念旧但警觉",
                "status": "闭门谢客中",
            },
            {
                "name": "银月怀表",
                "kind": "道具",
                "aliases": ["老表", "时计"],
                "summary": "十年前观测所遗落的星象怀表。",
                "attitude": "无",
                "status": "寄放在书馆柜台抽屉里",
            },
        ],
        chapter_note="初遇并寄放银月怀表",
        session_id=sid_mem,
        conv_id="conv-mem",
    )

    # Check Delta Lorebook Deduplication on consecutive turn right after Turn 1:
    # Constant lorebook entry was freshly injected on Turn 1 -> must be in carried_over_lore (NOT fresh_lore) on Turn 2!
    prep_t2 = store.prepare_turn("外面的雨停了吗？", session_id=sid_mem, conv_id="conv-mem", recent_turns=6)
    carried_names = [e["comment"] for e in prep_t2["carried_over_lore"]]
    assert "星幕旧书馆核心规则" in carried_names, f"Delta lore dedup failed: {prep_t2['fresh_lore']} vs {carried_names}"
    delta_t2 = format_turn_brief(prep_t2, delta=True)
    assert "Carried-Over Active World Info (Deduped)" in delta_t2

    # Push 15 filler turns so Floor 1-2 falls outside chunked window (recent_turns=6*2=12 + stride=16 = 28)
    for i in range(15):
        store.commit_turn(
            user_input=f"第{i+1}天只是在窗边安静看街景。",
            assistant_reply=f"苏星辞安静地翻阅古籍，替你添了一点热水({i+1})。",
            session_id=sid_mem,
            conv_id="conv-mem",
        )

    # (b) Dynamic Entity Card + (d) Alias-Aware Verbatim Recall:
    # User says "修表老头" & "那个老表" (neither word literally appeared in Floor 1-2!)
    prep_alias = store.prepare_turn("对了，那个老表和修表老头有消息了吗？", session_id=sid_mem, conv_id="conv-mem", recent_turns=6)
    ent_names = [e["name"] for e in prep_alias["triggered_entities"]]
    assert "老钟表匠" in ent_names and "银月怀表" in ent_names, f"Entity alias trigger failed: {ent_names}"
    recalled_floors = [h["floor"] for h in prep_alias["recalled_memories"]]
    assert any(f in (1, 2) for f in recalled_floors), f"Alias-aware recall missed Floor 1/2: {prep_alias['recalled_memories']}"

    # (c) Importance/Pin split: cold trivia (importance=2) must NOT be in pinned_facts,
    # must NOT appear on unrelated turn, and MUST surface in recalled_facts when alias "桂花茶" is mentioned!
    pinned_texts = [f["text"] for f in prep_alias["pinned_facts"]]
    assert any("星尘落雨" in t for t in pinned_texts)
    assert not any("桂花乌龙" in t for t in pinned_texts), "Low-importance trivia leaked into pinned core facts!"

    prep_cold = store.prepare_turn("今晚还想泡点桂花茶吗？", session_id=sid_mem, conv_id="conv-mem", recent_turns=6)
    assert any("桂花乌龙" in f["text"] for f in prep_cold["recalled_facts"]), f"Cold fact alias recall failed: {prep_cold['recalled_facts']}"

    # Unrelated query -> 0 entities, 0 cold facts, 0 recalled memories
    prep_unrel = store.prepare_turn("今天外面的风挺凉的。", session_id=sid_mem, conv_id="conv-mem", recent_turns=6)
    assert len(prep_unrel["recalled_memories"]) == 0
    assert len(prep_unrel["triggered_entities"]) == 0
    assert len(prep_unrel["recalled_facts"]) == 0

    # Verify --delta cuts prompt length drastically
    full_brief = format_turn_brief(prep_alias, delta=False)
    delta_brief = format_turn_brief(prep_alias, delta=True)
    assert len(delta_brief) < len(full_brief) * 0.45, f"Delta not compact enough: {len(delta_brief)} vs {len(full_brief)}"
    assert "银月怀表" in delta_brief and "老钟表匠" in delta_brief

    # 6. Verify Online Floor Editing & Multi-Character Group Chat
    store._write_json(
        store.chars_dir / "_tmp_guest_char.json",
        {
            "id": "_tmp_guest_char",
            "spec": "chara_card_v2",
            "name": "白露",
            "description": "总爱在雨夜蹭热茶的毒舌猫耳侦探。",
            "personality": "敏锐、嘴硬心软",
            "scenario": "",
            "first_mes": "喂，别光顾着聊天，茶要凉了。",
            "alternate_greetings": [],
            "mes_example": "",
            "system_prompt": "",
            "post_history_instructions": "",
            "creator_notes": "",
            "tags": [],
            "initial_state": {},
            "character_book": {
                "id": "_tmp_guest_book",
                "name": "白露专属书",
                "scan_depth": 4,
                "recursive_scanning": False,
                "max_recursion_steps": 1,
                "token_budget": 1000,
                "entries": [
                    {
                        "uid": "g1",
                        "comment": "白露的怀表秘密",
                        "content": "白露一直怀疑书馆里藏着失踪委托人的怀表。",
                        "keys": ["侦探", "委托"],
                        "secondary_keys": [],
                        "selective": False,
                        "selective_logic": "AND_ANY",
                        "constant": False,
                        "enabled": True,
                        "order": 100,
                        "position": "before_char",
                        "depth": 4,
                        "sticky": 0,
                        "cooldown": 0,
                        "delay": 0,
                        "probability": 100,
                        "case_sensitive": False,
                        "exclude_recursion": False,
                        "prevent_recursion": True,
                    }
                ],
            },
            "regex_scripts": [],
        },
    )
    # Edit floor 2 in-place
    edited = store.edit_floor(2, "苏星辞小心收起银月怀表，眉眼柔和地记下了星尘落雨。", session_id=sid_mem, conv_id="conv-mem")
    assert "眉眼柔和" in edited["content"]
    # Add second character card into the same session (Group Chat!)
    cast_after_add = store.add_cast_member("_tmp_guest_char", session_id=sid_mem, conv_id="conv-mem")
    assert "_tmp_guest_char" in cast_after_add
    prep_grp = store.prepare_turn("白露，你来这里是为了侦探委托吗？", session_id=sid_mem, conv_id="conv-mem")
    grp_brief = format_turn_brief(prep_grp, delta=False)
    assert "白露" in grp_brief and "Group Chat Co-Starring Character Cards" in grp_brief
    assert "白露的怀表秘密" in grp_brief, "Co-star character_book did not trigger in group chat!"
    # Remove guest cleanly
    cast_after_rm = store.remove_cast_member("_tmp_guest_char", session_id=sid_mem, conv_id="conv-mem")
    assert "_tmp_guest_char" not in cast_after_rm
    (store.chars_dir / "_tmp_guest_char.json").unlink(missing_ok=True)

    # 7. Verify Omnimundia-style Dice Check Engine, Auto-Cached Pending Check, Fast-Play --brief & World Tree Jump/Fork
    chk = store.perform_check("强行破解终端", stat_name="战术", difficulty=55, session_id=sid_mem, conv_id="conv-mem")
    assert chk["tier"] in ("crit_success", "success", "partial", "failure", "crit_failure")
    # Fast-Play commit: omit check_result explicitly -> must auto-consume pending_check, and mark summary_only=True
    fast_res = store.commit_turn(
        user_input="A. 强行破解终端",
        assistant_reply="博士顶着警报尝试破解终端，苏星辞在一旁紧张放风。",
        state_patch={"mood": "紧张", "affection_delta": 1, "inner_thought": "希望警报别响……"},
        choices=["A. 继续深挖", "B. 立刻撤离", "C. 佯装路过"],
        node_title="终端破解",
        session_id=sid_mem,
        conv_id="conv-mem",
        summary_only=True,
    )
    sess_after_fast = store.get_session(session_id=sid_mem)
    assert "pending_check" not in sess_after_fast, "pending_check was not consumed on commit!"
    head_fast = store.current_head(sess_after_fast)
    assert head_fast["summary_only"] is True
    assert head_fast["check_result"] and head_fast["check_result"]["stat_name"] == "战术"
    assert len(head_fast["choices"]) == 3
    r_omni = store.commit_turn(
        user_input="我尝试破解加密终端",
        assistant_reply="终端屏幕蓝光一闪，弹出了一条尘封的巴别塔加密日志。",
        choices=["A. [观察] 立刻读取日志", "B. [交涉] 喊凯尔希一起看", "C. [谨慎] 先备份再退出"],
        check_result=chk,
        node_title="破解终端",
        session_id=sid_mem,
        conv_id="conv-mem",
    )
    sess_after = store.get_session(session_id=sid_mem)
    head_after = store.current_head(sess_after)
    assert len(head_after["choices"]) == 3 and head_after["check_result"]["label"] == chk["label"]
    # Fork from root node n0 on the World Tree, then jump back to head_after
    forked = store.fork_from_node("alt_worldline", "n0", session_id=sid_mem, conv_id="conv-mem")
    assert forked["floor"] == 0 and forked["branch"] == "alt_worldline"
    jumped = store.jump_to_node(head_after["id"], session_id=sid_mem, conv_id="conv-mem")
    assert jumped["node_id"] == head_after["id"]

    # 8. Verify Canonical Arknights Main Story Scenario Spine, Chapter-Select, Auto-NPC Discovery & Promotion
    sc_sid = "_verify_scenario_sess"
    sc_sess = store.start_session(scenario_id="ak_main_act1", start_act="ep00", session_id=sc_sid, conv_id="conv-sc")
    assert sc_sess["scenario_id"] == "ak_main_act1"
    assert sc_sess["character_id"] == "ak_terra_world"
    assert len(sc_sess["scenario"]["acts"]) == 9
    prep_sc = store.prepare_turn("向走廊侦察寻找杜宾小队", session_id=sc_sid, conv_id="conv-sc")
    brief_sc = format_turn_brief(prep_sc, delta=False)
    assert "Active Scenario Spine" in brief_sc and "EP00" in brief_sc and "杜宾" in brief_sc

    res_sc = store.commit_turn(
        user_input="B. 联系杜宾小队汇合",
        assistant_reply="阿米娅与博士在切城通道遭遇整合运动哨兵，杜宾教官及时率队接应并汇合。",
        npcs_spec=["杜宾|罗德岛教官|持鞭严厉、沉着果断|信任(65)|率领小队在通道接应|教官/近卫 · 长鞭近战指挥|在B2走廊率队救出博士与阿米娅"],
        char_aff_spec=["杜宾:+15", "阿米娅:72"],
        player_abilities=["危机指挥|S|在高压绝境中迅速稳住战线"],
        player_info=["status=轻度失忆但头脑清醒"],
        act_next=True,
        choices=["A. 随杜宾撤出设施", "B. 调查石棺资料", "C. 观察整合运动部署"],
        session_id=sc_sid,
        conv_id="conv-sc",
        summary_only=True,
    )
    assert "杜宾" in res_sc["newly_discovered_npcs"]
    assert any(ac["name"] == "杜宾" and ac["affection"] == 70 for ac in res_sc["affection_changes"])
    assert any(ac["name"] == "阿米娅" and ac["affection"] == 72 for ac in res_sc["affection_changes"])
    # High affection alone MUST NOT spam-promote casual characters into Companion bar (only explicit --companion or manual promote)
    assert "阿米娅" not in res_sc["promoted_companions"], "Affection alone should NOT auto-spam Companion bar!"
    sc_live = store.get_session(session_id=sc_sid)
    assert sc_live["scenario"]["acts"][0]["status"] == "done"
    assert sc_live["scenario"]["acts"][1]["status"] == "active"
    assert "EP01" in sc_live["nodes"][sc_live["branches"]["main"]]["state"]["custom"]["当前章节"]
    assert sc_live["player_profile"]["basic"]["status"] == "轻度失忆但头脑清醒"
    assert any(a["name"] == "危机指挥" for a in sc_live["player_profile"]["abilities"])
    dubin_id = next(iter(sc_live["entities"].keys()))
    assert sc_live["entities"][dubin_id]["tier"] == "character"
    assert len(sc_live["entities"][dubin_id]["events"]) >= 1

    # Promote Dubin to Companion bar via --companion shorthand
    res_comp = store.commit_turn(
        user_input="与杜宾并肩突围建立深厚信任",
        assistant_reply="并肩杀出重围后，杜宾难得露出认可的微笑，将备用战术哨递给你。",
        companions_spec=["杜宾|信赖战友|虽严厉但已完全认可博士的指挥才能|教官长鞭,战术哨|并肩杀出切城外围封锁线"],
        session_id=sc_sid,
        conv_id="conv-sc",
        summary_only=True,
    )
    assert "杜宾" in res_comp["promoted_companions"]
    sc_live2 = store.get_session(session_id=sc_sid)
    assert sc_live2["entities"][dubin_id]["tier"] == "companion"
    assert sc_live2["entities"][dubin_id]["relations"]["bond"] == "信赖战友"
    assert "战术哨" in sc_live2["entities"][dubin_id]["items"]

    # Save SL slot BEFORE marrying/having child, then verify SL load rolls back Codex cleanly (no timeline cross-talk!)
    store.save_slot("before_family", note="结婚前快照", session_id=sc_sid, conv_id="conv-sc")

    # Marry companion & welcome offspring into 子嗣栏
    res_fam = store.commit_turn(
        user_input="在休战后的星夜与德克萨斯正式缔结誓约并迎来宝宝",
        assistant_reply="经过漫长战火，你们终于在和平的黎明成家，并迎来了继承双亲双眸的小生命。",
        marry_spec=["德克萨斯|在龙门黎明下许下相伴一生的约定"],
        children_spec=["小诺亚|德克萨斯|鲁珀族、黑发暗红瞳、安静又敏锐|幼年期|天生剑术直觉与超高战场洞察|小狼布偶,银色护身符|在和平的清晨平安降生"],
        session_id=sc_sid,
        conv_id="conv-sc",
        summary_only=True,
    )
    assert "德克萨斯" in res_fam["married_partners"]
    assert "小诺亚" in res_fam["born_children"]
    sc_live3 = store.get_session(session_id=sc_sid)
    kid_ent = next(e for e in sc_live3["entities"].values() if e["name"] == "小诺亚")
    assert kid_ent["tier"] == "offspring" and kid_ent["parent_name"] == "德克萨斯" and "小狼布偶" in kid_ent["items"]

    # Load SL slot before_family -> offspring must be cleanly rolled back with the save!
    store.load_slot("before_family", session_id=sc_sid, conv_id="conv-sc")
    sc_rolled = store.get_session(session_id=sc_sid)
    assert not any(e["name"] == "小诺亚" for e in sc_rolled["entities"].values()), "SL load failed to roll back Codex!"

    promoted = store.promote_entity_to_character(dubin_id, add_to_cast=True, session_id=sc_sid)
    assert promoted["name"] == "杜宾"
    assert promoted["id"] in store.get_session(session_id=sc_sid)["cast_ids"]
    (store.chars_dir / f"{promoted['id']}.json").unlink(missing_ok=True)
    store.session_path(sc_sid).unlink(missing_ok=True)

    # Also test jumping straight into EP06 局部坏死
    sc_ep6 = store.start_session(scenario_id="ak_main_act1", start_act="ep06", session_id="_verify_ep6", conv_id="conv-ep6")
    assert sc_ep6["scenario"]["acts"][5]["status"] == "done"
    assert sc_ep6["scenario"]["acts"][6]["status"] == "active"
    assert "霜星" in store.node_text(store.current_head(sc_ep6))
    store.session_path("_verify_ep6").unlink(missing_ok=True)

    # 9. Verify Novel Workshop: GBK decoding, chapter splitting, 0-token term extraction, slice bundle & mark_distilled
    from core.novel import NovelWorkshop
    nw = NovelWorkshop(sb_root)
    sample_novel_txt = (
        "第一章 青云初起\n\n"
        "「青云宗」坐落于苍穹山脉之巅，少年林尘手持古剑，立于山门之前，耳畔回荡着青云宗长老的嘱托。"
        "传说唯有踏入筑基境，方能窥见「青云宗」深处的秘密。这一夜山风凛冽，林尘暗暗立誓一定要查清灭门真相。\n\n"
        "第二章 暗影秘境\n\n"
        "三日后，林尘随同门师姐苏璃潜入「暗影秘境」。秘境之中危机四伏，血煞教妖人早已在此布下天罗地网。"
        "「暗影秘境」核心石碑突然亮起幽光，苏璃祭出灵符护住林尘，一场生死恶战瞬间爆发。\n\n"
        "第三章 血煞伏击\n\n"
        "血煞教护法冷笑现身，周身黑雾翻涌，竟是金丹境强者！林尘凭借奇遇所得残卷临危破阵，与苏璃携手杀出重围，"
        "并在石碑下发现了指向苍穹山脉更深处的古老玉简，新的风暴就此拉开帷幕。\n"
    )
    gbk_bytes = sample_novel_txt.encode("gb18030")
    mf = nw.import_novel_bytes("_verify_tmp_novel.txt", gbk_bytes)
    assert mf["encoding"] == "gb18030" and mf["chapter_count"] == 3
    assert "青云宗" in mf["top_terms"]
    bd = nw.prepare_distill_bundle(mf["id"], start_ch=1, end_ch=2, mode="create", player_role="外门弟子林尘")
    assert bd["chapter_count"] == 2 and Path(bd["bundle_path"]).exists()
    assert "原创小说一键蒸馏" in bd["prompt"]
    mf2 = nw.mark_distilled(mf["id"], "1-2", world_id="w1", scenario_id="s1", lorebook_id="l1")
    assert mf2["distilled_ranges"][0]["end"] == 2 and mf2["targets"]["scenario_id"] == "s1"
    bd_app = nw.prepare_distill_bundle(mf["id"], start_ch=3, end_ch=3, mode="append")
    assert "小说增量蒸馏" in bd_app["prompt"] and "s1" in bd_app["prompt"]
    nw.delete_novel(mf["id"])

    # 10. Verify World-Adaptive Codex Schema auto-detection (Urban vs Arknights vs Xianxia vs Custom)
    from core.codex_schema import detect_genre_id, resolve_codex_schema
    assert detect_genre_id(character=store.get_character("su_xingci")) == "urban"
    assert detect_genre_id(character=store.get_character("ak_terra_world")) == "arknights"
    assert detect_genre_id(scenario={"name": "青云修仙传", "world": "仙侠宗门"}) == "xianxia"
    assert detect_genre_id(scenario={"name": "霓虹2099", "world": "赛博朋克"}) == "scifi"
    urban_schema = resolve_codex_schema(character=store.get_character("su_xingci"))
    assert urban_schema["player"]["trait_a"] == "年龄 / 背景" and "源石" not in urban_schema["entity"]["sec2_skills"]
    ak_schema = resolve_codex_schema(character=store.get_character("ak_terra_world"))
    assert ak_schema["player"]["trait_a"] == "种族" and "源石技艺" in ak_schema["entity"]["sec2_skills"]

    # 11. Verify Global & World Directives Library + Delta Freshness Injection
    prev_dirs = store.list_directives()
    d_glob = store.upsert_directive(
        title="_tmp_全局禁水规则",
        content="禁止无意义水字数。",
        scope="global",
        category="文风",
    )
    d_world = store.upsert_directive(
        title="_tmp_方舟专属规则",
        content="仅在明日方舟主线一中生效。",
        scope="world",
        target="ak_main_act1",
        category="防OOC",
    )
    d_sid = "_verify_dir_sess"
    store.start_session(scenario_id="ak_main_act1", session_id=d_sid, conv_id="conv-dir")
    # Turn 1: commit once so both directives are marked seen
    store.commit_turn(
        user_input="开局测试",
        assistant_reply="剧情推进测试。",
        session_id=d_sid,
        conv_id="conv-dir",
        summary_only=True,
    )
    # Turn 2 delta: existing rules should be carried over (titles only)
    prep_d2 = store.prepare_turn("继续推进", session_id=d_sid, conv_id="conv-dir")
    brief_d2 = format_turn_brief(prep_d2, delta=True)
    assert "_tmp_全局禁水规则" in brief_d2 and "禁止无意义水字数" not in brief_d2
    # Mid-session edit/add new directive -> MUST surface in FULL even in --delta mode!
    d_mid = store.upsert_directive(
        title="_tmp_中途热更规则",
        content="这是在网页端中途刚刚新增的规则正文！",
        scope="world",
        target="ak_main_act1",
        category="系统",
    )
    prep_d3 = store.prepare_turn("再推一轮", session_id=d_sid, conv_id="conv-dir")
    brief_d3 = format_turn_brief(prep_d3, delta=True)
    assert "Newly Added / Updated Directives" in brief_d3 and "网页端中途刚刚新增的规则正文" in brief_d3
    # Cleanup temp directives & session without disturbing user's real directives
    store.session_path(d_sid).unlink(missing_ok=True)
    store._save_directives(prev_dirs)

    # 12. Verify Rewind / World-Tree Timeline Codex Isolation & Tagged --npc Parsing (背景/技能/评级)
    iso_sid = "_verify_rewind_iso"
    store.start_session(scenario_id="ak_main_act1", start_act="ep00", session_id=iso_sid, conv_id="conv-iso")
    store.commit_turn(
        user_input="初遇干员",
        assistant_reply="在通道遇上杜宾。",
        npcs_spec=["杜宾|罗德岛教官|背景=佩洛族 · 资深教官|外貌=严厉干练|态度=信任|动向=殿后|技能=长鞭近战与新兵战术指导|评级=精英教官|事件=石棺通道接应"],
        session_id=iso_sid,
        conv_id="conv-iso",
        summary_only=True,
    )
    iso_s1 = store.get_session(session_id=iso_sid)
    dub = iso_s1["entities"][next(iter(iso_s1["entities"]))]
    assert "佩洛族" in dub["race"] and "长鞭" in dub["combat"]["skills"] and "精英教官" in dub["combat"]["power"]
    store.commit_turn(
        user_input="继续深入",
        assistant_reply="未来支线偶遇路人甲。",
        npcs_spec=["未来路人|整合运动哨兵|背景=乌萨斯感染者|外貌=紧张|态度=敌对|动向=巡逻|技能=短刀伏击|评级=普通|事件=未来支线遭遇"],
        session_id=iso_sid,
        conv_id="conv-iso",
        summary_only=True,
    )
    assert any(e["name"] == "未来路人" for e in store.get_session(session_id=iso_sid)["entities"].values())
    # Rewind back to Floor 2 -> "未来路人" from Floor 4 MUST disappear completely!
    store.rewind(2, session_id=iso_sid, conv_id="conv-iso")
    ents_after_rw = store.get_session(session_id=iso_sid)["entities"]
    assert any(e["name"] == "杜宾" for e in ents_after_rw.values())
    assert not any(e["name"] == "未来路人" for e in ents_after_rw.values()), "Rewind leaked future NPC into Codex!"
    store.session_path(iso_sid).unlink(missing_ok=True)

    # 13. Verify Unified Pro Codex Parser across ALL 4 bars:
    #     - True-name merge (`原称=`) without splitting cards
    #     - Incremental skill/item/relation accumulation (zero accidental overwrite)
    #     - Safe Chinese colons `：` inside prose values
    #     - Player Chinese key updates (`背景=` / `阵营=` / `状态=`)
    p_sid = "_verify_pro_codex"
    store.start_session("su_xingci", session_id=p_sid, conv_id="conv-pro")
    store.commit_turn(
        user_input="驿站初遇",
        assistant_reply="偶遇神秘姐姐。",
        npcs_spec=["神秘姐姐|神通快递驿站姐姐|背景=22岁·江城本地|外貌=英气绝美|技能=驿站运营|事件=她说：这歌真好听"],
        char_aff_spec=["神秘姐姐:+15"],
        player_info=["身份=江城艺大大二生", "背景=20岁·重生大学生", "状态=精力充沛"],
        player_abilities=["书法|54|一手清隽好字"],
        session_id=p_sid,
        conv_id="conv-pro",
        summary_only=True,
    )
    # Now reveal true name "赵可唯" with `原称=神秘姐姐` AND add new skill -> MUST merge in-place & keep old skill + affection + event!
    store.commit_turn(
        user_input="揭晓真名并切磋武艺",
        assistant_reply="她笑着自报家门叫赵可唯，并露了一手戏曲武生身段。",
        npcs_spec=["赵可唯|原称=神秘姐姐|技能=戏曲武生身段|事件=自报家门并切磋"],
        companions_spec=["赵可唯|羁绊=核心挚友|看法=觉得秋远极有才气|物品=旧戏折子|关系=赵汉威：亲弟弟"],
        children_spec=["小星|赵可唯|背景=继承双亲灵气|阶段=幼年期|天赋=极强乐感|物品=小玉佩|事件=平安降生"],
        session_id=p_sid,
        conv_id="conv-pro",
        summary_only=True,
    )
    ps = store.get_session(session_id=p_sid)
    assert "神秘姐姐" not in ps["entities"], "Old codename was not merged into true name!"
    zkw = ps["entities"]["赵可唯"]
    assert "神秘姐姐" in zkw["aliases"]
    assert zkw["affection"] == 15, f"Affection lost during rename merge: {zkw['affection']}"
    assert "驿站运营" in zkw["combat"]["skills"] and "戏曲武生身段" in zkw["combat"]["skills"], f"Skills overwritten: {zkw['combat']['skills']}"
    assert any("她说：这歌真好听" in ev for ev in zkw["events"]), f"Chinese colon split bug: {zkw['events']}"
    assert zkw["tier"] == "companion" and "旧戏折子" in zkw["items"] and "赵汉威：亲弟弟" in zkw["relations"]["others"]
    kid_p = ps["entities"]["小星"]
    assert kid_p["tier"] == "offspring" and kid_p["parent_name"] == "赵可唯" and "极强乐感" in kid_p["talent"]
    assert ps["player_profile"]["basic"]["title"] == "江城艺大大二生" and ps["player_profile"]["basic"]["race"] == "20岁·重生大学生"
    store.session_path(p_sid).unlink(missing_ok=True)

    # Clean up test sessions & restore user's original config untouched
    store.session_path(test_sid).unlink(missing_ok=True)
    store.session_path(sid_a).unlink(missing_ok=True)
    store.session_path(sid_mem).unlink(missing_ok=True)
    store.save_config(prev_cfg)

    print(f"ALL AGY-TAVERN TESTS PASSED! (Delta saved {round((1 - len(delta_brief)/len(full_brief))*100)}% chars)")


import unittest


class TavernCoreIntegrationTest(unittest.TestCase):
    def test_core_end_to_end(self) -> None:
        run_tests()


if __name__ == "__main__":
    run_tests()
