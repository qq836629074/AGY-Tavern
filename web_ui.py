#!/usr/bin/env python3
"""AGY-Tavern Local Web UI Server (zero external dependencies, pure Python stdlib)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import re
import socket
import sys
import tempfile
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
import urllib.request

ROOT = Path(__file__).resolve().parent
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
sys.path.insert(0, str(ROOT))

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
from core.models import normalize_character_card, normalize_lorebook, safe_id_path, slugify
from core.novel import NovelWorkshop
from core.novel_distill import run_novel_distill_stream
from core.pack import (
    export_character_png,
    export_world_pack,
    import_world_pack,
    inspect_world_pack,
)
from core.session import TavernStore
from core.tavern_agent import run_tavern_agent_stream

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
_SESSION_LIST_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_SESSION_LIST_CACHE_LOCK = threading.Lock()
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:;"
)


class _PayloadTooLargeError(Exception):
    pass


def _sanitize_error_msg(exc: Exception) -> str:
    msg = str(exc) or exc.__class__.__name__
    msg = re.sub(r"[A-Za-z]:\\[^\s'\",;:)}\]]+", "<local-path>", msg)
    msg = re.sub(r"/(?:Users|home|var|tmp|etc|opt)/[^\s'\",;:)}\]]+", "<local-path>", msg)
    return msg[:300]


def _extract_host_without_port(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    return h.split(":", 1)[0]


def compute_data_etag(store: TavernStore) -> str:
    """Fast O(files) metadata fingerprint (mtime_ns + size) to power HTTP 304 without parsing JSON."""
    h = hashlib.sha1()
    watched_files: list[Path] = [
        store.config_path,
        store.directives_path,
        store.data_dir / "api_config.json",
    ]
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
        watched_files.extend(sorted(store.avatars_dir.glob("*.png"), key=lambda x: x.name))
    for fp in watched_files:
        try:
            st = fp.stat()
            h.update(f"{fp.name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8", errors="ignore"))
        except OSError:
            continue
    return f'W/"{h.hexdigest()[:16]}"'


_LIVE_PAYLOAD_CACHE_LOCK = threading.Lock()
_LIVE_PAYLOAD_CACHE: dict[str, Any] = {"root": None, "etag": None, "payload": None}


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
            characters.append(
                {
                    "id": p.stem,
                    "name": c.get("name", p.stem),
                    "personality": c.get("personality", ""),
                    "description": c.get("description", ""),
                    "scenario": c.get("scenario", ""),
                    "first_mes": c.get("first_mes", ""),
                    "alternate_greetings": c.get("alternate_greetings", []),
                    "tags": c.get("tags", []),
                    "has_character_book": bool(c.get("character_book")),
                    "avatar": avatar_url_if_exists(store.avatars_dir, p.stem),
                }
            )
        except Exception:
            continue

    lorebooks = []
    for p in sorted(store.lore_dir.glob("*.json")):
        try:
            lorebooks.append(store._read_json(p))
        except Exception:
            continue

    personas = []
    for p in sorted(store.personas_dir.glob("*.json")):
        try:
            pobj = dict(store._read_json(p))
            pobj["avatar"] = avatar_url_if_exists(store.avatars_dir, persona_avatar_key(p.stem))
            personas.append(pobj)
        except Exception:
            continue

    presets = []
    for p in sorted(store.presets_dir.glob("*.json")):
        try:
            presets.append(store._read_json(p))
        except Exception:
            continue

    scenarios = []
    for p in sorted(store.scenarios_dir.glob("*.json")):
        try:
            scenarios.append(store._read_json(p))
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
            summary = {
                "id": s["id"],
                "character_id": s["character_id"],
                "char_label": char_label,
                "scenario_id": s.get("scenario_id"),
                "scenario_name": sc_obj.get("name") if sc_obj else None,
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
            avatar_file = store.avatars_dir / f"{char['id']}.png"

            messages = []
            active_path_ids = {n["id"] for n in chain}
            for n in chain:
                swipes = n.get("swipes") or [""]
                aidx = min(max(0, int(n.get("active_swipe", 0))), len(swipes) - 1)
                messages.append(
                    {
                        "id": n["id"],
                        "floor": n["floor"],
                        "role": n["role"],
                        "speaker": char["name"] if n["role"] == "assistant" else persona["name"],
                        "title": n.get("title") or f"F{n['floor']}",
                        "content": swipes[aidx],
                        "summary_only": bool(n.get("summary_only", False)),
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
                "key_facts": s.get("key_facts", []),
                "entities": enriched_entities,
                "chapters": s.get("chapters", []),
                "active_branch": s["active_branch"],
                "branches": {
                    b: s["nodes"][nid]["floor"] for b, nid in s["branches"].items()
                },
                "current_floor": head["floor"],
                "state": head.get("state") or {},
                "triggered_lore": head.get("triggered_lore", []),
                "saves": list((s.get("saves") or {}).values()),
                "messages": messages,
                "latest_choices": head.get("choices") or [],
                "tree_nodes": tree_nodes,
                "updated_at": s.get("updated_at", ""),
            }
        except Exception:
            active_session_data = None

    payload = {
        "config": cfg,
        "api_config": LLMApiManager(store).get_public_config(),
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
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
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
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(data)

    def _check_local_request(self, require_same_origin: bool = False) -> tuple[bool, str]:
        """Validate Host and browser Origin/Referer against localhost to block cross-site CSRF."""
        host_hdr = self.headers.get("Host", "")
        if host_hdr:
            hostname = _extract_host_without_port(host_hdr)
            if hostname not in ALLOWED_LOCAL_HOSTS:
                return False, "Forbidden Host header"
        if require_same_origin:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                if origin.lower() == "null":
                    return False, "Blocked null Origin"
                ohost = (urlparse(origin).hostname or "").lower()
                if ohost not in ALLOWED_LOCAL_HOSTS:
                    return False, "Blocked cross-origin request"
            else:
                referer = (self.headers.get("Referer") or "").strip()
                if referer:
                    rhost = (urlparse(referer).hostname or "").lower()
                    if rhost not in ALLOWED_LOCAL_HOSTS:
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

        try:
            if path == "/api/ping":
                self._send_json({"ok": True, "app": "agy-tavern", "instance_id": INSTANCE_ID})
                return

            if path == "/api/live":
                etag = compute_data_etag(self.store)
                if self.headers.get("If-None-Match") == etag:
                    self._send_not_modified(etag)
                    return
                self._send_json(build_state_payload(self.store), etag=etag)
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

            if path.startswith("/api/avatars/"):
                fname = path[len("/api/avatars/"):]
                if not fname or "/" in fname or "\\" in fname or not fname.lower().endswith(".png"):
                    self._send_json({"error": "Invalid avatar name"}, 400)
                    return
                avatar_path = safe_id_path(self.store.avatars_dir, fname[:-4], ".png")
                if avatar_path.exists() and avatar_path.is_file():
                    self._send_bytes(
                        avatar_path.read_bytes(),
                        "image/png",
                        extra_headers={"Cache-Control": "no-cache"},
                    )
                else:
                    self._send_json({"error": "Avatar not found"}, 404)
                return

            # Static files from web/
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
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
            extra = {"Content-Security-Policy": CSP_HEADER} if target.suffix.lower() == ".html" else None
            self._send_bytes(target.read_bytes(), ctype, extra_headers=extra)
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
    def _infer_roll_stat(user_input: str) -> str:
        t = user_input or ""
        rules = (
            ("说服|交涉|劝说|谈话|套话|表白|撒娇|道歉|讨价|沟通|聊", "交涉"),
            ("观察|查看|检查|搜查|寻找|打量|留意|侦察|看清|线索", "观察"),
            ("潜行|躲藏|悄悄|偷听|跟踪|隐蔽|溜进", "潜行"),
            ("战术|指挥|部署|布局|策略|破解|分析|推理", "战术"),
            ("源石|法术|施法|灵力|魔法", "源石技艺"),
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
            stat = str(body.get("roll_stat") or self._infer_roll_stat(user_input))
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
            if (not str(sess.get("memory_summary") or "").strip()) or (newest_overflow_floor > last_auto_floor):
                overflow_slice = [
                    {
                        "floor": n.get("floor", 0),
                        "role": n.get("role", "assistant"),
                        "content": store.node_text(n),
                    }
                    for n in chain_now[:win_start]
                    if int(n.get("floor", 0)) > last_auto_floor
                ][-20:]
                if overflow_slice:
                    pending_overflow = {
                        "session_id": sess["id"],
                        "newest_overflow_floor": newest_overflow_floor,
                        "overflow_slice": overflow_slice,
                        "existing_summary": str(sess.get("memory_summary") or ""),
                        "persona_id": sess["persona_id"],
                        "character_id": sess["character_id"],
                        "profile": dict(profile),
                    }

        prep = store.prepare_turn(user_input, session_id=sess["id"], recent_turns=ctx_turns, as_swipe=as_swipe)
        system_prompt, messages = build_chat_messages(
            prep=prep,
            user_input=user_input,
            enable_meta_sync=enable_meta,
            dice_check=dice_check,
            as_swipe=as_swipe,
        )
        sent_user_api_content = (
            messages[-1]["content"] if (messages and messages[-1]["role"] == "user") else user_input
        )

        # Start SSE response stream
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            self._send_sse_event({"type": "start", "model": profile.get("model"), "as_swipe": as_swipe})
            if dice_check:
                self._send_sse_event({"type": "dice", "check": dice_check})

            full_chunks: list[str] = []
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
            if not prose.strip():
                if thinking_chars > 0:
                    raise RuntimeError(
                        f"推理模型思考过程已消耗全部 max_tokens（共思考 {thinking_chars} 字）导致未输出正文，请在「🔌 API 接入」中将「最大输出 Tokens」调大至 6144 或 8192 后重试！"
                    )
                raise RuntimeError("模型返回了空内容，请检查 API 配置或模型名称")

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
            if enable_meta and need_choices:
                fb_meta = generate_fallback_meta(
                    profile=profile,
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
                # Persist last_auto_summary_floor immediately to prevent retry loops on timeout/unchanged summary
                try:
                    with store._store_lock():
                        fresh = store.get_session(session_id=ov_sid)
                        fresh["last_auto_summary_floor"] = max(
                            int(fresh.get("last_auto_summary_floor", -1)), ov_floor
                        )
                        store.save_session(fresh)
                except Exception:
                    pass

                def _bg_summarize_overflow() -> None:
                    try:
                        p_obj = store.get_persona(ov["persona_id"])
                        c_obj = store.get_character(ov["character_id"])
                        new_sum, new_facts = summarize_overflow_history(
                            profile=ov["profile"],
                            existing_summary=ov["existing_summary"],
                            overflow_messages=ov["overflow_slice"],
                            persona_name=p_obj.get("name", "主角"),
                            character_name=c_obj.get("name", ""),
                        )
                        if new_sum and (new_sum != ov["existing_summary"] or new_facts):
                            with store._store_lock():
                                fresh = store.get_session(session_id=ov_sid)
                                cur_sum = str(fresh.get("memory_summary") or "").strip()
                                old_sum = str(ov["existing_summary"] or "").strip()
                                if cur_sum == old_sum or not cur_sum:
                                    fresh["memory_summary"] = new_sum
                                elif new_sum not in cur_sum:
                                    # Main turn updated summary while background thread ran -> merge instead of clobbering
                                    merged = f"{new_sum}\n{cur_sum}"
                                    fresh["memory_summary"] = merged[-2400:] if len(merged) > 2400 else merged
                                fresh["last_auto_summary_floor"] = max(
                                    int(fresh.get("last_auto_summary_floor", -1)), ov_floor
                                )
                                if new_facts:
                                    kf = list(fresh.get("key_facts") or [])
                                    existing_texts = {
                                        str(f.get("text") if isinstance(f, dict) else f).strip()
                                        for f in kf
                                    }
                                    for ft in new_facts:
                                        if ft not in existing_texts:
                                            kf.append(
                                                {
                                                    "text": ft,
                                                    "floor": ov_floor,
                                                    "importance": 5,
                                                    "pinned": True,
                                                }
                                            )
                                            existing_texts.add(ft)
                                    # Enforce 80-fact cap (keep pinned + highest importance / newest)
                                    if len(kf) > 80:
                                        pinned_k = [x for x in kf if isinstance(x, dict) and x.get("pinned")]
                                        normal_k = [x for x in kf if not (isinstance(x, dict) and x.get("pinned"))]
                                        if len(pinned_k) >= 80:
                                            kf = pinned_k[-80:]
                                        else:
                                            kf = pinned_k + normal_k[-(80 - len(pinned_k)):]
                                    fresh["key_facts"] = kf
                                store.save_session(fresh)
                    except Exception:
                        pass

                threading.Thread(target=_bg_summarize_overflow, daemon=True).start()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Client cancelled generation cleanly
            return
        except Exception as exc:
            try:
                self._send_sse_event({"type": "error", "error": _sanitize_error_msg(exc)})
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
        ok, reason = self._check_local_request(require_same_origin=True)
        if not ok:
            self._send_json({"error": reason}, 403)
            return

        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            store = self.store
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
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

            body = self._read_json_body()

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
                sess = store.start_session(
                    char_id=body.get("char_id") or None,
                    greeting_index=int(body.get("greeting_index", 0)),
                    custom_opening=body.get("custom_opening") or None,
                    custom_time=body.get("custom_time") or None,
                    custom_location=body.get("custom_location") or None,
                    save_as_greeting=bool(body.get("save_as_greeting", False)),
                    lorebook_ids=body.get("lorebook_ids") or [],
                    cast_ids=body.get("cast_ids") or [],
                    persona_id=body.get("persona_id") or None,
                    preset_id=body.get("preset_id") or None,
                    scenario_id=body.get("scenario_id") or None,
                    start_act=body.get("start_act") or None,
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
                res = store.checkout_branch(body["name"])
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
                self._send_json({"ok": True, "card": {"id": card["id"], "name": card["name"]}})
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
                nw = NovelWorkshop(store.root)
                nw.delete_novel(str(body["novel_id"]))
                self._send_json({"ok": True})
                return

            if path == "/api/character/save":
                card = normalize_character_card(body, card_id=body.get("id") or None)
                with store._store_lock():
                    store._write_json(safe_id_path(store.chars_dir, card["id"], ".json"), card)
                self._send_json({"ok": True, "id": card["id"]})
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

            if path == "/api/preset/save":
                pr = store.save_preset(body)
                self._send_json({"ok": True, "preset": pr})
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
                # Security: ONLY inherit saved api_key when testing an explicitly saved profile ID;
                # never leak active profile's key to a brand-new unsaved base_url!
                merged = dict(existing) if existing else {"provider": "openai_compat", "base_url": "", "api_key": "", "model": ""}
                for k in ("provider", "base_url", "model", "temperature", "max_tokens", "timeout", "reasoning_effort"):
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
                merged = dict(existing) if existing else {"provider": "openai_compat", "base_url": "", "api_key": ""}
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

            if path == "/api/llm/novel_distill_stream":
                self._handle_llm_novel_distill_stream(body)
                return

            if path == "/api/llm/agent_stream":
                self._handle_llm_agent_stream(body)
                return

            self._send_json({"error": f"Unknown endpoint: {path}"}, 404)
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


def run_server(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    chosen_port: int | None = None
    for candidate in range(port, port + 20):
        if _port_in_use(host, candidate):
            if _probe_instance_id(host, candidate) == INSTANCE_ID:
                url = f"http://{host}:{candidate}"
                print(f"AGY-Tavern Web UI is already running for this folder at {url}", flush=True)
                if open_browser:
                    webbrowser.open(url)
                return
            continue
        chosen_port = candidate
        break

    if chosen_port is None:
        raise RuntimeError(f"Ports {port}-{port + 19} are all occupied.")

    url = f"http://{host}:{chosen_port}"
    server = ThreadingHTTPServer((host, chosen_port), TavernRequestHandler)
    server.daemon_threads = True
    print("==================================================", flush=True)
    print(f"  AGY-Tavern Web UI running at {url}", flush=True)
    if chosen_port != port:
        print(f"  (Port {port} is used by another instance; auto-switched to {chosen_port})", flush=True)
    print("  Close this window (or press Ctrl+C) to stop.", flush=True)
    print("==================================================", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AGY-Tavern Local Web UI Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Automatically open the Web UI in default browser")
    args = parser.parse_args()
    run_server(args.host, args.port, open_browser=args.open)
