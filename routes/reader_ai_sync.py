"""Routes for AI reading bridge (transmigrate, continue, lore, spoiler-free lookup) and WebDAV sync."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import ParseResult, parse_qs

from core.llm_api import LLMApiManager
from core.reader_ai_bridge import (
    build_continue_prompt_parts,
    build_lore_entry_from_reading,
    extract_local_entities_l0,
    get_virtual_chapter_content,
    list_virtual_chapters,
    save_reading_lore_entry,
    save_virtual_chapter,
    soft_delete_virtual_chapter,
    spoiler_free_entity_lookup,
    transmigrate_from_chapter,
)
from core.webdav_sync import WebDavClient, WebDavConfigManager, WebDavError, sync_with_webdav
from routes.reader_shelf import ensure_reader_db


def _get_root(handler: Any) -> Path:
    root = getattr(handler.store, "root", None)
    if root is None:
        root = getattr(handler.store, "data_dir", ".")
    return Path(root)


def _q1(qs: dict[str, list[str]], key: str, default: str = "") -> str:
    vals = qs.get(key)
    if not vals:
        return default
    return str(vals[0] or default).strip()


def _to_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _call_llm_text(store: Any, system_prompt: str, user_prompt: str) -> tuple[str | None, str | None]:
    """Call LLMApiManager to generate text, returning (content, error_message)."""
    try:
        mgr = LLMApiManager(store)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        # Try common generation method names supported by LLMApiManager
        for method_name in ("chat_completion", "generate", "chat"):
            fn = getattr(mgr, method_name, None)
            if callable(fn):
                res = fn(messages)
                if isinstance(res, dict):
                    text = res.get("content") or res.get("text") or ""
                    if not text and isinstance(res.get("choices"), list) and res["choices"]:
                        msg = res["choices"][0].get("message") or {}
                        text = msg.get("content") or res["choices"][0].get("text") or ""
                    return str(text).strip(), None
                if isinstance(res, str):
                    return res.strip(), None
        return None, "未找到可用的 LLM 调用接口，请先配置 API Key 或直接传入 content。"
    except Exception as exc:  # noqa: BLE001
        return None, f"LLM 调用失败（请检查 API Key 配置）: {exc}"


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    if not path.startswith("/api/reader/"):
        return False

    qs = parse_qs(parsed.query or "")
    root = _get_root(handler)

    if path == "/api/reader/ai/virtual_chapters":
        book_id = _q1(qs, "book_id")
        if not book_id:
            handler._send_json({"ok": False, "error": "缺少 book_id 参数"}, status=400)
            return True
        after_raw = _q1(qs, "after_chapter_index")
        after_idx = _to_int(after_raw) if after_raw != "" else None
        db = ensure_reader_db(handler.store)
        if after_idx is not None:
            chapters = list_virtual_chapters(db, book_id, after_chapter_index=after_idx)
        else:
            chapters = list_virtual_chapters(db, book_id)
        handler._send_json({"ok": True, "chapters": chapters})
        return True

    if path == "/api/reader/ai/virtual_chapter":
        vchap_id = _q1(qs, "vchap_id")
        if not vchap_id:
            handler._send_json({"ok": False, "error": "缺少 vchap_id 参数"}, status=400)
            return True
        db = ensure_reader_db(handler.store)
        chapter = get_virtual_chapter_content(root, db, vchap_id)
        if not chapter:
            handler._send_json({"ok": False, "error": "未找到该虚拟章节"}, status=404)
            return True
        handler._send_json({"ok": True, "chapter": chapter})
        return True

    if path == "/api/reader/ai/entities_l0":
        book_id = _q1(qs, "book_id")
        if not book_id:
            handler._send_json({"ok": False, "error": "缺少 book_id 参数"}, status=400)
            return True
        up_to_index = _to_int(_q1(qs, "up_to_index"), 0)
        q = _q1(qs, "q")
        db = ensure_reader_db(handler.store)
        entities = extract_local_entities_l0(root, db, book_id, up_to_index, query=q)
        handler._send_json({"ok": True, "entities": entities})
        return True

    if path == "/api/reader/sync/config":
        cfg = WebDavConfigManager(root).get_public_config()
        handler._send_json({"ok": True, "config": cfg})
        return True

    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    if not path.startswith("/api/reader/"):
        return False

    del parsed  # unused
    root = _get_root(handler)
    data = body if isinstance(body, dict) else {}

    if path == "/api/reader/transmigrate":
        book_id = str(data.get("book_id") or "").strip()
        if not book_id:
            handler._send_json({"ok": False, "error": "缺少 book_id 参数"}, status=400)
            return True
        chapter_index = _to_int(data.get("chapter_index"), 0)
        protagonist_name = str(data.get("protagonist_name") or "").strip()
        mode = str(data.get("mode") or "fast").strip()
        if mode not in ("fast", "distill"):
            mode = "fast"
        cache_strategy = str(data.get("cache_strategy") or "fast").strip().lower()
        if cache_strategy not in ("fast", "full", "all_cached"):
            cache_strategy = "fast"
        butterfly_wish = str(data.get("butterfly_wish") or "").strip()
        persona_id = str(data.get("persona_id") or "").strip() or None
        preset_id = str(data.get("preset_id") or "").strip() or None
        player_role = str(data.get("player_role") or "").strip()
        extra_note = str(data.get("extra_note") or "").strip()
        custom_opening = str(data.get("custom_opening") or "").strip() or None
        custom_time = str(data.get("custom_time") or "").strip() or None
        custom_location = str(data.get("custom_location") or "").strip() or None
        dice_enabled = bool(data.get("dice_enabled", False))
        auto_start = bool(data.get("auto_start", True))
        raw_lore_ids = data.get("lorebook_ids")
        lorebook_ids = (
            [str(x).strip() for x in raw_lore_ids if str(x or "").strip()]
            if isinstance(raw_lore_ids, list)
            else None
        )
        raw_cast_ids = data.get("cast_ids")
        cast_ids = (
            [str(x).strip() for x in raw_cast_ids if str(x or "").strip()]
            if isinstance(raw_cast_ids, list)
            else None
        )

        # Merge extra design notes / butterfly wish cleanly into dynamic wish text (never static prompt)
        combined_wish_parts = [p for p in (butterfly_wish, player_role and f"玩家身份：{player_role}", extra_note) if p]
        combined_wish = "\n".join(combined_wish_parts)

        db = ensure_reader_db(handler.store)
        result = transmigrate_from_chapter(
            handler.store,
            db,
            book_id=book_id,
            chapter_index=chapter_index,
            protagonist_name=protagonist_name,
            player_role=player_role,
            mode=mode,
            cache_strategy=cache_strategy,
            butterfly_wish=combined_wish,
        )
        res_dict = dict(result) if isinstance(result, dict) else {"result": result}
        scenario_id = str(res_dict.get("scenario_id") or "").strip()

        # If a real direct-read scenario was created and auto_start is requested, start a real session with player's 2-step setup
        if auto_start and scenario_id and hasattr(handler.store, "start_session") and hasattr(handler.store, "get_scenario"):
            try:
                if handler.store.get_scenario(scenario_id):
                    sess = handler.store.start_session(
                        scenario_id=scenario_id,
                        start_act=res_dict.get("start_act") or None,
                        persona_id=persona_id,
                        preset_id=preset_id,
                        lorebook_ids=lorebook_ids,
                        cast_ids=cast_ids,
                        custom_opening=custom_opening,
                        custom_time=custom_time,
                        custom_location=custom_location,
                        dice_enabled=dice_enabled,
                    )
                    if isinstance(sess, dict) and sess.get("id"):
                        res_dict["session_id"] = sess["id"]
                        res_dict["session"] = sess
                        # Persist dynamic butterfly wish / extra_note onto the started session's author note (dynamic slot, preserves prefix cache)
                        if combined_wish and hasattr(handler.store, "update_author_note"):
                            try:
                                handler.store.update_author_note(sess["id"], combined_wish)
                            except Exception:
                                pass
            except Exception as exc:
                res_dict["start_warning"] = str(exc)

        handler._send_json({"ok": True, **res_dict})
        return True

    if path == "/api/reader/continue/prepare":
        book_id = str(data.get("book_id") or "").strip()
        if not book_id:
            handler._send_json({"ok": False, "error": "缺少 book_id 参数"}, status=400)
            return True
        after_chapter_index = _to_int(data.get("after_chapter_index"), 0)
        direction = str(data.get("direction") or "").strip()
        db = ensure_reader_db(handler.store)
        parts = build_continue_prompt_parts(
            root,
            db,
            book_id=book_id,
            after_chapter_index=after_chapter_index,
            direction=direction,
        )
        handler._send_json({"ok": True, "parts": parts})
        return True

    if path in ("/api/reader/continue/generate", "/api/reader/continue/stream"):
        book_id = str(data.get("book_id") or "").strip()
        if not book_id:
            handler._send_json({"ok": False, "error": "缺少 book_id 参数"}, status=400)
            return True
        after_chapter_index = _to_int(data.get("after_chapter_index"), 0)
        direction = str(data.get("direction") or "").strip()
        title = str(data.get("title") or "").strip()
        db = ensure_reader_db(handler.store)

        parts = build_continue_prompt_parts(
            root,
            db,
            book_id=book_id,
            after_chapter_index=after_chapter_index,
            direction=direction,
        )
        style_sample_hash = parts.get("style_sample_hash") if isinstance(parts, dict) else ""

        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            system_prompt = parts.get("system_prompt", "") if isinstance(parts, dict) else ""
            user_prompt = parts.get("user_prompt", "") if isinstance(parts, dict) else ""
            content, err = _call_llm_text(handler.store, system_prompt, user_prompt)
            if err or not content:
                handler._send_json(
                    {"ok": False, "error": err or "未配置 API Key 且未提供 content"},
                    status=400,
                )
                return True

        saved = save_virtual_chapter(
            root,
            db,
            book_id=book_id,
            after_chapter_index=after_chapter_index,
            title=title or f"续写第 {after_chapter_index + 1} 章",
            content=content,
            direction=direction,
            style_sample_hash=style_sample_hash or "",
        )
        handler._send_json(
            {
                "ok": True,
                "virtual_chapter": saved,
                "style_sample_hash": style_sample_hash,
            }
        )
        return True

    if path == "/api/reader/ai/virtual_chapter/delete":
        vchap_id = str(data.get("vchap_id") or "").strip()
        if not vchap_id:
            handler._send_json({"ok": False, "error": "缺少 vchap_id 参数"}, status=400)
            return True
        db = ensure_reader_db(handler.store)
        deleted = soft_delete_virtual_chapter(db, vchap_id)
        handler._send_json({"ok": bool(deleted), "vchap_id": vchap_id})
        return True

    if path == "/api/reader/ai/lore/save":
        book_id = str(data.get("book_id") or "").strip()
        book_name = str(data.get("book_name") or "").strip()
        entry_name = str(data.get("entry_name") or "").strip()
        summary = str(data.get("summary") or "").strip()
        keys = data.get("keys")
        if not isinstance(keys, list):
            keys = [entry_name] if entry_name else []
        chapter_index = _to_int(data.get("chapter_index"), 0)

        entry = build_lore_entry_from_reading(
            book_name=book_name,
            entry_name=entry_name,
            summary=summary,
            keys=keys,
            chapter_index=chapter_index,
        )
        if isinstance(entry, dict):
            entry["constant"] = False
        result = save_reading_lore_entry(handler.store, book_id, book_name, entry)
        handler._send_json({"ok": True, "result": result, "entry": entry})
        return True

    if path == "/api/reader/ai/lookup":
        book_id = str(data.get("book_id") or "").strip()
        entity_name = str(data.get("entity_name") or data.get("selected_text") or "").strip()
        if not book_id or not entity_name:
            handler._send_json({"ok": False, "error": "缺少 book_id 或 entity_name 参数"}, status=400)
            return True
        current_chapter_index = _to_int(data.get("current_chapter_index"), 0)
        use_llm = bool(data.get("use_llm", False))
        db = ensure_reader_db(handler.store)
        llm_fn = (lambda s, u: _call_llm_text(handler.store, s, u)[0]) if use_llm else None
        result = spoiler_free_entity_lookup(
            root,
            db,
            book_id,
            entity_name,
            current_chapter_index,
            llm_call=llm_fn,
        )
        handler._send_json({"ok": True, **(result if isinstance(result, dict) else {"result": result})})
        return True

    if path == "/api/reader/ai/ask":
        book_id = str(data.get("book_id") or "").strip()
        selected_text = str(data.get("selected_text") or "").strip()
        question = str(data.get("question") or "").strip()
        if not book_id or not selected_text:
            handler._send_json({"ok": False, "error": "缺少 book_id 或 selected_text 参数"}, status=400)
            return True
        current_chapter_index = _to_int(data.get("current_chapter_index"), 0)
        db = ensure_reader_db(handler.store)
        lookup = spoiler_free_entity_lookup(
            root,
            db,
            book_id,
            selected_text,
            current_chapter_index,
            llm_call=None,
        )
        system_prompt = (
            "你是一个零剧透阅读助手。你只能根据提供的已读章节上下文（"
            f"index <= {current_chapter_index}）回答问题，严禁透露后续剧情。"
        )
        user_prompt = f"划词内容：{selected_text}\n问题：{question}\n零剧透本地摘录：{lookup}"
        answer, err = _call_llm_text(handler.store, system_prompt, user_prompt)
        if err or not answer:
            handler._send_json(
                {
                    "ok": True,
                    "answer": "",
                    "fallback": True,
                    "hint": err or "未配置 API Key，已降级返回零剧透本地摘录。",
                    "lookup": lookup,
                }
            )
            return True
        handler._send_json({"ok": True, "answer": answer, "fallback": False, "lookup": lookup})
        return True

    if path == "/api/reader/sync/config":
        if hasattr(handler, "_is_loopback_client") and not handler._is_loopback_client():
            handler._send_json({"ok": False, "error": "仅允许本机回环地址修改 WebDAV 配置"}, status=403)
            return True
        mgr = WebDavConfigManager(root)
        try:
            mgr.save_config(data)
        except ValueError as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "config": mgr.get_public_config()})
        return True

    if path == "/api/reader/sync/test":
        cfg_mgr = WebDavConfigManager(root)
        cfg = cfg_mgr.load_config() if hasattr(cfg_mgr, "load_config") else cfg_mgr.get_public_config()
        try:
            client = WebDavClient.from_config(cfg)
            result = client.test_connection()
            handler._send_json({"ok": True, "result": result})
        except WebDavError as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
        return True

    if path == "/api/reader/sync/run":
        domains = data.get("domains") if isinstance(data.get("domains"), list) else None
        dry_run = bool(data.get("dry_run", False))
        db = ensure_reader_db(handler.store)
        try:
            stats = sync_with_webdav(root, db, domains=domains, dry_run=dry_run)
            handler._send_json({"ok": True, **(stats if isinstance(stats, dict) else {"stats": stats})})
        except WebDavError as exc:
            status = getattr(exc, "status_code", 502) or 502
            handler._send_json({"ok": False, "error": str(exc)}, status=status)
        return True

    return False
