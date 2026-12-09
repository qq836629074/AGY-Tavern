#!/usr/bin/env python3
"""AGY-Tavern CLI — Local SillyTavern-compatible RP, World Info, SL & HUD engine (per-conversation isolated)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core.avatar_gen import save_avatar_from_file
from core.exporter import export_session_html, export_session_markdown, inspect_session_export
from core.novel import NovelWorkshop
from core.renderer import build_hud_html, format_turn_brief
from core.session import TavernStore


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _slim_commit_output(res: dict[str, object]) -> dict[str, object]:
    """Compact token-saving stdout summary for CLI turn-commit (full state stays persisted on disk)."""
    slim: dict[str, object] = {
        "ok": True,
        "session_id": res.get("session_id"),
        "branch": res.get("branch"),
        "floor": res.get("floor"),
        "turns_in_conv": res.get("turns_in_conv"),
        "compact_hint": bool(res.get("compact_hint", False)),
        "dice_enabled": bool(res.get("dice_enabled", False)),
    }
    st = res.get("state")
    if isinstance(st, dict):
        if st.get("time"):
            slim["time"] = st["time"]
        if st.get("location"):
            slim["loc"] = st["location"]
    if res.get("dice_enabled") and res.get("next_raw_d100") is not None:
        slim["next_raw_d100"] = res["next_raw_d100"]
    if res.get("check_result"):
        slim["check_result"] = res["check_result"]
    if (res.get("swipe_count") or 1) != 1 or (res.get("swipe_index") or 0) != 0:
        slim["swipe_index"] = res.get("swipe_index", 0)
        slim["swipe_count"] = res.get("swipe_count", 1)
    if res.get("affection_delta"):
        slim["affection_delta"] = res["affection_delta"]
    for key in (
        "affection_changes",
        "triggered_lore",
        "newly_discovered_npcs",
        "removed_npcs",
        "promoted_companions",
        "married_partners",
        "born_children",
        "scenario_progress",
        "compact_tip",
        "dice_tip",
        "codex_tip",
        "hud_written",
    ):
        val = res.get(key)
        if val:
            slim[key] = val
    return slim


def _read_text_arg(value: str | None, file_path: str | None) -> str:
    if file_path:
        return Path(file_path).read_text(encoding="utf-8")
    return value or ""


def _parse_json_arg(raw: str, flag_name: str, expected_type: type | None = None) -> object:
    try:
        val = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(
            json.dumps(
                {
                    "error": f"参数 {flag_name} 不是合法的 JSON（位置第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）",
                    "hint": "PowerShell 下建议使用 --stat / --mood / -c 等免 JSON 短参数，或通过 --stdin-json 传入。",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        sys.exit(2)
    if expected_type is not None and not isinstance(val, expected_type):
        print(
            json.dumps(
                {"error": f"参数 {flag_name} 需要 {expected_type.__name__} 类型的 JSON，实际为 {type(val).__name__}"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        sys.exit(2)
    return val


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    store = TavernStore(ROOT)

    # Shared --conv parent parser so --conv works both before or after the subcommand
    conv_parent = argparse.ArgumentParser(add_help=False)
    conv_parent.add_argument(
        "--conv",
        dest="conv_id",
        default=None,
        help="Antigravity conversation ID for strict per-conversation session isolation",
    )

    parser = argparse.ArgumentParser(
        prog="tavern.py",
        description="AGY-Tavern Local RP Engine",
        parents=[conv_parent],
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # status / list / exit
    sub.add_parser("status", parents=[conv_parent], help="Show current tavern status for this conversation")
    sub.add_parser("list", parents=[conv_parent], help="List characters, lorebooks, personas, presets, and sessions")
    sub.add_parser("exit", parents=[conv_parent], help="Exit tavern RP mode for this conversation only")

    # import
    p_imp_c = sub.add_parser("import-card", parents=[conv_parent], help="Import SillyTavern V2/V3 PNG or JSON card")
    p_imp_c.add_argument("path")
    p_imp_c.add_argument("--id", dest="card_id", default=None)

    p_imp_l = sub.add_parser("import-lore", parents=[conv_parent], help="Import SillyTavern World Info JSON")
    p_imp_l.add_argument("path")
    p_imp_l.add_argument("--id", dest="book_id", default=None)

    # start / resume
    p_start = sub.add_parser("start", parents=[conv_parent], help="Start a new RP session bound to this conversation")
    p_start.add_argument("char_id", nargs="?", default=None)
    p_start.add_argument("--scenario", default=None, help="Launch directly from a Scenario ID (auto-binds cast/lore/chapters)")
    p_start.add_argument("--act", dest="start_act", default=None, help="Optional starting chapter/act ID (e.g. ep00, ep06, ep10)")
    p_start.add_argument("--greeting", type=int, default=0, help="0=first_mes, 1+=alternate_greetings")
    p_start.add_argument("--opening", default=None, help="Custom Floor 0 opening scene text")
    p_start.add_argument("--time", dest="custom_time", default=None, help="Custom initial scene time")
    p_start.add_argument("--location", dest="custom_location", default=None, help="Custom initial scene location")
    p_start.add_argument("--save-greeting", action="store_true", help="Also save custom opening into character's alternate_greetings")
    p_start.add_argument("--lore", nargs="*", default=[], help="Extra lorebook IDs to attach")
    p_start.add_argument("--cast", nargs="*", default=[], help="Extra co-starring character IDs for group chat")
    p_start.add_argument("--persona", default=None)
    p_start.add_argument("--preset", default=None)
    p_start.add_argument("--session-id", default=None)

    p_res = sub.add_parser("resume", parents=[conv_parent], help="Resume an existing session in this conversation")
    p_res.add_argument("session_id")

    # turn-prep / turn-commit / render-hud / recall
    p_prep = sub.add_parser("turn-prep", parents=[conv_parent], help="Scan World Info, recall older memories & optionally roll dice in 1 step")
    p_prep.add_argument("--user", dest="user_text", default=None)
    p_prep.add_argument("--user-file", default=None)
    p_prep.add_argument("--recent", type=int, default=10)
    p_prep.add_argument("--delta", action="store_true", help="Token-saving incremental brief (omit repeated card/history)")
    p_prep.add_argument("--roll-stat", default=None, help="Optional: roll a d100 attribute check in the same command (auto-cached for commit)")
    p_prep.add_argument("--roll-dc", type=int, default=45, help="Difficulty for merged --roll-stat check (default 45: Easy 30 / Normal 45 / Hard 60 / Extreme 75)")
    p_prep.add_argument("--roll-action", default=None, help="Short label for merged dice check action")
    p_prep.add_argument("--json", action="store_true", dest="as_json")

    p_com = sub.add_parser("turn-commit", parents=[conv_parent], help="Commit turn, update state & sync Web UI / World Tree")
    p_com.add_argument("--user", dest="user_text", default=None)
    p_com.add_argument("--user-file", default=None)
    p_com.add_argument("--reply", dest="reply_text", default=None)
    p_com.add_argument("--reply-file", default=None)
    p_com.add_argument("--brief", dest="brief_text", default=None, help="Fast-Play Mode: concise 1-2 sentence plot recap (avoids duplicating full prose)")
    p_com.add_argument("--state", default=None, help="JSON string of state patch")
    p_com.add_argument("--mood", default=None, help="Shorthand: update state.mood")
    p_com.add_argument("--aff", type=int, default=None, help="Shorthand: single-card affection_delta integer")
    p_com.add_argument("--char-aff", action="append", default=[], help="Per-character affection update: '角色名:+3' or '角色名:-2' or '角色名:80' (repeatable)")
    p_com.add_argument("--loc", default=None, help="Shorthand: update state.location")
    p_com.add_argument("--time", dest="state_time", default=None, help="Shorthand: update state.time")
    p_com.add_argument("--outfit", default=None, help="Shorthand: update state.outfit")
    p_com.add_argument("--thought", default=None, help="Shorthand: update state.inner_thought")
    p_com.add_argument("--stat", action="append", default=[], help="Shorthand: update state.custom key=value (repeatable, zero JSON quoting! e.g. --stat '余额=3662元')")
    p_com.add_argument("--add-item", action="append", default=[], help="Shorthand: add item(s) to inventory")
    p_com.add_argument("--rm-item", action="append", default=[], help="Shorthand: remove item(s) from inventory")
    p_com.add_argument("--summary", default=None, help="Updated long-term memory summary")
    p_com.add_argument("--fact", action="append", default=[], help="Append fact (plain text or JSON with importance/pinned/aliases)")
    p_com.add_argument("--entity", action="append", default=[], help="Upsert dynamic entity card JSON (name, kind, aliases, summary, attitude, status)")
    p_com.add_argument("--chapter", default=None, help="Record a chapter milestone recap")
    p_com.add_argument("-c", "--choice", action="append", default=[], help="Shorthand: add a next-turn choice (repeatable, zero JSON escaping)")
    p_com.add_argument("--choices", default=None, help="JSON array of next-turn choices (e.g. '[\"A. ...\",\"B. ...\"]')")
    p_com.add_argument("--check-json", default=None, help="JSON object of dice check outcome for this turn (auto-consumed if rolled via prep/roll)")
    p_com.add_argument("--use-preroll", action="store_true", help="Zero-latency dice: consume session's pre-rolled next_raw_d100 right inside turn-commit")
    p_com.add_argument("--roll-stat", default=None, help="Stat name when using --use-preroll (default: 综合)")
    p_com.add_argument("--roll-dc", type=int, default=45, help="DC when using --use-preroll (Easy 30 / Normal 45 / Hard 60 / Extreme 75)")
    p_com.add_argument("--roll-action", default=None, help="Short action label when using --use-preroll")
    p_com.add_argument("--title", dest="node_title", default=None, help="Short node title shown on the World Tree")
    p_com.add_argument("--npc", action="append", default=[], help="Auto-discover/update Character-tier NPC: '姓名|身份|外貌性格|态度|动向|战斗信息|经历事件'")
    p_com.add_argument("--rm-npc", action="append", default=[], help="Auto-remove a dead or permanently departed NPC from Codex by name/alias/id (repeatable)")
    p_com.add_argument("--companion", action="append", default=[], help="Promote/update Companion-tier ally: '姓名|羁绊定位|对主角看法|随身物品|经历事件|战斗信息'")
    p_com.add_argument("--marry", action="append", default=[], help="Marry a high-affection companion: '伙伴姓名|誓约备注'")
    p_com.add_argument("--child", action="append", default=[], help="Record/update offspring: '子嗣名|伴侣名|种族外貌性格|年龄阶段|血脉天赋|随身信物|成长事件'")
    p_com.add_argument("--player-ability", action="append", default=[], help="Add/update player ability: '能力名|等级|描述'")
    p_com.add_argument("--player-info", action="append", default=[], help="Update player basic field: 'faction=罗德岛' or 'status=轻伤'")
    p_com.add_argument("--act-next", action="store_true", help="Mark current Scenario Act done & advance to next Act")
    p_com.add_argument("--act-done", default=None, help="Mark specific Scenario Act ID done (e.g. act1)")
    p_com.add_argument("--clock-delta", type=int, default=None, help="Adjust Scenario world clock (e.g. -2 for 2 hours elapsed)")
    p_com.add_argument("--swipe", action="store_true", help="Store reply as alternate swipe on current floor")
    p_com.add_argument("--stdin-json", action="store_true", help="Read structured turn-commit payload from UTF-8 stdin (immune to PowerShell quoting)")
    p_com.add_argument("--hud-out", default=None, help="Write standalone inline HTML HUD to this path")
    p_com.add_argument("--verbose", action="store_true", help="Print full state JSON instead of compact token-saving confirmation")

    p_hud = sub.add_parser("render-hud", parents=[conv_parent], help="Render current floor HTML HUD")
    p_hud.add_argument("--out", default=None)

    p_rec = sub.add_parser("recall", parents=[conv_parent], help="Search full local history via alias-aware BM25 Memory Recall")
    p_rec.add_argument("query")
    p_rec.add_argument("--top", type=int, default=5)

    p_ent = sub.add_parser("entity-upsert", parents=[conv_parent], help="Create or update a dynamic NPC/item/place entity card")
    p_ent.add_argument("--json", dest="entity_json", required=True, help="Entity JSON object")

    sub.add_parser("entities", parents=[conv_parent], help="List all dynamic entity cards in active session")

    # Author's Note / Preset / Lore attach
    p_an = sub.add_parser("an", parents=[conv_parent], help="Set or clear Author's Note")
    p_an.add_argument("text", nargs="?", default="")
    p_an.add_argument("--clear", action="store_true", help="Clear Author's Note")
    p_an.add_argument("--depth", type=int, default=2)

    # Directives (Global & World Rules Library)
    sub.add_parser("directive-list", parents=[conv_parent], help="List all global & world directives")
    p_dadd = sub.add_parser("directive-add", parents=[conv_parent], help="Add or update a global/world directive")
    p_dadd.add_argument("--id", dest="dir_id", default=None)
    p_dadd.add_argument("--title", required=True)
    p_dadd.add_argument("--content", required=True)
    p_dadd.add_argument("--scope", choices=["global", "world"], default="global")
    p_dadd.add_argument("--target", default="", help="World/character/scenario ID when scope=world")
    p_dadd.add_argument("--category", default="文风")
    p_dadd.add_argument("--order", type=int, default=100)
    p_dadd.add_argument("--disabled", action="store_true")

    p_dtog = sub.add_parser("directive-toggle", parents=[conv_parent], help="Toggle or set a directive enabled/disabled")
    p_dtog.add_argument("dir_id")
    p_dtog.add_argument("--on", action="store_true")
    p_dtog.add_argument("--off", action="store_true")

    p_ddel = sub.add_parser("directive-del", parents=[conv_parent], help="Delete a directive by ID")
    p_ddel.add_argument("dir_id")

    p_pr = sub.add_parser("set-preset", parents=[conv_parent], help="Switch writing style preset")
    p_pr.add_argument("preset_id")

    p_al = sub.add_parser("attach-lore", parents=[conv_parent], help="Attach standalone lorebook ID")
    p_al.add_argument("book_id")

    # SL / Branch / Rewind / Swipe
    p_save = sub.add_parser("save", parents=[conv_parent], help="Save current state & floor to a named SL slot")
    p_save.add_argument("slot")
    p_save.add_argument("--note", default="")

    p_load = sub.add_parser("load", parents=[conv_parent], help="Load a named SL save slot")
    p_load.add_argument("slot")

    p_rw = sub.add_parser("rewind", parents=[conv_parent], help="Rewind active branch to a specific floor")
    p_rw.add_argument("floor", type=int)

    p_br = sub.add_parser("branch", parents=[conv_parent], help="Fork a new timeline branch")
    p_br.add_argument("name")
    p_br.add_argument("--from", dest="from_floor", type=int, default=None)

    p_co = sub.add_parser("checkout", parents=[conv_parent], help="Switch active timeline branch")
    p_co.add_argument("name")

    p_sw = sub.add_parser("swipe-select", parents=[conv_parent], help="Select a specific swipe index on current floor")
    p_sw.add_argument("index", type=int)

    p_ed = sub.add_parser("edit", parents=[conv_parent], help="Edit the text of any floor in-place")
    p_ed.add_argument("floor", type=int)
    p_ed.add_argument("--text", default=None)
    p_ed.add_argument("--text-file", default=None)

    p_ca = sub.add_parser("cast-add", parents=[conv_parent], help="Invite another Character Card into the current group RP")
    p_ca.add_argument("char_id")

    p_cr = sub.add_parser("cast-remove", parents=[conv_parent], help="Remove a co-starring Character Card from group RP")
    p_cr.add_argument("char_id")

    p_roll = sub.add_parser("roll", parents=[conv_parent], help="Roll a true d100 attribute check (Omnimundia/TRPG style)")
    p_roll.add_argument("--action", default="自由行动")
    p_roll.add_argument("--stat", default="综合")
    p_roll.add_argument("--dc", type=int, default=45)

    p_dice = sub.add_parser("dice", parents=[conv_parent], help="Toggle or inspect d100 dice check mode (default OFF)")
    p_dice.add_argument("mode", choices=["on", "off", "status"])

    p_jump = sub.add_parser("jump", parents=[conv_parent], help="Jump active branch to any World Tree node ID")
    p_jump.add_argument("node_id")

    p_hist = sub.add_parser("history", parents=[conv_parent], help="Print current branch dialogue history")
    p_hist.add_argument("--last", type=int, default=20)

    sub.add_parser("novel-list", parents=[conv_parent], help="List imported TXT novels in Novel Workshop")

    p_nmark = sub.add_parser("novel-mark-distilled", parents=[conv_parent], help="Mark chapter range of an imported novel as distilled")
    p_nmark.add_argument("novel_id")
    p_nmark.add_argument("--range", dest="range_str", required=True, help="Chapter range e.g. 1-20")
    p_nmark.add_argument("--world", dest="world_id", default=None)
    p_nmark.add_argument("--scenario", dest="scenario_id", default=None)
    p_nmark.add_argument("--lore", dest="lore_id", default=None)

    p_av = sub.add_parser("set-avatar", parents=[conv_parent], help="Bind a local PNG/JPG image as avatar for a character, codex entity, or persona")
    p_av.add_argument("--type", dest="target_type", choices=["character", "entity", "persona"], required=True)
    p_av.add_argument("--id", dest="target_id", required=True)
    p_av.add_argument("--file", dest="file_path", required=True)
    p_av.add_argument("--session", dest="session_id", default=None, help="Session ID (used when --type entity)")

    p_exp = sub.add_parser("export-book", parents=[conv_parent], help="Export active branch to offline HTML ebook or Markdown (auto-recovers Antigravity fast-play full prose)")
    p_exp.add_argument("--format", dest="fmt", choices=["html", "md"], default="html")
    p_exp.add_argument("--session", dest="session_id", default=None)
    p_exp.add_argument("--out", dest="out_path", default=None, help="Output file path (defaults to current directory)")
    p_exp.add_argument("--no-recover", action="store_true", help="Do not recover full prose from Antigravity transcript logs")
    p_exp.add_argument("--no-player", action="store_true", help="Omit player action cards for pure novel prose")

    args = parser.parse_args()
    cid = args.conv_id

    if args.cmd == "status":
        cfg = store.get_config()
        binding = store.get_binding(cid) if cid else {
            "tavern_mode": cfg.get("tavern_mode", False),
            "session_id": cfg.get("active_session"),
        }
        out: dict[str, object] = {
            "conv_id": cid or "(global)",
            "tavern_mode": binding.get("tavern_mode", False),
            "session_id": binding.get("session_id"),
            "all_bindings": cfg.get("bindings", {}),
        }
        if binding.get("session_id"):
            try:
                sess = store.get_session(session_id=binding["session_id"])
                head = store.current_head(sess)
                out["session"] = {
                    "id": sess["id"],
                    "character_id": sess["character_id"],
                    "persona_id": sess["persona_id"],
                    "preset_id": sess["preset_id"],
                    "lorebook_ids": sess["lorebook_ids"],
                    "active_branch": sess["active_branch"],
                    "branches": {
                        b: sess["nodes"][nid]["floor"]
                        for b, nid in sess["branches"].items()
                    },
                    "current_floor": head["floor"],
                    "dice_enabled": bool(sess.get("dice_enabled", False)),
                    "next_raw_d100": sess.get("next_raw_d100") if sess.get("dice_enabled") else None,
                    "state": head["state"],
                    "author_note": sess.get("author_note", ""),
                    "saves": list(sess.get("saves", {}).keys()),
                }
            except Exception as exc:
                out["session_error"] = str(exc)
        _print_json(out)

    elif args.cmd == "list":
        _print_json(
            {
                "scenarios": store.list_items(store.scenarios_dir),
                "characters": store.list_items(store.chars_dir),
                "lorebooks": store.list_items(store.lore_dir),
                "personas": store.list_items(store.personas_dir),
                "presets": store.list_items(store.presets_dir),
                "sessions": [p.stem for p in sorted(store.sessions_dir.glob("*.json"))],
            }
        )

    elif args.cmd == "exit":
        if cid:
            cur = store.get_binding(cid)
            store.set_binding(conv_id=cid, session_id=cur.get("session_id"), tavern_mode=False)
            _print_json({"conv_id": cid, "tavern_mode": False, "message": "Exited tavern mode for this conversation only."})
        else:
            store.set_binding(conv_id=None, session_id=None, tavern_mode=False)
            _print_json({"tavern_mode": False, "message": "Exited tavern mode. All saves preserved."})

    elif args.cmd == "import-card":
        card = store.import_character(Path(args.path), card_id=args.card_id)
        _print_json(
            {
                "imported": card["id"],
                "name": card["name"],
                "alternate_greetings": len(card.get("alternate_greetings", [])),
                "has_character_book": bool(card.get("character_book")),
            }
        )

    elif args.cmd == "import-lore":
        book = store.import_lorebook(Path(args.path), book_id=args.book_id)
        _print_json({"imported": book["id"], "name": book["name"], "entries": len(book["entries"])})

    elif args.cmd == "start":
        sess = store.start_session(
            char_id=args.char_id,
            greeting_index=args.greeting,
            custom_opening=args.opening,
            custom_time=args.custom_time,
            custom_location=args.custom_location,
            save_as_greeting=args.save_greeting,
            lorebook_ids=args.lore,
            cast_ids=args.cast,
            persona_id=args.persona,
            preset_id=args.preset,
            scenario_id=args.scenario,
            start_act=args.start_act,
            session_id=args.session_id,
            conv_id=cid,
        )
        head = store.current_head(sess)
        _print_json(
            {
                "conv_id": cid,
                "session_id": sess["id"],
                "scenario_id": sess.get("scenario_id"),
                "character_id": sess["character_id"],
                "cast_ids": sess.get("cast_ids", [sess["character_id"]]),
                "branch": sess["active_branch"],
                "floor": head["floor"],
                "opening": store.node_text(head),
                "choices": head.get("choices", []),
                "state": head["state"],
            }
        )

    elif args.cmd == "resume":
        sess = store.get_session(session_id=args.session_id)
        if cid:
            sess["bound_conv_id"] = cid
            store.save_session(sess)
        store.set_binding(conv_id=cid, session_id=sess["id"], tavern_mode=True, reset_turns=True)
        head = store.current_head(sess)
        _print_json(
            {
                "conv_id": cid,
                "resumed": sess["id"],
                "branch": sess["active_branch"],
                "floor": head["floor"],
                "last_message": store.node_text(head),
                "state": head["state"],
                "memory_summary": sess.get("memory_summary", ""),
                "key_facts": sess.get("key_facts", []),
            }
        )

    elif args.cmd == "turn-prep":
        utext = _read_text_arg(args.user_text, args.user_file)
        if not args.delta and cid:
            store.reset_conv_turns(cid)
        prep = store.prepare_turn(utext, conv_id=cid, recent_turns=args.recent)
        if args.roll_stat:
            chk = store.perform_check(
                action=args.roll_action or (utext[:32] if utext else "自由行动"),
                stat_name=args.roll_stat,
                difficulty=args.roll_dc,
                conv_id=cid,
                save_pending=True,
            )
            prep["dice_check"] = chk
        if args.as_json:
            _print_json(prep)
        else:
            print(format_turn_brief(prep, delta=args.delta))

    elif args.cmd == "turn-commit":
        in_payload: dict[str, object] = {}
        if args.stdin_json:
            raw_in = sys.stdin.read().strip()
            if raw_in:
                in_payload = _parse_json_arg(raw_in, "--stdin-json", dict)  # type: ignore[assignment]

        utext = str(in_payload.get("user") or "") or _read_text_arg(args.user_text, args.user_file)
        summary_only = False
        if in_payload.get("reply"):
            rtext = str(in_payload["reply"])
        elif in_payload.get("brief"):
            rtext = str(in_payload["brief"]).strip()
            summary_only = True
        elif args.reply_text or args.reply_file:
            rtext = _read_text_arg(args.reply_text, args.reply_file)
        elif args.brief_text:
            rtext = args.brief_text.strip()
            summary_only = True
        else:
            rtext = ""
            summary_only = True

        patch: dict[str, object] = dict(in_payload.get("state") or {}) if isinstance(in_payload.get("state"), dict) else {}
        if args.state:
            patch.update(_parse_json_arg(args.state, "--state", dict))  # type: ignore[arg-type]
        if args.mood is not None:
            patch["mood"] = args.mood
        if args.aff is not None:
            patch["affection_delta"] = args.aff
        if args.loc is not None:
            patch["location"] = args.loc
        if args.state_time is not None:
            patch["time"] = args.state_time
        if args.outfit is not None:
            patch["outfit"] = args.outfit
        if args.thought is not None:
            patch["inner_thought"] = args.thought
        if args.stat:
            custom_map = dict(patch.get("custom") or {}) if isinstance(patch.get("custom"), dict) else {}
            for raw_st in args.stat:
                s = str(raw_st).strip()
                if "=" in s:
                    k, v = s.split("=", 1)
                elif "：" in s:
                    k, v = s.split("：", 1)
                elif ":" in s:
                    k, v = s.split(":", 1)
                else:
                    continue
                k, v = k.strip(), v.strip()
                if k:
                    custom_map[k] = v
            if custom_map:
                patch["custom"] = custom_map
        if args.add_item:
            prev_add = patch.get("inventory_add") or []
            if isinstance(prev_add, str):
                prev_add = [prev_add]
            patch["inventory_add"] = list(prev_add) + list(args.add_item)
        if args.rm_item:
            prev_rm = patch.get("inventory_remove") or []
            if isinstance(prev_rm, str):
                prev_rm = [prev_rm]
            patch["inventory_remove"] = list(prev_rm) + list(args.rm_item)

        parsed_facts = []
        for f_raw in args.fact or []:
            s = f_raw.strip()
            if s.startswith("{"):
                try:
                    parsed_facts.append(json.loads(s))
                    continue
                except json.JSONDecodeError:
                    pass
            parsed_facts.append(s)
        parsed_entities = [_parse_json_arg(e, "--entity", dict) for e in (args.entity or [])]
        if isinstance(in_payload.get("entities"), list):
            parsed_entities.extend(in_payload["entities"])
        parsed_choices = list(in_payload.get("choices") or []) + list(args.choice or [])
        if args.choices:
            parsed_choices.extend(_parse_json_arg(args.choices, "--choices", list))  # type: ignore[arg-type]
        parsed_check = in_payload.get("check") or (_parse_json_arg(args.check_json, "--check-json", dict) if args.check_json else None)
        preroll_spec = in_payload.get("preroll") if isinstance(in_payload.get("preroll"), dict) else None
        if not preroll_spec and args.use_preroll:
            preroll_spec = {
                "action": args.roll_action or (utext[:24] if utext else "自由行动"),
                "stat": args.roll_stat or "综合",
                "dc": args.roll_dc,
            }
        npcs_all = list(in_payload.get("npcs") or []) + list(args.npc or [])
        rm_npcs_all = list(in_payload.get("remove_npcs") or []) + list(args.rm_npc or [])
        comps_all = list(in_payload.get("companions") or []) + list(args.companion or [])
        marry_all = list(in_payload.get("marry") or []) + list(args.marry or [])
        kids_all = list(in_payload.get("children") or []) + list(args.child or [])
        caff_all = list(in_payload.get("char_aff") or []) + list(args.char_aff or [])
        pab_all = list(in_payload.get("player_abilities") or []) + list(args.player_ability or [])
        pinf_all = list(in_payload.get("player_info") or []) + list(args.player_info or [])
        res = store.commit_turn(
            user_input=utext,
            assistant_reply=rtext,
            state_patch=patch or None,
            summary_update=args.summary or in_payload.get("summary"),
            facts_add=parsed_facts or None,
            entities_upsert=parsed_entities or None,
            chapter_note=args.chapter or in_payload.get("chapter"),
            choices=parsed_choices or None,
            check_result=parsed_check,
            preroll_check=preroll_spec,
            node_title=args.node_title or in_payload.get("title"),
            npcs_spec=npcs_all or None,
            remove_npcs=rm_npcs_all or None,
            companions_spec=comps_all or None,
            marry_spec=marry_all or None,
            children_spec=kids_all or None,
            char_aff_spec=caff_all or None,
            player_abilities=pab_all or None,
            player_info=pinf_all or None,
            act_next=bool(args.act_next or in_payload.get("act_next")),
            act_done=args.act_done or in_payload.get("act_done"),
            clock_delta=args.clock_delta if args.clock_delta is not None else in_payload.get("clock_delta"),
            conv_id=cid,
            as_swipe=args.swipe,
            summary_only=summary_only,
        )
        if args.hud_out:
            sess = store.get_session(conv_id=cid)
            char = store.get_character(sess["character_id"])
            hud = build_hud_html(
                char_name=char["name"],
                branch=res["branch"],
                floor=res["floor"],
                state=res["state"],
                affection_delta=res["affection_delta"],
                triggered_lore=res["triggered_lore"],
                swipe_index=res["swipe_index"],
                swipe_count=res["swipe_count"],
            )
            Path(args.hud_out).write_text(hud, encoding="utf-8")
            res["hud_written"] = args.hud_out
        if args.verbose:
            _print_json(res)
        else:
            print(json.dumps(_slim_commit_output(res), ensure_ascii=False, separators=(",", ":")))

    elif args.cmd == "recall":
        _print_json(store.search_memory(args.query, conv_id=cid, top_k=args.top))

    elif args.cmd == "entity-upsert":
        _print_json(store.upsert_entity(_parse_json_arg(args.entity_json, "--json", dict), conv_id=cid))  # type: ignore[arg-type]

    elif args.cmd == "entities":
        sess = store.get_session(conv_id=cid)
        _print_json(list((sess.get("entities") or {}).values()))

    elif args.cmd == "render-hud":
        sess = store.get_session(conv_id=cid)
        char = store.get_character(sess["character_id"])
        head = store.current_head(sess)
        hud = build_hud_html(
            char_name=char["name"],
            branch=sess["active_branch"],
            floor=head["floor"],
            state=head["state"],
            triggered_lore=head.get("triggered_lore", []),
            swipe_index=head.get("active_swipe", 0),
            swipe_count=len(head.get("swipes", [""])),
        )
        if args.out:
            Path(args.out).write_text(hud, encoding="utf-8")
            _print_json({"hud_written": args.out})
        else:
            print(hud)

    elif args.cmd == "an":
        sess = store.get_session(conv_id=cid)
        sess["author_note"] = "" if (args.clear or args.text == "--clear") else args.text
        sess["author_note_depth"] = args.depth
        store.save_session(sess)
        _print_json({"author_note": sess["author_note"], "depth": sess["author_note_depth"]})

    elif args.cmd == "set-preset":
        sess = store.get_session(conv_id=cid)
        store.get_preset(args.preset_id)
        sess["preset_id"] = args.preset_id
        store.save_session(sess)
        _print_json({"preset_id": args.preset_id})

    elif args.cmd == "attach-lore":
        sess = store.get_session(conv_id=cid)
        store.get_lorebook(args.book_id)
        if args.book_id not in sess["lorebook_ids"]:
            sess["lorebook_ids"].append(args.book_id)
            store.save_session(sess)
        _print_json({"lorebook_ids": sess["lorebook_ids"]})

    elif args.cmd == "save":
        _print_json(store.save_slot(args.slot, note=args.note, conv_id=cid))

    elif args.cmd == "load":
        _print_json(store.load_slot(args.slot, conv_id=cid))

    elif args.cmd == "rewind":
        _print_json(store.rewind(args.floor, conv_id=cid))

    elif args.cmd == "branch":
        _print_json(store.create_branch(args.name, from_floor=args.from_floor, conv_id=cid))

    elif args.cmd == "checkout":
        _print_json(store.checkout_branch(args.name, conv_id=cid))

    elif args.cmd == "swipe-select":
        _print_json(store.select_swipe(args.index, conv_id=cid))

    elif args.cmd == "edit":
        new_txt = _read_text_arg(args.text, args.text_file)
        _print_json(store.edit_floor(args.floor, new_txt, conv_id=cid))

    elif args.cmd == "cast-add":
        _print_json({"cast_ids": store.add_cast_member(args.char_id, conv_id=cid)})

    elif args.cmd == "cast-remove":
        _print_json({"cast_ids": store.remove_cast_member(args.char_id, conv_id=cid)})

    elif args.cmd == "roll":
        _print_json(store.perform_check(action=args.action, stat_name=args.stat, difficulty=args.dc, conv_id=cid))

    elif args.cmd == "dice":
        if args.mode == "status":
            sess = store.get_session(conv_id=cid)
            _print_json({"session_id": sess["id"], "dice_enabled": bool(sess.get("dice_enabled", False))})
        else:
            _print_json(store.set_dice_enabled(args.mode == "on", conv_id=cid))

    elif args.cmd == "jump":
        _print_json(store.jump_to_node(args.node_id, conv_id=cid))

    elif args.cmd == "history":
        sess = store.get_session(conv_id=cid)
        char = store.get_character(sess["character_id"])
        persona = store.get_persona(sess["persona_id"])
        chain = store.get_branch_chain(sess)[-args.last :]
        for n in chain:
            spk = char["name"] if n["role"] == "assistant" else persona["name"]
            print(f"[F{n['floor']}] {spk}: {store.node_text(n)}\n")

    elif args.cmd == "novel-list":
        nw = NovelWorkshop(ROOT)
        _print_json(nw.list_novels())

    elif args.cmd == "novel-mark-distilled":
        nw = NovelWorkshop(ROOT)
        _print_json(
            nw.mark_distilled(
                novel_id=args.novel_id,
                range_str=args.range_str,
                world_id=args.world_id,
                scenario_id=args.scenario_id,
                lorebook_id=args.lore_id,
            )
        )

    elif args.cmd == "directive-list":
        _print_json(store.list_directives())

    elif args.cmd == "directive-add":
        target = args.target
        if args.scope == "world" and not target:
            try:
                sess = store.get_session(conv_id=cid)
                target = sess.get("scenario_id") or sess.get("character_id") or ""
            except Exception:
                target = ""
        rec = store.upsert_directive(
            title=args.title,
            content=args.content,
            scope=args.scope,
            target=target,
            category=args.category,
            enabled=not args.disabled,
            order=args.order,
            dir_id=args.dir_id,
        )
        _print_json(rec)

    elif args.cmd == "directive-toggle":
        en = True if args.on else (False if args.off else None)
        _print_json(store.toggle_directive(args.dir_id, enabled=en))

    elif args.cmd == "directive-del":
        _print_json({"ok": store.delete_directive(args.dir_id), "id": args.dir_id})

    elif args.cmd == "set-avatar":
        sid = args.session_id
        if args.target_type == "entity" and not sid:
            try:
                sid = store.get_session(conv_id=cid)["id"]
            except Exception:
                sid = None
        res = save_avatar_from_file(
            store,
            target_type=args.target_type,
            target_id=args.target_id,
            file_path=args.file_path,
            session_id=sid,
        )
        _print_json({"ok": True, **res})

    elif args.cmd == "export-book":
        sid = args.session_id or store.get_session(conv_id=cid)["id"]
        recover_agy = not args.no_recover
        include_player = not args.no_player
        if args.fmt == "md":
            fname, content = export_session_markdown(
                store,
                session_id=sid,
                recover_antigravity=recover_agy,
                include_player_turns=include_player,
            )
        else:
            fname, content = export_session_html(
                store,
                session_id=sid,
                recover_antigravity=recover_agy,
                include_player_turns=include_player,
            )
        out_p = Path(args.out_path) if args.out_path else Path(fname)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(content, encoding="utf-8")
        info = inspect_session_export(store, session_id=sid)
        _print_json({"ok": True, "file": str(out_p.resolve()), "bytes": len(content.encode("utf-8")), **info})


if __name__ == "__main__":
    main()
