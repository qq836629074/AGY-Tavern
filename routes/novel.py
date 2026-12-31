"""Novel direct-read, /m reader, import/export, quick-gen & Edge-TTS HTTP routes."""

from __future__ import annotations

import base64
import copy
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import ParseResult, parse_qs, quote, unquote

from core.exporter import (
    export_session_epub,
    export_session_html,
    export_session_markdown,
    inspect_session_export,
    publish_session_to_bookshelf,
)
from core.llm_api import LLMApiManager
from core.models import safe_id_path
from core.novel import NovelWorkshop
from core.pack import export_character_png, export_world_pack, import_world_pack, inspect_world_pack


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    import web_ui as w

    store = handler.store

    if path == "/api/pack/export":
        qs = parse_qs(parsed.query)
        sc_id = str((qs.get("scenario_id") or [""])[0]).strip()
        if not sc_id:
            handler._send_json({"error": "缺少 scenario_id 参数"}, 400)
            return True
        fname, zbytes = export_world_pack(store, sc_id)
        disp = f"attachment; filename=\"worldpack.agypack.zip\"; filename*=UTF-8''{quote(fname)}"
        handler._send_bytes(zbytes, "application/zip", extra_headers={"Content-Disposition": disp})
        return True

    if path == "/api/character/export_png":
        qs = parse_qs(parsed.query)
        cid = str((qs.get("id") or [""])[0]).strip()
        if not cid:
            handler._send_json({"error": "缺少角色卡 id 参数"}, 400)
            return True
        fname, png_bytes = export_character_png(store, cid)
        disp = f"attachment; filename=\"character_card.png\"; filename*=UTF-8''{quote(fname)}"
        handler._send_bytes(png_bytes, "image/png", extra_headers={"Content-Disposition": disp})
        return True

    if path == "/api/session/export_info":
        qs = parse_qs(parsed.query)
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        engine_mode = str(LLMApiManager(store).get_public_config().get("engine_mode") or "antigravity")
        recover_raw = str((qs.get("recover_agy") or ["1"])[0]).strip().lower()
        recover_agy = (engine_mode != "api") and (recover_raw not in ("0", "false", "no"))
        info = inspect_session_export(store, session_id=sid, recover_antigravity=recover_agy)
        info["engine_mode"] = engine_mode
        handler._send_json(info)
        return True

    if path == "/api/session/export":
        qs = parse_qs(parsed.query)
        fmt = str((qs.get("format") or ["html"])[0]).strip().lower()
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        engine_mode = str(LLMApiManager(store).get_public_config().get("engine_mode") or "antigravity")
        recover_raw = str((qs.get("recover_agy") or ["1"])[0]).strip().lower()
        include_player_raw = str((qs.get("include_player") or ["1"])[0]).strip().lower()
        strip_ooc_raw = str((qs.get("strip_ooc") or ["1"])[0]).strip().lower()
        recover_agy = (engine_mode != "api") and (recover_raw not in ("0", "false", "no"))
        include_player = include_player_raw not in ("0", "false", "no")
        strip_ooc = strip_ooc_raw not in ("0", "false", "no")
        if fmt == "epub":
            try:
                fname, epub_bytes = export_session_epub(
                    store,
                    session_id=sid,
                    recover_antigravity=recover_agy,
                    include_player_turns=include_player,
                    strip_ooc=strip_ooc,
                )
            except ValueError as exc:
                handler._send_json({"error": w._sanitize_error_msg(exc)}, 400)
                return True
            disp = f"attachment; filename=\"story.epub\"; filename*=UTF-8''{quote(fname)}"
            handler._send_bytes(
                epub_bytes,
                "application/epub+zip",
                extra_headers={"Content-Disposition": disp},
            )
        elif fmt in ("md", "markdown"):
            fname, content = export_session_markdown(
                store,
                session_id=sid,
                recover_antigravity=recover_agy,
                include_player_turns=include_player,
            )
            disp = f"attachment; filename=\"story.md\"; filename*=UTF-8''{quote(fname)}"
            handler._send_bytes(
                content.encode("utf-8"),
                "text/markdown; charset=utf-8",
                extra_headers={"Content-Disposition": disp},
            )
        else:
            fname, content = export_session_html(
                store,
                session_id=sid,
                recover_antigravity=recover_agy,
                include_player_turns=include_player,
            )
            disp = f"attachment; filename=\"story.html\"; filename*=UTF-8''{quote(fname)}"
            handler._send_bytes(
                content.encode("utf-8"),
                "text/html; charset=utf-8",
                extra_headers={"Content-Disposition": disp},
            )
        return True

    if path == "/api/novel/chapter":
        from core.direct_read import load_single_novel_chapter

        qs = parse_qs(parsed.query)
        nid = str((qs.get("novel_id") or [""])[0]).strip()
        raw_idx = str((qs.get("index") or ["1"])[0]).strip()
        try:
            ch_idx = int(raw_idx) if raw_idx else 1
        except ValueError:
            handler._send_json({"error": "index 必须为正整数"}, 400)
            return True
        inc_toc = str((qs.get("include_toc") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
        try:
            data = load_single_novel_chapter(store.root, nid, ch_idx, include_toc=inc_toc)
        except ValueError as exc:
            handler._send_json({"error": w._sanitize_error_msg(exc)}, 400)
            return True
        except FileNotFoundError as exc:
            handler._send_json({"error": w._sanitize_error_msg(exc)}, 404)
            return True
        handler._send_json({"ok": True, **data})
        return True

    if path == "/api/novel/search":
        from core.direct_read import search_novel_text

        qs = parse_qs(parsed.query)
        nid = str((qs.get("novel_id") or [""])[0]).strip()
        q = str((qs.get("q") or [""])[0]).strip()
        raw_lim = str((qs.get("limit") or ["40"])[0]).strip()
        try:
            lim = int(raw_lim) if raw_lim else 40
        except ValueError:
            lim = 40
        try:
            data = search_novel_text(store.root, nid, q, limit=lim)
        except ValueError as exc:
            handler._send_json({"error": w._sanitize_error_msg(exc)}, 400)
            return True
        except FileNotFoundError as exc:
            handler._send_json({"error": w._sanitize_error_msg(exc)}, 404)
            return True
        handler._send_json({"ok": True, **data})
        return True

    if path == "/api/novel/prefetch_config":
        from core.session import DEFAULT_DISTILL_PREFETCH_CONFIG, normalize_distill_prefetch_config

        gcfg = store.get_config()
        merged = dict(DEFAULT_DISTILL_PREFETCH_CONFIG)
        raw_pf = gcfg.get("distill_prefetch") if isinstance(gcfg, dict) else None
        if isinstance(raw_pf, dict):
            merged.update(raw_pf)
        norm = normalize_distill_prefetch_config(merged)
        handler._send_json({"ok": True, "distill_prefetch": norm, **norm})
        return True

    if path == "/api/novel/prefetch_status":
        from core.direct_read import get_act_prefetch_status

        qs = parse_qs(parsed.query)
        sid = str((qs.get("session_id") or [""])[0]).strip() or None
        handler._send_json(get_act_prefetch_status(store, session_id=sid))
        return True

    if path == "/api/novel/progress":
        handler._send_json({"ok": True, "progress": w._load_reader_progress(store)})
        return True

    if path == "/api/novel/reader_meta":
        handler._send_json({"ok": True, "meta": w._load_reader_meta(store)})
        return True

    if path.startswith("/api/novel/reader_cover/"):
        nid = unquote(path[len("/api/novel/reader_cover/") :]).strip()
        if not nid:
            handler._send_json({"error": "Not found"}, 404)
            return True
        cdir = w._reader_covers_dir(store)
        found: tuple[Path, str] | None = None
        for ext, mime in (
            (".png", "image/png"),
            (".jpg", "image/jpeg"),
            (".jpeg", "image/jpeg"),
            (".webp", "image/webp"),
            (".gif", "image/gif"),
            (".avif", "image/avif"),
        ):
            try:
                cand = safe_id_path(cdir, nid, ext)
            except ValueError:
                handler._send_json({"error": "Invalid novel_id"}, 400)
                return True
            if cand.is_file():
                found = (cand, mime)
                break
        if not found:
            handler._send_json({"error": "Cover not found"}, 404)
            return True
        try:
            raw_cover = found[0].read_bytes()
        except OSError:
            handler._send_json({"error": "Cover not found"}, 404)
            return True
        handler._send_bytes(raw_cover, found[1], extra_headers={"Cache-Control": "no-cache"})
        return True

    return False


def handle_raw_post(handler: Any, path: str, parsed: ParseResult, ctype: str) -> bool:
    import web_ui as w

    store = handler.store
    if path == "/api/import/novel" and ctype != "application/json":
        qs = parse_qs(parsed.query)
        raw_name = (qs.get("filename") or [None])[0] or handler.headers.get("X-Filename") or "novel.txt"
        filename = unquote(str(raw_name)).strip() or "novel.txt"
        raw_bytes = handler._read_raw_body(w.MAX_NOVEL_UPLOAD_BYTES, label="小说 TXT 文件")
        nw = NovelWorkshop(store.root)
        manifest = nw.import_novel_bytes(filename, raw_bytes)
        handler._send_json({"ok": True, "novel": manifest})
        return True

    if path == "/api/novel/reader_cover" and ctype != "application/json":
        qs = parse_qs(parsed.query)
        nid = unquote(str((qs.get("novel_id") or [""])[0])).strip()
        raw_bytes = handler._read_raw_body(5 * 1024 * 1024, label="小说封面图片")
        meta = w._save_reader_cover_bytes(store, nid, raw_bytes)
        handler._send_json({"ok": True, "meta": meta})
        return True

    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    import web_ui as w

    store = handler.store

    if path == "/api/import/card":
        filename = str(body.get("filename") or "card.json")
        raw_bytes = base64.b64decode(str(body["data_base64"]))
        suffix = Path(filename).suffix.lower() or ".json"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(raw_bytes)
            tmp_path = Path(tmp.name)
        try:
            card = store.import_character(tmp_path)
        finally:
            tmp_path.unlink(missing_ok=True)
        handler._send_json(
            {"ok": True, "card": {"id": card["id"], "name": card["name"]}, "era_sanitized": card.get("era_sanitized")}
        )
        return True

    if path == "/api/import/lore":
        filename = str(body.get("filename") or "lore.json")
        raw_bytes = base64.b64decode(str(body["data_base64"]))
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
            tmp.write(raw_bytes)
            tmp_path = Path(tmp.name)
        try:
            book = store.import_lorebook(tmp_path, book_id=Path(filename).stem)
        finally:
            tmp_path.unlink(missing_ok=True)
        handler._send_json({"ok": True, "lorebook": {"id": book["id"], "name": book["name"]}})
        return True

    if path == "/api/import/novel":
        filename = str(body.get("filename") or "novel.txt")
        raw_bytes = base64.b64decode(str(body["data_base64"]))
        nw = NovelWorkshop(store.root)
        manifest = nw.import_novel_bytes(filename, raw_bytes)
        handler._send_json({"ok": True, "novel": manifest})
        return True

    if path == "/api/session/publish_to_shelf":
        from core.llm_api import LLMApiManager as _LLMApiManager

        sid = str(body.get("session_id") or "").strip() or None
        engine_mode = str(_LLMApiManager(store).get_public_config().get("engine_mode") or "antigravity")
        recover_agy = (engine_mode != "api") and bool(body.get("recover_agy", True))
        include_player = bool(body.get("include_player", True))
        strip_ooc = bool(body.get("strip_ooc", True))
        custom_title = str(body.get("title") or "").strip()
        try:
            res = publish_session_to_bookshelf(
                store,
                session_id=sid,
                recover_antigravity=recover_agy,
                include_player_turns=include_player,
                strip_ooc=strip_ooc,
                custom_title=custom_title,
            )
        except ValueError as exc:
            handler._send_json({"error": w._sanitize_error_msg(exc)}, 400)
            return True
        w._invalidate_live_cache()
        handler._send_json(res)
        return True

    if path == "/api/pack/inspect":
        raw_bytes = base64.b64decode(str(body["data_base64"]))
        preview = inspect_world_pack(store, raw_bytes)
        handler._send_json({"ok": True, "preview": preview})
        return True

    if path == "/api/pack/import":
        raw_bytes = base64.b64decode(str(body["data_base64"]))
        policy = str(body.get("conflict_policy") or "skip")
        report = import_world_pack(store, raw_bytes, conflict_policy=policy)
        handler._send_json({"ok": True, "report": report})
        return True

    if path == "/api/character/export_png":
        cid = str(body.get("id") or "").strip()
        if not cid:
            raise ValueError("缺少角色卡 id")
        cover_b64 = str(body.get("cover_base64") or "").strip()
        custom_png = base64.b64decode(cover_b64) if cover_b64 else None
        fname, png_bytes = export_character_png(store, cid, custom_png_bytes=custom_png)
        handler._send_json(
            {
                "ok": True,
                "filename": fname,
                "data_base64": base64.b64encode(png_bytes).decode("ascii"),
            }
        )
        return True

    if path == "/api/novel/prepare_distill":
        nw = NovelWorkshop(store.root)
        res = nw.prepare_distill_bundle(
            novel_id=str(body["novel_id"]),
            start_ch=int(body.get("start_ch", 1)),
            end_ch=int(body.get("end_ch", 20)),
            mode=str(body.get("mode") or "create"),
            player_role=str(body.get("player_role") or ""),
            extra_note=str(body.get("extra_note") or ""),
        )
        handler._send_json({"ok": True, **res})
        return True

    if path == "/api/novel/delete":
        nid = str(body["novel_id"])
        nw = NovelWorkshop(store.root)
        nw.delete_novel(nid)
        w._cleanup_reader_novel_records(store, nid)
        handler._send_json({"ok": True})
        return True

    if path == "/api/novel/reader_meta":
        nid = str(body.get("novel_id") or "").strip()
        ct = body.get("custom_title") if "custom_title" in body else None
        clear_cov = bool(body.get("clear_cover", False))
        meta = w._update_reader_meta(store, nid, custom_title=ct, clear_cover=clear_cov)
        handler._send_json({"ok": True, "meta": meta})
        return True

    if path == "/api/novel/reader_cover":
        nid = str(body.get("novel_id") or "").strip()
        img_url = str(body.get("image_url") or "").strip()
        if img_url:
            fb_url = str(body.get("fallback_url") or "").strip()
            try:
                raw_bytes, _ = w.fetch_remote_image_for_proxy(img_url, fallback_url=fb_url)
            except Exception:
                if fb_url and fb_url != img_url:
                    raw_bytes, _ = w.fetch_remote_image_for_proxy(fb_url)
                else:
                    raise
        else:
            raw_b64 = str(body.get("data_base64") or "").strip()
            if raw_b64.startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[-1]
            raw_bytes = base64.b64decode(raw_b64) if raw_b64 else b""
        meta = w._save_reader_cover_bytes(store, nid, raw_bytes)
        handler._send_json({"ok": True, "meta": meta})
        return True

    if path == "/api/novel/progress":
        nid = str(body.get("novel_id") or "").strip()
        ch_idx = int(body.get("chapter_index") or 1)
        ratio = float(body.get("scroll_ratio") or 0.0)
        prog = w._save_reader_progress_entry(store, nid, ch_idx, ratio)
        handler._send_json({"ok": True, "progress": prog})
        return True

    if path == "/api/novel/direct_read_create":
        from core.direct_read import create_direct_read_world

        res = create_direct_read_world(
            store,
            novel_id=str(body.get("novel_id") or "").strip(),
            target_chars_per_act=int(body.get("target_chars_per_act") or 12000),
            player_role=str(body.get("player_role") or ""),
            protagonist_name=str(body.get("protagonist_name") or ""),
            start_chapter=int(body.get("start_chapter") or 1),
            auto_start=bool(body.get("auto_start", False)),
            extra_note=str(body.get("extra_note") or ""),
            use_light_llm=bool(body.get("use_light_llm", False)),
            profile_id=str(body.get("profile_id") or "").strip() or None,
            build_agy_prompt=bool(body.get("build_agy_prompt", False)),
        )
        handler._send_json({"ok": True, **res})
        return True

    if path == "/api/ai/quick_generate":
        from core.quick_gen import (
            build_agy_quick_gen_prompt,
            generate_ip_character,
            generate_ip_scenario,
        )

        kind = str(body.get("kind") or "scenario").strip().lower()
        prompt_text = str(body.get("prompt") or "").strip()
        auto_start = bool(body.get("auto_start", False))
        if bool(body.get("build_agy_prompt", False)):
            if not prompt_text:
                handler._send_json({"error": "请先输入一句话设定或知名 IP 名称"}, 400)
                return True
            handler._send_json(
                {
                    "ok": True,
                    "mode": "agy_prompt",
                    "kind": kind,
                    "agy_prompt": build_agy_quick_gen_prompt(kind, prompt_text, auto_start=auto_start),
                }
            )
            return True
        profile_id = str(body.get("profile_id") or "").strip() or None
        if kind == "character":
            res = generate_ip_character(store, prompt_text, profile_id=profile_id, auto_start=auto_start)
        else:
            res = generate_ip_scenario(store, prompt_text, profile_id=profile_id, auto_start=auto_start)
        handler._send_json(res)
        return True

    if path == "/api/novel/prefetch_config":
        from core.session import DEFAULT_DISTILL_PREFETCH_CONFIG, normalize_distill_prefetch_config

        src = body.get("distill_prefetch") if isinstance(body.get("distill_prefetch"), dict) else body
        if not isinstance(src, dict):
            handler._send_json({"error": "请求体必须为 JSON 对象"}, 400)
            return True

        with store._store_lock():
            gcfg = store.get_config()
            cur = dict(DEFAULT_DISTILL_PREFETCH_CONFIG)
            if isinstance(gcfg.get("distill_prefetch"), dict):
                cur.update(gcfg["distill_prefetch"])

            for bool_field in ("enabled", "auto_micro_distill_on_enter"):
                if bool_field in src:
                    raw_val = src.get(bool_field)
                    if isinstance(raw_val, bool):
                        cur[bool_field] = raw_val
                    elif isinstance(raw_val, (int, float)) and raw_val in (0, 1):
                        cur[bool_field] = bool(raw_val)
                    elif isinstance(raw_val, str) and raw_val.strip().lower() in ("true", "false", "1", "0", "yes", "no", "on", "off"):
                        cur[bool_field] = raw_val.strip().lower() in ("true", "1", "yes", "on")
                    else:
                        handler._send_json({"error": f"{bool_field} 必须为布尔值"}, 400)
                        return True

            for field, lo, hi, label in (
                ("lookahead_steps", 1, 3, "提前预蒸幕数 (lookahead_steps)"),
                ("workshop_initial_acts", 1, 5, "首蒸幕数 (workshop_initial_acts)"),
                ("cooldown_sec_on_rate_limit", 10, 300, "限流冷却秒数 (cooldown_sec_on_rate_limit)"),
            ):
                if field in src and src.get(field) not in (None, ""):
                    raw_val = src.get(field)
                    if isinstance(raw_val, bool):
                        handler._send_json({"error": f"{label} 必须为整数"}, 400)
                        return True
                    try:
                        iv = int(raw_val)
                    except (TypeError, ValueError):
                        handler._send_json({"error": f"{label} 必须为整数"}, 400)
                        return True
                    if iv < lo or iv > hi:
                        handler._send_json({"error": f"{label} 必须在 {lo}～{hi} 之间"}, 400)
                        return True
                    cur[field] = iv

            norm = normalize_distill_prefetch_config(cur)
            gcfg["distill_prefetch"] = norm
            store.save_config(gcfg)

        handler._send_json({"ok": True, "distill_prefetch": norm, **norm})
        return True

    if path == "/api/novel/prefetch_trigger":
        from core.direct_read import trigger_act_prefetch

        raw_act_idx = body.get("act_idx")
        parsed_act_idx: int | None = None
        if raw_act_idx not in (None, ""):
            try:
                parsed_act_idx = int(raw_act_idx)
            except (TypeError, ValueError):
                handler._send_json({"error": "act_idx 必须为整数"}, 400)
                return True
        res = trigger_act_prefetch(
            store,
            session_id=str(body.get("session_id") or "").strip() or None,
            act_idx=parsed_act_idx,
            force=bool(body.get("force", False)),
        )
        handler._send_json(res)
        return True

    if path == "/api/novel/micro_distill_act":
        from core.direct_read import micro_distill_act

        res = micro_distill_act(
            store,
            session_id=str(body.get("session_id") or "").strip() or None,
            act_id=str(body.get("act_id") or "").strip(),
            profile_id=str(body.get("profile_id") or "").strip(),
            force=bool(body.get("force", False)),
            wait=bool(body.get("wait", False)),
        )
        handler._send_json(res)
        return True

    if path == "/api/session/act_switch_settings":
        sid = str(body.get("session_id") or "").strip() or None
        with store._store_lock():
            cfg = store.get_config()
            if "auto_dossier_on_act_end" in body:
                enabled = bool(body.get("auto_dossier_on_act_end", False))
            elif "auto_archive_on_act_switch" in body:
                enabled = bool(body.get("auto_archive_on_act_switch", False))
            else:
                enabled = bool(cfg.get("auto_dossier_on_act_end", cfg.get("auto_archive_on_act_switch", False)))
            if "auto_archive_keep_recent" in body:
                try:
                    keep_recent = max(1, min(10, int(body.get("auto_archive_keep_recent") or 3)))
                except (TypeError, ValueError):
                    keep_recent = 3
            else:
                try:
                    keep_recent = max(1, min(10, int(cfg.get("auto_archive_keep_recent") or 3)))
                except (TypeError, ValueError):
                    keep_recent = 3
            if "auto_opening_on_act_switch" in body:
                auto_opening = bool(body.get("auto_opening_on_act_switch", False))
            else:
                auto_opening = bool(cfg.get("auto_opening_on_act_switch", False))
            if "auto_summary_on_act_end" in body:
                auto_summary = bool(body.get("auto_summary_on_act_end", True))
            else:
                auto_summary = bool(cfg.get("auto_summary_on_act_end", True))
            if "auto_facts_on_act_end" in body:
                auto_facts = bool(body.get("auto_facts_on_act_end", True))
            else:
                auto_facts = bool(cfg.get("auto_facts_on_act_end", True))

            def _parse_nonneg(key: str, default: int) -> int:
                raw_v = body.get(key) if key in body else cfg.get(key, default)
                try:
                    return max(0, int(raw_v))
                except (TypeError, ValueError):
                    return default

            retention_limit = _parse_nonneg("key_facts_retention_limit", 120)
            inject_limit = _parse_nonneg("key_facts_inject_limit", 20)

            cfg["auto_archive_on_act_switch"] = enabled
            cfg["auto_dossier_on_act_end"] = enabled
            cfg["auto_archive_keep_recent"] = keep_recent
            cfg["auto_opening_on_act_switch"] = auto_opening
            cfg["auto_summary_on_act_end"] = auto_summary
            cfg["auto_facts_on_act_end"] = auto_facts
            cfg["key_facts_retention_limit"] = retention_limit
            cfg["key_facts_inject_limit"] = inject_limit
            store.save_config(cfg)
            target_sid = sid or cfg.get("active_session")
            if target_sid:
                try:
                    sess = store.get_session(target_sid)
                    if isinstance(sess, dict):
                        sess["auto_archive_on_act_switch"] = enabled
                        sess["auto_dossier_on_act_end"] = enabled
                        sess["auto_archive_keep_recent"] = keep_recent
                        sess["auto_opening_on_act_switch"] = auto_opening
                        sess["auto_summary_on_act_end"] = auto_summary
                        sess["auto_facts_on_act_end"] = auto_facts
                        sess["key_facts_retention_limit"] = retention_limit
                        sess["key_facts_inject_limit"] = inject_limit
                        store.save_session(sess)
                except Exception:
                    pass
        handler._send_json(
            {
                "ok": True,
                "auto_archive_on_act_switch": enabled,
                "auto_dossier_on_act_end": enabled,
                "auto_archive_keep_recent": keep_recent,
                "auto_opening_on_act_switch": auto_opening,
                "auto_summary_on_act_end": auto_summary,
                "auto_facts_on_act_end": auto_facts,
                "key_facts_retention_limit": retention_limit,
                "key_facts_inject_limit": inject_limit,
            }
        )
        return True

    if path == "/api/session/act_transition_step":
        import uuid as _uuid
        from core.direct_read import (
            append_free_continue_act,
            archive_early_floors_to_dossier,
            commit_pending_act_if_ready,
            extend_direct_read_acts,
            get_scenario_coverage,
            micro_distill_act,
            trigger_act_prefetch,
        )
        from core.llm_api import (
            LLMApiManager,
            build_chat_messages,
            parse_tavern_meta,
            stream_llm_completion,
        )

        sid = str(body.get("session_id") or "").strip() or None
        try:
            step = int(body.get("step") or 0)
        except (TypeError, ValueError):
            step = 0
        if step not in (1, 2, 3):
            handler._send_json({"ok": False, "error": "step 必须为 1、2 或 3"}, 400)
            return True
        run_id = str(body.get("run_id") or "").strip() or _uuid.uuid4().hex[:10]
        use_llm = bool(body.get("use_llm", True))
        with store._store_lock():
            try:
                sess = store.get_session(sid) if sid else (store.get_session() if store.get_config().get("active_session") else None)
            except Exception:
                sess = None
            if not isinstance(sess, dict):
                handler._send_json({"ok": False, "error": "未找到目标会话"}, 404)
                return True
            sc = sess.get("scenario")
            if not isinstance(sc, dict):
                handler._send_json({"ok": False, "error": "当前会话未挂载剧本"}, 400)
                return True

            acts = sc.get("acts") or []
            active_pos = next((i for i, a in enumerate(acts) if isinstance(a, dict) and a.get("status") == "active"), -1)
            cur_act_before = acts[active_pos] if active_pos >= 0 else None
            prev_title_default = str((cur_act_before or {}).get("title") or "上一幕").strip()

            pipe = sess.get("act_transition_pipeline")
            if not isinstance(pipe, dict) or pipe.get("run_id") != run_id:
                pipe = {
                    "run_id": run_id,
                    "from_act_title": prev_title_default,
                    "to_act_title": "",
                    "to_act_id": "",
                    "to_act_index": -1,
                    "steps": {},
                }
            steps_map = pipe.setdefault("steps", {})
            step_key = str(step)
            existing_step = steps_map.get(step_key) if isinstance(steps_map.get(step_key), dict) else None
            if existing_step and existing_step.get("status") in ("done", "skipped"):
                handler._send_json(
                    {
                        "ok": True,
                        "cached": True,
                        "step": step,
                        "run_id": run_id,
                        "step_result": existing_step,
                        "pipeline": pipe,
                    }
                )
                return True
            sess_id = sess["id"]

        if step == 1:
            cfg_now = store.get_config()
            raw_keep = body.get("keep_recent")
            if raw_keep is None:
                raw_keep = sess.get("auto_archive_keep_recent") or cfg_now.get("auto_archive_keep_recent") or 3
            try:
                keep_n = max(1, min(10, int(raw_keep)))
            except (TypeError, ValueError):
                keep_n = 3
            try:
                d_res = archive_early_floors_to_dossier(
                    store,
                    session_id=sess["id"],
                    keep_recent=keep_n,
                    dossier_title=f"{pipe.get('from_act_title') or '上一幕'} · 换幕归档",
                    use_llm=use_llm,
                )
                step_info = {
                    "status": "done",
                    "dossier_id": d_res.get("dossier_id"),
                    "archived_count": int(d_res.get("archived_count") or 0),
                    "kept_recent": keep_n,
                    "summary_mode": d_res.get("summary_mode") or "local",
                    "detail": f"已压缩 {int(d_res.get('archived_count') or 0)} 楼进回忆录（{ 'AI因果纪要' if d_res.get('summary_mode') == 'llm' else '本地摘录' }），保留末尾 {keep_n} 楼衔接",
                }
            except ValueError as ve:
                step_info = {
                    "status": "skipped",
                    "archived_count": 0,
                    "kept_recent": keep_n,
                    "detail": str(ve) or "当前无需压缩早期楼层，已自动跳过",
                }
            except Exception as exc:
                step_info = {"status": "failed", "error": str(exc), "detail": f"压缩失败：{exc}"}
                steps_map[step_key] = step_info
                with store._store_lock():
                    sess = store.get_session(sess_id)
                    cur_pipe = sess.get("act_transition_pipeline")
                    if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                        cur_pipe.setdefault("steps", {})[step_key] = step_info
                        pipe = cur_pipe
                    else:
                        sess["act_transition_pipeline"] = pipe
                    store.save_session(sess)
                handler._send_json({"ok": False, "step": 1, "run_id": run_id, "retryable": True, "error": str(exc), "step_result": step_info, "pipeline": pipe}, 500)
                return True

            steps_map[step_key] = step_info
            with store._store_lock():
                sess = store.get_session(sess_id)
                cur_pipe = sess.get("act_transition_pipeline")
                if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                    cur_pipe.setdefault("steps", {})[step_key] = step_info
                    pipe = cur_pipe
                else:
                    sess["act_transition_pipeline"] = pipe
                store.save_session(sess)
            handler._send_json({"ok": True, "step": 1, "run_id": run_id, "step_result": step_info, "pipeline": pipe})
            return True

        if step == 2:
            try:
                from core.session import get_distill_prefetch_config

                # Short-lock Phase A: idempotent act reuse / activation and immediate pipeline save
                with store._store_lock():
                    sess = store.get_session(sess_id)
                    sc = sess.get("scenario") or {}
                    acts = sc.get("acts") or []
                    nid = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
                    pf_cfg = get_distill_prefetch_config(store, sess)
                    auto_enter_distill = bool(pf_cfg.get("auto_micro_distill_on_enter", True))
                    prefetch_enabled = bool(pf_cfg.get("enabled", True))

                    cur_pipe = sess.get("act_transition_pipeline")
                    if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                        pipe = cur_pipe
                        steps_map = pipe.setdefault("steps", {})

                    reused_act_id = str(pipe.get("to_act_id") or "").strip()
                    cur_act = None
                    next_idx = -1
                    if reused_act_id:
                        for j, a in enumerate(acts):
                            if isinstance(a, dict) and str(a.get("id") or "") == reused_act_id:
                                if a.get("status") != "active":
                                    a["status"] = "active"
                                cur_act = a
                                next_idx = j
                                break

                    if cur_act is None:
                        active_pos = next((i for i, a in enumerate(acts) if isinstance(a, dict) and a.get("status") == "active"), -1)
                        if active_pos >= 0:
                            acts[active_pos]["status"] = "done"
                            for j in range(active_pos + 1, len(acts)):
                                if isinstance(acts[j], dict) and acts[j].get("status") != "done":
                                    acts[j]["status"] = "active"
                                    cur_act = acts[j]
                                    next_idx = j
                                    break
                        else:
                            for j, a in enumerate(acts):
                                if isinstance(a, dict) and a.get("status") == "pending":
                                    a["status"] = "active"
                                    cur_act = a
                                    next_idx = j
                                    break

                    if cur_act is not None:
                        if auto_enter_distill and next_idx >= 0:
                            try:
                                commit_pending_act_if_ready(store, sess, next_idx)
                            except Exception:
                                pass
                        pipe["to_act_id"] = str(cur_act.get("id") or "")
                        pipe["to_act_title"] = str(cur_act.get("title") or f"第 {next_idx + 1} 幕")
                        pipe["to_act_index"] = next_idx
                        sess["act_transition_pipeline"] = pipe
                        store.save_session(sess)

                    need_extend = (cur_act is None or next_idx >= max(0, len(acts) - 2)) and bool(nid)
                    fetch_online_ext = cur_act is None
                    sc_copy_for_ext = copy.deepcopy(sc) if need_extend else None

                # Lock-free Phase B: optional novel chapter extension (may fetch online)
                if need_extend and sc_copy_for_ext is not None:
                    ext_new = None
                    try:
                        ext_new = extend_direct_read_acts(
                            store,
                            sc_copy_for_ext,
                            nid,
                            batch_size=int(body.get("batch_size") or 40),
                            fetch_online=fetch_online_ext,
                        )
                    except Exception:
                        ext_new = None
                    if ext_new:
                        with store._store_lock():
                            sess = store.get_session(sess_id)
                            sc = sess.get("scenario") or {}
                            existing_acts = sc.get("acts") or []
                            existing_ids = {str(a.get("id") or "") for a in existing_acts if isinstance(a, dict)}
                            for na in (sc_copy_for_ext.get("acts") or []):
                                if isinstance(na, dict) and str(na.get("id") or "") not in existing_ids:
                                    existing_acts.append(na)
                                    existing_ids.add(str(na.get("id") or ""))
                            sc["acts"] = existing_acts
                            for meta_k in ("has_more_acts", "last_extend_source", "last_extend_error", "next_chapter_idx"):
                                if meta_k in sc_copy_for_ext:
                                    sc[meta_k] = sc_copy_for_ext[meta_k]
                            if cur_act is None:
                                for j, a in enumerate(existing_acts):
                                    if isinstance(a, dict) and a.get("status") == "pending":
                                        a["status"] = "active"
                                        cur_act = a
                                        next_idx = j
                                        break
                                if cur_act is not None:
                                    if auto_enter_distill and next_idx >= 0:
                                        try:
                                            commit_pending_act_if_ready(store, sess, next_idx)
                                        except Exception:
                                            pass
                                    pipe["to_act_id"] = str(cur_act.get("id") or "")
                                    pipe["to_act_title"] = str(cur_act.get("title") or f"第 {next_idx + 1} 幕")
                                    pipe["to_act_index"] = next_idx
                                    sess["act_transition_pipeline"] = pipe
                            store.save_session(sess)

                # Short-lock Phase C: if still no act, append free-continue act and persist immediately
                if cur_act is None:
                    with store._store_lock():
                        sess = store.get_session(sess_id)
                        sc = sess.get("scenario") or {}
                        cur_act = append_free_continue_act(store, sc, activate=True, session=sess)
                        acts = sc.get("acts") or []
                        next_idx = next((i for i, a in enumerate(acts) if a is cur_act), len(acts) - 1)
                        pipe["to_act_id"] = str((cur_act or {}).get("id") or "")
                        pipe["to_act_title"] = str((cur_act or {}).get("title") or f"第 {next_idx + 1} 幕")
                        pipe["to_act_index"] = next_idx
                        sess["act_transition_pipeline"] = pipe
                        store.save_session(sess)

                new_act_id = str((cur_act or {}).get("id") or "")
                new_act_title = str((cur_act or {}).get("title") or f"第 {next_idx + 1} 幕")
                distill_note = "已激活新幕"
                # Lock-free Phase D: optional micro-distillation & background prefetch
                if not auto_enter_distill and nid and new_act_id and not (cur_act or {}).get("micro_distilled"):
                    distill_note = "已激活新幕（已关闭自动蒸本幕，跳过微蒸馏）"
                elif auto_enter_distill and use_llm and nid and new_act_id and not (cur_act or {}).get("micro_distilled"):
                    try:
                        md_res = micro_distill_act(store, session_id=sess_id, act_id=new_act_id, force=False, wait=True)
                        if isinstance(md_res, dict) and md_res.get("ok"):
                            distill_note = "已读原著完成新幕微蒸世界书与大纲"
                        elif isinstance(md_res, dict) and md_res.get("error"):
                            distill_note = f"已激活新幕（微蒸降级：{md_res.get('error')}）"
                    except Exception as md_exc:
                        distill_note = f"已激活新幕（微蒸降级：{md_exc}）"
                if prefetch_enabled:
                    try:
                        trigger_act_prefetch(store, sess_id)
                    except Exception:
                        pass

                step_info = {
                    "status": "done",
                    "to_act_id": new_act_id,
                    "to_act_title": new_act_title,
                    "to_act_index": next_idx,
                    "detail": f"进入「{new_act_title}」· {distill_note}",
                }
                with store._store_lock():
                    sess = store.get_session(sess_id)
                    cur_pipe = sess.get("act_transition_pipeline")
                    if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                        pipe = cur_pipe
                    pipe["to_act_id"] = new_act_id
                    pipe["to_act_title"] = new_act_title
                    pipe["to_act_index"] = next_idx
                    pipe.setdefault("steps", {})[step_key] = step_info
                    sess["act_transition_pipeline"] = pipe
                    store.save_session(sess)
                    sc_final = sess.get("scenario") or sc
                    cur_act_final = next(
                        (a for a in (sc_final.get("acts") or []) if isinstance(a, dict) and str(a.get("id") or "") == new_act_id),
                        cur_act,
                    )
                    cov = get_scenario_coverage(store.root, sc_final)
                handler._send_json({"ok": True, "step": 2, "run_id": run_id, "active_act": cur_act_final, "coverage": cov, "step_result": step_info, "pipeline": pipe})
                return True
            except Exception as exc:
                step_info = {"status": "failed", "error": str(exc), "detail": f"换幕蒸馏失败：{exc}"}
                steps_map[step_key] = step_info
                try:
                    with store._store_lock():
                        sess = store.get_session(sess_id)
                        cur_pipe = sess.get("act_transition_pipeline")
                        if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                            cur_pipe.setdefault("steps", {})[step_key] = step_info
                            pipe = cur_pipe
                        else:
                            sess["act_transition_pipeline"] = pipe
                        store.save_session(sess)
                except Exception:
                    pass
                handler._send_json({"ok": False, "step": 2, "run_id": run_id, "retryable": True, "error": str(exc), "step_result": step_info, "pipeline": pipe}, 500)
                return True

        # Step 3: generate opening prose for the new act
        try:
            api_mgr = LLMApiManager(store)
            writer_prof = api_mgr.resolve_role_client("writer") if use_llm else None
            if not isinstance(writer_prof, dict) or (not writer_prof.get("api_key") and not writer_prof.get("base_url")):
                step_info = {"status": "skipped", "detail": "未配置主写作 API，已跳过自动生成新幕开场正文"}
                steps_map[step_key] = step_info
                with store._store_lock():
                    sess = store.get_session(sess_id)
                    cur_pipe = sess.get("act_transition_pipeline")
                    if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                        cur_pipe.setdefault("steps", {})[step_key] = step_info
                        pipe = cur_pipe
                    else:
                        sess["act_transition_pipeline"] = pipe
                    store.save_session(sess)
                handler._send_json({"ok": True, "step": 3, "run_id": run_id, "step_result": step_info, "pipeline": pipe})
                return True

            act_title = str(pipe.get("to_act_title") or "新的一幕").strip()
            opening_cue = f"【换幕转场】正式进入「{act_title}」，请自然承接上一幕尾声并开启本幕开场剧情。"
            prep = store.prepare_turn(user_input=opening_cue, session_id=sess_id)
            sys_p, msgs = build_chat_messages(prep=prep, user_input=opening_cue, enable_meta_sync=True)
            raw_out = "".join(stream_llm_completion(writer_prof, sys_p, msgs))
            prose, meta = parse_tavern_meta(raw_out)
            if not prose.strip():
                raise RuntimeError("主模型返回空开场正文")

            meta_dict = meta if isinstance(meta, dict) else {}
            state_patch: dict[str, Any] = {}
            for k in ("mood", "location", "time", "weather", "outfit", "inner_thought"):
                if meta_dict.get(k) not in (None, ""):
                    state_patch[k] = str(meta_dict[k])
            if meta_dict.get("affection_delta") not in (None, "", 0):
                try:
                    state_patch["affection_delta"] = int(meta_dict["affection_delta"])
                except (ValueError, TypeError):
                    pass
            if isinstance(meta_dict.get("custom"), dict) and meta_dict["custom"]:
                state_patch["custom"] = {str(k): str(v) for k, v in meta_dict["custom"].items()}
            if meta_dict.get("inventory_add"):
                state_patch["inventory_add"] = meta_dict["inventory_add"]
            if meta_dict.get("inventory_remove"):
                state_patch["inventory_remove"] = meta_dict["inventory_remove"]

            raw_choices = meta_dict.get("choices")
            choices_list = (
                [str(x).strip() for x in raw_choices if str(x).strip()] or None
                if isinstance(raw_choices, list)
                else None
            )

            store.commit_turn(
                user_input=opening_cue,
                assistant_reply=prose,
                session_id=sess_id,
                node_title=f"开场 · {act_title[:16]}",
                state_patch=state_patch or None,
                choices=choices_list,
            )
            step_info = {"status": "done", "chars": len(prose), "detail": f"已生成「{act_title}」开场正文（{len(prose)} 字）"}
            steps_map[step_key] = step_info
            with store._store_lock():
                sess = store.get_session(sess_id)
                cur_pipe = sess.get("act_transition_pipeline")
                if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                    cur_pipe.setdefault("steps", {})[step_key] = step_info
                    pipe = cur_pipe
                else:
                    sess["act_transition_pipeline"] = pipe
                store.save_session(sess)
            handler._send_json({"ok": True, "step": 3, "run_id": run_id, "step_result": step_info, "pipeline": pipe})
            return True
        except Exception as exc:
            step_info = {"status": "failed", "error": str(exc), "detail": f"生成开场正文失败：{exc}"}
            steps_map[step_key] = step_info
            try:
                with store._store_lock():
                    sess = store.get_session(sess_id)
                    cur_pipe = sess.get("act_transition_pipeline")
                    if isinstance(cur_pipe, dict) and cur_pipe.get("run_id") == run_id:
                        cur_pipe.setdefault("steps", {})[step_key] = step_info
                        pipe = cur_pipe
                    else:
                        sess["act_transition_pipeline"] = pipe
                    store.save_session(sess)
            except Exception:
                pass
            handler._send_json({"ok": False, "step": 3, "run_id": run_id, "retryable": True, "error": str(exc), "step_result": step_info, "pipeline": pipe}, 500)
            return True

    if path == "/api/session/archive_dossier":
        from core.direct_read import archive_early_floors_to_dossier

        res = archive_early_floors_to_dossier(
            store,
            session_id=str(body.get("session_id") or "").strip() or None,
            keep_recent=int(body.get("keep_recent") or 40),
            dossier_title=str(body.get("dossier_title") or ""),
        )
        handler._send_json({"ok": True, **res})
        return True

    if path == "/api/session/next_act":
        from core.direct_read import (
            append_free_continue_act,
            commit_pending_act_if_ready,
            extend_direct_read_acts,
            get_scenario_coverage,
            trigger_act_prefetch,
        )

        sid = str(body.get("session_id") or "").strip() or None
        use_llm = bool(body.get("use_llm", True))
        try:
            sess = store.get_session(sid) if sid else (store.get_session() if store.get_config().get("active_session") else None)
        except Exception:
            sess = None
        if not isinstance(sess, dict):
            handler._send_json({"ok": False, "error": "未找到目标会话"}, 404)
            return True
        sc = sess.get("scenario")
        if not isinstance(sc, dict):
            handler._send_json({"ok": False, "error": "当前会话未挂载剧本"}, 400)
            return True

        acts = sc.get("acts") or []
        nid = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
        prev_act: dict[str, Any] | None = None
        cur_act: dict[str, Any] | None = None
        next_idx = -1
        source_used = "existing"
        warning_msg = ""

        # 1. Mark current active act done and advance to the next pending act if one exists
        active_pos = next((i for i, a in enumerate(acts) if isinstance(a, dict) and a.get("status") == "active"), -1)
        if active_pos >= 0:
            prev_act = acts[active_pos]
            prev_act["status"] = "done"
            for j in range(active_pos + 1, len(acts)):
                if isinstance(acts[j], dict) and acts[j].get("status") != "done":
                    acts[j]["status"] = "active"
                    cur_act = acts[j]
                    next_idx = j
                    break
        else:
            for j, a in enumerate(acts):
                if isinstance(a, dict) and a.get("status") == "pending":
                    a["status"] = "active"
                    cur_act = a
                    next_idx = j
                    break

        # 2. Lazily top up more novel acts when near the end or when no pending act remained
        if (cur_act is None or next_idx >= max(0, len(acts) - 2)) and nid:
            try:
                ext_new = extend_direct_read_acts(
                    store,
                    sc,
                    nid,
                    batch_size=int(body.get("batch_size") or 40),
                    fetch_online=(cur_act is None),
                )
                acts = sc.get("acts") or acts
                if cur_act is None and ext_new:
                    for j, a in enumerate(acts):
                        if isinstance(a, dict) and a.get("status") == "pending":
                            a["status"] = "active"
                            cur_act = a
                            next_idx = j
                            source_used = str(sc.get("last_extend_source") or "novel")
                            break
                elif sc.get("last_extend_error"):
                    warning_msg = str(sc.get("last_extend_error") or "").strip()
            except Exception as exc:
                warning_msg = f"续切原著章节失败：{exc}"
                sc["last_extend_error"] = warning_msg

        # 3. If still no next act, generate an AI free-continue act (respecting use_llm)
        from core.session import get_distill_prefetch_config

        pf_cfg = get_distill_prefetch_config(store, sess)
        auto_enter_distill = bool(pf_cfg.get("auto_micro_distill_on_enter", True))
        prefetch_enabled = bool(pf_cfg.get("enabled", True))

        if cur_act is None:
            ai_title = ""
            ai_goal = ""
            ai_hints = ""
            if use_llm:
                try:
                    from core.llm_api import LLMApiManager, stream_llm_completion
                    from core.direct_read import extract_json_object

                    api_mgr = LLMApiManager(store)
                    profile = api_mgr.resolve_role_client("extractor")
                    if profile:
                        last_a = prev_act or (acts[-1] if acts else {})
                        mem_sum = str(sess.get("memory_summary") or "")[:500]
                        usr_p = (
                            f"剧本：《{sc.get('name', '')}》\n"
                            f"上一幕：{last_a.get('title', '')}（目标：{last_a.get('goal', '')}）\n"
                            f"近期剧情摘要：{mem_sum or '无'}\n"
                            '请为下一阶段自由演进设计1幕精简 JSON：{"title":"幕标题","goal":"核心目标(30-70字)","hints":"推进提示(20-50字)"}'
                        )
                        run_p = dict(profile)
                        run_p["max_tokens"] = 400
                        run_p["temperature"] = 0.6
                        raw = "".join(stream_llm_completion(run_p, "你是简洁的互动剧本策划，只输出JSON。", [{"role": "user", "content": usr_p}]))
                        parsed = extract_json_object(raw)
                        ai_title = str(parsed.get("title") or "").strip()
                        ai_goal = str(parsed.get("goal") or "").strip()
                        ai_hints = str(parsed.get("hints") or "").strip()
                except Exception:
                    pass
            cur_act = append_free_continue_act(
                store,
                sc,
                title=ai_title,
                goal=ai_goal,
                hints=ai_hints,
                activate=True,
                session=sess,
            )
            acts = sc.get("acts") or acts
            next_idx = next((i for i, a in enumerate(acts) if a is cur_act), len(acts) - 1)
            source_used = "ai_continue"
        else:
            if auto_enter_distill and next_idx >= 0:
                try:
                    commit_pending_act_if_ready(store, sess, next_idx)
                except Exception:
                    pass
            store.save_session(sess)

        # 4. Trigger next-act background prefetch (for direct-read / workshop novels)
        if prefetch_enabled:
            try:
                trigger_act_prefetch(store, sess["id"])
            except Exception:
                pass

        cov = get_scenario_coverage(store.root, sc)
        act_title = str((cur_act or {}).get("title") or "")
        handler._send_json(
            {
                "ok": True,
                "advanced": True,
                "source": source_used,
                "prev_act": prev_act,
                "active_act": cur_act,
                "act_index": next_idx,
                "total_acts": len(acts),
                "coverage": cov,
                "warning": warning_msg,
                "message": f"▶ 已进入下一幕：{act_title}" if act_title else "▶ 已进入下一幕",
            }
        )
        return True

    if path == "/api/session/extend_act":
        from core.direct_read import (
            append_free_continue_act,
            extend_direct_read_acts,
            get_scenario_coverage,
        )

        sid = str(body.get("session_id") or "").strip() or None
        mode = str(body.get("mode") or "auto").strip().lower()
        if mode not in ("auto", "novel", "ai"):
            mode = "auto"

        try:
            sess = store.get_session(sid) if sid else (store.get_session() if store.get_config().get("active_session") else None)
        except Exception:
            sess = None
        if not isinstance(sess, dict):
            handler._send_json({"ok": False, "error": "未找到目标会话"}, 404)
            return True
        sc = sess.get("scenario")
        if not isinstance(sc, dict):
            handler._send_json({"ok": False, "error": "当前会话未挂载剧本"}, 400)
            return True

        acts = sc.get("acts") or []
        nid = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
        new_acts: list[dict[str, Any]] = []
        source_used = ""
        warning_msg = ""

        if mode in ("auto", "novel") and nid:
            try:
                new_acts = extend_direct_read_acts(
                    store,
                    sc,
                    nid,
                    batch_size=int(body.get("batch_size") or 40),
                )
                source_used = str(sc.get("last_extend_source") or "novel")
                warning_msg = str(sc.get("last_extend_error") or "").strip()
            except Exception as exc:
                warning_msg = f"续切原著章节失败：{exc}"
                sc["last_extend_error"] = warning_msg

        if new_acts:
            acts = sc.get("acts") or acts
            cur_act = next((a for a in acts if a.get("status") == "active"), None)
            if cur_act is None:
                for a in acts:
                    if a.get("status") == "pending":
                        a["status"] = "active"
                        cur_act = a
                        break
            store.save_session(sess)
            cov = get_scenario_coverage(store.root, sc)
            src_label = "书源缓存" if source_used.startswith("online") else "后续章节"
            handler._send_json(
                {
                    "ok": True,
                    "source": source_used or "novel",
                    "added_count": len(new_acts),
                    "new_acts": new_acts,
                    "active_act": cur_act,
                    "coverage": cov,
                    "warning": warning_msg,
                    "message": f"📚 已从{src_label}续切 {len(new_acts)} 幕新剧情",
                }
            )
            return True

        if mode == "novel":
            store.save_session(sess)
            cov = get_scenario_coverage(store.root, sc)
            handler._send_json(
                {
                    "ok": False,
                    "source": "none",
                    "added_count": 0,
                    "coverage": cov,
                    "warning": warning_msg,
                    "error": warning_msg or "没有更多可切的本地或已缓存章节",
                }
            )
            return True

        # Fall back to AI free-continuation act (or explicit mode == "ai")
        ai_title = str(body.get("title") or "").strip()
        ai_goal = str(body.get("goal") or "").strip()
        ai_hints = str(body.get("hints") or "").strip()
        ai_loc = str(body.get("location") or "").strip()
        ai_time = str(body.get("time") or "").strip()

        # Optional lightweight LLM draft if caller didn't supply title/goal and API profile exists
        if not ai_title and not ai_goal and bool(body.get("use_llm", False)):
            try:
                from core.llm_api import LLMApiManager, stream_llm_completion
                from core.direct_read import extract_json_object

                api_mgr = LLMApiManager(store)
                profile = api_mgr.resolve_role_client("extractor")
                if profile:
                    last_act = acts[-1] if acts else {}
                    mem_sum = str(sess.get("memory_summary") or "")[:500]
                    usr_p = (
                        f"剧本：《{sc.get('name', '')}》\n"
                        f"上一幕：{last_act.get('title', '')}（目标：{last_act.get('goal', '')}）\n"
                        f"近期剧情摘要：{mem_sum or '无'}\n"
                        '请为下一阶段自由演进设计1幕精简 JSON：{"title":"幕标题","goal":"核心目标(30-70字)","hints":"推进提示(20-50字)"}'
                    )
                    run_p = dict(profile)
                    run_p["max_tokens"] = 400
                    run_p["temperature"] = 0.6
                    raw = "".join(stream_llm_completion(run_p, "你是简洁的互动剧本策划，只输出JSON。", [{"role": "user", "content": usr_p}]))
                    parsed = extract_json_object(raw)
                    ai_title = str(parsed.get("title") or "").strip()
                    ai_goal = str(parsed.get("goal") or "").strip()
                    ai_hints = str(parsed.get("hints") or "").strip()
            except Exception:
                pass

        new_act = append_free_continue_act(
            store,
            sc,
            title=ai_title,
            goal=ai_goal,
            hints=ai_hints,
            location=ai_loc,
            time=ai_time,
            activate=True,
            session=sess,
        )
        cov = get_scenario_coverage(store.root, sc)
        handler._send_json(
            {
                "ok": True,
                "source": "ai_continue",
                "added_count": 1,
                "new_acts": [new_act],
                "active_act": new_act,
                "coverage": cov,
                "warning": warning_msg,
                "message": f"✦ 已自由续建新幕：{new_act['title']}",
            }
        )
        return True

    if path == "/api/llm/novel_distill_stream":
        handler._handle_llm_novel_distill_stream(body)
        return True

    return False
