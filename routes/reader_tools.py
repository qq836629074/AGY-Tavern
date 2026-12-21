"""Backend HTTP routes for reader purification rules, TXT TOC rules/resplit,
Legado 5-entry debugger, and high-availability Edge-TTS / HttpTTS reader audio.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import ParseResult, parse_qs

from core.legado_debug import debug_book_source
from core.legado_replace import (
    export_replace_rule_legado,
    import_replace_rules,
    import_txt_toc_rules,
    list_replace_rules,
    list_txt_toc_rules,
    purify_text,
    re_split_local_book_toc,
    seed_default_txt_toc_rules_if_empty,
    soft_delete_replace_rule,
    soft_delete_txt_toc_rule,
    upsert_replace_rule,
)
from core.tts_edge import EDGE_VOICES, EdgeTtsError, list_voices
from core.tts_reader import (
    DEFAULT_VOICE,
    HttpTtsConfigManager,
    is_edge_circuit_open,
    reset_edge_circuit,
    synthesize_chunk_with_boundaries,
    synthesize_http_tts,
    synthesize_smart,
)
from routes.reader_shelf import ensure_reader_db


def _get_store_root(handler: Any) -> Path:
    store = getattr(handler, "store", None)
    root = getattr(store, "root", None) or getattr(store, "data_dir", None)
    if root:
        return Path(root)
    return Path.cwd()


def _parse_bool_param(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return default


def _parse_import_items(body: dict[str, Any], key: str = "rules") -> list[dict[str, Any]]:
    raw = body.get(key)
    if raw is None and "raw_text" in body:
        raw_text = str(body.get("raw_text") or "").strip()
        if not raw_text:
            return []
        raw = json.loads(raw_text)
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _get_circuit_status() -> tuple[bool, float]:
    status = is_edge_circuit_open()
    if isinstance(status, tuple) and len(status) >= 2:
        return bool(status[0]), float(status[1] or 0.0)
    return bool(status), 0.0


def _load_full_text_for_book(db: Any, book_id: str) -> str:
    """Reconstruct full text for a local book from cached chapter files."""
    if not book_id or not hasattr(db, "list_chapters"):
        return ""
    chapters = db.list_chapters(book_id)
    parts: list[str] = []
    for ch in chapters:
        idx = int(ch.get("chapter_index", 0) or 0)
        title = str(ch.get("title") or "").strip()
        content = str(db.get_chapter_content(book_id, idx) or "")
        if not content:
            continue
        if title and not content.lstrip().startswith(title):
            parts.append(f"{title}\n{content}")
        else:
            parts.append(content)
    return "\n\n".join(p for p in parts if p)


def _lookup_toc_rule_regex(db: Any, rule_id: str) -> str:
    if not rule_id:
        return ""
    for rule in list_txt_toc_rules(db):
        rid = str(rule.get("id") or rule.get("rule_id") or "")
        if rid == rule_id:
            return str(rule.get("rule") or rule.get("rule_regex") or "")
    return ""


def _lookup_book_source(db: Any, source_url: str) -> dict[str, Any] | None:
    if not source_url:
        return None
    conn = getattr(db, "conn", None)
    if conn is None:
        return None
    row = conn.execute(
        "SELECT raw_json FROM book_sources WHERE source_url = ? AND deleted_at IS NULL LIMIT 1",
        (source_url,),
    ).fetchone()
    if not row:
        return None
    raw_json = row["raw_json"] if hasattr(row, "keys") else row[0]
    if isinstance(raw_json, dict):
        return raw_json
    if isinstance(raw_json, str) and raw_json.strip():
        return json.loads(raw_json)
    return None


def _is_loopback_allowed(handler: Any) -> bool:
    check_fn = getattr(handler, "_is_loopback_client", None)
    if callable(check_fn):
        return bool(check_fn())
    return True


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    qs = parse_qs(parsed.query)

    if path == "/api/reader/replace_rules":
        db = ensure_reader_db(handler.store)
        enabled_only = _parse_bool_param(qs.get("enabled_only", [None])[0], default=False)
        rules = list_replace_rules(db, enabled_only=enabled_only)
        handler._send_json({"ok": True, "rules": rules}, status=200)
        return True

    if path == "/api/reader/replace_rules/export":
        db = ensure_reader_db(handler.store)
        rules = list_replace_rules(db, enabled_only=False)
        exported = [export_replace_rule_legado(r) for r in rules]
        fmt = str(qs.get("format", [""])[0] or "").strip().lower()
        if fmt == "json":
            handler._send_json({"ok": True, "rules": exported}, status=200)
            return True
        payload_bytes = json.dumps(exported, ensure_ascii=False, indent=2).encode("utf-8")
        handler._send_bytes(
            payload_bytes,
            "application/json; charset=utf-8",
            status=200,
            extra_headers={
                "Content-Disposition": 'attachment; filename="legado_replace_rules.json"'
            },
        )
        return True

    if path == "/api/reader/txt_toc_rules":
        db = ensure_reader_db(handler.store)
        seed_default_txt_toc_rules_if_empty(db)
        rules = list_txt_toc_rules(db)
        handler._send_json({"ok": True, "rules": rules}, status=200)
        return True

    if path == "/api/reader/tts/voices":
        root = _get_store_root(handler)
        open_flag, rem = _get_circuit_status()
        http_configs = HttpTtsConfigManager(root).get_public_configs()
        voices = list_voices() if callable(list_voices) else list(EDGE_VOICES)
        handler._send_json(
            {
                "ok": True,
                "edge_voices": voices,
                "circuit_open": open_flag,
                "cooldown_remaining_sec": rem,
                "http_configs": http_configs,
            },
            status=200,
        )
        return True

    if path == "/api/reader/tts/http_config":
        root = _get_store_root(handler)
        configs = HttpTtsConfigManager(root).get_public_configs()
        handler._send_json({"ok": True, "configs": configs}, status=200)
        return True

    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    if not isinstance(body, dict):
        body = {}

    if path == "/api/reader/replace_rules/upsert":
        db = ensure_reader_db(handler.store)
        try:
            rule = upsert_replace_rule(db, body)
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "rule": rule}, status=200)
        return True

    if path == "/api/reader/replace_rules/import":
        db = ensure_reader_db(handler.store)
        try:
            items = _parse_import_items(body, key="rules")
            result = import_replace_rules(db, items)
        except json.JSONDecodeError as exc:
            handler._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, status=400)
            return True
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "result": result}, status=200)
        return True

    if path == "/api/reader/replace_rules/delete":
        db = ensure_reader_db(handler.store)
        rule_ids: list[str] = []
        if body.get("rule_id") is not None:
            rule_ids.append(str(body["rule_id"]).strip())
        if isinstance(body.get("rule_ids"), list):
            for rid in body["rule_ids"]:
                s = str(rid or "").strip()
                if s and s not in rule_ids:
                    rule_ids.append(s)
        if not rule_ids:
            handler._send_json({"ok": False, "error": "Missing rule_id or rule_ids"}, status=400)
            return True
        deleted = 0
        for rid in rule_ids:
            if soft_delete_replace_rule(db, rid):
                deleted += 1
        handler._send_json({"ok": True, "deleted": deleted, "rule_ids": rule_ids}, status=200)
        return True

    if path == "/api/reader/purify_preview":
        db = ensure_reader_db(handler.store)
        text = str(body.get("text") or "")
        book_name = str(body.get("book_name") or "")
        source_url = str(body.get("source_url") or "")
        is_title = _parse_bool_param(body.get("is_title"), default=False)
        source_replace_regex = str(body.get("source_replace_regex") or "")
        strip_duplicate_title = str(body.get("strip_duplicate_title") or "")
        try:
            rules = list_replace_rules(db, enabled_only=True)
            purified = purify_text(
                text,
                rules,
                book_name=book_name,
                source_url=source_url,
                is_title=is_title,
                source_replace_regex=source_replace_regex,
                strip_duplicate_title=strip_duplicate_title,
            )
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "result": purified}, status=200)
        return True

    if path == "/api/reader/txt_toc_rules/import":
        db = ensure_reader_db(handler.store)
        try:
            items = _parse_import_items(body, key="rules")
            result = import_txt_toc_rules(db, items)
        except json.JSONDecodeError as exc:
            handler._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, status=400)
            return True
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "result": result}, status=200)
        return True

    if path == "/api/reader/txt_toc_rules/delete":
        db = ensure_reader_db(handler.store)
        rule_id = str(body.get("rule_id") or "").strip()
        if not rule_id:
            handler._send_json({"ok": False, "error": "Missing rule_id"}, status=400)
            return True
        deleted = bool(soft_delete_txt_toc_rule(db, rule_id))
        handler._send_json({"ok": True, "deleted": deleted, "rule_id": rule_id}, status=200)
        return True

    if path == "/api/reader/txt_toc_rules/resplit":
        db = ensure_reader_db(handler.store)
        book_id = str(body.get("book_id") or "").strip()
        rule_id = str(body.get("rule_id") or "").strip()
        rule_regex = str(body.get("rule_regex") or "").strip()
        if not book_id:
            handler._send_json({"ok": False, "error": "Missing book_id"}, status=400)
            return True
        if not rule_regex and rule_id:
            rule_regex = _lookup_toc_rule_regex(db, rule_id)
        full_text = body.get("full_text")
        if full_text is None:
            full_text = _load_full_text_for_book(db, book_id)
        else:
            full_text = str(full_text)
        try:
            stats = re_split_local_book_toc(db, book_id, full_text, rule_id, rule_regex)
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "stats": stats}, status=200)
        return True

    if path == "/api/legado/debug":
        db = ensure_reader_db(handler.store)
        query = str(body.get("query") or "").strip()
        if not query:
            handler._send_json({"ok": False, "error": "Missing query"}, status=400)
            return True
        src = body.get("source")
        if not isinstance(src, dict):
            source_url = str(body.get("source_url") or "").strip()
            if not source_url:
                handler._send_json({"ok": False, "error": "Missing source or source_url"}, status=400)
                return True
            try:
                src = _lookup_book_source(db, source_url)
            except Exception as exc:
                handler._send_json({"ok": False, "error": f"Failed to load source: {exc}"}, status=500)
                return True
            if not src:
                handler._send_json({"ok": False, "error": "Book source not found"}, status=404)
                return True
        try:
            result = debug_book_source(src, query, db=db)
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=500)
            return True
        handler._send_json({"ok": True, "result": result}, status=200)
        return True

    if path == "/api/reader/tts/speak":
        text = str(body.get("text") or "")
        if not text.strip():
            handler._send_json({"ok": False, "error": "Missing text"}, status=400)
            return True
        if len(text) > 4000:
            handler._send_json({"ok": False, "error": "Text length exceeds 4000 characters"}, status=400)
            return True
        engine = str(body.get("engine") or "edge").strip().lower()
        if engine not in ("edge", "http_tts", "auto"):
            engine = "edge"
        voice = str(body.get("voice") or "").strip() or None
        rate = str(body.get("rate") or "+0%").strip()
        pitch = str(body.get("pitch") or "+0Hz").strip()
        http_config_id = str(body.get("http_config_id") or "").strip() or None
        fmt = str(body.get("format") or "json").strip().lower()
        root = _get_store_root(handler)
        http_cfg: dict[str, Any] | None = None
        if http_config_id:
            http_cfg = HttpTtsConfigManager(root).get_config(http_config_id)
            if http_cfg is None and engine == "http_tts":
                handler._send_json(
                    {"ok": False, "error": f"HttpTTS config not found: {http_config_id}"},
                    status=404,
                )
                return True
        elif engine in ("http_tts", "auto"):
            for item in HttpTtsConfigManager(root).list_configs():
                if item.get("enabled", True) and str(item.get("url") or "").strip():
                    http_cfg = item
                    break
        try:
            res = synthesize_smart(
                text,
                engine=engine,
                voice=voice or DEFAULT_VOICE,
                rate=rate,
                pitch=pitch,
                http_config=http_cfg,
                root=root,
            )
        except EdgeTtsError as exc:
            if getattr(exc, "circuit_open", False):
                handler._send_json(
                    {"ok": False, "circuit_open": True, "error": str(exc), "status_code": 503},
                    status=503,
                )
                return True
            err_code = int(getattr(exc, "status_code", 502) or 502)
            if err_code not in (400, 401, 403, 404, 429, 500, 502, 503, 504):
                err_code = 502
            handler._send_json({"ok": False, "error": str(exc), "status_code": err_code}, status=err_code)
            return True
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=500)
            return True

        audio_bytes = res.get("audio") or res.get("audio_bytes") or b""
        content_type = str(res.get("mime") or res.get("content_type") or "audio/mpeg")
        duration_ms = int(res.get("duration_ms") or 0)
        used_engine = str(res.get("engine") or engine)
        fallback_from = res.get("fallback_from")
        boundaries = res.get("boundaries") or []

        if fmt == "audio":
            handler._send_bytes(
                audio_bytes,
                content_type,
                status=200,
                extra_headers={
                    "X-TTS-Duration-Ms": str(duration_ms),
                    "X-TTS-Engine": used_engine,
                },
            )
            return True

        handler._send_json(
            {
                "ok": True,
                "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                "content_type": content_type,
                "boundaries": boundaries,
                "duration_ms": duration_ms,
                "engine": used_engine,
                "fallback_from": fallback_from,
            },
            status=200,
        )
        return True

    if path == "/api/reader/tts/http_config":
        if not _is_loopback_allowed(handler):
            handler._send_json({"ok": False, "error": "Forbidden: loopback only"}, status=403)
            return True
        root = _get_store_root(handler)
        mgr = HttpTtsConfigManager(root)
        action = str(body.get("action") or "save").strip().lower()
        try:
            if action == "delete":
                config_id = str(body.get("id") or body.get("config_id") or "").strip()
                if not config_id:
                    handler._send_json({"ok": False, "error": "Missing config id"}, status=400)
                    return True
                mgr.delete_config(config_id)
            elif action == "save":
                cfg = body.get("config") if isinstance(body.get("config"), dict) else body
                mgr.save_config(cfg)
            else:
                handler._send_json({"ok": False, "error": f"Unknown action: {action}"}, status=400)
                return True
        except Exception as exc:
            handler._send_json({"ok": False, "error": str(exc)}, status=400)
            return True
        handler._send_json({"ok": True, "configs": mgr.get_public_configs()}, status=200)
        return True

    if path == "/api/reader/tts/reset_circuit":
        reset_edge_circuit()
        handler._send_json({"ok": True}, status=200)
        return True

    return False
