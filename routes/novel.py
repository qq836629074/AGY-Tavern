"""Novel direct-read, /m reader, import/export, quick-gen & Edge-TTS HTTP routes."""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import ParseResult, parse_qs, quote, unquote

from core.exporter import export_session_html, export_session_markdown, inspect_session_export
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
        recover_agy = (engine_mode != "api") and (recover_raw not in ("0", "false", "no"))
        include_player = include_player_raw not in ("0", "false", "no")
        if fmt in ("md", "markdown"):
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

            if "enabled" in src:
                raw_en = src.get("enabled")
                if isinstance(raw_en, bool):
                    cur["enabled"] = raw_en
                elif isinstance(raw_en, (int, float)) and raw_en in (0, 1):
                    cur["enabled"] = bool(raw_en)
                elif isinstance(raw_en, str) and raw_en.strip().lower() in ("true", "false", "1", "0", "yes", "no", "on", "off"):
                    cur["enabled"] = raw_en.strip().lower() in ("true", "1", "yes", "on")
                else:
                    handler._send_json({"error": "enabled 必须为布尔值"}, 400)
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

    if path == "/api/llm/novel_distill_stream":
        handler._handle_llm_novel_distill_stream(body)
        return True

    return False
