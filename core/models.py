"""Character Card (V2/V3 JSON & PNG) and Lorebook data loaders."""

from __future__ import annotations

import base64
import json
import re
import struct
import zlib
from pathlib import Path
from typing import Any

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_ZLIB_DECOMPRESS_BYTES = 10 * 1024 * 1024  # 10 MB cap against PNG zip bombs


def slugify(name: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", name.strip())
    cleaned = cleaned.strip("_").lower()
    return cleaned or "unnamed"


def safe_id_path(base_dir: Path, raw_id: str, suffix: str = ".json") -> Path:
    """Resolve `<base_dir>/<raw_id><suffix>` safely, blocking path traversal while allowing Unicode/Chinese IDs."""
    ident = str(raw_id or "").strip()
    if (
        not ident
        or ident in (".", "..")
        or ".." in ident
        or "/" in ident
        or "\\" in ident
        or "\x00" in ident
        or any(ord(ch) < 32 for ch in ident)
    ):
        raise ValueError(f"非法标识符: {raw_id!r}")
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / f"{ident}{suffix}").resolve()
    if not candidate.is_relative_to(base_resolved) or candidate.parent != base_resolved:
        raise ValueError(f"路径越界被拦截: {raw_id!r}")
    return candidate


def _safe_zlib_decompress(payload: bytes, max_bytes: int = MAX_ZLIB_DECOMPRESS_BYTES) -> bytes:
    decomp = zlib.decompressobj()
    out = decomp.decompress(payload, max_bytes + 1)
    if len(out) > max_bytes or not decomp.eof:
        raise ValueError("PNG 压缩元数据超出安全大小上限")
    return out


def extract_png_character_json(png_source: Path | bytes) -> dict[str, Any]:
    """Extract SillyTavern V3 (ccv3) or V2 (chara) base64 JSON from PNG chunks.

    Pure stdlib parser supporting tEXt / zTXt / iTXt with strict chunk bounds & zip-bomb protection.
    """
    if isinstance(png_source, (bytes, bytearray)):
        raw = bytes(png_source)
        src_name = "<memory.png>"
    else:
        raw = png_source.read_bytes()
        src_name = png_source.name
    if not raw.startswith(PNG_SIGNATURE):
        raise ValueError(f"Not a valid PNG file: {src_name}")

    pos = len(PNG_SIGNATURE)
    raw_len = len(raw)
    found: dict[str, str] = {}

    while pos + 12 <= raw_len:
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        if length > raw_len - pos - 12:
            raise ValueError(f"Corrupted PNG chunk length in {src_name}")
        chunk_type = raw[pos + 4 : pos + 8]
        chunk_data = raw[pos + 8 : pos + 8 + length]
        expected_crc = struct.unpack(">I", raw[pos + 8 + length : pos + 12 + length])[0]
        pos += 12 + length

        if chunk_type in (b"tEXt", b"zTXt", b"iTXt"):
            actual_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
            if actual_crc != expected_crc:
                continue

        if chunk_type == b"tEXt":
            sep = chunk_data.find(b"\x00")
            if sep != -1:
                keyword = chunk_data[:sep].decode("latin-1", errors="ignore")
                text = chunk_data[sep + 1 :].decode("latin-1", errors="ignore")
                if keyword in ("chara", "ccv3"):
                    found[keyword] = text
        elif chunk_type == b"zTXt":
            sep = chunk_data.find(b"\x00")
            if sep != -1 and sep + 2 <= len(chunk_data):
                keyword = chunk_data[:sep].decode("latin-1", errors="ignore")
                if keyword in ("chara", "ccv3"):
                    text = _safe_zlib_decompress(chunk_data[sep + 2 :]).decode(
                        "utf-8", errors="ignore"
                    )
                    found[keyword] = text
        elif chunk_type == b"iTXt":
            sep = chunk_data.find(b"\x00")
            if sep != -1 and sep + 3 <= len(chunk_data):
                keyword = chunk_data[:sep].decode("latin-1", errors="ignore")
                if keyword in ("chara", "ccv3"):
                    rest = chunk_data[sep + 1 :]
                    if len(rest) < 2:
                        continue
                    comp_flag = rest[0]
                    lang_end = rest.find(b"\x00", 2)
                    if lang_end == -1:
                        continue
                    trans_end = rest.find(b"\x00", lang_end + 1)
                    if trans_end == -1:
                        continue
                    payload = rest[trans_end + 1 :]
                    if comp_flag == 1:
                        payload = _safe_zlib_decompress(payload)
                    found[keyword] = payload.decode("utf-8", errors="ignore")
        elif chunk_type == b"IEND":
            break

    # Prefer CCv3 over V2 chara
    encoded = found.get("ccv3") or found.get("chara")
    if not encoded:
        raise ValueError(
            f"PNG file does not contain SillyTavern 'ccv3' or 'chara' metadata: {src_name}"
        )

    decoded = base64.b64decode(encoded).decode("utf-8")
    return json.loads(decoded)


