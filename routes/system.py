"""System, live state, LAN companion auth, updater & time-sense HTTP routes."""

from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.parse import ParseResult, parse_qs

from core.agy_cli import AgyCliManager
from core.companion import COMPANION
from core.time_sense import fetch_real_weather, normalize_time_sense_config
from core.tts_edge import EdgeTtsError, is_rate_str, list_voices, normalize_pitch, normalize_voice, synthesize_to_file
from core.updater import (
    APP_VERSION,
    apply_hot_update,
    check_for_updates,
    is_android_runtime,
    list_update_backups,
    load_deleted_builtins,
    open_update_backups_dir,
    restore_default_builtins,
    restore_update_backup,
)


def _send_edge_tts_audio(handler: Any, text: str, voice: str, rate: Any, pitch: Any) -> None:
    import re

    clean_text = str(text or "").strip()
    if not clean_text:
        handler._send_json({"ok": False, "error": "朗读文本不能为空"}, 400)
        return
    try:
        cache_dir = handler.store.root / "data" / ".cache" / "tts_edge"
        mp3_path = synthesize_to_file(
            text=clean_text,
            voice=normalize_voice(voice),
            rate=is_rate_str(rate),
            pitch=normalize_pitch(pitch),
            cache_dir=cache_dir,
            timeout=15.0,
        )
        raw = mp3_path.read_bytes()
    except EdgeTtsError as exc:
        code = int(getattr(exc, "status_code", 502) or 502)
        if code not in (400, 401, 403, 404, 429, 500, 502, 503, 504):
            code = 502
        handler._send_json({"ok": False, "error": str(exc), "status_code": code}, code)
        return
    except Exception as exc:
        handler._send_json({"ok": False, "error": f"Edge-TTS 合成失败: {exc}"}, 502)
        return

    total = len(raw)
    range_hdr = str(handler.headers.get("Range") or "").strip()
    m_rng = re.match(r"^bytes=(\d*)-(\d*)$", range_hdr)
    if m_rng and total > 0:
        start_s, end_s = m_rng.group(1), m_rng.group(2)
        if start_s == "" and end_s:
            suffix = min(total, int(end_s))
            start, end = max(0, total - suffix), total - 1
        else:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else (total - 1)
        if 0 <= start <= end < total:
            chunk = raw[start : end + 1]
            handler._send_bytes(
                chunk,
                "audio/mpeg",
                status=206,
                extra_headers={
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Cache-Control": "private, max-age=3600",
                },
            )
            return
    handler._send_bytes(
        raw,
        "audio/mpeg",
        status=200,
        extra_headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=3600",
        },
    )


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    import web_ui as w

    if path == "/api/tts/edge/voices":
        handler._send_json({"ok": True, "voices": list_voices()})
        return True

    if path == "/api/tts/edge/speak":
        qs = parse_qs(parsed.query)
        text = str((qs.get("text") or [""])[0])
        voice = str((qs.get("voice") or [""])[0])
        rate = (qs.get("rate") or [""])[0]
        pitch = (qs.get("pitch") or [""])[0]
        _send_edge_tts_audio(handler, text=text, voice=voice, rate=rate, pitch=pitch)
        return True

    if path == "/api/ping":
        handler._send_json(
            {"ok": True, "app": "agy-tavern", "version": APP_VERSION, "instance_id": w.INSTANCE_ID}
        )
        return True

    if path == "/api/companion/status":
        is_local = handler._is_loopback_client()
        st = COMPANION.get_status(include_secrets=is_local)
        st["is_local_client"] = is_local
        handler._send_json({"ok": True, "companion": st})
        return True

    if path == "/api/update/check":
        handler._send_json(check_for_updates(timeout=8.0))
        return True

    if path == "/api/update/backups":
        backups_dir = str((w.ROOT / "data" / "update_backups").resolve())
        handler._send_json(
            {
                "ok": True,
                "is_android": is_android_runtime(),
                "backups_dir": backups_dir,
                "backups": list_update_backups(w.ROOT),
            }
        )
        return True

    if path == "/api/builtins/deleted":
        handler._send_json({"ok": True, "paths": sorted(load_deleted_builtins(w.ROOT))})
        return True

    if path == "/api/time_sense/weather":
        cfg = handler.store.get_config()
        ts_cfg = normalize_time_sense_config(cfg.get("time_sense"))
        weather = None
        if ts_cfg["mode"] == "realtime" and ts_cfg["weather_enabled"] and ts_cfg["city"]:
            weather = fetch_real_weather(ts_cfg["city"], timeout=5.0)
        handler._send_json(
            {
                "ok": True,
                "mode": ts_cfg["mode"],
                "city": ts_cfg["city"],
                "weather_enabled": ts_cfg["weather_enabled"],
                "weather": weather,
                "suggested_ambiance": (weather or {}).get("ambiance") if weather else None,
            }
        )
        return True

    if path in ("/api/live", "/api/state"):
        is_local = handler._is_loopback_client()
        agy_mgr = AgyCliManager(handler.store)
        cli_allowed = handler._is_agy_cli_allowed_for_client(agy_mgr)
        scope_tag = "local" if is_local else ("lan_cli" if cli_allowed else "lan_nocli")
        etag = f"{w.compute_data_etag(handler.store)}-{scope_tag}"
        if path == "/api/live" and handler.headers.get("If-None-Match") == etag:
            handler._send_not_modified(etag)
            return True
        live_data = dict(w.build_state_payload(handler.store))
        if not cli_allowed:
            live_data["agy_cli"] = handler._restricted_agy_cli_payload()
        else:
            cli_copy = dict(live_data.get("agy_cli") or {})
            cli_copy["is_local_client"] = is_local
            cli_copy["lan_restricted"] = False
            live_data["agy_cli"] = cli_copy
        handler._send_json(live_data, etag=etag)
        return True

    return False


