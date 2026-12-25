"""World-book / character-card / preset / persona / directive HTTP routes."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import ParseResult, parse_qs

from core.lore_manager import (
    analyze_lorebook_conflicts,
    batch_toggle_lorebook,
    create_lorebook,
    extract_embedded_character_book,
    get_lore_manager_overview,
    rename_lorebook,
    search_lore_entries,
    update_lore_entry,
)
from core.lorebook import evaluate_lorebooks
from core.llm_api import LLMApiManager
from core.models import normalize_character_card, safe_id_path, slugify
from core.time_sense import normalize_birthday
from core.updater import record_deleted_builtin, unrecord_deleted_builtin
from core.worldline import (
    delete_worldline_entry,
    delete_worldline_memoir,
    export_worldline_overlay,
    import_worldline_overlay,
    list_worldline_snapshots,
    load_pending_diffs,
    load_worldline_overlay,
    propose_worldline_diffs_llm,
    resolve_pending_diff,
    rollback_worldline_snapshot,
    upsert_worldline_entry,
    upsert_worldline_memoir,
)
from core.codex_schema import (
    BUILTIN_CODEX_TEMPLATES,
    load_codex_templates_config,
    normalize_codex_template,
    resolve_active_codex_template,
    save_codex_templates_config,
)


def _resolve_worldline_target(
    store: Any,
    session_id: Any = None,
    branch_id: Any = None,
) -> tuple[str, str, dict[str, Any]]:
    sid = str(session_id or "").strip() or None
    session = store.get_session(session_id=sid)
    resolved_sid = str(session.get("id") or "")
    resolved_branch = str(branch_id or "").strip() or str(session.get("active_branch") or "main")
    return resolved_sid, resolved_branch, session


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    store = handler.store

    if path == "/api/character/get":
        qs = parse_qs(parsed.query)
        cid = str((qs.get("id") or [""])[0]).strip()
        if not cid:
            raise ValueError("缺少角色卡 id")
        card = handler.store.get_character(cid)
        handler._send_json({"ok": True, "character": card})
        return True
    if path == "/api/codex/templates":
        qs = parse_qs(parsed.query)
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        if not sid:
            try:
                sid = store.resolve_session_id()
            except Exception:
                sid = None
        cfg_tpl = load_codex_templates_config(store.root)
        active_tpl = resolve_active_codex_template(store.root, sid)
        has_override = bool(sid and isinstance(cfg_tpl.get("session_overrides"), dict) and sid in cfg_tpl["session_overrides"])
        handler._send_json(
            {
                "ok": True,
                "active_template": active_tpl,
                "has_session_override": has_override,
                "session_id": sid or "",
                "config": cfg_tpl,
                "presets": list(BUILTIN_CODEX_TEMPLATES.values()),
            }
        )
        return True

    if path == "/api/worldline/state":
        qs = parse_qs(parsed.query)
        sid_in = str((qs.get("session_id") or [""])[0]).strip() or None
        bid_in = str((qs.get("branch_id") or [""])[0]).strip() or None
        sid, branch_id, _ = _resolve_worldline_target(store, sid_in, bid_in)
        handler._send_json(
            {
                "ok": True,
                "session_id": sid,
                "branch_id": branch_id,
                "overlay": load_worldline_overlay(store, sid, branch_id),
                "pending_diffs": load_pending_diffs(store, sid, branch_id),
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/export":
        qs = parse_qs(parsed.query)
        sid_in = str((qs.get("session_id") or [""])[0]).strip() or None
        bid_in = str((qs.get("branch_id") or [""])[0]).strip() or None
        sid, branch_id, _ = _resolve_worldline_target(store, sid_in, bid_in)
        handler._send_json(
            {
                "ok": True,
                "export_data": export_worldline_overlay(store, sid, branch_id),
            }
        )
        return True
    # ---- v0.5.0 Lorebook Manager, Scenario/Tree & External Engine GET Routes ----
    if path == "/api/lorebook/manager/overview":
        qs = parse_qs(parsed.query)
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        handler._send_json(get_lore_manager_overview(handler.store, session_id=sid))
        return True
    if path == "/api/lorebook/search":
        qs = parse_qs(parsed.query)
        q = str((qs.get("q") or qs.get("query") or [""])[0])
        bid = str((qs.get("book_id") or [""])[0]).strip() or None
        en_only = str((qs.get("enabled_only") or [""])[0]).strip().lower() in ("1", "true", "yes")
        handler._send_json(search_lore_entries(handler.store, query=q, book_id=bid, enabled_only=en_only))
        return True
    if path == "/api/lorebook/conflicts":
        qs = parse_qs(parsed.query)
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        inc_emb = str((qs.get("include_embedded") or ["1"])[0]).strip().lower() not in ("0", "false", "no")
        bids = [str(x).strip() for x in (qs.get("book_id") or []) if str(x).strip()] or None
        handler._send_json(
            analyze_lorebook_conflicts(
                handler.store,
                book_ids=bids,
                include_embedded=inc_emb,
                session_id=sid,
            )
        )
        return True

    return False


def handle_raw_post(handler: Any, path: str, parsed: ParseResult, ctype: str) -> bool:
    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    store = handler.store

    if path == "/api/character/save":
        raw_payload = dict(body or {})
        cid_in = str(raw_payload.get("id") or "").strip() or None
        if cid_in:
            try:
                existing_card = store.get_character(cid_in)
                for keep_key in (
                    "character_book",
                    "regex_scripts",
                    "initial_state",
                    "codex_schema",
                    "initial_choices",
                    "era_sanitized",
                    "genre",
                ):
                    if keep_key not in raw_payload and keep_key in existing_card:
                        raw_payload[keep_key] = existing_card[keep_key]
            except Exception:
                pass
        card = normalize_character_card(raw_payload, card_id=cid_in)
        with store._store_lock():
            out_path = safe_id_path(store.chars_dir, card["id"], ".json")
            store._write_json(out_path, card)
        unrecord_deleted_builtin(store.root, f"data/characters/{out_path.name}")
        handler._send_json({"ok": True, "id": card["id"], "card": {"id": card["id"], "name": card["name"]}})
        return True
    if path == "/api/character/delete":
        ok = store.delete_character(str(body["id"]))
        handler._send_json({"ok": ok})
        return True
    if path == "/api/lorebook/delete":
        ok = store.delete_lorebook(str(body["book_id"]))
        handler._send_json({"ok": ok})
        return True
    if path == "/api/lorebook/delete_entry":
        ok = store.delete_lore_entry(str(body["book_id"]), str(body["uid"]))
        handler._send_json({"ok": ok})
        return True
    if path == "/api/lorebook/batch_toggle":
        res = batch_toggle_lorebook(
            store,
            book_id=str(body["book_id"]),
            enabled=bool(body["enabled"]),
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/search":
        res = search_lore_entries(
            store,
            query=str(body.get("query") or body.get("q") or ""),
            book_id=body.get("book_id") or None,
            enabled_only=bool(body.get("enabled_only", False)),
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/conflicts":
        res = analyze_lorebook_conflicts(
            store,
            book_ids=body.get("book_ids") or None,
            include_embedded=bool(body.get("include_embedded", True)),
            session_id=body.get("session_id") or None,
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/extract_embedded":
        res = extract_embedded_character_book(
            store,
            char_id=str(body["char_id"]),
            new_book_id=body.get("new_book_id") or None,
            new_book_name=body.get("new_book_name") or None,
            disable_embedded=bool(body.get("disable_embedded", True)),
            clear_embedded=bool(body.get("clear_embedded", False)),
            mount_to_session=bool(body.get("mount_to_session", True)),
            session_id=body.get("session_id") or None,
        )
        handler._send_json(res)
        return True
    if path == "/api/preset/save":
        pr = store.save_preset(body)
        handler._send_json({"ok": True, "preset": pr})
        return True
    if path == "/api/preset/import_st":
        from core.models import parse_st_preset_json

        raw_json = body.get("raw")
        if isinstance(raw_json, str):
            raw_json = json.loads(raw_json)
        if not isinstance(raw_json, dict):
            handler._send_json({"error": "请上传合法的 SillyTavern 预设 JSON 文件"}, 400)
            return True
        fallback_name = str(body.get("filename") or "Imported ST Preset").strip()
        parsed_pr = parse_st_preset_json(raw_json, fallback_name=fallback_name)
        saved_pr = store.save_preset(parsed_pr)
        sampling_applied = False
        if bool(body.get("apply_sampling", False)) and isinstance(parsed_pr.get("sampling"), dict):
            mgr = LLMApiManager(store)
            try:
                cur_prof = mgr.get_active_profile()
                if cur_prof and cur_prof.get("id"):
                    upd_prof = dict(cur_prof)
                    for sk in ("temperature", "top_p", "min_p", "frequency_penalty", "presence_penalty"):
                        if sk in parsed_pr["sampling"]:
                            upd_prof[sk] = parsed_pr["sampling"][sk]
                    mgr.save_profile(upd_prof, activate=False)
                    sampling_applied = True
            except Exception:
                sampling_applied = False
        handler._send_json(
            {
                "ok": True,
                "preset": saved_pr,
                "sampling": parsed_pr.get("sampling") or {},
                "regex_count": len(parsed_pr.get("regex_scripts") or []),
                "sampling_applied": sampling_applied,
            }
        )
        return True
    if path == "/api/preset/delete":
        ok = store.delete_preset(str(body["id"]))
        handler._send_json({"ok": ok})
        return True
    if path == "/api/lorebook/toggle":
        book_id = str(body["book_id"])
        uid = str(body["uid"])
        enabled = bool(body["enabled"])
        with store._store_lock():
            book = store.get_lorebook(book_id)
            for e in book.get("entries", []):
                if str(e.get("uid")) == uid:
                    e["enabled"] = enabled
            store._write_json(safe_id_path(store.lore_dir, book_id, ".json"), book)
        handler._send_json({"ok": True})
        return True
    if path == "/api/config/lore_preload":
        scope = str(body.get("scope") or "global").strip().lower()
        raw_val = body.get("preload_all_lore")
        with store._store_lock():
            if scope == "session":
                cfg = store.get_config()
                if not cfg.get("active_session"):
                    raise ValueError("当前没有激活的存档，无法设置单存档覆写")
                s = store.get_session()
                if raw_val is None or raw_val == "" or raw_val == "inherit":
                    s.pop("preload_all_lore", None)
                    saved_val = None
                else:
                    saved_val = bool(raw_val)
                    s["preload_all_lore"] = saved_val
                store.save_session(s)
                handler._send_json({"ok": True, "scope": "session", "preload_all_lore": saved_val})
            else:
                cfg = store.get_config()
                saved_val = bool(raw_val)
                cfg["preload_all_lore"] = saved_val
                store.save_config(cfg)
                handler._send_json({"ok": True, "scope": "global", "preload_all_lore": saved_val})
        return True
    if path == "/api/config/lore_budget":
        raw_b = int(body.get("lore_budget_chars") or 12000)
        clamped_b = max(2000, min(40000, raw_b))
        with store._store_lock():
            cfg = store.get_config()
            cfg["lore_budget_chars"] = clamped_b
            store.save_config(cfg)
        handler._send_json({"ok": True, "lore_budget_chars": clamped_b})
        return True
    if path == "/api/lorebook/create":
        res = create_lorebook(
            store,
            name=str(body.get("name") or ""),
            description=str(body.get("description") or ""),
            mount_to_session=bool(body.get("mount_to_session", False)),
            session_id=str(body.get("session_id") or "").strip() or None,
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/rename":
        res = rename_lorebook(
            store,
            str(body.get("book_id") or ""),
            name=str(body.get("name") or ""),
            description=body.get("description") if "description" in body else None,
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/update_entry":
        res = update_lore_entry(
            store,
            str(body.get("book_id") or ""),
            str(body.get("uid") or ""),
            body,
        )
        handler._send_json(res)
        return True
    if path == "/api/lorebook/add_entry":
        book_id = str(body["book_id"])
        with store._store_lock():
            book = store.get_lorebook(book_id)
            entries = book.get("entries", [])
            new_uid = f"e{len(entries) + 1}_{slugify(body.get('comment', 'entry'))[:8]}"
            raw_entry = {
                "uid": new_uid,
                "comment": body.get("comment") or "新词条",
                "content": body.get("content") or "",
                "state_condition": str(body.get("state_condition") or "").strip(),
                "keys": body.get("keys") or [],
                "secondary_keys": body.get("secondary_keys") or [],
                "selective": bool(body.get("secondary_keys")),
                "selective_logic": body.get("selective_logic", "AND_ANY"),
                "constant": bool(body.get("constant", False)),
                "enabled": True,
                "order": int(body.get("order", 100)),
                "sticky": int(body.get("sticky", 0)),
                "cooldown": int(body.get("cooldown", 0)),
                "delay": int(body.get("delay", 0)),
                "probability": 100,
                "case_sensitive": False,
                "exclude_recursion": False,
                "prevent_recursion": bool(body.get("constant", False)),
            }
            entries.append(raw_entry)
            book["entries"] = entries
            store._write_json(safe_id_path(store.lore_dir, book_id, ".json"), book)
        handler._send_json({"ok": True, "entry": raw_entry})
        return True
    if path == "/api/lorebook/test":
        sample_text = str(body.get("text") or "")
        books = []
        for p in sorted(store.lore_dir.glob("*.json")):
            books.append(store._read_json(p))
        if store.get_config().get("active_session"):
            try:
                s = store.get_session()
                c = store.get_character(s["character_id"])
                if c.get("character_book"):
                    books.insert(0, c["character_book"])
            except Exception:
                pass
        hits, _ = evaluate_lorebooks(books, [sample_text], current_floor=1, scan_depth_override=1)
        handler._send_json(
            {
                "ok": True,
                "hits": [
                    {
                        "comment": h["comment"],
                        "book_id": h["book_id"],
                        "reason": h["trigger_reason"],
                        "order": h["order"],
                        "content": h["content"],
                    }
                    for h in hits
                ],
            }
        )
        return True
    if path == "/api/persona/save":
        pid = slugify(body.get("id") or body.get("name") or "default_user")
        tags = body.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        persona = {
            "id": pid,
            "name": str(body.get("name") or "旅人").strip(),
            "world": str(body.get("world") or "通用世界观").strip(),
            "birthday": normalize_birthday(body.get("birthday")),
            "description": str(body.get("description") or "").strip(),
            "default_lorebooks": list(body.get("default_lorebooks") or []),
            "default_preset": str(body.get("default_preset") or "galgame_sweet").strip(),
            "tags": tags,
        }
        with store._store_lock():
            out_path = safe_id_path(store.personas_dir, pid, ".json")
            store._write_json(out_path, persona)
            if body.get("activate", True):
                cfg = store.get_config()
                cfg["active_persona"] = pid
                store.save_config(cfg)
        unrecord_deleted_builtin(store.root, f"data/personas/{out_path.name}")
        handler._send_json({"ok": True, "persona": persona})
        return True
    if path == "/api/persona/select":
        pid = str(body["id"])
        sync_world = bool(body.get("sync_world", True))
        with store._store_lock():
            persona = store.get_persona(pid)
            cfg = store.get_config()
            cfg["active_persona"] = pid
            if sync_world and persona.get("default_preset"):
                cfg["default_preset"] = persona["default_preset"]
            store.save_config(cfg)
            if cfg.get("active_session") and body.get("apply_to_session", True):
                try:
                    s = store.get_session()
                    s["persona_id"] = pid
                    if sync_world:
                        if persona.get("default_lorebooks"):
                            s["lorebook_ids"] = list(persona["default_lorebooks"])
                        if persona.get("default_preset"):
                            s["preset_id"] = persona["default_preset"]
                    store.save_session(s)
                except Exception:
                    pass
        handler._send_json({"ok": True, "active_persona": pid, "persona": persona})
        return True
    if path == "/api/persona/delete":
        pid = str(body["id"])
        if pid in ("default_user",):
            raise ValueError("默认人设不可删除")
        with store._store_lock():
            p_path = safe_id_path(store.personas_dir, pid, ".json")
            existed = p_path.exists()
            p_path.unlink(missing_ok=True)
            if existed:
                record_deleted_builtin(store.root, f"data/personas/{p_path.name}")
            cfg = store.get_config()
            if cfg.get("active_persona") == pid:
                cfg["active_persona"] = "default_user"
                store.save_config(cfg)
        handler._send_json({"ok": True})
        return True
    if path == "/api/directive/save":
        rec = store.upsert_directive(
            title=str(body.get("title", "")),
            content=str(body.get("content", "")),
            scope=str(body.get("scope", "global")),
            target=str(body.get("target", "")),
            category=str(body.get("category", "文风")),
            enabled=bool(body.get("enabled", True)),
            order=int(body.get("order", 100)),
            dir_id=body.get("id") or None,
        )
        handler._send_json({"ok": True, "directive": rec})
        return True
    if path == "/api/directive/toggle":
        en = body.get("enabled")
        rec = store.toggle_directive(
            str(body["id"]),
            enabled=bool(en) if en is not None else None,
        )
        handler._send_json({"ok": True, "directive": rec})
        return True
    if path == "/api/codex/templates/save":
        scope = str(body.get("scope") or "global").strip().lower()
        sid = str(body.get("session_id") or "").strip() or None
        action = str(body.get("action") or "save").strip().lower()
        cfg_tpl = load_codex_templates_config(store.root)
        if action == "clear_override":
            if sid and isinstance(cfg_tpl.get("session_overrides"), dict):
                cfg_tpl["session_overrides"].pop(sid, None)
            save_codex_templates_config(store.root, cfg_tpl)
        elif action == "select_preset":
            pid = str(body.get("preset_id") or "general_trpg").strip()
            preset = BUILTIN_CODEX_TEMPLATES.get(pid)
            if not preset:
                handler._send_json({"ok": False, "error": f"未知模板预设：{pid}"}, 400)
                return True
            if scope == "session" and sid:
                cfg_tpl.setdefault("session_overrides", {})[sid] = normalize_codex_template(preset)
            else:
                cfg_tpl["active_template_id"] = pid
                cfg_tpl.setdefault("templates", {})[pid] = normalize_codex_template(preset)
            save_codex_templates_config(store.root, cfg_tpl)
        else:
            raw_tpl = body.get("template")
            if not isinstance(raw_tpl, dict):
                handler._send_json({"ok": False, "error": "缺少 template 对象"}, 400)
                return True
            norm_tpl = normalize_codex_template(raw_tpl)
            if scope == "session" and sid:
                cfg_tpl.setdefault("session_overrides", {})[sid] = norm_tpl
            else:
                cfg_tpl["active_template_id"] = norm_tpl["id"]
                cfg_tpl.setdefault("templates", {})[norm_tpl["id"]] = norm_tpl
            save_codex_templates_config(store.root, cfg_tpl)
        if not sid:
            try:
                sid = store.resolve_session_id()
            except Exception:
                sid = None
        handler._send_json(
            {
                "ok": True,
                "active_template": resolve_active_codex_template(store.root, sid),
                "has_session_override": bool(sid and sid in (cfg_tpl.get("session_overrides") or {})),
                "config": cfg_tpl,
            }
        )
        return True

    if path == "/api/worldline/memoir/save":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        memoir_data = body.get("memoir") if isinstance(body.get("memoir"), dict) else body
        overlay = upsert_worldline_memoir(
            store,
            sid,
            branch_id,
            memoir_data,
            current_floor=_resolve_current_floor(store, session),
            mark_user_edited=bool(body.get("mark_user_edited", True)),
        )
        handler._send_json(
            {
                "ok": True,
                "session_id": sid,
                "branch_id": branch_id,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True

    if path == "/api/worldline/memoir/delete":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        overlay = delete_worldline_memoir(
            store,
            sid,
            branch_id,
            str(body.get("uid") or ""),
            current_floor=_resolve_current_floor(store, session),
        )
        handler._send_json(
            {
                "ok": True,
                "session_id": sid,
                "branch_id": branch_id,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True

    if path == "/api/worldline/entry/save":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        overlay = upsert_worldline_entry(
            store,
            sid,
            branch_id,
            body.get("entry") or {},
            current_floor=int(head.get("floor", 0)),
        )
        handler._send_json(
            {
                "ok": True,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/entry/delete":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        overlay = delete_worldline_entry(
            store,
            sid,
            branch_id,
            str(body.get("uid") or ""),
            current_floor=int(head.get("floor", 0)),
        )
        handler._send_json(
            {
                "ok": True,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/diff/resolve":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        res = resolve_pending_diff(
            store,
            sid,
            branch_id,
            str(body.get("diff_id") or ""),
            str(body.get("action") or "accept"),
            edits=body.get("edits") if isinstance(body.get("edits"), dict) else None,
            current_floor=int(head.get("floor", 0)),
        )
        handler._send_json(
            {
                "ok": True,
                "overlay": res.get("overlay"),
                "pending_diffs": res.get("pending_items", []),
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/snapshot/rollback":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        overlay = rollback_worldline_snapshot(
            store,
            sid,
            branch_id,
            str(body.get("snapshot_name") or ""),
            current_floor=int(head.get("floor", 0)),
        )
        handler._send_json(
            {
                "ok": True,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/import":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        overlay = import_worldline_overlay(
            store,
            sid,
            branch_id,
            body.get("payload"),
            merge=bool(body.get("merge", False)),
            current_floor=int(head.get("floor", 0)),
        )
        handler._send_json(
            {
                "ok": True,
                "overlay": overlay,
                "snapshots": list_worldline_snapshots(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/worldline/propose":
        sid, branch_id, session = _resolve_worldline_target(
            store, body.get("session_id"), body.get("branch_id")
        )
        head = store.current_head(session)
        profile = LLMApiManager(store).resolve_role_client("extractor")
        recent_facts = list(session.get("key_facts") or [])[-24:]
        base_entries: list[dict[str, Any]] = []
        seen_bids: set[str] = set()
        for cid_item in list(session.get("cast_ids") or [session.get("character_id")]):
            if not cid_item:
                continue
            try:
                cb = store.get_character(cid_item).get("character_book")
                if isinstance(cb, dict) and cb.get("id") not in seen_bids:
                    seen_bids.add(str(cb.get("id") or ""))
                    for ent in (cb.get("entries") or []):
                        if isinstance(ent, dict) and ent.get("enabled", True):
                            base_entries.append({**ent, "book_id": cb.get("id", "")})
            except Exception:
                continue
        for bid in list(session.get("lorebook_ids") or []):
            if bid in seen_bids:
                continue
            try:
                bk = store.get_lorebook(bid)
                seen_bids.add(bid)
                for ent in (bk.get("entries") or []):
                    if isinstance(ent, dict) and ent.get("enabled", True):
                        base_entries.append({**ent, "book_id": bid})
            except Exception:
                continue
        added, _ = propose_worldline_diffs_llm(
            store,
            profile,
            session,
            recent_facts=recent_facts,
            base_canon_entries=base_entries,
            current_floor=int(head.get("floor", 0)),
            branch_id=branch_id,
        )
        handler._send_json(
            {
                "ok": True,
                "added": added,
                "pending_diffs": load_pending_diffs(store, sid, branch_id),
            }
        )
        return True
    if path == "/api/directive/delete":
        ok = store.delete_directive(str(body["id"]))
        handler._send_json({"ok": ok})
        return True

    return False