def normalize_character_card(raw: dict[str, Any], card_id: str | None = None) -> dict[str, Any]:
    """Normalize SillyTavern V1, V2, V3, or native AGY-Tavern character JSON."""
    data = raw.get("data", raw) if isinstance(raw.get("data"), dict) else raw

    name = str(data.get("name") or raw.get("name") or "Unnamed").strip()
    cid = card_id or slugify(name)

    alt_greetings = data.get("alternate_greetings") or []
    if not isinstance(alt_greetings, list):
        alt_greetings = []

    tags = data.get("tags") or []
    if not isinstance(tags, list):
        tags = []

    extensions = data.get("extensions") or {}
    if not isinstance(extensions, dict):
        extensions = {}

    default_state = extensions.get("agy_initial_state") or data.get("initial_state") or {
        "time": "傍晚",
        "location": "未知之地",
        "weather": "微风",
        "mood": "平静",
        "affection": 50,
        "outfit": "日常装束",
        "inventory": [],
        "inner_thought": "……",
        "custom": {},
    }

    char_book = data.get("character_book")
    normalized_book = normalize_lorebook(char_book, default_name=f"{name}_book") if char_book else None

    card: dict[str, Any] = {
        "id": cid,
        "spec": raw.get("spec") or "chara_card_v2",
        "name": name,
        "description": str(data.get("description") or "").strip(),
        "personality": str(data.get("personality") or "").strip(),
        "scenario": str(data.get("scenario") or "").strip(),
        "first_mes": str(data.get("first_mes") or "").strip(),
        "alternate_greetings": [str(g) for g in alt_greetings],
        "mes_example": str(data.get("mes_example") or "").strip(),
        "system_prompt": str(data.get("system_prompt") or "").strip(),
        "post_history_instructions": str(data.get("post_history_instructions") or "").strip(),
        "creator_notes": str(data.get("creator_notes") or "").strip(),
        "tags": [str(t) for t in tags],
        "initial_state": default_state,
        "character_book": normalized_book,
        "regex_scripts": extensions.get("regex_scripts") or [],
    }
    if data.get("genre"):
        card["genre"] = str(data["genre"]).strip()
    if isinstance(data.get("codex_schema"), dict):
        card["codex_schema"] = data["codex_schema"]
    if isinstance(data.get("initial_choices"), list) and data["initial_choices"]:
        card["initial_choices"] = [str(c).strip() for c in data["initial_choices"] if str(c).strip()][:5]
    return card


def _as_list(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        return [s.strip() for s in val.split(",") if s.strip()]
    if isinstance(val, list):
        return [str(s).strip() for s in val if str(s).strip()]
    return []


def normalize_lorebook(raw: dict[str, Any], default_name: str = "lorebook") -> dict[str, Any]:
    """Normalize SillyTavern World Info / Character Book (dict or list entries)."""
    name = str(raw.get("name") or default_name).strip()
    raw_entries = raw.get("entries", [])
    if isinstance(raw_entries, dict):
        entries_iter = list(raw_entries.values())
    elif isinstance(raw_entries, list):
        entries_iter = raw_entries
    else:
        entries_iter = []

    normalized_entries: list[dict[str, Any]] = []
    for idx, item in enumerate(entries_iter):
        if not isinstance(item, dict):
            continue
        uid = str(item.get("uid", item.get("id", idx)))
        # SillyTavern uses `disable: true` OR `enabled: false`
        if "enabled" in item:
            enabled = bool(item["enabled"])
        else:
            enabled = not bool(item.get("disable", False))

        keys = _as_list(item.get("key") or item.get("keys"))
        secondary_keys = _as_list(
            item.get("keysecondary") or item.get("secondary_keys")
        )
        selective_logic = item.get("selectiveLogic", item.get("selective_logic", "AND_ANY"))
        logic_map = {0: "AND_ANY", 1: "NOT_ALL", 2: "NOT_ANY", 3: "AND_ALL"}
        if isinstance(selective_logic, int):
            selective_logic = logic_map.get(selective_logic, "AND_ANY")

        normalized_entries.append(
            {
                "uid": uid,
                "comment": str(item.get("comment") or item.get("name") or f"entry_{uid}"),
                "content": str(item.get("content") or "").strip(),
                "keys": keys,
                "secondary_keys": secondary_keys,
                "selective": bool(item.get("selective", bool(secondary_keys))),
                "selective_logic": str(selective_logic).upper(),
                "constant": bool(item.get("constant", False)),
                "enabled": enabled,
                "order": int(item.get("order", item.get("insertion_order", 100))),
                "position": str(item.get("position", "before_char")),
                "depth": int(item.get("depth", 4)),
                "sticky": int(item.get("sticky") or 0),
                "cooldown": int(item.get("cooldown") or 0),
                "delay": int(item.get("delay") or 0),
                "probability": int(item.get("probability", 100)),
                "case_sensitive": bool(item.get("caseSensitive", item.get("case_sensitive", False))),
                "exclude_recursion": bool(item.get("excludeRecursion", item.get("exclude_recursion", False))),
                "prevent_recursion": bool(item.get("preventRecursion", item.get("prevent_recursion", False))),
            }
        )

    return {
        "id": slugify(name),
        "name": name,
        "scan_depth": int(raw.get("scan_depth", 4)),
        "recursive_scanning": bool(raw.get("recursive_scanning", True)),
        "max_recursion_steps": int(raw.get("max_recursion_steps", 3)),
        "token_budget": int(raw.get("token_budget", 2400)),
        "entries": normalized_entries,
    }


def expand_macros(text: str, char_name: str, user_name: str, state: dict[str, Any] | None = None) -> str:
    """Expand standard SillyTavern macros like {{char}}, {{user}}, and state placeholders safely (backslash-safe)."""
    if not text:
        return ""
    out = re.sub(r"\{\{char\}\}", lambda _: str(char_name), text, flags=re.IGNORECASE)
    out = re.sub(r"\{\{user\}\}", lambda _: str(user_name), out, flags=re.IGNORECASE)
    if state:
        for key in ("time", "location", "weather", "mood", "affection", "outfit"):
            val = state.get(key)
            if val is not None:
                val_s = str(val)
                out = re.sub(
                    rf"\{{\{{{key}\}}\}}", lambda _, v=val_s: v, out, flags=re.IGNORECASE
                )
    return out