def handle_raw_post(handler: Any, path: str, parsed: ParseResult, ctype: str) -> bool:
    import web_ui as w

    if path != "/api/lan/auth":
        return False

    client_ip = str((handler.client_address or ("", 0))[0] or "unknown")
    locked_sec = w._lan_auth_check_rate_limit(client_ip)
    if locked_sec > 0:
        msg = f"尝试次数过多，请 {locked_sec} 秒后再试"
        if ctype == "application/json":
            handler._send_json({"ok": False, "error": msg, "retry_after": locked_sec}, 429)
        else:
            handler._send_bytes(w._lan_pin_login_html(msg), "text/html; charset=utf-8", status=429)
        return True
    raw = handler._read_raw_body(4096, label="PIN验证")
    pin_val = ""
    if ctype == "application/json":
        try:
            pin_val = str(json.loads(raw.decode("utf-8")).get("pin") or "").strip()
        except Exception:
            pin_val = ""
    else:
        qs_form = parse_qs(raw.decode("utf-8", errors="replace"))
        pin_val = str((qs_form.get("pin") or [""])[0]).strip()
    pin_ok = bool(
        (w.LAN_MODE_ENABLED and w.LAN_PIN_CODE and secrets.compare_digest(pin_val, w.LAN_PIN_CODE))
        or COMPANION.verify_pin(pin_val)
    )
    if pin_ok:
        from core.companion import make_lan_auth_cookie
        w._lan_auth_clear_failure(client_ip)
        auth_tok = COMPANION.auth_token or w.LAN_AUTH_TOKEN
        cookie_hdr = make_lan_auth_cookie(auth_tok)
        if ctype == "application/json":
            handler._send_bytes(
                json.dumps({"ok": True}).encode("utf-8"),
                "application/json; charset=utf-8",
                extra_headers={"Set-Cookie": cookie_hdr},
            )
        else:
            handler.send_response(302)
            handler.send_header("Location", "/m")
            handler.send_header("Set-Cookie", cookie_hdr)
            handler.end_headers()
    else:
        lock_now = w._lan_auth_record_failure(client_ip)
        err_txt = f"口令错误次数过多，已锁定 {lock_now} 秒" if lock_now else "口令错误，请核对电脑端显示的 6 位 PIN"
        status_code = 429 if lock_now else 401
        if ctype == "application/json":
            handler._send_json({"ok": False, "error": err_txt}, status_code)
        else:
            handler._send_bytes(w._lan_pin_login_html(err_txt), "text/html; charset=utf-8", status=status_code)
    return True


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    import web_ui as w

    store = handler.store

    if path == "/api/tts/edge/speak":
        _send_edge_tts_audio(
            handler,
            text=str(body.get("text") or ""),
            voice=str(body.get("voice") or ""),
            rate=body.get("rate"),
            pitch=body.get("pitch"),
        )
        return True

    if path == "/api/session/memory":
        res = store.update_session_memory(
            action=str(body.get("action") or "set_summary"),
            memory_summary=body.get("memory_summary") if "memory_summary" in body else None,
            fact_text=str(body.get("fact_text") or body.get("text") or ""),
            fact_index=body.get("fact_index"),
            fact_id=str(body.get("fact_id") or ""),
            pinned=body.get("pinned") if "pinned" in body else None,
            importance=body.get("importance") if "importance" in body else None,
            facts_list=body.get("facts_list") if isinstance(body.get("facts_list"), list) else None,
            session_id=body.get("session_id"),
        )
        handler._send_json({"ok": True, **res})
        return True

    if path == "/api/update/apply":
        if not handler._is_loopback_client():
            handler._send_json({"error": "为保护宿主机安全，版本更新仅允许电脑本机操作"}, 403)
            return True
        prefer_git = bool(body.get("prefer_git", False))
        res = apply_hot_update(w.ROOT, download_url=None, prefer_git=prefer_git)
        handler._send_json(res, status=200 if res.get("ok") else (409 if res.get("git_dirty") else 500))
        return True

    if path == "/api/update/backups/open":
        if not handler._is_loopback_client():
            handler._send_json({"ok": False, "error": "打开备份目录仅允许电脑本机操作"}, 403)
            return True
        bid = str(body.get("backup_id") or "").strip() or None
        res = open_update_backups_dir(w.ROOT, backup_id=bid)
        handler._send_json(res, status=200 if res.get("ok") else 400)
        return True

    if path == "/api/update/backups/restore":
        if not handler._is_loopback_client():
            handler._send_json({"ok": False, "error": "为保护宿主机安全，源码还原仅允许电脑本机操作"}, 403)
            return True
        bid = str(body.get("backup_id") or "").strip()
        res = restore_update_backup(w.ROOT, bid)
        handler._send_json(res, status=200 if res.get("ok") else 400)
        return True

    if path == "/api/builtins/restore_defaults":
        fetch_remote = bool(body.get("fetch_remote", False))
        if fetch_remote and not handler._is_loopback_client():
            handler._send_json({"ok": False, "error": "联网拉取默认预设仅允许电脑本机操作"}, 403)
            return True
        res = restore_default_builtins(w.ROOT, fetch_remote=fetch_remote)
        handler._send_json(res, status=200 if res.get("ok") else 500)
        return True

    if path == "/api/time_sense/config":
        cfg = store.get_config()
        ts_cfg = normalize_time_sense_config(body)
        cfg["time_sense"] = ts_cfg
        store.save_config(cfg)
        handler._send_json({"ok": True, "time_sense": ts_cfg})
        return True

    if path == "/api/mode":
        enabled = bool(body.get("tavern_mode"))
        cfg = store.get_config()
        active_sid = cfg.get("active_session")
        bound_cid = None
        if active_sid:
            try:
                s = store.get_session(session_id=active_sid)
                bound_cid = s.get("bound_conv_id")
            except Exception:
                bound_cid = None
        if bound_cid:
            store.set_binding(conv_id=bound_cid, session_id=active_sid, tavern_mode=enabled)
        else:
            store.set_binding(conv_id=None, session_id=active_sid, tavern_mode=enabled)
        handler._send_json({"ok": True, "bound_conv_id": bound_cid, "tavern_mode": enabled})
        return True

    if path == "/api/inspector/layout":
        act = str(body.get("action") or "replace").strip().lower()
        layout = store.mutate_inspector_layout(act, body)
        handler._send_json({"ok": True, "inspector_layout": layout})
        return True

    if path == "/api/companion/toggle":
        if not handler._is_loopback_client():
            handler._send_json({"error": "为保护宿主机安全，局域网伴侣开关仅允许在电脑本机操作"}, 403)
            return True
        want_on = bool(body.get("enabled", True))
        if want_on:
            pref_port = int(body["port"]) if body.get("port") else None
            custom_pin = str(body.get("pin") or "").strip()
            st = COMPANION.enable(preferred_port=pref_port, custom_pin=custom_pin)
        else:
            st = COMPANION.disable()
        if w.LAN_MODE_ENABLED:
            w.LAN_PIN_CODE = COMPANION.pin_code
            w.LAN_AUTH_TOKEN = COMPANION.auth_token
        st["is_local_client"] = True
        handler._send_json({"ok": True, "companion": st})
        return True

    if path == "/api/companion/rotate_pin":
        if not handler._is_loopback_client():
            handler._send_json({"error": "刷新局域网 PIN 仅允许在电脑本机操作"}, 403)
            return True
        st = COMPANION.rotate_pin(str(body.get("pin") or "").strip())
        if w.LAN_MODE_ENABLED:
            w.LAN_PIN_CODE = COMPANION.pin_code
            w.LAN_AUTH_TOKEN = COMPANION.auth_token
        st["is_local_client"] = True
        handler._send_json({"ok": True, "companion": st})
        return True

    if path == "/api/lan/logout":
        handler._send_bytes(
            json.dumps({"ok": True}).encode("utf-8"),
            "application/json; charset=utf-8",
            extra_headers={"Set-Cookie": "agy_lan_token=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"},
        )
        return True

    return False
