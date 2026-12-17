#!/usr/bin/env python3
"""AGY-Tavern Local Web UI Server (zero external dependencies, pure Python stdlib)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import ipaddress
import secrets
import socket
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
import urllib.request

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
WEB_DIR = ROOT / "web"


def _compute_instance_id() -> str:
    h = hashlib.sha256()
    h.update(str(ROOT.resolve()).lower().encode("utf-8"))
    for rel in ("web_ui.py", "core/llm_api.py", "core/session.py", "core/tavern_agent.py"):
        fp = ROOT / rel
        try:
            st = fp.stat()
            h.update(f"|{rel}:{st.st_mtime_ns}:{st.st_size}".encode("utf-8"))
        except OSError:
            h.update(f"|{rel}:missing".encode("utf-8"))
    return h.hexdigest()[:12]


INSTANCE_ID = _compute_instance_id()


def _is_same_url_origin(url_a: str, url_b: str) -> bool:
    """Return True only when two HTTP(S) URLs share exact (scheme, hostname, effective_port)."""
    try:
        pa = urlparse(str(url_a or "").strip())
        pb = urlparse(str(url_b or "").strip())
    except ValueError:
        return False
    sa, sb = (pa.scheme or "").lower(), (pb.scheme or "").lower()
    ha, hb = (pa.hostname or "").lower(), (pb.hostname or "").lower()
    if sa not in ("http", "https") or sa != sb or not ha or ha != hb:
        return False
    try:
        port_a = pa.port or (443 if sa == "https" else 80)
        port_b = pb.port or (443 if sb == "https" else 80)
    except ValueError:
        return False
    return port_a == port_b

from core.agy_cli import (
    AGY_EFFORT_LEVELS,
    AgyCliManager,
    build_agy_cli_prompt,
    find_agy_binary,
    get_agy_cache_generation,
    stream_agy_cli_events,
)
from core.companion import COMPANION, is_allowed_companion_host
from core.agy_transcript import (
    locate_agy_brain_dir,
    needs_prose_recovery,
    recover_antigravity_prose_cached,
)
from core.auto_sprite import (
    ALLOWED_IMAGE_EXTS as SPRITE_IMAGE_EXTS,
    auto_fetch_character_avatar,
    auto_fetch_character_sprite,
    auto_populate_visuals,
    cycle_character_avatar,
    cycle_character_sprite,
    find_or_fetch_scene_bg,
    import_sprite_files,
    import_sprite_pack_zip,
    list_character_sprites,
    save_custom_scene_bg,
    scenes_dir_for,
)
from core.image_sources import (
    SUPPORTED_SOURCE_TYPES,
    apply_media_selection,
    fetch_remote_image_for_proxy,
    get_magius_api_base,
    load_image_sources,
    save_image_sources,
    search_media_candidates,
    test_image_sources,
)
from core.magius_search import (
    MAGIUS_SUB_SOURCES,
    QUICK_TAG_PRESETS,
    TAG_CATEGORIES,
    is_nsfw_passphrase_valid,
    magius_autocomplete,
    magius_search_artworks,
)
from core.workshop import (
    bind_local_novel_to_scenario,
    export_workshop_submission,
    fetch_workshop_catalog,
    fetch_workshop_cover,
    install_workshop_item,
    save_workshop_sources,
)
from core.online_voices import (
    cancel_offline_download,
    download_curated_online_pack,
    fetch_or_cache_ak_clip,
    fetch_or_cache_ba_clip,
    get_offline_download_status,
    online_cache_dir,
    start_offline_download_job,
    sync_ba_schaledb_index,
)
from core.voice_pack import (
    ALLOWED_AUDIO_EXTS as VOICE_AUDIO_EXTS,
    bind_character_voice,
    download_and_install_voice_pack,
    get_voice_pack_manifest,
    install_voice_pack_from_zip_bytes,
    mount_local_voice_dir,
    resolve_mounted_voice_file,
    save_voice_pack_config,
    uninstall_voice_pack,
    unmount_local_voice_dir,
    upload_custom_voice_clip,
    voice_cues_dir,
)
from core.avatar_gen import (
    avatar_url_if_exists,
    delete_target_avatar,
    entity_avatar_key,
    generate_avatar_image,
    get_public_image_api_config,
    persona_avatar_key,
    save_image_api_config,
    save_target_avatar,
)
from core.chapter_grounding import normalize_grounding_level, resolve_source_novel_id
from core.codex_schema import list_genre_presets
from core.exporter import (
    export_session_html,
    export_session_markdown,
    inspect_session_export,
)
from core.llm_api import (
    LLMApiManager,
    META_OPEN_TAG,
    build_chat_messages,
    extract_streaming_choices,
    fetch_available_models,
    generate_fallback_choices,
    generate_fallback_meta,
    parse_tavern_meta,
    stream_llm_events,
    summarize_overflow_history,
    test_api_connection,
)
from core.lorebook import evaluate_lorebooks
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
from core.ext_config import (
    load_ext_config,
    probe_all_engines,
    redact_ext_config,
    save_ext_config,
)
from core.ext_image import (
    ExtEngineDisabledError,
    cancel_image_job,
    fetch_checkpoints,
    get_default_workflow_templates,
    get_image_job_status,
    list_floor_cgs,
    list_image_jobs,
    resolve_cg_file,
    start_floor_cg_job,
    start_sprite_forge_job,
    start_sprite_slot_reroll,
)
from core.ext_voice import (
    clear_voice_cache,
    get_voice_cache_stats,
    resolve_cached_voice_file,
    synthesize_speech,
)
from core.tree_scenario_ops import (
    handle_branch_delete_post,
    handle_branch_rename_post,
    handle_scenario_acts_post,
    handle_scenario_detail_get,
    handle_scenario_update_post,
    handle_tree_node_edit_post,
    handle_tree_node_get,
)
from core.memory import merge_summary_safely, prune_key_facts
from core.models import normalize_character_card, normalize_lorebook, safe_id_path, slugify
from core.novel import NovelWorkshop
from core.novel_distill import run_novel_distill_stream
from core.pack import (
    export_character_png,
    export_world_pack,
    import_world_pack,
    inspect_world_pack,
)
from core.session import INSPECTOR_PANEL_CATALOG, TavernStore
from core.tavern_agent import run_tavern_agent_stream
from core.time_sense import (
    fetch_real_weather,
    get_time_sense_snapshot,
    normalize_birthday,
    normalize_time_sense_config,
)
from core.updater import APP_VERSION, apply_hot_update, check_for_updates

MAX_BODY_BYTES = 36 * 1024 * 1024  # 36 MB JSON/base64 upload limit
MAX_NOVEL_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB raw binary TXT novel upload limit
MAX_BG_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB custom wallpaper image upload limit
_BG_FORMATS: tuple[tuple[str, str], ...] = (
    (".png", "image/png"),
    (".jpg", "image/jpeg"),
    (".webp", "image/webp"),
    (".gif", "image/gif"),
)


def _detect_bg_image_format(raw: bytes) -> tuple[str, str]:
    """Validate uploaded wallpaper bytes via magic headers (PNG / JPEG / WebP / GIF)."""
    if len(raw) < 12:
        raise ValueError("上传的文件不是有效的图片格式（仅支持 PNG / JPG / WebP / GIF）")
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png", "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return ".jpg", "image/jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif", "image/gif"
    raise ValueError("不支持的图片格式，请上传 PNG、JPG、WebP 或 GIF 图片")


def _find_custom_bg_file(store: TavernStore) -> tuple[Path, str] | None:
    bg_dir = store.data_dir / "backgrounds"
    if not bg_dir.exists():
        return None
    for ext, mime in _BG_FORMATS:
        p = bg_dir / f"custom_bg{ext}"
        if p.exists() and p.is_file():
            return p, mime
    return None


def _save_custom_bg_bytes(store: TavernStore, raw: bytes) -> dict[str, Any]:
    ext, mime = _detect_bg_image_format(raw)
    bg_dir = store.data_dir / "backgrounds"
    bg_dir.mkdir(parents=True, exist_ok=True)
    for old_ext, _ in _BG_FORMATS:
        old_p = bg_dir / f"custom_bg{old_ext}"
        if old_p.exists() and old_ext != ext:
            old_p.unlink(missing_ok=True)
    target = bg_dir / f"custom_bg{ext}"
    tmp = bg_dir / f"custom_bg{ext}.tmp"
    tmp.write_bytes(raw)
    tmp.replace(target)
    st = target.stat()
    return {
        "has_bg": True,
        "url": f"/api/bg/current?v={st.st_mtime_ns}",
        "mime": mime,
        "size": st.st_size,
    }


def _clear_custom_bg(store: TavernStore) -> None:
    bg_dir = store.data_dir / "backgrounds"
    if not bg_dir.exists():
        return
    for ext, _ in _BG_FORMATS:
        (bg_dir / f"custom_bg{ext}").unlink(missing_ok=True)
ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
LAN_MODE_ENABLED: bool = False
LAN_PIN_CODE: str = ""
LAN_AUTH_TOKEN: str = ""
_LAN_AUTH_FAIL_LOCK = threading.Lock()
_LAN_AUTH_FAILS: dict[str, dict[str, float | int]] = {}
_LAN_AUTH_MAX_ATTEMPTS = 5
_LAN_AUTH_WINDOW_SEC = 300.0
_LAN_AUTH_LOCKOUT_SEC = 180.0


def _lan_auth_check_rate_limit(client_ip: str) -> int:
    """Return remaining lockout seconds (>0 means blocked)."""
    now = time.monotonic()
    with _LAN_AUTH_FAIL_LOCK:
        rec = _LAN_AUTH_FAILS.get(client_ip)
        if not rec:
            return 0
        locked_until = float(rec.get("locked_until", 0.0))
        if locked_until > now:
            return int(locked_until - now) + 1
        if locked_until > 0.0:
            # Lockout expired: clear prior failure counter so user is not re-locked on the first retry
            _LAN_AUTH_FAILS.pop(client_ip, None)
            return 0
        if now - float(rec.get("first_ts", 0.0)) > _LAN_AUTH_WINDOW_SEC:
            _LAN_AUTH_FAILS.pop(client_ip, None)
            return 0
    return 0


def _lan_auth_record_failure(client_ip: str) -> int:
    """Record a failed PIN attempt and return lockout seconds if threshold reached."""
    now = time.monotonic()
    with _LAN_AUTH_FAIL_LOCK:
        if len(_LAN_AUTH_FAILS) > 256:
            expired = [k for k, v in _LAN_AUTH_FAILS.items() if now - float(v.get("first_ts", 0.0)) > _LAN_AUTH_WINDOW_SEC and float(v.get("locked_until", 0.0)) <= now]
            for k in expired:
                _LAN_AUTH_FAILS.pop(k, None)
        rec = _LAN_AUTH_FAILS.get(client_ip)
        prev_locked_until = float((rec or {}).get("locked_until", 0.0))
        lock_expired = prev_locked_until > 0.0 and prev_locked_until <= now
        if not rec or lock_expired or (now - float(rec.get("first_ts", 0.0)) > _LAN_AUTH_WINDOW_SEC):
            rec = {"count": 1, "first_ts": now, "locked_until": 0.0}
        else:
            rec["count"] = int(rec.get("count", 0)) + 1
        if int(rec["count"]) >= _LAN_AUTH_MAX_ATTEMPTS:
            rec["locked_until"] = now + _LAN_AUTH_LOCKOUT_SEC
            _LAN_AUTH_FAILS[client_ip] = rec
            return int(_LAN_AUTH_LOCKOUT_SEC)
        _LAN_AUTH_FAILS[client_ip] = rec
    return 0


def _lan_auth_clear_failure(client_ip: str) -> None:
    with _LAN_AUTH_FAIL_LOCK:
        _LAN_AUTH_FAILS.pop(client_ip, None)


def _is_private_lan_host(hostname: str) -> bool:
    """Return True if hostname is loopback, RFC1918 private LAN, or Tailscale CGNAT."""
    return is_allowed_companion_host(hostname)


def _is_companion_active() -> bool:
    return bool(LAN_MODE_ENABLED or COMPANION.enabled)


def _detect_lan_ipv4() -> str:
    """Best-effort local LAN IPv4 detection (no outbound traffic sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        s.close()
    return "127.0.0.1"


def _lan_pin_login_html(error_msg: str = "") -> bytes:
    err_html = f'<div style="color:#ff7b7b;font-size:13px;margin-bottom:10px;">{error_msg}</div>' if error_msg else ""
    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>AGY-Tavern 局域网安全验证</title>
<style>body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#111420;color:#eef2ff;font-family:system-ui,-apple-system,sans-serif;}}
.card{{width:min(360px,90vw);background:#1b2033;border:1px solid rgba(255,255,255,.12);border-radius:16px;padding:24px;box-shadow:0 16px 40px rgba(0,0,0,.45);text-align:center;}}
input{{width:100%;box-sizing:border-box;padding:12px;font-size:20px;letter-spacing:6px;text-align:center;border-radius:10px;border:1px solid rgba(255,255,255,.2);background:#0f1320;color:#fff;margin:12px 0;}}
button{{width:100%;padding:11px;border:none;border-radius:10px;background:#6d5dfc;color:#fff;font-size:15px;font-weight:600;cursor:pointer;}}</style>
</head><body><div class="card"><h2 style="margin:0 0 8px;">📱 AGY-Tavern 局域网访问</h2>
<p style="font-size:13px;color:#9aa4b5;margin:0 0 12px;">请输入电脑端终端显示的 6 位安全口令（PIN）</p>{err_html}
<form method="POST" action="/api/lan/auth"><input name="pin" type="password" inputmode="numeric" maxlength="12" placeholder="••••••" autofocus required/>
<button type="submit">验证并进入酒馆</button></form></div></body></html>"""
    return html.encode("utf-8")
_SESSION_LIST_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_SESSION_LIST_CACHE_LOCK = threading.Lock()
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:;"
)


class _PayloadTooLargeError(Exception):
    pass


def _sanitize_error_msg(exc: Exception) -> str:
    msg = str(exc) or exc.__class__.__name__
    msg = re.sub(r"[A-Za-z]:\\[^\s'\",;:)}\]]+", "<local-path>", msg)
    msg = re.sub(r"/(?:Users|home|var|tmp|etc|opt)/[^\s'\",;:)}\]]+", "<local-path>", msg)
    return msg[:300]


def _rescue_turn_error(
    store: TavernStore,
    session_id: str,
    user_input: str,
    raw_partial: str,
    exc: Exception,
) -> dict[str, str]:
    """Persist API turn traceback to data/logs/api_errors.log and rescue generated partial prose to data/drafts/."""
    out: dict[str, str] = {}
    ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ts_file = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        logs_dir = store.data_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_fp = logs_dir / "api_errors.log"
        tb = traceback.format_exc()
        entry = (
            f"\n[{ts_str}] session={session_id} err={exc.__class__.__name__}: {exc}\n"
            f"input={str(user_input or '')[:120]}\n{tb}\n"
        )
        with log_fp.open("a", encoding="utf-8", errors="replace") as f:
            f.write(entry)
    except Exception:
        pass

    partial = str(raw_partial or "")
    idx = partial.lower().find(META_OPEN_TAG)
    if idx >= 0:
        partial = partial[:idx]
    partial = partial.strip()
    if len(partial) >= 20:
        try:
            drafts_dir = store.data_dir / "drafts"
            drafts_dir.mkdir(parents=True, exist_ok=True)
            safe_sid = slugify(session_id or "session")[:32]
            fname = f"draft_{safe_sid}_{ts_file}.txt"
            draft_fp = drafts_dir / fname
            draft_fp.write_text(
                f"# 时间：{ts_str}\n# 存档：{session_id}\n# 输入：{user_input}\n# 错误：{_sanitize_error_msg(exc)}\n\n{partial}\n",
                encoding="utf-8",
            )
            out["draft_file"] = f"data/drafts/{fname}"
            out["draft_text"] = partial
        except Exception:
            out["draft_text"] = partial
    return out


def _extract_host_without_port(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    return h.split(":", 1)[0]


_TRANSCRIPT_WATCH_CACHE: dict[str, Any] = {"key": None, "paths": []}


def _get_watched_transcript_paths(store: TavernStore) -> list[Path]:
    """Return bound Antigravity transcript log files to stat in compute_data_etag (O(1) cached)."""
    try:
        cfg_st = store.config_path.stat()
        cache_key = (str(store.root), cfg_st.st_mtime_ns, cfg_st.st_size)
    except OSError:
        cache_key = (str(store.root), 0, 0)
    if _TRANSCRIPT_WATCH_CACHE.get("key") == cache_key:
        return list(_TRANSCRIPT_WATCH_CACHE.get("paths") or [])

    paths: list[Path] = []
    try:
        brain_root = locate_agy_brain_dir(store)
        if brain_root is not None:
            cfg = store.get_config()
            cids: list[str] = []
            bindings = cfg.get("bindings") if isinstance(cfg.get("bindings"), dict) else {}
            active_sid = str(cfg.get("active_session") or "").strip()
            for cid, info in bindings.items():
                scid = str(cid or "").strip()
                if not scid:
                    continue
                if isinstance(info, dict) and (not active_sid or str(info.get("session_id") or "") == active_sid):
                    if scid not in cids:
                        cids.append(scid)
            if not cids and active_sid:
                try:
                    s = store.get_session(active_sid)
                    bcid = str(s.get("bound_conv_id") or "").strip()
                    if bcid:
                        cids.append(bcid)
                except Exception:
                    pass
            for cid in cids[:4]:
                logs = brain_root / cid / ".system_generated" / "logs"
                for fname in ("transcript_full.jsonl", "transcript.jsonl"):
                    lp = logs / fname
                    if lp.exists() and lp.is_file():
                        paths.append(lp)
                        break
    except Exception:
        paths = []

    _TRANSCRIPT_WATCH_CACHE["key"] = cache_key
    _TRANSCRIPT_WATCH_CACHE["paths"] = paths
    return list(paths)


def compute_data_etag(store: TavernStore) -> str:
    """Fast O(files) metadata fingerprint (mtime_ns + size) to power HTTP 304 without parsing JSON."""
    h = hashlib.sha1()
    watched_files: list[Path] = [
        store.config_path,
        store.directives_path,
        store.data_dir / "api_config.json",
        store.data_dir / "agy_cli_config.json",
    ]
    h.update(f"companion:{int(_is_companion_active())}:{COMPANION.get_status(include_secrets=False).get('port', 0)}|agygen:{get_agy_cache_generation()}|".encode("utf-8"))
    watched_files.extend(_get_watched_transcript_paths(store))
    for folder in (
        store.chars_dir,
        store.lore_dir,
        store.personas_dir,
        store.presets_dir,
        store.scenarios_dir,
        store.sessions_dir,
        store.avatars_dir,
    ):
        if folder.exists():
            watched_files.extend(sorted(folder.iterdir(), key=lambda p: p.name))
    novels_dir = store.data_dir / "novels"
    if novels_dir.exists():
        for p in sorted(novels_dir.iterdir(), key=lambda x: x.name):
            if p.is_dir():
                mf = p / "manifest.json"
                if mf.exists():
                    watched_files.append(mf)
    if store.avatars_dir.exists():
        for av_item in sorted(store.avatars_dir.iterdir(), key=lambda x: x.name):
            if av_item.is_file() and av_item.suffix.lower() in SPRITE_IMAGE_EXTS:
                watched_files.append(av_item)
            elif av_item.is_dir():
                sdir = av_item / "sprites"
                if sdir.is_dir():
                    for sp in sorted(sdir.iterdir(), key=lambda x: x.name):
                        if sp.is_file() and sp.suffix.lower() in SPRITE_IMAGE_EXTS:
                            watched_files.append(sp)
    for fp in watched_files:
        try:
            st = fp.stat()
            try:
                rel_key = fp.relative_to(store.data_dir).as_posix()
            except ValueError:
                rel_key = fp.name
            h.update(f"{rel_key}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8", errors="ignore"))
        except OSError:
            continue
    return f'W/"{h.hexdigest()[:16]}"'


_LIVE_PAYLOAD_CACHE_LOCK = threading.Lock()
_LAST_PROMPT_INSPECT_LOCK = threading.Lock()
_LAST_PROMPT_INSPECT: dict[str, dict[str, Any]] = {}
_LIVE_PAYLOAD_CACHE: dict[str, Any] = {"root": None, "etag": None, "payload": None}


def _invalidate_live_cache() -> None:
    with _LIVE_PAYLOAD_CACHE_LOCK:
        _LIVE_PAYLOAD_CACHE["etag"] = None
        _LIVE_PAYLOAD_CACHE["payload"] = None


def _reader_progress_path(store: TavernStore) -> Path:
    return store.data_dir / "reader_progress.json"


def _load_reader_progress(store: TavernStore) -> dict[str, dict[str, Any]]:
    fp = _reader_progress_path(store)
    if not fp.is_file():
        return {}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _save_reader_progress_entry(
    store: TavernStore,
    novel_id: str,
    chapter_index: int,
    scroll_ratio: float = 0.0,
) -> dict[str, dict[str, Any]]:
    nid = str(novel_id or "").strip()
    if not nid:
        raise ValueError("缺少 novel_id 参数")
    # Strict path-traversal guard on novel_id
    safe_id_path(store.root / "data" / "novels", nid, "")
    ch_idx = max(1, int(chapter_index or 1))
    try:
        ratio = float(scroll_ratio)
    except (TypeError, ValueError):
        ratio = 0.0
    if not (0.0 <= ratio <= 1.0):
        ratio = min(1.0, max(0.0, ratio))
    now_iso = datetime.now().isoformat(timespec="seconds")
    with store._store_lock():
        data = _load_reader_progress(store)
        data[nid] = {
            "chapter_index": ch_idx,
            "scroll_ratio": round(ratio, 4),
            "updated_at": now_iso,
        }
        if len(data) > 500:
            ordered = sorted(
                data.items(),
                key=lambda kv: str(kv[1].get("updated_at") or ""),
                reverse=True,
            )[:500]
            data = dict(ordered)
        store._write_json(_reader_progress_path(store), data)
        return data


def _reader_meta_path(store: TavernStore) -> Path:
    return store.data_dir / "reader_bookshelf_meta.json"


def _reader_covers_dir(store: TavernStore) -> Path:
    return store.data_dir / "reader_covers"


def _sniff_raster_image_ext(raw: bytes) -> tuple[str, str] | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if len(raw) >= 12 and raw[4:8] == b"ftyp" and any(b in raw[8:16] for b in (b"avif", b"avis")):
        return ".avif", "image/avif"
    return None


def _load_reader_meta(store: TavernStore) -> dict[str, dict[str, Any]]:
    fp = _reader_meta_path(store)
    raw_map: dict[str, dict[str, Any]] = {}
    if fp.is_file():
        try:
            loaded = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw_map = {str(k): dict(v) for k, v in loaded.items() if isinstance(v, dict)}
        except Exception:
            raw_map = {}
    cdir = _reader_covers_dir(store)
    out: dict[str, dict[str, Any]] = {}
    for nid, item in raw_map.items():
        entry: dict[str, Any] = {}
        ct = str(item.get("custom_title") or "").strip()
        if ct:
            entry["custom_title"] = ct
        ext = str(item.get("cover_ext") or "").strip().lower()
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"):
            try:
                cpath = safe_id_path(cdir, nid, ext)
                if cpath.is_file():
                    ver = int(item.get("cover_v") or int(cpath.stat().st_mtime))
                    entry["cover_ext"] = ext
                    entry["cover_v"] = ver
                    entry["cover_url"] = f"/api/novel/reader_cover/{quote(nid, safe='')}?v={ver}"
            except (ValueError, OSError):
                pass
        if item.get("updated_at"):
            entry["updated_at"] = str(item["updated_at"])
        if entry:
            out[nid] = entry
    return out


def _save_reader_meta_raw(store: TavernStore, data: dict[str, dict[str, Any]]) -> None:
    clean: dict[str, dict[str, Any]] = {}
    for nid, item in data.items():
        if not isinstance(item, dict):
            continue
        rec: dict[str, Any] = {}
        if str(item.get("custom_title") or "").strip():
            rec["custom_title"] = str(item["custom_title"]).strip()[:120]
        if str(item.get("cover_ext") or "").strip():
            rec["cover_ext"] = str(item["cover_ext"]).strip().lower()
        if item.get("cover_v"):
            rec["cover_v"] = int(item["cover_v"])
        if rec:
            rec["updated_at"] = str(item.get("updated_at") or datetime.now().isoformat(timespec="seconds"))
            clean[nid] = rec
    store._write_json(_reader_meta_path(store), clean)


def _update_reader_meta(
    store: TavernStore,
    novel_id: str,
    *,
    custom_title: str | None = None,
    clear_cover: bool = False,
) -> dict[str, dict[str, Any]]:
    nid = str(novel_id or "").strip()
    if not nid:
        raise ValueError("缺少 novel_id 参数")
    safe_id_path(store.root / "data" / "novels", nid, "")
    with store._store_lock():
        data = _load_reader_meta(store)
        rec = dict(data.get(nid) or {})
        if custom_title is not None:
            ct = str(custom_title).strip()[:120]
            if ct:
                rec["custom_title"] = ct
            else:
                rec.pop("custom_title", None)
        if clear_cover:
            cdir = _reader_covers_dir(store)
            for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"):
                try:
                    cp = safe_id_path(cdir, nid, ext)
                    if cp.is_file():
                        cp.unlink(missing_ok=True)
                except (ValueError, OSError):
                    pass
            rec.pop("cover_ext", None)
            rec.pop("cover_v", None)
            rec.pop("cover_url", None)
        rec["updated_at"] = datetime.now().isoformat(timespec="seconds")
        data[nid] = rec
        _save_reader_meta_raw(store, data)
        return _load_reader_meta(store)


def _save_reader_cover_bytes(store: TavernStore, novel_id: str, raw_bytes: bytes) -> dict[str, dict[str, Any]]:
    nid = str(novel_id or "").strip()
    if not nid:
        raise ValueError("缺少 novel_id 参数")
    safe_id_path(store.root / "data" / "novels", nid, "")
    if not raw_bytes:
        raise ValueError("封面图片为空")
    if len(raw_bytes) > 5 * 1024 * 1024:
        raise _PayloadTooLargeError("封面图片超过 5MB 大小限制")
    sniff = _sniff_raster_image_ext(raw_bytes)
    if not sniff:
        raise ValueError("仅支持 PNG / JPG / WEBP / GIF / AVIF 图片作为封面")
    ext, _ = sniff
    cdir = _reader_covers_dir(store)
    cdir.mkdir(parents=True, exist_ok=True)
    with store._store_lock():
        for old_ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"):
            try:
                old_p = safe_id_path(cdir, nid, old_ext)
                if old_p.is_file() and old_ext != ext:
                    old_p.unlink(missing_ok=True)
            except (ValueError, OSError):
                pass
        dst = safe_id_path(cdir, nid, ext)
        tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(6)}.tmp")
        try:
            tmp.write_bytes(raw_bytes)
            os.replace(tmp, dst)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        data = _load_reader_meta(store)
        rec = dict(data.get(nid) or {})
        rec["cover_ext"] = ext
        rec["cover_v"] = int(time.time() * 1000)
        rec["updated_at"] = datetime.now().isoformat(timespec="seconds")
        data[nid] = rec
        _save_reader_meta_raw(store, data)
        return _load_reader_meta(store)


def _cleanup_reader_novel_records(store: TavernStore, novel_id: str) -> None:
    nid = str(novel_id or "").strip()
    if not nid:
        return
    with store._store_lock():
        prog = _load_reader_progress(store)
        if nid in prog:
            prog.pop(nid, None)
            store._write_json(_reader_progress_path(store), prog)
        meta = _load_reader_meta(store)
        if nid in meta:
            meta.pop(nid, None)
            _save_reader_meta_raw(store, meta)
        cdir = _reader_covers_dir(store)
        for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"):
            try:
                cp = safe_id_path(cdir, nid, ext)
                if cp.is_file():
                    cp.unlink(missing_ok=True)
            except (ValueError, OSError):
                pass


def build_state_payload(store: TavernStore) -> dict[str, Any]:
    """Assemble full snapshot for the Web UI live sync (ETag-keyed in-memory cache)."""
    root_key = str(store.root.resolve())
    etag = compute_data_etag(store)
    with _LIVE_PAYLOAD_CACHE_LOCK:
        if (
            _LIVE_PAYLOAD_CACHE["root"] == root_key
            and _LIVE_PAYLOAD_CACHE["etag"] == etag
            and _LIVE_PAYLOAD_CACHE["payload"] is not None
        ):
            return _LIVE_PAYLOAD_CACHE["payload"]

    cfg = store.get_config()

    characters = []
    for p in sorted(store.chars_dir.glob("*.json")):
        try:
            c = store._read_json(p)
            cid = str(c.get("id") or p.stem)
            characters.append(
                {
                    "id": cid,
                    "name": c.get("name", cid),
                    "personality": c.get("personality", ""),
                    "description": c.get("description", ""),
                    "scenario": c.get("scenario", ""),
                    "first_mes": c.get("first_mes", ""),
                    "alternate_greetings": c.get("alternate_greetings", []),
                    "tags": c.get("tags", []),
                    "has_character_book": bool(c.get("character_book")),
                    "avatar": avatar_url_if_exists(store.avatars_dir, cid),
                }
            )
        except Exception:
            continue

    lorebooks = []
    for p in sorted(store.lore_dir.glob("*.json")):
        try:
            lobj = dict(store._read_json(p))
            lobj["id"] = str(lobj.get("id") or p.stem)
            lorebooks.append(lobj)
        except Exception:
            continue

    personas = []
    for p in sorted(store.personas_dir.glob("*.json")):
        try:
            pobj = dict(store._read_json(p))
            pid = str(pobj.get("id") or p.stem)
            pobj["id"] = pid
            pobj["avatar"] = avatar_url_if_exists(store.avatars_dir, persona_avatar_key(pid))
            personas.append(pobj)
        except Exception:
            continue

    presets = []
    for p in sorted(store.presets_dir.glob("*.json")):
        try:
            pre = dict(store._read_json(p))
            pre["id"] = str(pre.get("id") or p.stem)
            presets.append(pre)
        except Exception:
            continue

    scenarios = []
    for p in sorted(store.scenarios_dir.glob("*.json")):
        try:
            sc = dict(store._read_json(p))
            sc["id"] = str(sc.get("id") or p.stem)
            scenarios.append(sc)
        except Exception:
            continue
    scenarios.sort(key=lambda x: (int(x.get("order", 99)), x.get("id", "")))

    sessions = []
    for p in sorted(store.sessions_dir.glob("*.json"), reverse=True):
        try:
            st = p.stat()
            cache_key = str(p)
            with _SESSION_LIST_CACHE_LOCK:
                cached = _SESSION_LIST_CACHE.get(cache_key)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                sessions.append(dict(cached[2]))
                continue
            s = store._read_json(p)
            head = store.current_head(s)
            sc_obj = s.get("scenario") if isinstance(s.get("scenario"), dict) else None
            char_label = s["character_id"]
            try:
                char_label = store.get_character(s["character_id"]).get("name", char_label)
            except Exception:
                pass
            display_title = f"📜 {sc_obj['name']}" if sc_obj and sc_obj.get("name") else char_label
            ent_vals = list((s.get("entities") or {}).values())
            active_act_title = ""
            if sc_obj and isinstance(sc_obj.get("acts"), list):
                act_hit = next((a for a in sc_obj["acts"] if isinstance(a, dict) and a.get("status") == "active"), None)
                if act_hit:
                    active_act_title = str(act_hit.get("title") or "").strip()
            summary = {
                "id": s["id"],
                "character_id": s["character_id"],
                "char_label": char_label,
                "avatar": avatar_url_if_exists(store.avatars_dir, s["character_id"]),
                "scenario_id": s.get("scenario_id"),
                "scenario_name": sc_obj.get("name") if sc_obj else None,
                "act_title": active_act_title,
                "display_title": display_title,
                "codex_count": len(ent_vals),
                "active_branch": s["active_branch"],
                "floor": head["floor"],
                "updated_at": s.get("updated_at", ""),
            }
            with _SESSION_LIST_CACHE_LOCK:
                _SESSION_LIST_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, summary)
            sessions.append(dict(summary))
        except Exception:
            continue

    active_session_data = None
    if cfg.get("active_session"):
        try:
            s = store.get_session()
            char = store.get_character(s["character_id"])
            persona = store.get_persona(s["persona_id"])
            chain = store.get_branch_chain(s)
            head = chain[-1]

            recovered_prose_map: dict[int, str] = {}
            if any(needs_prose_recovery(n) for n in chain):
                try:
                    rec = recover_antigravity_prose_cached(store, s, chain)
                    recovered_prose_map = rec.get("prose_by_floor") or {}
                except Exception:
                    recovered_prose_map = {}

            messages = []
            active_path_ids = {n["id"] for n in chain}
            for n in chain:
                swipes = n.get("swipes") or [""]
                aidx = min(max(0, int(n.get("active_swipe", 0))), len(swipes) - 1)
                raw_content = swipes[aidx]
                is_summary = bool(n.get("summary_only", False))
                needs_rec = needs_prose_recovery(n)
                fl_num = int(n.get("floor", 0))
                recovered_text = recovered_prose_map.get(fl_num) if needs_rec else None
                messages.append(
                    {
                        "id": n["id"],
                        "floor": n["floor"],
                        "role": n["role"],
                        "speaker": char["name"] if n["role"] == "assistant" else persona["name"],
                        "title": n.get("title") or f"F{n['floor']}",
                        "content": recovered_text if recovered_text else raw_content,
                        "summary_only": is_summary or (needs_rec and bool(recovered_text)),
                        "recovered_prose": bool(recovered_text),
                        "brief_summary": raw_content if recovered_text else "",
                        "choices": n.get("choices") or [],
                        "check_result": n.get("check_result"),
                        "discovered_npcs": n.get("discovered_npcs") or [],
                        "removed_npcs": n.get("removed_npcs") or [],
                        "act_clear": n.get("act_clear"),
                        "promoted_companions": n.get("promoted_companions") or [],
                        "married_partners": n.get("married_partners") or [],
                        "born_children": n.get("born_children") or [],
                        "affection_changes": n.get("affection_changes") or [],
                        "swipe_index": aidx,
                        "swipe_count": len(swipes),
                        "triggered_lore": n.get("triggered_lore", []),
                        "usage": n.get("usage"),
                        "archived_dossier_id": n.get("archived_dossier_id") or "",
                        "archived_dossier_label": n.get("archived_dossier_label") or "",
                        "timestamp": n.get("timestamp", ""),
                    }
                )

            # Build full World Tree graph nodes across ALL branches
            branch_heads_map: dict[str, list[str]] = {}
            for bname, hid in (s.get("branches") or {}).items():
                branch_heads_map.setdefault(hid, []).append(bname)

            tree_nodes = []
            for nid, node in (s.get("nodes") or {}).items():
                sw = node.get("swipes") or [""]
                idx = min(max(0, int(node.get("active_swipe", 0))), len(sw) - 1)
                txt = sw[idx]
                st_n = node.get("state") or {}
                tree_nodes.append(
                    {
                        "id": nid,
                        "parent": node.get("parent"),
                        "floor": node.get("floor", 0),
                        "role": node.get("role", "assistant"),
                        "speaker": char["name"] if node.get("role") == "assistant" else persona["name"],
                        "title": node.get("title") or (txt.strip()[:14] + ("…" if len(txt.strip()) > 14 else "")),
                        "snippet": txt.strip()[:180],
                        "affection": st_n.get("affection", 50),
                        "location": st_n.get("location", ""),
                        "check_result": node.get("check_result"),
                        "on_active_path": nid in active_path_ids,
                        "is_head": nid == head["id"],
                        "branch_heads": branch_heads_map.get(nid, []),
                    }
                )

            bound_cid = s.get("bound_conv_id")
            if bound_cid:
                session_tavern_mode = bool(cfg.get("bindings", {}).get(bound_cid, {}).get("tavern_mode", False))
            else:
                session_tavern_mode = bool(cfg.get("tavern_mode", False))

            cast_ids = list(s.get("cast_ids") or [s["character_id"]])
            cast_members = []
            for cid_item in cast_ids:
                try:
                    co = store.get_character(cid_item)
                    cast_members.append(
                        {
                            "id": cid_item,
                            "name": co["name"],
                            "primary": cid_item == s["character_id"],
                            "avatar": avatar_url_if_exists(store.avatars_dir, cid_item),
                        }
                    )
                except Exception:
                    continue

            enriched_entities = []
            for raw_ent in (s.get("entities") or {}).values():
                if not isinstance(raw_ent, dict):
                    continue
                ent_copy = dict(raw_ent)
                av_key = str(ent_copy.get("avatar_key") or "").strip()
                if not av_key and ent_copy.get("id"):
                    fallback_key = entity_avatar_key(s["id"], str(ent_copy["id"]))
                    if avatar_url_if_exists(store.avatars_dir, fallback_key):
                        av_key = fallback_key
                        ent_copy["avatar_key"] = av_key
                av_url = avatar_url_if_exists(store.avatars_dir, av_key) if av_key else None
                if not av_url and ent_copy.get("promoted_card_id"):
                    av_url = avatar_url_if_exists(store.avatars_dir, str(ent_copy["promoted_card_id"]))
                ent_copy["avatar"] = av_url
                eff_key = av_key or (str(ent_copy.get("promoted_card_id") or "") or (entity_avatar_key(s["id"], str(ent_copy["id"])) if ent_copy.get("id") else ""))
                ent_copy["effective_avatar_key"] = eff_key
                ent_copy["sprites"] = list_character_sprites(store.avatars_dir, eff_key) if eff_key else {"slots": {}}
                enriched_entities.append(ent_copy)

            active_session_data = {
                "id": s["id"],
                "bound_conv_id": bound_cid,
                "tavern_mode": session_tavern_mode,
                "character_id": s["character_id"],
                "cast_ids": cast_ids,
                "cast_members": cast_members,
                "character_name": char["name"],
                "is_world_card": "世界卡" in (char.get("tags") or []),
                "character_avatar": avatar_url_if_exists(store.avatars_dir, char["id"]),
                "character_sprites": list_character_sprites(store.avatars_dir, char["id"]),
                "character_book": char.get("character_book"),
                "persona_id": s["persona_id"],
                "persona_name": persona.get("name", "旅人"),
                "persona_avatar": avatar_url_if_exists(store.avatars_dir, persona_avatar_key(s["persona_id"])),
                "preset_id": s["preset_id"],
                "scenario_id": s.get("scenario_id"),
                "scenario": s.get("scenario"),
                "chapter_grounding": normalize_grounding_level(s.get("chapter_grounding")),
                "chapter_grounding_novel": resolve_source_novel_id(
                    store.root, s.get("scenario"), scenario_id=s.get("scenario_id")
                ),
                "scenario_sync_available": store.count_syncable_scenario_acts(s),
                "codex_schema": store.get_session_codex_schema(s),
                "dice_enabled": bool(s.get("dice_enabled", False)),
                "preload_all_lore": s.get("preload_all_lore"),
                "player_profile": store.ensure_player_profile(s),
                "lorebook_ids": s.get("lorebook_ids", []),
                "author_note": s.get("author_note", ""),
                "author_note_depth": s.get("author_note_depth", 2),
                "active_directive_count": len(store.get_active_directives(s)),
                "memory_summary": s.get("memory_summary", ""),
                "summary_stale": bool(s.get("summary_stale", False)),
                "key_facts": s.get("key_facts", []),
                "quarantined_facts_count": len(s.get("quarantined_facts") or []),
                "entities": enriched_entities,
                "chapters": s.get("chapters", []),
                "archived_dossiers": s.get("archived_dossiers") or [],
                "active_regex_scripts": (
                    (char.get("regex_scripts") or [])
                    + ((store.get_preset(s["preset_id"]) or {}).get("regex_scripts") or [])
                ),
                "active_branch": s["active_branch"],
                "branches": {
                    b: s["nodes"][nid]["floor"] for b, nid in s["branches"].items()
                },
                "current_floor": head["floor"],
                "state": head.get("state") or {},
                "triggered_lore": head.get("triggered_lore", []),
                "saves": list((s.get("saves") or {}).values()),
                "messages": messages,
                "usage_totals": {
                    "turns": sum(1 for m in messages if isinstance(m.get("usage"), dict) and int(m["usage"].get("prompt_tokens") or 0) > 0),
                    "prompt_tokens": sum(int((m.get("usage") or {}).get("prompt_tokens") or 0) for m in messages if isinstance(m.get("usage"), dict)),
                    "cached_tokens": sum(int((m.get("usage") or {}).get("cached_tokens") or 0) for m in messages if isinstance(m.get("usage"), dict)),
                    "miss_tokens": sum(int((m.get("usage") or {}).get("miss_tokens") or 0) for m in messages if isinstance(m.get("usage"), dict)),
                    "completion_tokens": sum(int((m.get("usage") or {}).get("completion_tokens") or 0) for m in messages if isinstance(m.get("usage"), dict)),
                },
                "latest_choices": head.get("choices") or [],
                "tree_nodes": tree_nodes,
                "updated_at": s.get("updated_at", ""),
            }
        except Exception:
            active_session_data = None

    active_persona_obj = None
    active_last_ts = None
    if active_session_data:
        active_last_ts = active_session_data.get("updated_at")
        pid_act = active_session_data.get("persona_id")
        active_persona_obj = next((x for x in personas if x.get("id") == pid_act), None)

    payload = {
        "app_version": APP_VERSION,
        "config": cfg,
        "inspector_layout": store.get_inspector_layout(),
        "inspector_catalog": [{"id": pid, "label": lbl} for pid, lbl in INSPECTOR_PANEL_CATALOG],
        "time_sense": get_time_sense_snapshot(
            cfg.get("time_sense"),
            persona=active_persona_obj,
            last_node_ts=active_last_ts,
            fetch_weather=False,
        ),
        "api_config": LLMApiManager(store).get_public_config(),
        "agy_cli": AgyCliManager(store).get_public_payload(active_session=active_session_data, include_models=False, non_blocking=True),
        "companion": COMPANION.get_status(include_secrets=False),
        "image_api": get_public_image_api_config(store),
        "genre_presets": list_genre_presets(),
        "directives": store.list_directives(),
        "scenarios": scenarios,
        "novels": NovelWorkshop(store.root).list_novels(),
        "characters": characters,
        "lorebooks": lorebooks,
        "personas": personas,
        "presets": presets,
        "sessions": sessions,
        "active_session": active_session_data,
        "tavern_cli_path": str((store.root / "tavern.py").resolve()),
    }
    with _LIVE_PAYLOAD_CACHE_LOCK:
        _LIVE_PAYLOAD_CACHE["root"] = root_key
        _LIVE_PAYLOAD_CACHE["etag"] = etag
        _LIVE_PAYLOAD_CACHE["payload"] = payload
    return payload


class _LazyStoreDescriptor:
    """Lazily instantiate TavernStore(ROOT) on first access so importing web_ui never touches real data/."""

    def __init__(self) -> None:
        self._override: TavernStore | None = None
        self._default: TavernStore | None = None

    def __get__(self, instance: Any, owner: type) -> TavernStore:
        if self._override is not None:
            return self._override
        if self._default is None:
            self._default = TavernStore(ROOT)
        return self._default

    def __set__(self, instance: Any, value: TavernStore | None) -> None:
        self._override = value


class TavernRequestHandler(BaseHTTPRequestHandler):
    store: Any = _LazyStoreDescriptor()

    def log_message(self, format: str, *args: Any) -> None:
        # Keep daemon stdout clean
        pass

    def _send_json(self, data: Any, status: int = 200, etag: str | None = None) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8", errors="replace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if etag:
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_not_modified(self, etag: str) -> None:
        self.send_response(304)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        has_cc = bool(extra_headers and any(str(hk).lower() == "cache-control" for hk in extra_headers))
        if not has_cc:
            self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(data)

    def _is_loopback_client(self) -> bool:
        client_ip = str((self.client_address or ("", 0))[0] or "")
        return client_ip in ("127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1")

    def _is_agy_cli_allowed_for_client(self, agy_mgr: AgyCliManager) -> bool:
        if self._is_loopback_client():
            return True
        return bool(agy_mgr.load_config().get("allow_lan_cli", False))

    @staticmethod
    def _restricted_agy_cli_payload() -> dict[str, Any]:
        return {
            "installed": False,
            "logged_in": False,
            "ready": False,
            "version": "",
            "account": "",
            "error": "为保护宿主机安全，非本机设备默认禁止调用本机 agy CLI（可在电脑端设置中按需放行）",
            "direct_mode": False,
            "effective_direct": False,
            "model": "",
            "effort": "",
            "context_turns": 16,
            "enable_meta_sync": True,
            "allow_lan_cli": False,
            "lan_restricted": True,
            "is_local_client": False,
            "models": [],
            "active_thread": None,
        }

    def _is_host_allowed(self, hostname: str) -> bool:
        if hostname in ALLOWED_LOCAL_HOSTS:
            return True
        if _is_companion_active() and _is_private_lan_host(hostname):
            return True
        return False

    def _is_lan_authenticated(self) -> bool:
        if not _is_companion_active():
            return True
        if self._is_loopback_client():
            return True
        cookie_hdr = self.headers.get("Cookie") or ""
        for part in cookie_hdr.split(";"):
            k, _, v = part.strip().partition("=")
            if k.strip() == "agy_lan_token":
                tok = v.strip()
                if LAN_AUTH_TOKEN and secrets.compare_digest(tok, LAN_AUTH_TOKEN):
                    return True
                if COMPANION.verify_cookie_token(tok):
                    return True
        return False

    def _check_local_request(self, require_same_origin: bool = False) -> tuple[bool, str]:
        """Validate Host and browser Origin/Referer against localhost (or private LAN when --lan is enabled)."""
        host_hdr = self.headers.get("Host", "")
        if host_hdr:
            hostname = _extract_host_without_port(host_hdr)
            if not self._is_host_allowed(hostname):
                return False, "Forbidden Host header"
        if require_same_origin:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                if origin.lower() == "null":
                    return False, "Blocked null Origin"
                ohost = (urlparse(origin).hostname or "").lower()
                if not self._is_host_allowed(ohost):
                    return False, "Blocked cross-origin request"
            else:
                referer = (self.headers.get("Referer") or "").strip()
                if referer:
                    rhost = (urlparse(referer).hostname or "").lower()
                    if not self._is_host_allowed(rhost):
                        return False, "Blocked cross-origin referer"
        return True, ""

    def _read_raw_body(self, max_bytes: int, label: str = "请求体") -> bytes:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0:
            raise ValueError("Invalid Content-Length header")
        if length > max_bytes:
            limit_mb = max(1, max_bytes // (1024 * 1024))
            raise _PayloadTooLargeError(f"{label}超过 {limit_mb}MB 大小限制")
        if length == 0:
            return b""
        buf = bytearray()
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            buf.extend(chunk)
            remaining -= len(chunk)
        return bytes(buf)

    def _read_json_body(self) -> dict[str, Any]:
        raw = self._read_raw_body(MAX_BODY_BYTES, label="请求体")
        if not raw:
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    def do_GET(self) -> None:
        ok, reason = self._check_local_request(require_same_origin=False)
        if not ok:
            self._send_json({"error": reason}, 403)
            return

        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if _is_companion_active() and path == "/api/lan/pair":
            qs_pair = parse_qs(parsed.query)
            code_val = str((qs_pair.get("code") or [""])[0]).strip()
            if COMPANION.verify_pair_code(code_val):
                tok = COMPANION.auth_token or LAN_AUTH_TOKEN
                self.send_response(302)
                self.send_header("Location", "/m")
                self.send_header("Set-Cookie", f"agy_lan_token={tok}; Path=/; HttpOnly; SameSite=Lax")
                self.end_headers()
            else:
                self._send_bytes(
                    _lan_pin_login_html("配对二维码已过期或无效，请输入电脑端当前的 6 位 PIN"),
                    "text/html; charset=utf-8",
                    status=401,
                )
            return

        if _is_companion_active() and not self._is_lan_authenticated():
            if path.startswith("/api/"):
                self._send_json({"error": "需要局域网 PIN 口令验证", "lan_auth_required": True}, 401)
            else:
                self._send_bytes(_lan_pin_login_html(), "text/html; charset=utf-8", status=401)
            return

        try:
            if path == "/api/ping":
                self._send_json({"ok": True, "app": "agy-tavern", "version": APP_VERSION, "instance_id": INSTANCE_ID})
                return

            if path == "/api/agy_cli/status":
                qs = parse_qs(parsed.query)
                force = str((qs.get("refresh") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                agy_mgr = AgyCliManager(self.store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"ok": True, "agy_cli": self._restricted_agy_cli_payload()})
                    return
                if force:
                    agy_mgr.get_status(force=True)
                try:
                    act_sess = self.store.get_session()
                except Exception:
                    act_sess = None
                payload_cli = agy_mgr.get_public_payload(
                    active_session=act_sess,
                    include_models=force,
                    non_blocking=not force,
                )
                payload_cli["is_local_client"] = self._is_loopback_client()
                payload_cli["lan_restricted"] = False
                self._send_json({"ok": True, "agy_cli": payload_cli})
                return

            if path == "/api/agy_cli/models":
                qs = parse_qs(parsed.query)
                force = str((qs.get("refresh") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                agy_mgr = AgyCliManager(self.store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端调用 agy CLI"}, 403)
                    return
                models = agy_mgr.list_models(force=force)
                self._send_json({"ok": True, "models": models})
                return

            if path == "/api/agy_cli/usage":
                agy_mgr = AgyCliManager(self.store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端调用 agy CLI"}, 403)
                    return
                self._send_json(agy_mgr.get_usage())
                return

            if path == "/api/companion/status":
                is_local = self._is_loopback_client()
                st = COMPANION.get_status(include_secrets=is_local)
                st["is_local_client"] = is_local
                self._send_json({"ok": True, "companion": st})
                return

            if path == "/api/update/check":
                self._send_json(check_for_updates(timeout=8.0))
                return

            if path == "/api/llm/inspect":
                qs = parse_qs(parsed.query)
                req_sid = str((qs.get("session_id") or [""])[0]).strip()
                with _LAST_PROMPT_INSPECT_LOCK:
                    snap = _LAST_PROMPT_INSPECT.get(req_sid) if req_sid else None
                    if snap is None:
                        try:
                            act_sid = self.store.resolve_session_id()
                        except Exception:
                            act_sid = None
                        if act_sid:
                            snap = _LAST_PROMPT_INSPECT.get(act_sid)
                    if snap is None:
                        snap = _LAST_PROMPT_INSPECT.get("_latest")
                self._send_json({"ok": True, "inspection": snap})
                return

            if path == "/api/time_sense/weather":
                cfg = self.store.get_config()
                ts_cfg = normalize_time_sense_config(cfg.get("time_sense"))
                weather = None
                if ts_cfg["mode"] == "realtime" and ts_cfg["weather_enabled"] and ts_cfg["city"]:
                    weather = fetch_real_weather(ts_cfg["city"], timeout=5.0)
                self._send_json(
                    {
                        "ok": True,
                        "mode": ts_cfg["mode"],
                        "city": ts_cfg["city"],
                        "weather_enabled": ts_cfg["weather_enabled"],
                        "weather": weather,
                        "suggested_ambiance": (weather or {}).get("ambiance") if weather else None,
                    }
                )
                return

            if path == "/api/live":
                is_local = self._is_loopback_client()
                agy_mgr = AgyCliManager(self.store)
                cli_allowed = self._is_agy_cli_allowed_for_client(agy_mgr)
                scope_tag = "local" if is_local else ("lan_cli" if cli_allowed else "lan_nocli")
                etag = f"{compute_data_etag(self.store)}-{scope_tag}"
                if self.headers.get("If-None-Match") == etag:
                    self._send_not_modified(etag)
                    return
                live_data = dict(build_state_payload(self.store))
                if not cli_allowed:
                    live_data["agy_cli"] = self._restricted_agy_cli_payload()
                else:
                    cli_copy = dict(live_data.get("agy_cli") or {})
                    cli_copy["is_local_client"] = is_local
                    cli_copy["lan_restricted"] = False
                    live_data["agy_cli"] = cli_copy
                self._send_json(live_data, etag=etag)
                return

            if path == "/api/pack/export":
                qs = parse_qs(parsed.query)
                sc_id = str((qs.get("scenario_id") or [""])[0]).strip()
                if not sc_id:
                    self._send_json({"error": "缺少 scenario_id 参数"}, 400)
                    return
                fname, zbytes = export_world_pack(self.store, sc_id)
                disp = f"attachment; filename=\"worldpack.agypack.zip\"; filename*=UTF-8''{quote(fname)}"
                self._send_bytes(zbytes, "application/zip", extra_headers={"Content-Disposition": disp})
                return

            if path == "/api/backup/export":
                from core.backup import export_full_backup_zip

                qs = parse_qs(parsed.query)
                inc_sec = str((qs.get("include_secrets") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                fname, zbytes, _ = export_full_backup_zip(self.store, include_secrets=inc_sec)
                disp = f"attachment; filename=\"agy_tavern_backup.zip\"; filename*=UTF-8''{quote(fname)}"
                self._send_bytes(zbytes, "application/zip", extra_headers={"Content-Disposition": disp})
                return

            if path == "/api/character/export_png":
                qs = parse_qs(parsed.query)
                cid = str((qs.get("id") or [""])[0]).strip()
                if not cid:
                    self._send_json({"error": "缺少角色卡 id 参数"}, 400)
                    return
                fname, png_bytes = export_character_png(self.store, cid)
                disp = f"attachment; filename=\"character_card.png\"; filename*=UTF-8''{quote(fname)}"
                self._send_bytes(png_bytes, "image/png", extra_headers={"Content-Disposition": disp})
                return

            if path == "/api/session/export_info":
                qs = parse_qs(parsed.query)
                sid = str((qs.get("session_id") or [""])[0]).strip() or None
                engine_mode = str(LLMApiManager(self.store).get_public_config().get("engine_mode") or "antigravity")
                recover_raw = str((qs.get("recover_agy") or ["1"])[0]).strip().lower()
                # Strictly isolate Antigravity transcript recovery to Antigravity mode only
                recover_agy = (engine_mode != "api") and (recover_raw not in ("0", "false", "no"))
                info = inspect_session_export(self.store, session_id=sid, recover_antigravity=recover_agy)
                info["engine_mode"] = engine_mode
                self._send_json(info)
                return

            if path == "/api/session/export":
                qs = parse_qs(parsed.query)
                fmt = str((qs.get("format") or ["html"])[0]).strip().lower()
                sid = str((qs.get("session_id") or [""])[0]).strip() or None
                engine_mode = str(LLMApiManager(self.store).get_public_config().get("engine_mode") or "antigravity")
                recover_raw = str((qs.get("recover_agy") or ["1"])[0]).strip().lower()
                include_player_raw = str((qs.get("include_player") or ["1"])[0]).strip().lower()
                # Strictly isolate Antigravity transcript recovery to Antigravity mode only
                recover_agy = (engine_mode != "api") and (recover_raw not in ("0", "false", "no"))
                include_player = include_player_raw not in ("0", "false", "no")
                if fmt in ("md", "markdown"):
                    fname, content = export_session_markdown(
                        self.store,
                        session_id=sid,
                        recover_antigravity=recover_agy,
                        include_player_turns=include_player,
                    )
                    disp = f"attachment; filename=\"story.md\"; filename*=UTF-8''{quote(fname)}"
                    self._send_bytes(
                        content.encode("utf-8"),
                        "text/markdown; charset=utf-8",
                        extra_headers={"Content-Disposition": disp},
                    )
                else:
                    fname, content = export_session_html(
                        self.store,
                        session_id=sid,
                        recover_antigravity=recover_agy,
                        include_player_turns=include_player,
                    )
                    disp = f"attachment; filename=\"story.html\"; filename*=UTF-8''{quote(fname)}"
                    self._send_bytes(
                        content.encode("utf-8"),
                        "text/html; charset=utf-8",
                        extra_headers={"Content-Disposition": disp},
                    )
                return

            if path == "/api/bg/info":
                found = _find_custom_bg_file(self.store)
                if found:
                    bp, mime = found
                    st = bp.stat()
                    self._send_json(
                        {
                            "ok": True,
                            "has_bg": True,
                            "url": f"/api/bg/current?v={st.st_mtime_ns}",
                            "mime": mime,
                            "size": st.st_size,
                        }
                    )
                else:
                    self._send_json({"ok": True, "has_bg": False, "url": None, "size": 0})
                return

            if path == "/api/bg/current":
                found = _find_custom_bg_file(self.store)
                if found:
                    bp, mime = found
                    self._send_bytes(
                        bp.read_bytes(),
                        mime,
                        extra_headers={"Cache-Control": "no-cache"},
                    )
                else:
                    self._send_json({"error": "No custom background set"}, 404)
                return

            if path == "/api/image_sources":
                self._send_json({
                    "ok": True,
                    "sources": load_image_sources(self.store),
                    "supported_types": list(SUPPORTED_SOURCE_TYPES),
                })
                return

            if path == "/api/voice_pack/status":
                self._send_json(get_voice_pack_manifest(self.store))
                return

            if path == "/api/voice_pack/online/download_status":
                self._send_json(get_offline_download_status(self.store))
                return

            if path == "/api/character/get":
                qs = parse_qs(parsed.query)
                cid = str((qs.get("id") or [""])[0]).strip()
                if not cid:
                    raise ValueError("缺少角色卡 id")
                card = self.store.get_character(cid)
                self._send_json({"ok": True, "character": card})
                return

            # ---- v0.5.0 Lorebook Manager, Scenario/Tree & External Engine GET Routes ----
            if path == "/api/lorebook/manager/overview":
                qs = parse_qs(parsed.query)
                sid = str((qs.get("session_id") or [""])[0]).strip() or None
                self._send_json(get_lore_manager_overview(self.store, session_id=sid))
                return

            if path == "/api/lorebook/search":
                qs = parse_qs(parsed.query)
                q = str((qs.get("q") or qs.get("query") or [""])[0])
                bid = str((qs.get("book_id") or [""])[0]).strip() or None
                en_only = str((qs.get("enabled_only") or [""])[0]).strip().lower() in ("1", "true", "yes")
                self._send_json(search_lore_entries(self.store, query=q, book_id=bid, enabled_only=en_only))
                return

            if path == "/api/lorebook/conflicts":
                qs = parse_qs(parsed.query)
                sid = str((qs.get("session_id") or [""])[0]).strip() or None
                inc_emb = str((qs.get("include_embedded") or ["1"])[0]).strip().lower() not in ("0", "false", "no")
                bids = [str(x).strip() for x in (qs.get("book_id") or []) if str(x).strip()] or None
                self._send_json(
                    analyze_lorebook_conflicts(
                        self.store,
                        book_ids=bids,
                        include_embedded=inc_emb,
                        session_id=sid,
                    )
                )
                return

            if path == "/api/novel/chapter":
                from core.direct_read import load_single_novel_chapter

                qs = parse_qs(parsed.query)
                nid = str((qs.get("novel_id") or [""])[0]).strip()
                raw_idx = str((qs.get("index") or ["1"])[0]).strip()
                try:
                    ch_idx = int(raw_idx) if raw_idx else 1
                except ValueError:
                    self._send_json({"error": "index 必须为正整数"}, 400)
                    return
                inc_toc = str((qs.get("include_toc") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
                try:
                    data = load_single_novel_chapter(
                        self.store.root,
                        nid,
                        ch_idx,
                        include_toc=inc_toc,
                    )
                except ValueError as exc:
                    self._send_json({"error": _sanitize_error_msg(exc)}, 400)
                    return
                except FileNotFoundError as exc:
                    self._send_json({"error": _sanitize_error_msg(exc)}, 404)
                    return
                self._send_json({"ok": True, **data})
                return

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
                    data = search_novel_text(self.store.root, nid, q, limit=lim)
                except ValueError as exc:
                    self._send_json({"error": _sanitize_error_msg(exc)}, 400)
                    return
                except FileNotFoundError as exc:
                    self._send_json({"error": _sanitize_error_msg(exc)}, 404)
                    return
                self._send_json({"ok": True, **data})
                return

            if path == "/api/novel/progress":
                self._send_json({"ok": True, "progress": _load_reader_progress(self.store)})
                return

            if path == "/api/novel/reader_meta":
                self._send_json({"ok": True, "meta": _load_reader_meta(self.store)})
                return

            if path.startswith("/api/novel/reader_cover/"):
                nid = unquote(path[len("/api/novel/reader_cover/") :]).strip()
                if not nid:
                    self._send_json({"error": "Not found"}, 404)
                    return
                cdir = _reader_covers_dir(self.store)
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
                        self._send_json({"error": "Invalid novel_id"}, 400)
                        return
                    if cand.is_file():
                        found = (cand, mime)
                        break
                if not found:
                    self._send_json({"error": "Cover not found"}, 404)
                    return
                try:
                    raw_cover = found[0].read_bytes()
                except OSError:
                    self._send_json({"error": "Cover not found"}, 404)
                    return
                self._send_bytes(
                    raw_cover,
                    found[1],
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            if path == "/api/scenario/detail":
                qs = parse_qs(parsed.query)
                sc_id = str((qs.get("id") or qs.get("scenario_id") or [""])[0]).strip()
                self._send_json(handle_scenario_detail_get(self.store, sc_id))
                return

            if path == "/api/session/tree/node":
                qs = parse_qs(parsed.query)
                nid = str((qs.get("node_id") or qs.get("id") or [""])[0]).strip()
                sid = str((qs.get("session_id") or [""])[0]).strip() or None
                self._send_json(handle_tree_node_get(self.store, nid, session_id=sid))
                return

            if path == "/api/ext/config":
                self._send_json(
                    {
                        "ok": True,
                        "config": redact_ext_config(load_ext_config(self.store)),
                        "templates": get_default_workflow_templates(),
                        "voice_cache_stats": get_voice_cache_stats(self.store),
                    }
                )
                return

            if path == "/api/ext/image/checkpoints":
                self._send_json(fetch_checkpoints(self.store))
                return

            if path == "/api/ext/image/jobs":
                self._send_json({"ok": True, "jobs": list_image_jobs()})
                return

            if path.startswith("/api/ext/image/jobs/"):
                job_id = path[len("/api/ext/image/jobs/"):].strip("/")
                self._send_json(get_image_job_status(job_id))
                return

            if path == "/api/ext/cg":
                qs = parse_qs(parsed.query)
                sid = str((qs.get("session_id") or [""])[0]).strip()
                self._send_json({"ok": True, "items": list_floor_cgs(self.store, session_id=sid)})
                return

            if path.startswith("/api/ext/cg/"):
                fname = path[len("/api/ext/cg/"):].strip("/")
                cg_path = resolve_cg_file(self.store, fname)
                if not cg_path:
                    self._send_json({"error": "CG image not found"}, 404)
                    return
                cmime, _ = mimetypes.guess_type(str(cg_path))
                self._send_bytes(
                    cg_path.read_bytes(),
                    cmime or "image/png",
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            if path.startswith("/api/ext/voice/cache/"):
                fname = path[len("/api/ext/voice/cache/"):].strip("/")
                found_voice = resolve_cached_voice_file(self.store, fname)
                if not found_voice:
                    self._send_json({"error": "Cached voice clip not found"}, 404)
                    return
                vp, vmime = found_voice
                self._send_bytes(
                    vp.read_bytes(),
                    vmime or "audio/wav",
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            if path == "/api/workshop/catalog":
                qs = parse_qs(parsed.query)
                force_ref = str((qs.get("refresh") or ["0"])[0]).strip() in ("1", "true", "yes")
                cat = str((qs.get("category") or ["all"])[0]).strip().lower()
                q = str((qs.get("q") or [""])[0]).strip()
                res = fetch_workshop_catalog(
                    self.store,
                    force_refresh=force_ref,
                    category=cat,
                    query=q,
                    timeout=10.0,
                )
                self._send_json(res)
                return

            if path == "/api/workshop/cover":
                qs = parse_qs(parsed.query)
                cover_url = str((qs.get("url") or [""])[0]).strip()
                if not cover_url:
                    self._send_json({"error": "缺少 url 参数"}, 400)
                    return
                try:
                    raw_bytes, mime = fetch_workshop_cover(self.store, cover_url, timeout=8.0)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, 400)
                    return
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 404)
                    return
                self._send_bytes(
                    raw_bytes,
                    mime,
                    extra_headers={"Cache-Control": "public, max-age=3600"},
                )
                return

            if path == "/api/media/magius_autocomplete":
                qs = parse_qs(parsed.query)
                q = str((qs.get("q") or [""])[0]).strip()
                sub_src = str((qs.get("source") or ["pixiv"])[0]).strip().lower()
                api_base = get_magius_api_base(self.store)
                res = magius_autocomplete(q, sub_source=sub_src, api_base=api_base, timeout=6.0)
                self._send_json(res)
                return

            if path == "/api/media/magius_meta":
                qs = parse_qs(parsed.query)
                kind = str((qs.get("kind") or ["sprite"])[0]).strip().lower()
                self._send_json({
                    "ok": True,
                    "api_base": get_magius_api_base(self.store),
                    "sub_sources": list(MAGIUS_SUB_SOURCES),
                    "categories": list(TAG_CATEGORIES),
                    "quick_presets": QUICK_TAG_PRESETS.get(kind, QUICK_TAG_PRESETS["sprite"]),
                })
                return

            if path == "/api/media/proxy":
                qs = parse_qs(parsed.query)
                img_url = str((qs.get("url") or [""])[0]).strip()
                fb_url = str((qs.get("fallback") or [""])[0]).strip()
                if not img_url:
                    self._send_json({"error": "缺少 url 参数"}, 400)
                    return
                raw_bytes, mime = fetch_remote_image_for_proxy(img_url, fallback_url=fb_url)
                self._send_bytes(
                    raw_bytes,
                    mime,
                    extra_headers={"Cache-Control": "private, max-age=600"},
                )
                return

            if path.startswith("/api/sfx/voice_cues/"):
                sub = unquote(path[len("/api/sfx/voice_cues/"):]).strip("/")
                if not sub or "\\" in sub or ".." in sub:
                    self._send_json({"error": "Invalid audio path"}, 400)
                    return
                vroot = voice_cues_dir(self.store).resolve()
                ap = (vroot / sub).resolve()
                if not ap.is_relative_to(vroot) or ap.suffix.lower() not in VOICE_AUDIO_EXTS or not ap.is_file():
                    self._send_json({"error": "Audio clip not found"}, 404)
                    return
                amime, _ = mimetypes.guess_type(str(ap))
                self._send_bytes(
                    ap.read_bytes(),
                    amime or "audio/mpeg",
                    extra_headers={"Cache-Control": "private, max-age=3600"},
                )
                return

            if path.startswith("/api/sfx/voice_mount/"):
                rest = path[len("/api/sfx/voice_mount/"):].strip("/")
                parts = rest.split("/", 1)
                if len(parts) != 2 or not parts[0].isdigit():
                    self._send_json({"error": "Invalid mounted audio path"}, 400)
                    return
                ap = resolve_mounted_voice_file(self.store, int(parts[0]), parts[1])
                if not ap:
                    self._send_json({"error": "Mounted audio clip not found"}, 404)
                    return
                amime, _ = mimetypes.guess_type(str(ap))
                self._send_bytes(
                    ap.read_bytes(),
                    amime or "audio/ogg",
                    extra_headers={"Cache-Control": "private, max-age=3600"},
                )
                return

            if path.startswith("/api/sfx/online/ba/"):
                clip_rel = path[len("/api/sfx/online/ba/"):].strip("/")
                raw_audio, amime = fetch_or_cache_ba_clip(self.store, clip_rel)
                self._send_bytes(
                    raw_audio,
                    amime,
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            if path.startswith("/api/sfx/online/ak/"):
                rest = path[len("/api/sfx/online/ak/"):].strip("/")
                parts = rest.split("/")
                if len(parts) != 3:
                    self._send_json({"error": "Invalid Arknights voice path"}, 400)
                    return
                raw_audio, amime = fetch_or_cache_ak_clip(self.store, parts[0], parts[1], parts[2])
                self._send_bytes(
                    raw_audio,
                    amime,
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            if path == "/api/sprites/list":
                qs = parse_qs(parsed.query)
                akey = str((qs.get("key") or [""])[0]).strip()
                if not akey:
                    self._send_json({"error": "缺少 key 参数"}, 400)
                    return
                self._send_json({"ok": True, **list_character_sprites(self.store.avatars_dir, akey)})
                return

            if path.startswith("/api/scenes/"):
                fname = path[len("/api/scenes/"):]
                if not fname or "/" in fname or "\\" in fname or ".." in fname:
                    self._send_json({"error": "Invalid scene filename"}, 400)
                    return
                sdir = scenes_dir_for(self.store).resolve()
                sp = (sdir / fname).resolve()
                if not sp.is_relative_to(sdir) or not sp.is_file() or sp.suffix.lower() not in SPRITE_IMAGE_EXTS:
                    self._send_json({"error": "Scene background not found"}, 404)
                    return
                smime, _ = mimetypes.guess_type(str(sp))
                self._send_bytes(
                    sp.read_bytes(),
                    smime or "image/jpeg",
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            if path.startswith("/api/avatars/"):
                sub = path[len("/api/avatars/"):].strip("/")
                if not sub or "\\" in sub or ".." in sub:
                    self._send_json({"error": "Invalid avatar name"}, 400)
                    return
                av_root = self.store.avatars_dir.resolve()
                avatar_path = (av_root / sub).resolve()
                if (
                    not avatar_path.is_relative_to(av_root)
                    or avatar_path.suffix.lower() not in SPRITE_IMAGE_EXTS
                    or not avatar_path.is_file()
                ):
                    self._send_json({"error": "Avatar not found"}, 404)
                    return
                amime, _ = mimetypes.guess_type(str(avatar_path))
                self._send_bytes(
                    avatar_path.read_bytes(),
                    amime or "image/png",
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            # Static files from web/
            if path in ("/", ""):
                rel = "index.html"
            elif path in ("/m", "/m/", "/reader", "/reader/"):
                rel = "reader.html"
            else:
                rel = path.lstrip("/")
            web_root = WEB_DIR.resolve()
            target = (web_root / rel).resolve()
            if not target.is_relative_to(web_root) or not target.exists() or not target.is_file():
                self._send_json({"error": "Not found"}, 404)
                return

            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            is_html = target.suffix.lower() == ".html"
            if is_html:
                self._send_bytes(
                    target.read_bytes(),
                    ctype,
                    extra_headers={"Content-Security-Policy": CSP_HEADER},
                )
                return
            st_file = target.stat()
            static_etag = f'W/"{st_file.st_mtime_ns:x}-{st_file.st_size:x}"'
            if self.headers.get("If-None-Match") == static_etag:
                self._send_not_modified(static_etag)
                return
            qs_static = parse_qs(parsed.query)
            cache_ctrl = "public, max-age=604800" if qs_static.get("v") else "no-cache"
            self._send_bytes(
                target.read_bytes(),
                ctype,
                extra_headers={"Cache-Control": cache_ctrl, "ETag": static_etag},
            )
        except ExtEngineDisabledError as exc:
            self._send_json({"ok": False, "disabled": True, "error": _sanitize_error_msg(exc)}, 400)
        except ValueError as exc:
            self._send_json({"error": _sanitize_error_msg(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": _sanitize_error_msg(exc)}, 500)

    def _send_sse_event(self, payload: dict[str, Any]) -> None:
        chunk = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        self.wfile.write(chunk)
        self.wfile.flush()

    @staticmethod
    def _should_auto_roll(user_input: str) -> bool:
        """Only trigger automatic d100 check when the player attempts a risky/contested/skill action."""
        t = (user_input or "").strip()
        if not t:
            return False
        # Skip pure casual dialogue/short greetings unless explicit action verbs appear
        action_pat = (
            r"说服|交涉|劝说|套话|讨价|撒谎|威慑|观察|搜查|侦察|查探|勘察|寻找|破解|分析|推理|"
            r"潜行|躲藏|悄悄|偷听|跟踪|潜入|溜进|隐蔽|战术|指挥|突围|掩护|伏击|反制|撤离|接应|"
            r"源石|法术|施法|闪避|格斗|冲锋|攀爬|挡住|拉住|攻击|射击|斩|劈|刺|砸|撬|破门|抢|逃|追|救"
        )
        return bool(re.search(action_pat, t))

    @staticmethod
    def _infer_roll_stat(user_input: str, genre_id: str = "") -> str:
        t = user_input or ""
        g = str(genre_id or "").strip().lower()
        magic_stat = {
            "arknights": "源石技艺",
            "xianxia": "灵力/术法",
            "fantasy": "魔法",
        }.get(g, "法术/超凡")
        rules = (
            ("说服|交涉|劝说|谈话|套话|表白|撒娇|道歉|讨价|沟通|聊", "交涉"),
            ("观察|查看|检查|搜查|寻找|打量|留意|侦察|看清|线索", "观察"),
            ("潜行|躲藏|悄悄|偷听|跟踪|隐蔽|溜进", "潜行"),
            ("战术|指挥|部署|布局|策略|破解|分析|推理", "战术"),
            ("源石|法术|施法|灵力|魔法|术法", magic_stat),
            ("闪避|格斗|冲锋|奔跑|攀爬|挡住|拉住|体能|力气", "体能"),
        )
        for pat, stat in rules:
            if re.search(pat, t):
                return stat
        return "综合"

    def _handle_llm_chat_stream(self, body: dict[str, Any]) -> None:
        store = self.store
        mgr = LLMApiManager(store)
        profile = mgr.get_active_profile(body.get("profile_id") or None)
        if not profile.get("model"):
            self._send_json({"error": "请先在「🔌 API 接入」中填写模型名称"}, 400)
            return

        sess = store.get_session()
        as_swipe = bool(body.get("as_swipe", False))
        user_input = str(body.get("message") or "").strip()
        if as_swipe:
            chain = store.get_branch_chain(sess)
            last_u = next((n for n in reversed(chain) if n.get("role") == "user"), None)
            if not user_input and last_u:
                user_input = store.node_text(last_u)
        elif not user_input:
            self._send_json({"error": "消息内容不能为空"}, 400)
            return

        dice_check = None
        if bool(sess.get("dice_enabled", False)) and not as_swipe and (body.get("roll_stat") or self._should_auto_roll(user_input)):
            stat = str(body.get("roll_stat") or self._infer_roll_stat(user_input, str(sess.get("codex_genre") or "")))
            dc = int(body.get("roll_dc") or 45)
            dice_check = store.perform_check(
                action=user_input[:24],
                stat_name=stat,
                difficulty=dc,
                session_id=sess["id"],
                save_pending=True,
            )

        ctx_turns = int(profile.get("context_turns", 16))
        enable_meta = bool(profile.get("enable_meta_sync", True))
        length_mode = str(body.get("length_mode") or "").strip().lower()
        guided_instruction = str(body.get("guided_instruction") or "").strip()[:800]
        aux_profile = mgr.get_aux_profile(fallback_profile=profile)
        chain_now = store.get_branch_chain(sess)

        # Mirror prepare_turn's chunked eviction alignment (window_nodes = max(8, ctx_turns * 2), stride = 8)
        window_nodes = max(8, int(ctx_turns) * 2)
        stride = 8
        if len(chain_now) <= window_nodes + stride:
            win_start = 0
        else:
            win_start = ((len(chain_now) - window_nodes) // stride) * stride
            if win_start > 0 and win_start < len(chain_now) - 1 and chain_now[win_start].get("role") == "assistant":
                win_start += 1

        pending_overflow: dict[str, Any] | None = None
        if not as_swipe and enable_meta and win_start > 0:
            newest_overflow_floor = int(chain_now[win_start - 1].get("floor", 0))
            last_auto_floor = int(sess.get("last_auto_summary_floor", -1))
            if last_auto_floor > newest_overflow_floor:
                last_auto_floor = -1
            fail_map = sess.get("auto_summary_failures") or {}
            prev_fails = int(fail_map.get(str(newest_overflow_floor), 0)) if isinstance(fail_map, dict) else 0
            if prev_fails < 2 and ((not str(sess.get("memory_summary") or "").strip()) or bool(sess.get("summary_stale")) or (newest_overflow_floor > last_auto_floor)):
                overflow_slice = [
                    {
                        "floor": n.get("floor", 0),
                        "role": n.get("role", "assistant"),
                        "content": store.node_text(n),
                    }
                    for n in chain_now[:win_start]
                    if int(n.get("floor", 0)) > last_auto_floor
                ][-24:]
                if overflow_slice:
                    pending_overflow = {
                        "session_id": sess["id"],
                        "newest_overflow_floor": newest_overflow_floor,
                        "overflow_slice": overflow_slice,
                        "existing_summary": str(sess.get("memory_summary") or ""),
                        "persona_id": sess["persona_id"],
                        "character_id": sess["character_id"],
                        "profile": dict(aux_profile),
                    }

        prep = store.prepare_turn(user_input, session_id=sess["id"], recent_turns=ctx_turns, as_swipe=as_swipe)
        system_prompt, messages = build_chat_messages(
            prep=prep,
            user_input=user_input,
            enable_meta_sync=enable_meta,
            dice_check=dice_check,
            as_swipe=as_swipe,
            length_mode=length_mode,
            guided_instruction=guided_instruction,
        )
        from core.llm_api import build_prompt_inspection

        _pre_inspect = build_prompt_inspection(
            system_prompt,
            messages,
            prep=prep,
            usage_out=None,
            guided_instruction=guided_instruction,
            model=str(profile.get("model") or ""),
        )
        with _LAST_PROMPT_INSPECT_LOCK:
            _LAST_PROMPT_INSPECT[sess["id"]] = _pre_inspect
            _LAST_PROMPT_INSPECT["_latest"] = _pre_inspect
        sent_user_api_content = (
            messages[-1]["content"] if (messages and messages[-1]["role"] == "user") else user_input
        )

        # Start SSE response stream
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        full_chunks: list[str] = []
        try:
            self._send_sse_event({"type": "start", "model": profile.get("model"), "as_swipe": as_swipe})
            if dice_check:
                self._send_sse_event({"type": "dice", "check": dice_check})

            thinking_chars = 0
            in_meta = False
            meta_buf = ""
            last_choices_sig: tuple[tuple[str, ...], str, bool] = ((), "", False)
            hold_buf = ""
            tag_len = len(META_OPEN_TAG)

            def _try_emit_early_choices() -> None:
                nonlocal last_choices_sig
                done_ch, part_ch, closed = extract_streaming_choices(meta_buf)
                if not done_ch and not part_ch:
                    return
                sig = (tuple(done_ch), part_ch, closed)
                if sig == last_choices_sig:
                    return
                last_choices_sig = sig
                self._send_sse_event({
                    "type": "choices",
                    "choices": done_ch,
                    "partial": part_ch,
                    "complete": closed,
                })

            usage_out: dict[str, Any] = {}
            for kind, delta in stream_llm_events(profile, system_prompt, messages, usage_out=usage_out):
                if kind == "thinking":
                    thinking_chars += len(delta)
                    self._send_sse_event({"type": "thinking", "text": delta})
                    continue
                full_chunks.append(delta)
                if in_meta:
                    meta_buf += delta
                    _try_emit_early_choices()
                    continue
                hold_buf += delta
                tag_idx = hold_buf.lower().find(META_OPEN_TAG)
                if tag_idx >= 0:
                    visible = hold_buf[:tag_idx]
                    if visible:
                        self._send_sse_event({"type": "delta", "text": visible})
                    in_meta = True
                    meta_buf = hold_buf[tag_idx + tag_len :]
                    hold_buf = ""
                    self._send_sse_event({"type": "meta_syncing"})
                    _try_emit_early_choices()
                else:
                    keep = 0
                    max_k = min(len(hold_buf), tag_len - 1)
                    hold_low = hold_buf.lower()
                    for k in range(max_k, 0, -1):
                        if META_OPEN_TAG.startswith(hold_low[-k:]):
                            keep = k
                            break
                    visible = hold_buf[:-keep] if keep else hold_buf
                    hold_buf = hold_buf[-keep:] if keep else ""
                    if visible:
                        self._send_sse_event({"type": "delta", "text": visible})

            if not in_meta and hold_buf:
                self._send_sse_event({"type": "delta", "text": hold_buf})

            raw_full = "".join(full_chunks)
            prose, meta = parse_tavern_meta(raw_full)
            _post_inspect = build_prompt_inspection(
                system_prompt,
                messages,
                prep=prep,
                usage_out=usage_out,
                guided_instruction=guided_instruction,
                model=str(profile.get("model") or ""),
            )
            with _LAST_PROMPT_INSPECT_LOCK:
                _LAST_PROMPT_INSPECT[sess["id"]] = _post_inspect
                _LAST_PROMPT_INSPECT["_latest"] = _post_inspect
            if not prose.strip():
                from core.llm_api import format_empty_response_reason

                raise RuntimeError(format_empty_response_reason(usage_out, thinking_chars=thinking_chars))

            state_patch: dict[str, Any] = {}
            for k in ("mood", "location", "time", "weather", "outfit", "inner_thought"):
                if meta.get(k) not in (None, ""):
                    state_patch[k] = str(meta[k])
            if meta.get("affection_delta") not in (None, "", 0):
                try:
                    state_patch["affection_delta"] = int(meta["affection_delta"])
                except (ValueError, TypeError):
                    pass
            if isinstance(meta.get("custom"), dict) and meta["custom"]:
                state_patch["custom"] = {str(k): str(v) for k, v in meta["custom"].items()}
            if meta.get("inventory_add"):
                state_patch["inventory_add"] = meta["inventory_add"]
            if meta.get("inventory_remove"):
                state_patch["inventory_remove"] = meta["inventory_remove"]

            def _as_str_list(val: Any) -> list[str] | None:
                if isinstance(val, list):
                    out = [str(x).strip() for x in val if str(x).strip()]
                    return out or None
                return None

            choices_list = _as_str_list(meta.get("choices"))
            need_choices = not choices_list
            need_state = not any(meta.get(k) for k in ("title", "mood", "location", "time"))
            if enable_meta and (need_choices or not meta):
                fb_meta = generate_fallback_meta(
                    profile=aux_profile,
                    prose=prose,
                    persona_name=prep["persona"].get("name", "主角"),
                    character_name=prep["character"].get("name", ""),
                    current_state=prep.get("current_state"),
                    user_input=user_input,
                    memory_summary=str(prep.get("memory_summary") or ""),
                    need_state=need_state,
                    need_choices=need_choices,
                )
                if fb_meta:
                    if need_choices and fb_meta.get("choices"):
                        choices_list = list(fb_meta["choices"])
                        meta["choices"] = choices_list
                    if need_state:
                        if fb_meta.get("title") and not meta.get("title"):
                            meta["title"] = fb_meta["title"]
                        for k in ("mood", "location", "time"):
                            if fb_meta.get(k) and k not in state_patch:
                                state_patch[k] = str(fb_meta[k])
                                meta[k] = str(fb_meta[k])
                        if fb_meta.get("npcs") and not meta.get("npcs"):
                            meta["npcs"] = list(fb_meta["npcs"])

            usage_for_save: dict[str, Any] | None = None
            if usage_out:
                pt_val = int(usage_out.get("prompt_tokens") or 0)
                ct_val = int(usage_out.get("cached_tokens") or 0)
                usage_out["miss_tokens"] = max(0, pt_val - ct_val)
                if pt_val > 0:
                    usage_for_save = dict(usage_out)
                    if profile.get("model"):
                        usage_for_save["model"] = str(profile.get("model"))

            clock_delta_val: int | None = None
            if meta.get("clock_delta") not in (None, ""):
                try:
                    clock_delta_val = int(meta["clock_delta"])
                except (ValueError, TypeError):
                    clock_delta_val = None

            commit_res = store.commit_turn(
                user_input=user_input,
                assistant_reply=prose,
                state_patch=state_patch or None,
                summary_update=str(meta.get("summary") or "").strip() or None,
                facts_add=_as_str_list(meta.get("facts")),
                choices=choices_list,
                check_result=dice_check,
                node_title=str(meta.get("title") or "").strip() or None,
                npcs_spec=_as_str_list(meta.get("npcs")),
                remove_npcs=_as_str_list(meta.get("remove_npcs")),
                companions_spec=_as_str_list(meta.get("companions")),
                marry_spec=_as_str_list(meta.get("marry")),
                children_spec=_as_str_list(meta.get("children")),
                char_aff_spec=_as_str_list(meta.get("char_aff")),
                player_info=_as_str_list(meta.get("player_info")),
                player_abilities=_as_str_list(meta.get("player_abilities")),
                act_next=bool(meta.get("act_next", False)),
                clock_delta=clock_delta_val,
                session_id=sess["id"],
                as_swipe=as_swipe,
                summary_only=False,
                prep=prep,
                user_api_content=sent_user_api_content,
                assistant_api_content=raw_full,
                usage=usage_for_save,
            )
            self._send_sse_event({
                "type": "done",
                "result": commit_res,
                "prose": prose,
                "meta": meta,
                "usage": usage_out,
            })

            if pending_overflow:
                ov = pending_overflow
                ov_sid = ov["session_id"]
                ov_floor = int(ov["newest_overflow_floor"])

                def _bg_summarize_overflow() -> None:
                    st_out: dict[str, Any] = {}
                    try:
                        p_obj = store.get_persona(ov["persona_id"])
                        c_obj = store.get_character(ov["character_id"])
                        new_sum, new_facts = summarize_overflow_history(
                            profile=ov["profile"],
                            existing_summary=ov["existing_summary"],
                            overflow_messages=ov["overflow_slice"],
                            persona_name=p_obj.get("name", "主角"),
                            character_name=c_obj.get("name", ""),
                            status_out=st_out,
                        )
                        with store._store_lock():
                            fresh = store.get_session(session_id=ov_sid)
                            if st_out.get("ok"):
                                if new_sum and (new_sum != ov["existing_summary"] or new_facts):
                                    cur_sum = str(fresh.get("memory_summary") or "").strip()
                                    old_sum = str(ov["existing_summary"] or "").strip()
                                    if cur_sum == old_sum or not cur_sum:
                                        fresh["memory_summary"] = merge_summary_safely(old_sum, new_sum)
                                    elif new_sum not in cur_sum:
                                        fresh["memory_summary"] = merge_summary_safely(new_sum, cur_sum)
                                    if new_facts:
                                        kf = list(fresh.get("key_facts") or [])
                                        for ft in new_facts:
                                            kf.append(
                                                {
                                                    "text": ft,
                                                    "floor": ov_floor,
                                                    "importance": 5,
                                                    "pinned": True,
                                                }
                                            )
                                        fresh["key_facts"] = prune_key_facts(kf, max_total=120)
                                fresh["last_auto_summary_floor"] = max(
                                    int(fresh.get("last_auto_summary_floor", -1)), ov_floor
                                )
                                fresh["summary_stale"] = False
                                fail_map = fresh.get("auto_summary_failures")
                                if isinstance(fail_map, dict):
                                    fail_map.pop(str(ov_floor), None)
                                store.save_session(fresh)
                            else:
                                # Do NOT advance last_auto_summary_floor on failure; cap retries to 2 per range
                                fail_map = dict(fresh.get("auto_summary_failures") or {})
                                fail_map[str(ov_floor)] = int(fail_map.get(str(ov_floor), 0)) + 1
                                fresh["auto_summary_failures"] = fail_map
                                store.save_session(fresh)
                    except Exception:
                        pass

                threading.Thread(target=_bg_summarize_overflow, daemon=True).start()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Client cancelled generation cleanly
            return
        except Exception as exc:
            draft_info = _rescue_turn_error(
                store=store,
                session_id=sess["id"],
                user_input=user_input,
                raw_partial="".join(full_chunks),
                exc=exc,
            )
            try:
                err_ev: dict[str, Any] = {"type": "error", "error": _sanitize_error_msg(exc)}
                if draft_info.get("draft_text"):
                    err_ev["draft_text"] = draft_info["draft_text"]
                    err_ev["draft_file"] = draft_info.get("draft_file", "")
                self._send_sse_event(err_ev)
            except OSError:
                pass

    def _handle_agy_cli_chat_stream(self, body: dict[str, Any]) -> None:
        store = self.store
        agy_mgr = AgyCliManager(store)
        cfg = agy_mgr.load_config()
        st = agy_mgr.get_status(force=False)
        if not st.get("installed") or not st.get("logged_in"):
            self._send_json(
                {"error": "本机未检测到已登录的官方 agy CLI，请先安装并执行 agy login，或切回手动反重力模式"},
                400,
            )
            return
        bin_path = str(st.get("bin_path") or find_agy_binary(str(cfg.get("custom_bin_path") or "")))
        if not bin_path:
            self._send_json({"error": "未找到 agy 可执行文件"}, 400)
            return

        sess = store.get_session()
        as_swipe = bool(body.get("as_swipe", False))
        user_input = str(body.get("message") or "").strip()
        if as_swipe:
            chain = store.get_branch_chain(sess)
            last_u = next((n for n in reversed(chain) if n.get("role") == "user"), None)
            if not user_input and last_u:
                user_input = store.node_text(last_u)
        elif not user_input:
            self._send_json({"error": "消息内容不能为空"}, 400)
            return

        req_model = str(body.get("model") if "model" in body else cfg.get("model") or "").strip()
        req_effort = str(body.get("effort") if "effort" in body else cfg.get("effort") or "").strip().lower()
        length_mode = str(body.get("length_mode") or "").strip().lower()
        guided_instruction = str(body.get("guided_instruction") or "").strip()[:800]
        ctx_turns = int(cfg.get("context_turns", 16))
        enable_meta = bool(cfg.get("enable_meta_sync", True))
        timeout_sec = int(cfg.get("timeout", 240))

        dice_check = None
        if bool(sess.get("dice_enabled", False)) and not as_swipe and (body.get("roll_stat") or self._should_auto_roll(user_input)):
            stat = str(body.get("roll_stat") or self._infer_roll_stat(user_input, str(sess.get("codex_genre") or "")))
            dc = int(body.get("roll_dc") or 45)
            dice_check = store.perform_check(
                action=user_input[:24],
                stat_name=stat,
                difficulty=dc,
                session_id=sess["id"],
                save_pending=True,
            )

        prep = store.prepare_turn(user_input, session_id=sess["id"], recent_turns=ctx_turns, as_swipe=as_swipe)
        system_prompt, messages = build_chat_messages(
            prep=prep,
            user_input=user_input,
            enable_meta_sync=enable_meta,
            dice_check=dice_check,
            as_swipe=as_swipe,
            length_mode=length_mode,
            guided_instruction=guided_instruction,
        )
        from core.llm_api import build_prompt_inspection, format_empty_response_reason

        _pre_inspect = build_prompt_inspection(
            system_prompt,
            messages,
            prep=prep,
            usage_out=None,
            guided_instruction=guided_instruction,
            model=req_model or "agy-default",
        )
        with _LAST_PROMPT_INSPECT_LOCK:
            _LAST_PROMPT_INSPECT[sess["id"]] = _pre_inspect
            _LAST_PROMPT_INSPECT["_latest"] = _pre_inspect
        sent_user_api_content = (
            messages[-1]["content"] if (messages and messages[-1]["role"] == "user") else user_input
        )

        branch_name = str(sess.get("active_branch") or "main")
        head_node_id = str((sess.get("branches") or {}).get(branch_name) or "")
        existing_thread = agy_mgr.get_thread(sess["id"], branch_name)
        can_resume = bool(
            not as_swipe
            and existing_thread
            and existing_thread.get("conv_id")
            and head_node_id
            and str(existing_thread.get("last_node_id") or "") == head_node_id
            and (not req_model or not existing_thread.get("model") or existing_thread.get("model") == req_model)
        )
        resume_conv_id = str(existing_thread["conv_id"]) if (can_resume and existing_thread) else ""

        self._begin_sse_response()
        full_chunks: list[str] = []
        try:
            self._send_sse_event({
                "type": "start",
                "model": req_model or "antigravity",
                "effort": req_effort,
                "as_swipe": as_swipe,
                "resumed_thread": bool(resume_conv_id),
                "engine": "agy_cli",
            })
            if dice_check:
                self._send_sse_event({"type": "dice", "check": dice_check})

            thinking_chars = 0
            in_meta = False
            meta_buf = ""
            last_choices_sig: tuple[tuple[str, ...], str, bool] = ((), "", False)
            hold_buf = ""
            tag_len = len(META_OPEN_TAG)

            def _try_emit_early_choices() -> None:
                nonlocal last_choices_sig
                done_ch, part_ch, closed = extract_streaming_choices(meta_buf)
                if not done_ch and not part_ch:
                    return
                sig = (tuple(done_ch), part_ch, closed)
                if sig == last_choices_sig:
                    return
                last_choices_sig = sig
                self._send_sse_event({
                    "type": "choices",
                    "choices": done_ch,
                    "partial": part_ch,
                    "complete": closed,
                })

            usage_out: dict[str, Any] = {}
            cli_meta_out: dict[str, Any] = {}
            sandbox_cwd = agy_mgr._ensure_sandbox_dir()

            def _run_stream(conv_id_to_use: str) -> None:
                nonlocal thinking_chars, in_meta, meta_buf, hold_buf
                prompt_text = build_agy_cli_prompt(
                    system_prompt=system_prompt,
                    messages=messages,
                    resume_thread=bool(conv_id_to_use),
                    enable_meta_sync=enable_meta,
                )
                for kind, delta in stream_agy_cli_events(
                    bin_path=bin_path,
                    prompt_text=prompt_text,
                    model=req_model,
                    effort=req_effort,
                    conversation_id=conv_id_to_use,
                    cwd=sandbox_cwd,
                    timeout=timeout_sec,
                    usage_out=usage_out,
                    meta_out=cli_meta_out,
                ):
                    if kind == "thinking":
                        thinking_chars += len(delta)
                        self._send_sse_event({"type": "thinking", "text": delta})
                        continue
                    full_chunks.append(delta)
                    if in_meta:
                        meta_buf += delta
                        _try_emit_early_choices()
                        continue
                    hold_buf += delta
                    tag_idx = hold_buf.lower().find(META_OPEN_TAG)
                    if tag_idx >= 0:
                        visible = hold_buf[:tag_idx]
                        if visible:
                            self._send_sse_event({"type": "delta", "text": visible})
                        in_meta = True
                        meta_buf = hold_buf[tag_idx + tag_len :]
                        hold_buf = ""
                        self._send_sse_event({"type": "meta_syncing"})
                        _try_emit_early_choices()
                    else:
                        keep = 0
                        max_k = min(len(hold_buf), tag_len - 1)
                        hold_low = hold_buf.lower()
                        for k in range(max_k, 0, -1):
                            if META_OPEN_TAG.startswith(hold_low[-k:]):
                                keep = k
                                break
                        visible = hold_buf[:-keep] if keep else hold_buf
                        hold_buf = hold_buf[-keep:] if keep else ""
                        if visible:
                            self._send_sse_event({"type": "delta", "text": visible})

            try:
                _run_stream(resume_conv_id)
            except Exception:
                # If resuming an older CLI conversation failed before any text arrived, retry once with a fresh thread
                if resume_conv_id and not full_chunks:
                    usage_out.clear()
                    cli_meta_out.clear()
                    resume_conv_id = ""
                    _run_stream("")
                else:
                    raise

            if not in_meta and hold_buf:
                self._send_sse_event({"type": "delta", "text": hold_buf})

            raw_full = "".join(full_chunks)
            prose, meta = parse_tavern_meta(raw_full)
            effective_model = str(cli_meta_out.get("model") or req_model or "antigravity")
            _post_inspect = build_prompt_inspection(
                system_prompt,
                messages,
                prep=prep,
                usage_out=usage_out,
                guided_instruction=guided_instruction,
                model=effective_model,
            )
            with _LAST_PROMPT_INSPECT_LOCK:
                _LAST_PROMPT_INSPECT[sess["id"]] = _post_inspect
                _LAST_PROMPT_INSPECT["_latest"] = _post_inspect
            if not prose.strip():
                raise RuntimeError(format_empty_response_reason(usage_out, thinking_chars=thinking_chars))

            state_patch: dict[str, Any] = {}
            for k in ("mood", "location", "time", "weather", "outfit", "inner_thought"):
                if meta.get(k) not in (None, ""):
                    state_patch[k] = str(meta[k])
            if meta.get("affection_delta") not in (None, "", 0):
                try:
                    state_patch["affection_delta"] = int(meta["affection_delta"])
                except (ValueError, TypeError):
                    pass
            if isinstance(meta.get("custom"), dict) and meta["custom"]:
                state_patch["custom"] = {str(k): str(v) for k, v in meta["custom"].items()}
            if meta.get("inventory_add"):
                state_patch["inventory_add"] = meta["inventory_add"]
            if meta.get("inventory_remove"):
                state_patch["inventory_remove"] = meta["inventory_remove"]

            def _as_str_list(val: Any) -> list[str] | None:
                if isinstance(val, list):
                    out = [str(x).strip() for x in val if str(x).strip()]
                    return out or None
                return None

            choices_list = _as_str_list(meta.get("choices"))
            usage_for_save: dict[str, Any] | None = None
            if usage_out:
                pt_val = int(usage_out.get("prompt_tokens") or 0)
                ct_val = int(usage_out.get("cached_tokens") or 0)
                usage_out["miss_tokens"] = max(0, pt_val - ct_val)
                if pt_val > 0:
                    usage_for_save = dict(usage_out)
                    usage_for_save["model"] = effective_model

            clock_delta_val: int | None = None
            if meta.get("clock_delta") not in (None, ""):
                try:
                    clock_delta_val = int(meta["clock_delta"])
                except (ValueError, TypeError):
                    clock_delta_val = None

            commit_res = store.commit_turn(
                user_input=user_input,
                assistant_reply=prose,
                state_patch=state_patch or None,
                summary_update=str(meta.get("summary") or "").strip() or None,
                facts_add=_as_str_list(meta.get("facts")),
                choices=choices_list,
                check_result=dice_check,
                node_title=str(meta.get("title") or "").strip() or None,
                npcs_spec=_as_str_list(meta.get("npcs")),
                remove_npcs=_as_str_list(meta.get("remove_npcs")),
                companions_spec=_as_str_list(meta.get("companions")),
                marry_spec=_as_str_list(meta.get("marry")),
                children_spec=_as_str_list(meta.get("children")),
                char_aff_spec=_as_str_list(meta.get("char_aff")),
                player_info=_as_str_list(meta.get("player_info")),
                player_abilities=_as_str_list(meta.get("player_abilities")),
                act_next=bool(meta.get("act_next", False)),
                clock_delta=clock_delta_val,
                session_id=sess["id"],
                as_swipe=as_swipe,
                summary_only=False,
                prep=prep,
                user_api_content=sent_user_api_content,
                assistant_api_content=raw_full,
                usage=usage_for_save,
            )

            # Bind / refresh the CLI conversation ID for fast cached follow-ups on this branch
            new_conv_id = str(cli_meta_out.get("conversation_id") or resume_conv_id or "").strip()
            if new_conv_id:
                try:
                    updated_sess = store.get_session(session_id=sess["id"])
                    updated_branch = str(updated_sess.get("active_branch") or branch_name)
                    new_head = str(
                        commit_res.get("node_id")
                        or (updated_sess.get("branches") or {}).get(updated_branch)
                        or ""
                    )
                    prev_turns = int((existing_thread or {}).get("turns", 0)) if resume_conv_id else 0
                    agy_mgr.save_thread(
                        sess["id"],
                        updated_branch,
                        conv_id=new_conv_id,
                        last_node_id=new_head,
                        floor=int(commit_res.get("floor") or updated_sess.get("current_floor") or 0),
                        model=effective_model,
                        effort=req_effort,
                        turns=prev_turns + 1,
                    )
                except Exception:
                    pass

            self._send_sse_event({
                "type": "done",
                "result": commit_res,
                "prose": prose,
                "meta": meta,
                "usage": usage_out,
                "conversation_id": new_conv_id,
            })
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            draft_info = _rescue_turn_error(
                store=store,
                session_id=sess["id"],
                user_input=user_input,
                raw_partial="".join(full_chunks),
                exc=exc,
            )
            try:
                err_ev: dict[str, Any] = {"type": "error", "error": _sanitize_error_msg(exc)}
                if draft_info.get("draft_text"):
                    err_ev["draft_text"] = draft_info["draft_text"]
                    err_ev["draft_file"] = draft_info.get("draft_file", "")
                self._send_sse_event(err_ev)
            except OSError:
                pass

    def _begin_sse_response(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _handle_llm_novel_distill_stream(self, body: dict[str, Any]) -> None:
        store = self.store
        mgr = LLMApiManager(store)
        profile = mgr.get_active_profile(body.get("profile_id") or None)
        if not profile.get("model"):
            self._send_json({"error": "请先在「🔌 API 接入」中填写模型名称与密钥"}, 400)
            return
        novel_id = str(body.get("novel_id") or "").strip()
        if not novel_id:
            self._send_json({"error": "缺少 novel_id"}, 400)
            return
        self._begin_sse_response()
        try:
            for ev in run_novel_distill_stream(
                store=store,
                profile=profile,
                novel_id=novel_id,
                start_ch=int(body.get("start_ch", 1)),
                end_ch=int(body.get("end_ch", 20)),
                mode=str(body.get("mode") or "create"),
                player_role=str(body.get("player_role") or ""),
                extra_note=str(body.get("extra_note") or ""),
            ):
                self._send_sse_event(ev)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            try:
                self._send_sse_event({"type": "error", "error": _sanitize_error_msg(exc)})
            except OSError:
                pass

    def _handle_agy_cli_agent_stream(self, body: dict[str, Any]) -> None:
        """Run the full AGY-Tavern AI Copilot ReAct tool loop powered directly by local `agy` CLI."""
        store = self.store
        agy_mgr = AgyCliManager(store)
        cfg = agy_mgr.load_config()
        bin_path = find_agy_binary(str(cfg.get("custom_bin_path") or ""))
        if not bin_path:
            self._send_json({"error": "未检测到本机官方 agy CLI，请先安装并登录 Antigravity CLI"}, 400)
            return

        message = str(body.get("message") or "").strip()
        attachments = body.get("attachments") if isinstance(body.get("attachments"), list) else []
        if not message and not attachments:
            self._send_json({"error": "指令或附件不能同时为空"}, 400)
            return
        if not message and attachments:
            message = "请查看我上传的文件或图片，并告诉我需要如何处理。"
        history = body.get("history") if isinstance(body.get("history"), list) else []

        req_model = str(body.get("model") if "model" in body else cfg.get("model") or "").strip()
        req_effort = str(body.get("effort") if "effort" in body else cfg.get("effort") or "").strip().lower()
        if req_effort not in AGY_EFFORT_LEVELS:
            req_effort = ""
        try:
            max_steps = min(8, max(1, int(body.get("max_steps", 6))))
        except (TypeError, ValueError):
            max_steps = 6
        timeout_sec = max(30, min(900, int(cfg.get("timeout", 240))))
        sandbox_cwd = agy_mgr._ensure_sandbox_dir()

        def _detect_raster_ext(raw_bytes: bytes) -> str:
            if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                return ".png"
            if raw_bytes.startswith(b"\xff\xd8\xff"):
                return ".jpg"
            if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
                return ".gif"
            if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
                return ".webp"
            return ""

        def _stage_copilot_images(raw_imgs: list[dict[str, Any]], target_dir: str) -> list[str]:
            saved_names: list[str] = []
            max_img_bytes = 10 * 1024 * 1024
            for idx, img_item in enumerate(raw_imgs[:4], start=1):
                if not isinstance(img_item, dict):
                    continue
                b64 = str(img_item.get("data") or "").strip()
                if not b64:
                    continue
                try:
                    raw_b = base64.b64decode(b64, validate=False)
                except Exception:
                    continue
                if not raw_b or len(raw_b) > max_img_bytes:
                    continue
                ext = _detect_raster_ext(raw_b)
                if not ext:
                    continue
                fname = f"upload_{idx:02d}{ext}"
                (Path(target_dir) / fname).write_bytes(raw_b)
                saved_names.append(fname)
            return saved_names

        def _agy_copilot_stream_fn(
            _prof: dict[str, Any],
            sys_prompt: str,
            messages: list[dict[str, Any]],
        ):
            step_imgs: list[dict[str, Any]] = []
            for m in messages:
                if isinstance(m, dict) and isinstance(m.get("images"), list) and m["images"]:
                    step_imgs.extend(m["images"])

            tmp_ctx = tempfile.TemporaryDirectory(prefix="agy_copilot_img_", dir=sandbox_cwd) if step_imgs else None
            try:
                staged_files: list[str] = []
                run_cwd = sandbox_cwd
                if tmp_ctx is not None:
                    staged_files = _stage_copilot_images(step_imgs, tmp_ctx.name)
                    if staged_files:
                        run_cwd = tmp_ctx.name

                if staged_files:
                    file_list_str = ", ".join(staged_files)
                    guard = (
                        "【AGY-Tavern 反重力直连 AI 管家协议（最高优先级）】\n"
                        f"1. 本轮玩家上传了 {len(staged_files)} 张图片并已安全暂存于当前隔离沙盒目录中（文件名：{file_list_str}）。"
                        "你【仅允许】调用 `read_file` 读取上述指定图片文件以查看画面内容；严禁访问目录外的任何路径，严禁调用终端命令、写文件、浏览器、MCP 或子智能体等任何其他本地工具。\n"
                        "2. 看清图片内容后，如需读写酒馆资产/存档，仍只能且必须严格按下方系统提示中的 `<agent_action>{\"tool\":...,\"args\":{...}}</agent_action>` 格式输出酒馆内置工具标签。\n"
                        "3. 其余内容直接用清晰友好的中文回复玩家。\n"
                    )
                else:
                    guard = (
                        "【AGY-Tavern 反重力直连 AI 管家协议（最高优先级）】\n"
                        "1. 严禁调用任何本地文件、终端命令、浏览器、MCP 或子智能体工具，不要读写任何磁盘文件。\n"
                        "2. 如需读写酒馆资产/存档，只能且必须严格按下方系统提示中的 `<agent_action>{\"tool\":...,\"args\":{...}}</agent_action>` 格式输出酒馆内置工具标签。\n"
                        "3. 其余内容直接用清晰友好的中文回复玩家。\n"
                    )

                parts: list[str] = [guard]
                if str(sys_prompt or "").strip():
                    parts.append("========== 酒馆 AI 管家系统协议 ==========\n" + str(sys_prompt).strip())
                if messages:
                    hist_lines: list[str] = ["========== 对话与工具执行记录 =========="]
                    for m in messages:
                        role = "玩家" if m.get("role") == "user" else "AI管家"
                        content = str(m.get("content") or "").strip()
                        if step_imgs and not staged_files:
                            content = re.sub(
                                r"（用户同时上传了\s*\d+\s*张图片，请结合图片内容直接回复或调用酒馆工具处理。）",
                                "（用户尝试上传的图片格式无效或已损坏，无法读取画面内容，请礼貌提示用户重新上传 PNG/JPG/WebP/GIF 图片。）",
                                content,
                            )
                        if content:
                            hist_lines.append(f"【{role}】\n{content}")
                    parts.append("\n\n".join(hist_lines))
                if staged_files:
                    listing = "\n".join(f"- {fn}" for fn in staged_files)
                    parts.append(
                        "========== 本轮沙盒暂存图片（请先用 read_file 查看） ==========\n"
                        f"{listing}"
                    )
                prompt_text = "\n\n".join(parts)
                for kind, delta in stream_agy_cli_events(
                    bin_path=bin_path,
                    prompt_text=prompt_text,
                    model=req_model,
                    effort=req_effort,
                    conversation_id="",
                    cwd=run_cwd,
                    timeout=timeout_sec,
                ):
                    if kind == "thinking":
                        yield ("thinking", delta)
                    elif delta:
                        yield ("content", delta)
            finally:
                if tmp_ctx is not None:
                    try:
                        tmp_ctx.cleanup()
                    except Exception:
                        pass

        fake_profile: dict[str, Any] = {
            "id": "agy_cli",
            "name": "反重力直连",
            "provider": "agy_cli",
            "model": req_model or "antigravity",
            "base_url": "",
            "api_key": "",
            "max_tokens": 6144,
            "temperature": 0.6,
        }

        self._begin_sse_response()
        try:
            for ev in run_tavern_agent_stream(
                store=store,
                profile=fake_profile,
                history=history,
                user_message=message,
                max_steps=max_steps,
                attachments=attachments,
                stream_fn=_agy_copilot_stream_fn,
            ):
                self._send_sse_event(ev)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            try:
                self._send_sse_event({"type": "error", "error": _sanitize_error_msg(exc)})
            except OSError:
                pass

    def _handle_llm_agent_stream(self, body: dict[str, Any]) -> None:
        store = self.store
        mgr = LLMApiManager(store)
        profile = mgr.get_active_profile(body.get("profile_id") or None)
        if not profile.get("model"):
            self._send_json({"error": "请先在「🔌 API 接入」中填写模型名称与密钥"}, 400)
            return
        message = str(body.get("message") or "").strip()
        attachments = body.get("attachments") if isinstance(body.get("attachments"), list) else []
        if not message and not attachments:
            self._send_json({"error": "指令或附件不能同时为空"}, 400)
            return
        if not message and attachments:
            message = "请查看我上传的文件或图片，并告诉我需要如何处理。"
        history = body.get("history") if isinstance(body.get("history"), list) else []
        self._begin_sse_response()
        try:
            for ev in run_tavern_agent_stream(
                store=store,
                profile=profile,
                history=history,
                user_message=message,
                max_steps=min(8, max(1, int(body.get("max_steps", 6)))),
                attachments=attachments,
            ):
                self._send_sse_event(ev)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            try:
                self._send_sse_event({"type": "error", "error": _sanitize_error_msg(exc)})
            except OSError:
                pass

    def do_POST(self) -> None:
        global LAN_PIN_CODE, LAN_AUTH_TOKEN
        ok, reason = self._check_local_request(require_same_origin=True)
        if not ok:
            self._send_json({"error": reason}, 403)
            return

        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            store = self.store
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if path == "/api/lan/auth":
                client_ip = str((self.client_address or ("", 0))[0] or "unknown")
                locked_sec = _lan_auth_check_rate_limit(client_ip)
                if locked_sec > 0:
                    msg = f"尝试次数过多，请 {locked_sec} 秒后再试"
                    if ctype == "application/json":
                        self._send_json({"ok": False, "error": msg, "retry_after": locked_sec}, 429)
                    else:
                        self._send_bytes(_lan_pin_login_html(msg), "text/html; charset=utf-8", status=429)
                    return
                raw = self._read_raw_body(4096, label="PIN验证")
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
                    (LAN_MODE_ENABLED and LAN_PIN_CODE and secrets.compare_digest(pin_val, LAN_PIN_CODE))
                    or COMPANION.verify_pin(pin_val)
                )
                if pin_ok:
                    _lan_auth_clear_failure(client_ip)
                    auth_tok = COMPANION.auth_token or LAN_AUTH_TOKEN
                    if ctype == "application/json":
                        self._send_bytes(
                            json.dumps({"ok": True}).encode("utf-8"),
                            "application/json; charset=utf-8",
                            extra_headers={"Set-Cookie": f"agy_lan_token={auth_tok}; Path=/; HttpOnly; SameSite=Lax"},
                        )
                    else:
                        self.send_response(302)
                        self.send_header("Location", "/m")
                        self.send_header("Set-Cookie", f"agy_lan_token={auth_tok}; Path=/; HttpOnly; SameSite=Lax")
                        self.end_headers()
                else:
                    lock_now = _lan_auth_record_failure(client_ip)
                    err_txt = f"口令错误次数过多，已锁定 {lock_now} 秒" if lock_now else "口令错误，请核对电脑端显示的 6 位 PIN"
                    status_code = 429 if lock_now else 401
                    if ctype == "application/json":
                        self._send_json({"ok": False, "error": err_txt}, status_code)
                    else:
                        self._send_bytes(_lan_pin_login_html(err_txt), "text/html; charset=utf-8", status=status_code)
                return

            if _is_companion_active() and not self._is_lan_authenticated():
                self._send_json({"error": "需要局域网 PIN 口令验证", "lan_auth_required": True}, 401)
                return

            if path == "/api/backup/restore":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，恢复备份仅允许电脑本机操作"}, 403)
                    return
                from core.backup import MAX_BACKUP_RESTORE_BYTES, restore_full_backup_zip

                qs = parse_qs(parsed.query)
                restore_sec = str((qs.get("restore_secrets") or ["1"])[0]).strip().lower() not in ("0", "false", "no")
                raw_bytes = self._read_raw_body(MAX_BACKUP_RESTORE_BYTES, label="全量备份包")
                res = restore_full_backup_zip(store, raw_bytes, restore_secrets=restore_sec)
                with _LIVE_PAYLOAD_CACHE_LOCK:
                    _LIVE_PAYLOAD_CACHE.clear()
                self._send_json(res)
                return

            if path == "/api/import/novel" and ctype != "application/json":
                qs = parse_qs(parsed.query)
                raw_name = (qs.get("filename") or [None])[0] or self.headers.get("X-Filename") or "novel.txt"
                filename = unquote(str(raw_name)).strip() or "novel.txt"
                raw_bytes = self._read_raw_body(MAX_NOVEL_UPLOAD_BYTES, label="小说 TXT 文件")
                nw = NovelWorkshop(store.root)
                manifest = nw.import_novel_bytes(filename, raw_bytes)
                self._send_json({"ok": True, "novel": manifest})
                return

            if path == "/api/bg/upload" and ctype != "application/json":
                raw_bytes = self._read_raw_body(MAX_BG_UPLOAD_BYTES, label="背景图片")
                info = _save_custom_bg_bytes(store, raw_bytes)
                self._send_json({"ok": True, **info})
                return

            if path == "/api/novel/reader_cover" and ctype != "application/json":
                qs = parse_qs(parsed.query)
                nid = unquote(str((qs.get("novel_id") or [""])[0])).strip()
                raw_bytes = self._read_raw_body(5 * 1024 * 1024, label="小说封面图片")
                meta = _save_reader_cover_bytes(store, nid, raw_bytes)
                self._send_json({"ok": True, "meta": meta})
                return

            body = self._read_json_body()

            if path == "/api/update/apply":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，版本更新仅允许电脑本机操作"}, 403)
                    return
                # Ignore untrusted client-supplied arbitrary URLs unless strictly verified against official repo
                prefer_git = bool(body.get("prefer_git", False))
                res = apply_hot_update(ROOT, download_url=None, prefer_git=prefer_git)
                self._send_json(res, status=200 if res.get("ok") else 500)
                return

            if path == "/api/time_sense/config":
                cfg = store.get_config()
                ts_cfg = normalize_time_sense_config(body)
                cfg["time_sense"] = ts_cfg
                store.save_config(cfg)
                self._send_json({"ok": True, "time_sense": ts_cfg})
                return

            if path == "/api/avatar/auto_fetch":
                ttype = str(body.get("target_type") or "character").strip()
                tid = str(body.get("target_id") or "").strip()
                if not tid:
                    self._send_json({"error": "缺少 target_id"}, 400)
                    return
                if ttype == "entity":
                    sess_id = str(body.get("session_id") or "").strip() or store.get_config().get("active_session") or ""
                    akey = entity_avatar_key(sess_id, tid)
                elif ttype == "persona":
                    akey = persona_avatar_key(tid)
                else:
                    akey = tid
                res = auto_fetch_character_avatar(
                    store,
                    avatar_key=akey,
                    name=str(body.get("name") or tid),
                    description=str(body.get("description") or ""),
                    personality=str(body.get("personality") or ""),
                    role=str(body.get("role") or ""),
                    pick_index=int(body.get("pick_index", 0) or 0),
                )
                _invalidate_live_cache()
                self._send_json(res, status=200 if res.get("ok") else 404)
                return

            if path == "/api/avatar/cycle":
                ttype = str(body.get("target_type") or "character").strip()
                tid = str(body.get("target_id") or "").strip()
                if not tid:
                    self._send_json({"error": "缺少 target_id"}, 400)
                    return
                if ttype == "entity":
                    sess_id = str(body.get("session_id") or "").strip() or store.get_config().get("active_session") or ""
                    akey = entity_avatar_key(sess_id, tid)
                elif ttype == "persona":
                    akey = persona_avatar_key(tid)
                else:
                    akey = tid
                res = cycle_character_avatar(
                    store,
                    avatar_key=akey,
                    name=str(body.get("name") or tid),
                    description=str(body.get("description") or ""),
                    personality=str(body.get("personality") or ""),
                    role=str(body.get("role") or ""),
                )
                _invalidate_live_cache()
                self._send_json(res, status=200 if res.get("ok") else 404)
                return

            if path == "/api/sprites/auto_fetch":
                akey = str(body.get("avatar_key") or "").strip()
                if not akey:
                    self._send_json({"error": "缺少 avatar_key"}, 400)
                    return
                res = auto_fetch_character_sprite(
                    store,
                    avatar_key=akey,
                    name=str(body.get("name") or akey),
                    description=str(body.get("description") or ""),
                    personality=str(body.get("personality") or ""),
                    role=str(body.get("role") or ""),
                    force=bool(body.get("force", False)),
                    pick_index=int(body.get("pick_index", 0) or 0),
                )
                _invalidate_live_cache()
                self._send_json(res, status=200 if res.get("ok") else 404)
                return

            if path == "/api/sprites/cycle":
                akey = str(body.get("avatar_key") or "").strip()
                if not akey:
                    self._send_json({"error": "缺少 avatar_key"}, 400)
                    return
                res = cycle_character_sprite(
                    store,
                    avatar_key=akey,
                    name=str(body.get("name") or akey),
                    description=str(body.get("description") or ""),
                    personality=str(body.get("personality") or ""),
                    role=str(body.get("role") or ""),
                )
                _invalidate_live_cache()
                self._send_json(res, status=200 if res.get("ok") else 404)
                return

            if path == "/api/sprites/import_pack":
                akey = str(body.get("avatar_key") or "").strip()
                if not akey:
                    self._send_json({"error": "缺少 avatar_key"}, 400)
                    return
                if body.get("zip_base64"):
                    raw_zip = base64.b64decode(str(body["zip_base64"]))
                    info = import_sprite_pack_zip(store.avatars_dir, akey, raw_zip)
                    _invalidate_live_cache()
                    self._send_json({"ok": True, **info})
                    return
                raw_files = body.get("files") or []
                pairs: list[tuple[str, bytes]] = []
                for fitem in raw_files:
                    if isinstance(fitem, dict) and fitem.get("name") and fitem.get("base64"):
                        pairs.append((str(fitem["name"]), base64.b64decode(str(fitem["base64"]))))
                if not pairs:
                    self._send_json({"error": "请上传立绘 .zip 包或图片文件"}, 400)
                    return
                info = import_sprite_files(store.avatars_dir, akey, pairs)
                _invalidate_live_cache()
                self._send_json({"ok": True, **info})
                return

            if path == "/api/scenes/resolve":
                loc = str(body.get("location") or "").strip()
                tstr = str(body.get("time") or "").strip()
                allow_online = bool(body.get("allow_online", True))
                force = bool(body.get("force", False))
                pick_idx = int(body.get("pick_index", 0) or 0)
                res = find_or_fetch_scene_bg(
                    store,
                    loc,
                    time_str=tstr,
                    allow_online=allow_online,
                    force=force,
                    pick_index=pick_idx,
                )
                self._send_json(res)
                return

            if path == "/api/scenes/upload":
                loc = str(body.get("location") or "").strip() or "default_scene"
                b64 = str(body.get("image_base64") or "").strip()
                if not b64:
                    self._send_json({"error": "缺少图片数据"}, 400)
                    return
                raw_img = base64.b64decode(b64)
                ext = Path(str(body.get("filename") or "scene.jpg")).suffix or ".jpg"
                res = save_custom_scene_bg(store, loc, raw_img, fallback_ext=ext)
                self._send_json(res)
                return

            if path == "/api/image_sources/save":
                src_list = body.get("sources")
                if not isinstance(src_list, list):
                    self._send_json({"error": "sources 必须是列表"}, 400)
                    return
                saved = save_image_sources(store, src_list)
                self._send_json({"ok": True, "sources": saved})
                return

            if path == "/api/image_sources/test":
                sids = body.get("source_ids")
                results = test_image_sources(
                    store,
                    source_ids=list(sids) if isinstance(sids, list) and sids else None,
                    timeout=min(10.0, max(2.0, float(body.get("timeout", 5.0) or 5.0))),
                )
                self._send_json({"ok": True, "results": results})
                return

            if path == "/api/media/search_candidates":
                res = search_media_candidates(
                    store,
                    kind=str(body.get("kind") or "sprite").strip(),
                    query=str(body.get("query") or "").strip(),
                    name=str(body.get("name") or "").strip(),
                    description=str(body.get("description") or "").strip(),
                    personality=str(body.get("personality") or "").strip(),
                    role=str(body.get("role") or "").strip(),
                    location=str(body.get("location") or "").strip(),
                    time_str=str(body.get("time") or "").strip(),
                    limit=max(4, min(36, int(body.get("limit", 28) or 28))),
                    page=max(0, int(body.get("page", 0) or 0)),
                    source_ids=list(body["source_ids"]) if isinstance(body.get("source_ids"), list) and body["source_ids"] else None,
                    use_llm_tags=bool(body.get("use_llm_tags", False)),
                    search_mode=str(body.get("search_mode") or "auto").strip(),
                )
                self._send_json(res)
                return

            if path == "/api/scenario/bind_novel":
                res = bind_local_novel_to_scenario(
                    store,
                    scenario_id=str(body.get("scenario_id") or "").strip(),
                    novel_id=str(body.get("novel_id") or "").strip(),
                )
                _invalidate_live_cache()
                self._send_json(res)
                return

            if path == "/api/workshop/sources/save":
                src_list = body.get("sources")
                if not isinstance(src_list, list):
                    self._send_json({"error": "sources 必须是列表"}, 400)
                    return
                saved = save_workshop_sources(store, src_list)
                self._send_json({"ok": True, "sources": saved})
                return

            if path == "/api/workshop/install":
                res = install_workshop_item(
                    store,
                    pack_id=str(body.get("pack_id") or "").strip(),
                    download_url=str(body.get("download_url") or "").strip(),
                    name=str(body.get("name") or "").strip(),
                    version=str(body.get("version") or "1.0.0").strip(),
                    registry_id=str(body.get("registry_id") or "official_agy_workshop").strip(),
                    expected_sha256=str(body.get("sha256") or "").strip(),
                    conflict_policy=str(body.get("conflict_policy") or "overwrite").strip(),
                )
                _invalidate_live_cache()
                self._send_json(res)
                return

            if path == "/api/workshop/export_submission":
                tags_raw = body.get("tags")
                if isinstance(tags_raw, str):
                    tags_list = [t.strip() for t in tags_raw.replace("，", ",").split(",") if t.strip()]
                elif isinstance(tags_raw, list):
                    tags_list = [str(t).strip() for t in tags_raw if str(t).strip()]
                else:
                    tags_list = []
                cover_raw_bytes: bytes | None = None
                cover_b64 = str(body.get("cover_base64") or "").strip()
                if cover_b64:
                    if "," in cover_b64 and cover_b64.lower().startswith("data:image/"):
                        cover_b64 = cover_b64.split(",", 1)[1]
                    try:
                        cover_raw_bytes = base64.b64decode(cover_b64)
                    except Exception:
                        self._send_json({"error": "封面图片编码无效，请重新选择 PNG/JPG/WebP 图片"}, 400)
                        return
                fname, raw_zip, info = export_workshop_submission(
                    store,
                    pack_id=str(body.get("pack_id") or "").strip(),
                    name=str(body.get("name") or "").strip(),
                    category=str(body.get("category") or "scenario").strip(),
                    author=str(body.get("author") or "").strip(),
                    author_url=str(body.get("author_url") or "").strip(),
                    version=str(body.get("version") or "1.0.0").strip(),
                    description=str(body.get("description") or "").strip(),
                    tags=tags_list,
                    scenario_ids=list(body.get("scenario_ids") or []),
                    character_ids=list(body.get("character_ids") or []),
                    lorebook_ids=list(body.get("lorebook_ids") or []),
                    persona_ids=list(body.get("persona_ids") or []),
                    preset_ids=list(body.get("preset_ids") or []),
                    directive_ids=list(body.get("directive_ids") or []),
                    include_directives=bool(body.get("include_directives", False)),
                    cover_bytes=cover_raw_bytes,
                    auto_cover_from_avatar=bool(body.get("auto_cover_from_avatar", True)),
                )
                self._send_json({
                    "ok": True,
                    "filename": fname,
                    "zip_base64": base64.b64encode(raw_zip).decode("ascii"),
                    "size_bytes": len(raw_zip),
                    **info,
                })
                return

            if path == "/api/media/magius_unlock":
                passphrase = str(body.get("passphrase") or "").strip()
                ok_unlock = is_nsfw_passphrase_valid(passphrase)
                self._send_json({
                    "ok": ok_unlock,
                    "unlocked": ok_unlock,
                    "error": "" if ok_unlock else "暗号不正确，仍保持全年龄安全模式",
                }, 200 if ok_unlock else 403)
                return

            if path == "/api/media/magius_search":
                api_base = str(body.get("api_base") or "").strip() or get_magius_api_base(store)
                res = magius_search_artworks(
                    str(body.get("query") or "").strip(),
                    kind=str(body.get("kind") or "sprite").strip().lower(),
                    sub_source=str(body.get("source") or "pixiv").strip().lower(),
                    include_tags=body.get("include_tags") if isinstance(body.get("include_tags"), list) else [],
                    exclude_tags=body.get("exclude_tags") if isinstance(body.get("exclude_tags"), list) else [],
                    order=str(body.get("order") or "popular_d").strip(),
                    mode=str(body.get("mode") or "safe").strip(),
                    s_mode=str(body.get("s_mode") or "s_tag").strip(),
                    work_type=str(body.get("work_type") or "illust").strip(),
                    ai_filter=str(body.get("ai_filter") or "all").strip(),
                    min_bookmarks=max(0, int(body.get("min_bookmarks", 0) or 0)),
                    page=max(1, int(body.get("page", 1) or 1)),
                    chunk_pages=max(1, min(4, int(body.get("chunk_pages", 3) or 3))),
                    limit=max(4, min(100, int(body.get("limit", 72) or 72))),
                    auto_map_jp=bool(body.get("auto_map_jp", True)),
                    api_base=api_base,
                    nsfw_passphrase=str(body.get("nsfw_passphrase") or "").strip(),
                    timeout=20.0,
                )
                self._send_json(res)
                return

            if path == "/api/media/apply":
                kind = str(body.get("kind") or "sprite").strip()
                tkey = str(body.get("target_key") or "").strip()
                if not tkey and body.get("target_id"):
                    ttype = str(body.get("target_type") or "character").strip()
                    tid = str(body.get("target_id") or "").strip()
                    if ttype == "entity":
                        sess_id = str(body.get("session_id") or "").strip() or store.get_config().get("active_session") or ""
                        tkey = entity_avatar_key(sess_id, tid)
                    elif ttype == "persona":
                        tkey = persona_avatar_key(tid)
                    else:
                        tkey = tid
                res = apply_media_selection(
                    store,
                    kind=kind,
                    target_key=tkey,
                    location=str(body.get("location") or "").strip(),
                    slot=str(body.get("slot") or "normal").strip(),
                    image_url=str(body.get("image_url") or "").strip(),
                    fallback_url=str(body.get("fallback_url") or "").strip(),
                    image_b64=str(body.get("image_b64") or "").strip(),
                )
                _invalidate_live_cache()
                self._send_json(res)
                return

            if path == "/api/voice_pack/install":
                if body.get("zip_base64"):
                    raw_zip = base64.b64decode(str(body["zip_base64"]))
                    res = install_voice_pack_from_zip_bytes(store, raw_zip, source_label=str(body.get("filename") or "local_zip"))
                else:
                    res = download_and_install_voice_pack(
                        store,
                        custom_url=str(body.get("pack_url") or "").strip() or None,
                    )
                self._send_json(res)
                return

            if path == "/api/voice_pack/upload":
                raw_audio = base64.b64decode(str(body.get("audio_base64") or ""))
                res = upload_custom_voice_clip(
                    store,
                    scope=str(body.get("scope") or "archetypes").strip(),
                    bucket=str(body.get("bucket") or "gentle_f").strip(),
                    mood=str(body.get("mood") or "normal").strip(),
                    filename=str(body.get("filename") or "cue.mp3").strip(),
                    raw=raw_audio,
                )
                self._send_json(res)
                return

            if path == "/api/voice_pack/mount":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，挂载本机目录仅允许电脑本机操作"}, 403)
                    return
                folder = str(body.get("folder_path") or "").strip()
                self._send_json(mount_local_voice_dir(store, folder))
                return

            if path == "/api/voice_pack/unmount":
                folder = str(body.get("folder_path") or "").strip()
                self._send_json(unmount_local_voice_dir(store, folder))
                return

            if path == "/api/voice_pack/uninstall":
                self._send_json(uninstall_voice_pack(store))
                return

            if path == "/api/voice_pack/online/sync_ba":
                sync_res = sync_ba_schaledb_index(store)
                manifest = get_voice_pack_manifest(store)
                manifest["sync_result"] = sync_res
                self._send_json(manifest)
                return

            if path == "/api/voice_pack/online/download_curated":
                scope = str(body.get("scope") or "all").strip().lower()
                ak_lang = str(body.get("ak_lang") or "jp").strip().lower()
                tier = str(body.get("tier") or "curated").strip().lower()
                dl_res = download_curated_online_pack(store, scope=scope, ak_lang=ak_lang, tier=tier)
                manifest = get_voice_pack_manifest(store)
                manifest["download_result"] = dl_res
                self._send_json(manifest)
                return

            if path == "/api/voice_pack/online/download_start":
                scope = str(body.get("scope") or "all").strip().lower()
                ak_lang = str(body.get("ak_lang") or "jp").strip().lower()
                tier = str(body.get("tier") or "standard").strip().lower()
                self._send_json(start_offline_download_job(store, tier=tier, scope=scope, ak_lang=ak_lang))
                return

            if path == "/api/voice_pack/online/download_cancel":
                self._send_json(cancel_offline_download())
                return

            if path == "/api/voice_pack/online/clear_cache":
                import shutil as _shutil
                croot = online_cache_dir(store)
                if croot.is_dir():
                    for sub in ("ba/audio", "ak"):
                        p = croot / sub
                        if p.is_dir():
                            _shutil.rmtree(p, ignore_errors=True)
                self._send_json(get_voice_pack_manifest(store))
                return

            if path == "/api/voice_pack/bind":
                cname = str(body.get("character_name") or "").strip()
                akey = str(body.get("actor_key") or "").strip()
                self._send_json(bind_character_voice(store, cname, akey))
                return

            if path == "/api/voice_pack/config":
                patch: dict[str, Any] = {}
                if "pack_url" in body:
                    patch["pack_url"] = str(body.get("pack_url") or "").strip()
                if "clip_max_sec" in body:
                    try:
                        patch["clip_max_sec"] = max(0.0, min(15.0, float(body.get("clip_max_sec") or 0)))
                    except Exception:
                        pass
                if "online_ba_enabled" in body:
                    patch["online_ba_enabled"] = bool(body.get("online_ba_enabled"))
                if "online_ak_female_enabled" in body:
                    patch["online_ak_female_enabled"] = bool(body.get("online_ak_female_enabled"))
                if "online_ak_male_enabled" in body:
                    patch["online_ak_male_enabled"] = bool(body.get("online_ak_male_enabled"))
                if "ak_lang" in body:
                    patch["ak_lang"] = "cn" if str(body.get("ak_lang") or "").strip().lower() == "cn" else "jp"
                save_voice_pack_config(store, patch)
                self._send_json(get_voice_pack_manifest(store))
                return

            if path == "/api/visuals/auto_populate":
                res = auto_populate_visuals(
                    store,
                    session_id=str(body.get("session_id") or "").strip() or None,
                    allow_online=bool(body.get("allow_online", True)),
                    max_entities=max(1, min(20, int(body.get("max_entities", 8) or 8))),
                    max_scenes=max(1, min(10, int(body.get("max_scenes", 4) or 4))),
                )
                _invalidate_live_cache()
                self._send_json(res)
                return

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
                self._send_json({"ok": True, "bound_conv_id": bound_cid, "tavern_mode": enabled})
                return

            if path == "/api/session/start":
                raw_lores = body.get("lorebook_ids") if "lorebook_ids" in body else None
                raw_cast = body.get("cast_ids") if "cast_ids" in body else None
                sess = store.start_session(
                    char_id=body.get("char_id") or None,
                    greeting_index=int(body.get("greeting_index", 0)),
                    custom_opening=body.get("custom_opening") or None,
                    custom_time=body.get("custom_time") or None,
                    custom_location=body.get("custom_location") or None,
                    save_as_greeting=bool(body.get("save_as_greeting", False)),
                    lorebook_ids=list(raw_lores) if isinstance(raw_lores, list) else None,
                    cast_ids=list(raw_cast) if isinstance(raw_cast, list) else None,
                    persona_id=body.get("persona_id") or None,
                    preset_id=body.get("preset_id") or None,
                    scenario_id=body.get("scenario_id") or None,
                    start_act=body.get("start_act") or None,
                    prefer_char_greeting=bool(body.get("prefer_char_greeting", False)),
                    dice_enabled=bool(body.get("dice_enabled", False)),
                )
                self._send_json({"ok": True, "session_id": sess["id"]})
                return

            if path == "/api/session/resume":
                sid = str(body["session_id"])
                with store._store_lock():
                    store.get_session(sid)
                    cfg = store.get_config()
                    cfg["tavern_mode"] = True
                    cfg["active_session"] = sid
                    store.save_config(cfg)
                self._send_json({"ok": True, "session_id": sid})
                return

            if path == "/api/session/delete":
                sid = str(body["session_id"])
                store.delete_session(sid)
                self._send_json({"ok": True})
                return

            if path == "/api/session/dice":
                res = store.set_dice_enabled(bool(body.get("enabled")))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/state":
                patch = body.get("state_patch") if isinstance(body.get("state_patch"), dict) else body
                res = store.update_session_state_patch(
                    patch,
                    session_id=str(body.get("session_id") or "").strip() or None,
                )
                self._send_json({"ok": True, **res})
                return

            if path == "/api/inspector/layout":
                act = str(body.get("action") or "replace").strip().lower()
                layout = store.mutate_inspector_layout(act, body)
                self._send_json({"ok": True, "inspector_layout": layout})
                return

            if path == "/api/session/author_note":
                with store._store_lock():
                    sess = store.get_session()
                    sess["author_note"] = str(body.get("author_note", ""))
                    sess["author_note_depth"] = int(body.get("depth", 2))
                    store.save_session(sess)
                self._send_json({"ok": True})
                return

            if path == "/api/session/preset":
                with store._store_lock():
                    sess = store.get_session()
                    pid = str(body["preset_id"])
                    store.get_preset(pid)
                    sess["preset_id"] = pid
                    store.save_session(sess)
                self._send_json({"ok": True})
                return

            if path == "/api/session/lorebooks":
                with store._store_lock():
                    sess = store.get_session()
                    sess["lorebook_ids"] = list(body.get("lorebook_ids") or [])
                    store.save_session(sess)
                self._send_json({"ok": True})
                return

            if path == "/api/session/save":
                slot = store.save_slot(body["slot"], note=body.get("note", ""))
                self._send_json({"ok": True, "slot": slot})
                return

            if path == "/api/session/load":
                slot = store.load_slot(body["slot"])
                self._send_json({"ok": True, "slot": slot})
                return

            if path == "/api/session/rewind":
                res = store.rewind(int(body["floor"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/branch":
                from_floor = body.get("from_floor")
                res = store.create_branch(
                    body["name"],
                    from_floor=int(from_floor) if from_floor is not None else None,
                )
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/checkout":
                res = store.checkout_branch(str(body.get("name") or body.get("branch") or ""))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/swipe":
                res = store.select_swipe(int(body["index"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/recall":
                q = str(body.get("query") or "")
                hits = store.search_memory(q, top_k=5)
                self._send_json({"ok": True, "hits": hits})
                return

            if path == "/api/session/edit":
                res = store.edit_floor(int(body["floor"]), str(body["content"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/cast/add":
                cast = store.add_cast_member(str(body["char_id"]))
                self._send_json({"ok": True, "cast_ids": cast})
                return

            if path == "/api/session/cast/remove":
                cast = store.remove_cast_member(str(body["char_id"]))
                self._send_json({"ok": True, "cast_ids": cast})
                return

            if path == "/api/session/entity":
                rec = store.upsert_entity(body)
                self._send_json({"ok": True, "entity": rec})
                return

            if path == "/api/session/entity/delete":
                res = store.delete_entity(str(body["entity_id"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/tree/delete":
                res = store.delete_tree_node(str(body["node_id"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/tree/edit":
                self._send_json(handle_tree_node_edit_post(store, body))
                return

            if path == "/api/session/branch/rename":
                self._send_json(handle_branch_rename_post(store, body))
                return

            if path == "/api/session/branch/delete":
                self._send_json(handle_branch_delete_post(store, body))
                return

            if path == "/api/session/entity/promote":
                card = store.promote_entity_to_character(
                    entity_id=str(body["entity_id"]),
                    add_to_cast=bool(body.get("add_to_cast", True)),
                )
                self._send_json({"ok": True, "card": {"id": card["id"], "name": card["name"]}})
                return

            if path == "/api/session/entity/tier":
                ent = store.set_entity_tier(
                    entity_id=str(body["entity_id"]),
                    tier=str(body.get("tier") or "companion"),
                    bond=body.get("bond"),
                    to_player=body.get("to_player"),
                )
                self._send_json({"ok": True, "entity": ent})
                return

            if path == "/api/session/marry":
                ent = store.marry_companion(
                    entity_id=str(body["entity_id"]),
                    vow=str(body.get("vow") or "与主角正式缔结誓约，结为伴侣"),
                )
                self._send_json({"ok": True, "entity": ent})
                return

            if path == "/api/session/player":
                prof = store.update_player_profile(body)
                self._send_json({"ok": True, "player_profile": prof})
                return

            if path == "/api/session/codex_genre":
                schema = store.set_codex_genre(str(body.get("genre_id") or "auto"))
                self._send_json({"ok": True, "codex_schema": schema})
                return

            if path == "/api/session/grounding":
                res = store.set_chapter_grounding(str(body.get("level") or "compact"))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/scenario/sync":
                res = store.sync_scenario_acts()
                self._send_json({"ok": True, **res})
                return

            if path == "/api/scenario/save":
                sc = store.save_scenario(body)
                self._send_json({"ok": True, "scenario": sc})
                return

            if path == "/api/scenario/update":
                self._send_json(handle_scenario_update_post(store, body))
                return

            if path == "/api/scenario/acts":
                self._send_json(handle_scenario_acts_post(store, body))
                return

            if path == "/api/scenario/delete":
                ok = store.delete_scenario(str(body["id"]))
                self._send_json({"ok": ok})
                return

            if path == "/api/session/roll":
                res = store.perform_check(
                    action=str(body.get("action") or "自由行动"),
                    stat_name=str(body.get("stat_name") or "综合"),
                    difficulty=int(body.get("difficulty", 45)),
                )
                self._send_json({"ok": True, "check": res})
                return

            if path == "/api/session/jump":
                res = store.jump_to_node(str(body["node_id"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/session/fork_node":
                res = store.fork_from_node(str(body["name"]), str(body["node_id"]))
                self._send_json({"ok": True, **res})
                return

            if path == "/api/import/card":
                filename = str(body.get("filename") or "card.json")
                data_b64 = str(body["data_base64"])
                raw_bytes = base64.b64decode(data_b64)
                suffix = Path(filename).suffix.lower() or ".json"
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(raw_bytes)
                    tmp_path = Path(tmp.name)
                try:
                    card = store.import_character(tmp_path)
                finally:
                    tmp_path.unlink(missing_ok=True)
                self._send_json({"ok": True, "card": {"id": card["id"], "name": card["name"]}, "era_sanitized": card.get("era_sanitized")})
                return

            if path == "/api/import/lore":
                filename = str(body.get("filename") or "lore.json")
                data_b64 = str(body["data_base64"])
                raw_bytes = base64.b64decode(data_b64)
                with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
                    tmp.write(raw_bytes)
                    tmp_path = Path(tmp.name)
                try:
                    book = store.import_lorebook(tmp_path, book_id=Path(filename).stem)
                finally:
                    tmp_path.unlink(missing_ok=True)
                self._send_json({"ok": True, "lorebook": {"id": book["id"], "name": book["name"]}})
                return

            if path == "/api/import/novel":
                filename = str(body.get("filename") or "novel.txt")
                raw_bytes = base64.b64decode(str(body["data_base64"]))
                nw = NovelWorkshop(store.root)
                manifest = nw.import_novel_bytes(filename, raw_bytes)
                self._send_json({"ok": True, "novel": manifest})
                return

            if path == "/api/pack/inspect":
                raw_bytes = base64.b64decode(str(body["data_base64"]))
                preview = inspect_world_pack(store, raw_bytes)
                self._send_json({"ok": True, "preview": preview})
                return

            if path == "/api/pack/import":
                raw_bytes = base64.b64decode(str(body["data_base64"]))
                policy = str(body.get("conflict_policy") or "skip")
                report = import_world_pack(store, raw_bytes, conflict_policy=policy)
                self._send_json({"ok": True, "report": report})
                return

            if path == "/api/character/export_png":
                cid = str(body.get("id") or "").strip()
                if not cid:
                    raise ValueError("缺少角色卡 id")
                cover_b64 = str(body.get("cover_base64") or "").strip()
                custom_png = base64.b64decode(cover_b64) if cover_b64 else None
                fname, png_bytes = export_character_png(store, cid, custom_png_bytes=custom_png)
                self._send_json(
                    {
                        "ok": True,
                        "filename": fname,
                        "data_base64": base64.b64encode(png_bytes).decode("ascii"),
                    }
                )
                return

            if path == "/api/bg/upload":
                raw_b64 = str(body.get("data_base64") or "").strip()
                if raw_b64.startswith("data:"):
                    raw_b64 = raw_b64.split(",", 1)[-1]
                raw_bytes = base64.b64decode(raw_b64)
                if len(raw_bytes) > MAX_BG_UPLOAD_BYTES:
                    raise _PayloadTooLargeError("背景图片超过 25MB 大小限制")
                info = _save_custom_bg_bytes(store, raw_bytes)
                self._send_json({"ok": True, **info})
                return

            if path == "/api/bg/clear":
                _clear_custom_bg(store)
                self._send_json({"ok": True, "has_bg": False, "url": None})
                return

            if path == "/api/avatar/upload":
                raw_b64 = str(body.get("data_base64") or "").strip()
                if raw_b64.startswith("data:"):
                    raw_b64 = raw_b64.split(",", 1)[-1]
                png_bytes = base64.b64decode(raw_b64)
                res = save_target_avatar(
                    store,
                    target_type=str(body.get("target_type") or ""),
                    target_id=str(body.get("target_id") or ""),
                    png_bytes=png_bytes,
                    session_id=str(body.get("session_id") or "").strip() or None,
                )
                self._send_json({"ok": True, **res})
                return

            if path == "/api/avatar/delete":
                ok = delete_target_avatar(
                    store,
                    target_type=str(body.get("target_type") or ""),
                    target_id=str(body.get("target_id") or ""),
                    session_id=str(body.get("session_id") or "").strip() or None,
                )
                self._send_json({"ok": ok})
                return

            if path == "/api/avatar/config":
                pub = save_image_api_config(store, body)
                self._send_json({"ok": True, "image_api": pub})
                return

            if path == "/api/avatar/generate":
                res = generate_avatar_image(
                    store,
                    prompt=str(body.get("prompt") or ""),
                    style=str(body.get("style") or "anime"),
                    overrides=body.get("overrides") if isinstance(body.get("overrides"), dict) else None,
                )
                self._send_json({"ok": True, **res})
                return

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
                self._send_json({"ok": True, **res})
                return

            if path == "/api/novel/delete":
                nid = str(body["novel_id"])
                nw = NovelWorkshop(store.root)
                nw.delete_novel(nid)
                _cleanup_reader_novel_records(store, nid)
                self._send_json({"ok": True})
                return

            if path == "/api/novel/reader_meta":
                nid = str(body.get("novel_id") or "").strip()
                ct = body.get("custom_title") if "custom_title" in body else None
                clear_cov = bool(body.get("clear_cover", False))
                meta = _update_reader_meta(store, nid, custom_title=ct, clear_cover=clear_cov)
                self._send_json({"ok": True, "meta": meta})
                return

            if path == "/api/novel/reader_cover":
                nid = str(body.get("novel_id") or "").strip()
                img_url = str(body.get("image_url") or "").strip()
                if img_url:
                    fb_url = str(body.get("fallback_url") or "").strip()
                    try:
                        raw_bytes, _ = fetch_remote_image_for_proxy(img_url, fallback_url=fb_url)
                    except Exception:
                        if fb_url and fb_url != img_url:
                            raw_bytes, _ = fetch_remote_image_for_proxy(fb_url)
                        else:
                            raise
                else:
                    raw_b64 = str(body.get("data_base64") or "").strip()
                    if raw_b64.startswith("data:"):
                        raw_b64 = raw_b64.split(",", 1)[-1]
                    raw_bytes = base64.b64decode(raw_b64) if raw_b64 else b""
                meta = _save_reader_cover_bytes(store, nid, raw_bytes)
                self._send_json({"ok": True, "meta": meta})
                return

            if path == "/api/novel/progress":
                nid = str(body.get("novel_id") or "").strip()
                ch_idx = int(body.get("chapter_index") or 1)
                ratio = float(body.get("scroll_ratio") or 0.0)
                prog = _save_reader_progress_entry(store, nid, ch_idx, ratio)
                self._send_json({"ok": True, "progress": prog})
                return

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
                self._send_json({"ok": True, **res})
                return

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
                        self._send_json({"error": "请先输入一句话设定或知名 IP 名称"}, 400)
                        return
                    self._send_json(
                        {
                            "ok": True,
                            "mode": "agy_prompt",
                            "kind": kind,
                            "agy_prompt": build_agy_quick_gen_prompt(kind, prompt_text, auto_start=auto_start),
                        }
                    )
                    return
                profile_id = str(body.get("profile_id") or "").strip() or None
                if kind == "character":
                    res = generate_ip_character(store, prompt_text, profile_id=profile_id, auto_start=auto_start)
                else:
                    res = generate_ip_scenario(store, prompt_text, profile_id=profile_id, auto_start=auto_start)
                self._send_json(res)
                return

            if path == "/api/novel/micro_distill_act":
                from core.direct_read import micro_distill_act

                res = micro_distill_act(
                    store,
                    session_id=str(body.get("session_id") or "").strip() or None,
                    act_id=str(body.get("act_id") or "").strip(),
                    profile_id=str(body.get("profile_id") or "").strip(),
                    force=bool(body.get("force", False)),
                )
                self._send_json(res)
                return

            if path == "/api/session/archive_dossier":
                from core.direct_read import archive_early_floors_to_dossier

                res = archive_early_floors_to_dossier(
                    store,
                    session_id=str(body.get("session_id") or "").strip() or None,
                    keep_recent=int(body.get("keep_recent") or 40),
                    dossier_title=str(body.get("dossier_title") or ""),
                )
                self._send_json({"ok": True, **res})
                return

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
                    store._write_json(safe_id_path(store.chars_dir, card["id"], ".json"), card)
                self._send_json({"ok": True, "id": card["id"], "card": {"id": card["id"], "name": card["name"]}})
                return

            if path == "/api/character/delete":
                ok = store.delete_character(str(body["id"]))
                self._send_json({"ok": ok})
                return

            if path == "/api/lorebook/delete":
                ok = store.delete_lorebook(str(body["book_id"]))
                self._send_json({"ok": ok})
                return

            if path == "/api/lorebook/delete_entry":
                ok = store.delete_lore_entry(str(body["book_id"]), str(body["uid"]))
                self._send_json({"ok": ok})
                return

            if path == "/api/lorebook/batch_toggle":
                res = batch_toggle_lorebook(
                    store,
                    book_id=str(body["book_id"]),
                    enabled=bool(body["enabled"]),
                )
                self._send_json(res)
                return

            if path == "/api/lorebook/search":
                res = search_lore_entries(
                    store,
                    query=str(body.get("query") or body.get("q") or ""),
                    book_id=body.get("book_id") or None,
                    enabled_only=bool(body.get("enabled_only", False)),
                )
                self._send_json(res)
                return

            if path == "/api/lorebook/conflicts":
                res = analyze_lorebook_conflicts(
                    store,
                    book_ids=body.get("book_ids") or None,
                    include_embedded=bool(body.get("include_embedded", True)),
                    session_id=body.get("session_id") or None,
                )
                self._send_json(res)
                return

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
                self._send_json(res)
                return

            if path == "/api/preset/save":
                pr = store.save_preset(body)
                self._send_json({"ok": True, "preset": pr})
                return

            if path == "/api/preset/import_st":
                from core.models import parse_st_preset_json

                raw_json = body.get("raw")
                if isinstance(raw_json, str):
                    raw_json = json.loads(raw_json)
                if not isinstance(raw_json, dict):
                    self._send_json({"error": "请上传合法的 SillyTavern 预设 JSON 文件"}, 400)
                    return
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
                self._send_json(
                    {
                        "ok": True,
                        "preset": saved_pr,
                        "sampling": parsed_pr.get("sampling") or {},
                        "regex_count": len(parsed_pr.get("regex_scripts") or []),
                        "sampling_applied": sampling_applied,
                    }
                )
                return

            if path == "/api/preset/delete":
                ok = store.delete_preset(str(body["id"]))
                self._send_json({"ok": ok})
                return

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
                self._send_json({"ok": True})
                return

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
                        self._send_json({"ok": True, "scope": "session", "preload_all_lore": saved_val})
                    else:
                        cfg = store.get_config()
                        saved_val = bool(raw_val)
                        cfg["preload_all_lore"] = saved_val
                        store.save_config(cfg)
                        self._send_json({"ok": True, "scope": "global", "preload_all_lore": saved_val})
                return

            if path == "/api/config/lore_budget":
                raw_b = int(body.get("lore_budget_chars") or 12000)
                clamped_b = max(2000, min(40000, raw_b))
                with store._store_lock():
                    cfg = store.get_config()
                    cfg["lore_budget_chars"] = clamped_b
                    store.save_config(cfg)
                self._send_json({"ok": True, "lore_budget_chars": clamped_b})
                return

            if path == "/api/lorebook/create":
                res = create_lorebook(
                    store,
                    name=str(body.get("name") or ""),
                    description=str(body.get("description") or ""),
                    mount_to_session=bool(body.get("mount_to_session", False)),
                    session_id=str(body.get("session_id") or "").strip() or None,
                )
                self._send_json(res)
                return

            if path == "/api/lorebook/rename":
                res = rename_lorebook(
                    store,
                    str(body.get("book_id") or ""),
                    name=str(body.get("name") or ""),
                    description=body.get("description") if "description" in body else None,
                )
                self._send_json(res)
                return

            if path == "/api/lorebook/update_entry":
                res = update_lore_entry(
                    store,
                    str(body.get("book_id") or ""),
                    str(body.get("uid") or ""),
                    body,
                )
                self._send_json(res)
                return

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
                self._send_json({"ok": True, "entry": raw_entry})
                return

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
                self._send_json(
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
                return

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
                    store._write_json(safe_id_path(store.personas_dir, pid, ".json"), persona)
                    if body.get("activate", True):
                        cfg = store.get_config()
                        cfg["active_persona"] = pid
                        store.save_config(cfg)
                self._send_json({"ok": True, "persona": persona})
                return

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
                self._send_json({"ok": True, "active_persona": pid, "persona": persona})
                return

            if path == "/api/persona/delete":
                pid = str(body["id"])
                if pid in ("default_user",):
                    raise ValueError("默认人设不可删除")
                with store._store_lock():
                    safe_id_path(store.personas_dir, pid, ".json").unlink(missing_ok=True)
                    cfg = store.get_config()
                    if cfg.get("active_persona") == pid:
                        cfg["active_persona"] = "default_user"
                        store.save_config(cfg)
                self._send_json({"ok": True})
                return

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
                self._send_json({"ok": True, "directive": rec})
                return

            if path == "/api/directive/toggle":
                en = body.get("enabled")
                rec = store.toggle_directive(
                    str(body["id"]),
                    enabled=bool(en) if en is not None else None,
                )
                self._send_json({"ok": True, "directive": rec})
                return

            if path == "/api/directive/delete":
                ok = store.delete_directive(str(body["id"]))
                self._send_json({"ok": ok})
                return

            # ---- Direct LLM API Mode Routes (100% isolated from Antigravity mode) ----
            if path == "/api/llm/mode":
                mgr = LLMApiManager(store)
                pub = mgr.set_engine_mode(str(body.get("mode") or "antigravity"))
                self._send_json({"ok": True, "api_config": pub})
                return

            if path == "/api/llm/profile/save":
                mgr = LLMApiManager(store)
                pub = mgr.save_profile(body, activate=bool(body.get("activate", True)))
                self._send_json({"ok": True, "api_config": pub})
                return

            if path == "/api/llm/profile/select":
                mgr = LLMApiManager(store)
                pub = mgr.select_profile(str(body["id"]))
                self._send_json({"ok": True, "api_config": pub})
                return

            if path == "/api/llm/profile/aux":
                mgr = LLMApiManager(store)
                pub = mgr.select_aux_profile(str(body.get("id") or ""))
                self._send_json({"ok": True, "api_config": pub})
                return

            if path == "/api/llm/profile/effort":
                mgr = LLMApiManager(store)
                effort = str(body.get("reasoning_effort") or "").strip().lower()
                if effort not in ("", "none", "minimal", "low", "medium", "high", "max"):
                    raise ValueError("不支持的思考强度选项")
                with store._store_lock():
                    cfg = mgr.get_config()
                    target_id = str(body.get("id") or cfg["active_profile"])
                    prof = next((p for p in cfg["profiles"] if p.get("id") == target_id), None)
                    if not prof:
                        raise ValueError(f"API 配置不存在: {target_id}")
                    prof["reasoning_effort"] = effort
                    store._write_json(mgr.config_path, cfg)
                self._send_json({"ok": True, "api_config": mgr.get_public_config()})
                return

            if path == "/api/llm/profile/delete":
                mgr = LLMApiManager(store)
                pub = mgr.delete_profile(str(body["id"]))
                self._send_json({"ok": True, "api_config": pub})
                return

            if path == "/api/llm/test":
                mgr = LLMApiManager(store)
                req_id = str(body.get("id") or "").strip()
                cfg_all = mgr.get_config()
                existing = next((p for p in cfg_all["profiles"] if p.get("id") == req_id), None) if req_id else None
                # Security: ONLY inherit saved api_key when testing an explicitly saved profile ID
                # AND the requested base_url matches the saved profile's origin (prevents cross-domain key exfiltration).
                req_base_url = str(body.get("base_url") or "").strip()
                same_origin = bool(existing) and (
                    not req_base_url or _is_same_url_origin(str(existing.get("base_url") or ""), req_base_url)
                )
                merged = dict(existing) if existing else {"provider": "openai_compat", "base_url": "", "api_key": "", "model": ""}
                if not same_origin:
                    merged["api_key"] = ""
                for k in (
                    "provider",
                    "base_url",
                    "model",
                    "temperature",
                    "max_tokens",
                    "timeout",
                    "reasoning_effort",
                    "min_p",
                    "force_min_p",
                    "frequency_penalty",
                    "presence_penalty",
                ):
                    if body.get(k) not in (None, ""):
                        merged[k] = body[k]
                if body.get("api_key") and str(body["api_key"]).strip():
                    merged["api_key"] = str(body["api_key"]).strip()
                res = test_api_connection(merged)
                self._send_json(res)
                return

            if path == "/api/llm/models":
                mgr = LLMApiManager(store)
                req_id = str(body.get("id") or "").strip()
                cfg_all = mgr.get_config()
                existing = next((p for p in cfg_all["profiles"] if p.get("id") == req_id), None) if req_id else None
                req_base_url = str(body.get("base_url") or "").strip()
                same_origin = bool(existing) and (
                    not req_base_url or _is_same_url_origin(str(existing.get("base_url") or ""), req_base_url)
                )
                merged = dict(existing) if existing else {"provider": "openai_compat", "base_url": "", "api_key": ""}
                if not same_origin:
                    merged["api_key"] = ""
                for k in ("provider", "base_url"):
                    if body.get(k) not in (None, ""):
                        merged[k] = body[k]
                if body.get("api_key") and str(body["api_key"]).strip():
                    merged["api_key"] = str(body["api_key"]).strip()
                models = fetch_available_models(merged)
                self._send_json({"ok": True, "models": models})
                return

            if path == "/api/llm/chat_stream":
                self._handle_llm_chat_stream(body)
                return

            if path == "/api/agy_cli/chat_stream":
                agy_mgr = AgyCliManager(store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端调用 agy CLI"}, 403)
                    return
                self._handle_agy_cli_chat_stream(body)
                return

            if path == "/api/agy_cli/agent_stream":
                agy_mgr = AgyCliManager(store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端调用 agy CLI"}, 403)
                    return
                self._handle_agy_cli_agent_stream(body)
                return

            if path == "/api/agy_cli/settings":
                agy_mgr = AgyCliManager(store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端修改 agy CLI 配置"}, 403)
                    return
                agy_mgr.update_settings(body, allow_bin_path=self._is_loopback_client())
                try:
                    act_sess = store.get_session()
                except Exception:
                    act_sess = None
                payload_cli = agy_mgr.get_public_payload(active_session=act_sess, include_models=False)
                payload_cli["is_local_client"] = self._is_loopback_client()
                payload_cli["lan_restricted"] = False
                self._send_json({"ok": True, "agy_cli": payload_cli})
                return

            if path == "/api/agy_cli/thread/reset":
                agy_mgr = AgyCliManager(store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端操作 agy CLI 线程"}, 403)
                    return
                sess = store.get_session(session_id=body.get("session_id") or None)
                br = str(body.get("branch") or sess.get("active_branch") or "main")
                self._send_json(agy_mgr.reset_thread(sess["id"], br))
                return

            if path == "/api/agy_cli/thread/compact":
                agy_mgr = AgyCliManager(store)
                if not self._is_agy_cli_allowed_for_client(agy_mgr):
                    self._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端操作 agy CLI 线程"}, 403)
                    return
                sess = store.get_session(session_id=body.get("session_id") or None)
                br = str(body.get("branch") or sess.get("active_branch") or "main")
                self._send_json(agy_mgr.compact_thread(sess["id"], br))
                return

            if path == "/api/companion/toggle":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，局域网伴侣开关仅允许在电脑本机操作"}, 403)
                    return
                want_on = bool(body.get("enabled", True))
                if want_on:
                    pref_port = int(body["port"]) if body.get("port") else None
                    custom_pin = str(body.get("pin") or "").strip()
                    st = COMPANION.enable(preferred_port=pref_port, custom_pin=custom_pin)
                else:
                    st = COMPANION.disable()
                if LAN_MODE_ENABLED:
                    LAN_PIN_CODE = COMPANION.pin_code
                    LAN_AUTH_TOKEN = COMPANION.auth_token
                st["is_local_client"] = True
                self._send_json({"ok": True, "companion": st})
                return

            if path == "/api/companion/rotate_pin":
                if not self._is_loopback_client():
                    self._send_json({"error": "刷新局域网 PIN 仅允许在电脑本机操作"}, 403)
                    return
                st = COMPANION.rotate_pin(str(body.get("pin") or "").strip())
                if LAN_MODE_ENABLED:
                    LAN_PIN_CODE = COMPANION.pin_code
                    LAN_AUTH_TOKEN = COMPANION.auth_token
                st["is_local_client"] = True
                self._send_json({"ok": True, "companion": st})
                return

            if path == "/api/lan/logout":
                self._send_bytes(
                    json.dumps({"ok": True}).encode("utf-8"),
                    "application/json; charset=utf-8",
                    extra_headers={"Set-Cookie": "agy_lan_token=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"},
                )
                return

            if path == "/api/llm/novel_distill_stream":
                self._handle_llm_novel_distill_stream(body)
                return

            if path == "/api/llm/agent_stream":
                self._handle_llm_agent_stream(body)
                return

            # ---- v0.5.0 Optional External Engine Extension Center POST Routes ----
            if path == "/api/ext/config":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，修改扩展引擎配置仅允许电脑本机操作"}, 403)
                    return
                saved = save_ext_config(store, body)
                self._send_json(
                    {
                        "ok": True,
                        "config": redact_ext_config(saved),
                        "voice_cache_stats": get_voice_cache_stats(store),
                    }
                )
                return

            if path == "/api/ext/probe":
                if not self._is_loopback_client():
                    self._send_json({"error": "为保护宿主机安全，探测本机外部引擎仅允许电脑本机操作"}, 403)
                    return
                self._send_json(probe_all_engines(store))
                return

            if path == "/api/ext/image/forge_sprites":
                raw_seed = body.get("base_seed")
                base_seed = None if raw_seed in (None, "") else int(raw_seed)
                res = start_sprite_forge_job(
                    store,
                    avatar_key=str(body.get("avatar_key") or ""),
                    character_prompt=str(body.get("character_prompt") or ""),
                    slots=body.get("slots"),
                    base_seed=base_seed,
                    negative_prompt=str(body.get("negative_prompt") or ""),
                    width=int(body.get("width") or 768),
                    height=int(body.get("height") or 1152),
                )
                self._send_json(res)
                return

            if path == "/api/ext/image/reroll_slot":
                raw_seed = body.get("seed")
                seed_val = None if raw_seed in (None, "") else int(raw_seed)
                res = start_sprite_slot_reroll(
                    store,
                    avatar_key=str(body.get("avatar_key") or ""),
                    slot=str(body.get("slot") or "normal"),
                    character_prompt=str(body.get("character_prompt") or ""),
                    seed=seed_val,
                )
                self._send_json(res)
                return

            if path == "/api/ext/image/floor_cg":
                raw_seed = body.get("seed")
                seed_val = None if raw_seed in (None, "") else int(raw_seed)
                res = start_floor_cg_job(
                    store,
                    session_id=str(body.get("session_id") or ""),
                    floor=body.get("floor", 1),
                    scene_prompt=str(body.get("scene_prompt") or ""),
                    negative_prompt=str(body.get("negative_prompt") or ""),
                    width=int(body.get("width") or 1280),
                    height=int(body.get("height") or 720),
                    seed=seed_val,
                )
                self._send_json(res)
                return

            if path.startswith("/api/ext/image/jobs/") and path.endswith("/cancel"):
                job_id = path[len("/api/ext/image/jobs/") : -len("/cancel")].strip("/")
                self._send_json(cancel_image_job(job_id))
                return

            if path == "/api/ext/voice/speak":
                ref_audio_ov = str(body.get("ref_audio") or "") if self._is_loopback_client() else ""
                res = synthesize_speech(
                    store,
                    text=str(body.get("text") or ""),
                    actor=str(body.get("actor") or ""),
                    mood=str(body.get("mood") or "normal"),
                    speaker_override=str(body.get("speaker") or ""),
                    ref_audio_override=ref_audio_ov,
                    prompt_text_override=str(body.get("prompt_text") or ""),
                    text_lang=str(body.get("text_lang") or ""),
                    bypass_quotes_filter=bool(body.get("bypass_quotes_filter", False)),
                )
                self._send_json(res)
                return

            if path == "/api/ext/voice/cache/clear":
                self._send_json(clear_voice_cache(store))
                return

            self._send_json({"error": f"Unknown endpoint: {path}"}, 404)
        except ExtEngineDisabledError as exc:
            self._send_json({"ok": False, "disabled": True, "error": _sanitize_error_msg(exc)}, 400)
        except _PayloadTooLargeError as exc:
            self._send_json({"error": _sanitize_error_msg(exc)}, 413)
        except Exception as exc:
            self._send_json({"error": _sanitize_error_msg(exc)}, 400)


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def _probe_instance_id(host: str, port: int) -> str | None:
    """Query /api/ping on localhost (bypassing system proxies) to see if it's the same folder."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{host}:{port}/api/ping", timeout=0.5) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("app") == "agy-tavern":
                return str(data.get("instance_id") or "")
    except Exception:
        return None
    return None


class _TavernHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that avoids Windows SO_REUSEADDR port-hijacking so bind() detects collisions in <1ms."""

    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    lan_mode: bool = False,
    lan_pin: str = "",
) -> None:
    global LAN_MODE_ENABLED, LAN_PIN_CODE, LAN_AUTH_TOKEN
    if lan_mode or host == "0.0.0.0":
        host = "0.0.0.0"
        LAN_MODE_ENABLED = True
        LAN_PIN_CODE = str(lan_pin or "").strip() or f"{secrets.randbelow(900000) + 100000}"
        LAN_AUTH_TOKEN = secrets.token_hex(24)
    else:
        LAN_MODE_ENABLED = False
        LAN_PIN_CODE = ""
        LAN_AUTH_TOKEN = ""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    server: ThreadingHTTPServer | None = None
    chosen_port: int | None = None
    probe_host = "127.0.0.1" if host == "0.0.0.0" else host
    for candidate in range(port, port + 20):
        try:
            server = _TavernHTTPServer((host, candidate), TavernRequestHandler)
            chosen_port = candidate
            break
        except OSError:
            if _probe_instance_id(probe_host, candidate) == INSTANCE_ID:
                url = f"http://{probe_host}:{candidate}"
                print(f"AGY-Tavern Web UI is already running for this folder at {url}", flush=True)
                if open_browser:
                    webbrowser.open(url)
                return
            continue

    if server is None or chosen_port is None:
        raise RuntimeError(f"Ports {port}-{port + 19} are all occupied.")

    local_url = f"http://127.0.0.1:{chosen_port}"
    url = local_url if host == "0.0.0.0" else f"http://{host}:{chosen_port}"
    server.daemon_threads = True
    COMPANION.configure_main(
        host=host,
        port=chosen_port,
        handler_cls=TavernRequestHandler,
        lan_mode=LAN_MODE_ENABLED,
        lan_pin=LAN_PIN_CODE,
    )
    print("==================================================", flush=True)
    print(f"  AGY-Tavern v{APP_VERSION} Web UI running at {url}", flush=True)
    if LAN_MODE_ENABLED:
        lan_ip = _detect_lan_ipv4()
        print(f"  [LAN 手机访问] http://{lan_ip}:{chosen_port}", flush=True)
        print(f"  [LAN 安全口令 PIN] {LAN_PIN_CODE}  (仅限自家局域网使用！)", flush=True)
    if chosen_port != port:
        print(f"  (Port {port} is used by another instance; auto-switched to {chosen_port})", flush=True)
    print("  [排障提示] 若浏览器打不开 / 访问超时 / 接口无响应：", flush=True)
    print("    1) 请保持本黑框不要关闭，可手动复制上方网址到浏览器打开；", flush=True)
    print("    2) 如开启了 UU 加速器 / 游戏加速器 / 全局代理，请将其关闭或把 127.0.0.1 加入直连白名单；", flush=True)
    print("    3) 如被系统防火墙或杀毒软件拦截，请允许 Python 访问本地/专用网络。", flush=True)
    if LAN_MODE_ENABLED:
        print("    4) 手机连不上请确认与电脑在同一 Wi-Fi，关闭 VPN/加速器，并在防火墙放行当前端口。", flush=True)
    print("  Close this window (or press Ctrl+C) to stop.", flush=True)
    print("==================================================", flush=True)
    AgyCliManager(TavernRequestHandler.store).warm_up_async(include_models=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if COMPANION.enabled and not COMPANION.get_status(include_secrets=False).get("bound_by_main"):
                COMPANION.disable()
        except Exception:
            pass
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AGY-Tavern Local Web UI Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Automatically open the Web UI in default browser")
    parser.add_argument("--lan", action="store_true", help="Enable PIN-protected LAN phone access (binds 0.0.0.0)")
    parser.add_argument("--pin", default="", help="Optional custom PIN code when --lan is enabled")
    args = parser.parse_args()
    run_server(args.host, args.port, open_browser=args.open, lan_mode=args.lan, lan_pin=args.pin)
