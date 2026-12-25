"""Worldline Pack (.agypack.zip) & SillyTavern V2 PNG Character Card Exporter/Importer.

100% pure Python stdlib (zipfile, zlib, struct, base64, hashlib, json).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import struct
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .codex_schema import (
    load_codex_templates_config,
    normalize_codex_template,
    save_codex_templates_config,
)
from .models import (
    PNG_SIGNATURE,
    normalize_character_card,
    normalize_lorebook,
    safe_id_path,
    slugify,
)

if TYPE_CHECKING:
    from .session import TavernStore


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _detect_pack_avatar_ext(raw: bytes) -> str | None:
    """Validate image magic header and return canonical avatar extension (.png/.webp/.jpg/.gif)."""
    if not raw or len(raw) < 12:
        return None
    if raw.startswith(PNG_SIGNATURE):
        return ".png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    if raw[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return None

PACK_FORMAT = "agy-tavern-worldpack"
PACK_VERSION = "1.0"
MAX_ZIP_FILES = 120
MAX_SINGLE_FILE_BYTES = 12 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 40 * 1024 * 1024
ALLOWED_PREFIXES = (
    "manifest.json",
    "scenarios/",
    "characters/",
    "avatars/",
    "lorebooks/",
    "personas/",
    "presets/",
    "directives/",
    "codex_templates/",
)


# =========================================================================
# SillyTavern V2 PNG Character Card Export
# =========================================================================


def _build_st_character_book(book: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(book, dict):
        return None
    raw_entries = book.get("entries") or []
    if isinstance(raw_entries, dict):
        raw_entries = list(raw_entries.values())
    st_entries: list[dict[str, Any]] = []
    for idx, e in enumerate(raw_entries):
        if not isinstance(e, dict):
            continue
        st_entries.append(
            {
                "id": idx,
                "keys": list(e.get("keys") or []),
                "secondary_keys": list(e.get("secondary_keys") or []),
                "comment": str(e.get("comment") or f"Entry {idx + 1}"),
                "content": str(e.get("content") or ""),
                "constant": bool(e.get("constant", False)),
                "selective": bool(e.get("selective", False)),
                "insertion_order": int(e.get("order", 100)),
                "enabled": bool(e.get("enabled", True)),
                "position": str(e.get("position") or "before_char"),
                "extensions": {
                    "sticky": int(e.get("sticky", 0)),
                    "cooldown": int(e.get("cooldown", 0)),
                    "delay": int(e.get("delay", 0)),
                    "probability": int(e.get("probability", 100)),
                    "selectiveLogic": str(e.get("selective_logic") or "AND_ANY"),
                    "exclude_recursion": bool(e.get("exclude_recursion", False)),
                    "prevent_recursion": bool(e.get("prevent_recursion", False)),
                },
            }
        )
    return {
        "name": str(book.get("name") or "Character Book"),
        "description": str(book.get("description") or ""),
        "scan_depth": int(book.get("scan_depth", 4)),
        "token_budget": int(book.get("token_budget", 2048)),
        "recursive_scanning": bool(book.get("recursive_scanning", True)),
        "entries": st_entries,
    }


def build_sillytavern_v2_payload(card: dict[str, Any]) -> dict[str, Any]:
    """Convert an AGY-Tavern character card into a standard SillyTavern V2 JSON payload."""
    extensions: dict[str, Any] = {
        "agy_tavern_id": str(card.get("id") or ""),
        "agy_initial_state": card.get("initial_state") or {},
    }
    if card.get("initial_choices"):
        extensions["agy_initial_choices"] = list(card["initial_choices"])

    data_obj: dict[str, Any] = {
        "name": str(card.get("name") or "Unnamed"),
        "description": str(card.get("description") or ""),
        "personality": str(card.get("personality") or ""),
        "scenario": str(card.get("scenario") or ""),
        "first_mes": str(card.get("first_mes") or ""),
        "mes_example": str(card.get("mes_example") or ""),
        "creator_notes": str(card.get("creator_notes") or ""),
        "system_prompt": str(card.get("system_prompt") or ""),
        "post_history_instructions": str(card.get("post_history_instructions") or ""),
        "alternate_greetings": list(card.get("alternate_greetings") or []),
        "tags": list(card.get("tags") or []),
        "creator": "AGY-Tavern",
        "character_version": "0.3.0",
        "extensions": extensions,
    }
    char_book = _build_st_character_book(card.get("character_book"))
    if char_book:
        data_obj["character_book"] = char_book

    return {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        # V1 top-level compatibility mirror
        "name": data_obj["name"],
        "description": data_obj["description"],
        "personality": data_obj["personality"],
        "scenario": data_obj["scenario"],
        "first_mes": data_obj["first_mes"],
        "mes_example": data_obj["mes_example"],
        "data": data_obj,
    }


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_fallback_png(seed_text: str, width: int = 256, height: int = 256) -> bytes:
    """Generate a lightweight starry-gradient emblem PNG using pure Python stdlib."""
    digest = hashlib.sha256(seed_text.encode("utf-8", errors="ignore")).digest()
    # Derive harmonious dark-jewel palette from seed
    c1 = (24 + digest[0] % 48, 22 + digest[1] % 38, 56 + digest[2] % 64)
    c2 = (68 + digest[3] % 72, 40 + digest[4] % 56, 118 + digest[5] % 86)
    accent = (165 + digest[6] % 75, 130 + digest[7] % 85, 215 + digest[8] % 40)

    cx, cy = width / 2.0, height / 2.0
    max_r = min(width, height) * 0.44
    rows: list[bytes] = []

    for y in range(height):
        ty = y / max(1, height - 1)
        row = bytearray(1 + width * 3)
        row[0] = 0  # Filter type None
        dy = y - cy
        for x in range(width):
            tx = x / max(1, width - 1)
            mix = 0.55 * ty + 0.45 * tx
            r = c1[0] + (c2[0] - c1[0]) * mix
            g = c1[1] + (c2[1] - c1[1]) * mix
            b = c1[2] + (c2[2] - c1[2]) * mix

            dx = x - cx
            dist = math.hypot(dx, dy)
            # Soft central halo
            if dist < max_r:
                halo = (1.0 - dist / max_r) ** 2 * 0.42
                r += (accent[0] - r) * halo
                g += (accent[1] - g) * halo
                b += (accent[2] - b) * halo

            # Crisp double ring
            if abs(dist - max_r * 0.78) < 1.8 or abs(dist - max_r * 0.62) < 1.0:
                r = r * 0.45 + accent[0] * 0.55
                g = g * 0.45 + accent[1] * 0.55
                b = b * 0.45 + accent[2] * 0.55

            # 4-point star emblem in center (|dx|^0.55 + |dy|^0.55 < R)
            star_r = max_r * 0.42
            if abs(dx) < star_r and abs(dy) < star_r:
                star_metric = (abs(dx) / star_r) ** 0.58 + (abs(dy) / star_r) ** 0.58
                if star_metric < 1.0:
                    glow = 1.0 - star_metric * 0.65
                    r = r * (1.0 - glow) + 245 * glow
                    g = g * (1.0 - glow) + 236 * glow
                    b = b * (1.0 - glow) + 255 * glow

            off = 1 + x * 3
            row[off] = max(0, min(255, int(r)))
            row[off + 1] = max(0, min(255, int(g)))
            row[off + 2] = max(0, min(255, int(b)))
        rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), level=6)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def inject_chara_into_png(png_bytes: bytes, card: dict[str, Any]) -> bytes:
    """Strip any legacy chara/ccv3 text chunks and inject fresh SillyTavern V2 `chara` tEXt chunk."""
    if not isinstance(png_bytes, (bytes, bytearray)) or not bytes(png_bytes).startswith(PNG_SIGNATURE):
        raise ValueError("提供的封面图片不是有效的 PNG 文件")

    raw = bytes(png_bytes)
    payload = build_sillytavern_v2_payload(card)
    encoded_b64 = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    chara_chunk = _png_chunk(b"tEXt", b"chara\x00" + encoded_b64)

    out_chunks: list[bytes] = [PNG_SIGNATURE]
    pos = len(PNG_SIGNATURE)
    raw_len = len(raw)
    inserted = False

    while pos + 12 <= raw_len:
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        if length > raw_len - pos - 12:
            raise ValueError("源 PNG 文件结构损坏（chunk 长度越界）")
        chunk_type = raw[pos + 4 : pos + 8]
        chunk_data = raw[pos + 8 : pos + 8 + length]
        full_chunk = raw[pos : pos + 12 + length]
        pos += 12 + length

        # Strip existing chara / ccv3 chunks so importers always read our new payload
        if chunk_type in (b"tEXt", b"zTXt", b"iTXt"):
            sep = chunk_data.find(b"\x00")
            if sep != -1:
                kw = chunk_data[:sep].decode("latin-1", errors="ignore")
                if kw in ("chara", "ccv3"):
                    continue

        if chunk_type == b"IEND":
            out_chunks.append(chara_chunk)
            out_chunks.append(full_chunk)
            inserted = True
            break

        out_chunks.append(full_chunk)

    if not inserted:
        out_chunks.append(chara_chunk)
        out_chunks.append(_png_chunk(b"IEND", b""))

    return b"".join(out_chunks)


def export_character_png(
    store: TavernStore,
    char_id: str,
    custom_png_bytes: bytes | None = None,
) -> tuple[str, bytes]:
    """Export a character card as a SillyTavern V2 PNG image."""
    card = store.get_character(char_id)
    base_png: bytes | None = None
    if custom_png_bytes and bytes(custom_png_bytes).startswith(PNG_SIGNATURE):
        base_png = bytes(custom_png_bytes)
    else:
        av_path = safe_id_path(store.avatars_dir, card["id"], ".png")
        if av_path.exists():
            raw_av = av_path.read_bytes()
            if raw_av.startswith(PNG_SIGNATURE):
                base_png = raw_av
    if base_png is None:
        base_png = generate_fallback_png(f"{card['id']}:{card['name']}")

    out_png = inject_chara_into_png(base_png, card)
    safe_name = slugify(card.get("name") or card["id"])
    return f"{safe_name}_card.png", out_png


# =========================================================================
# .agypack.zip Worldline Bundle Export / Inspect / Import
# =========================================================================


def _safe_zip_member_name(name: str) -> str:
    norm = name.replace("\\", "/")
    if (
        not norm
        or norm.startswith("/")
        or norm.endswith("/")
        or ":" in norm.split("/")[0]
        or "\x00" in norm
    ):
        raise ValueError(f"压缩包包含非法路径: {name!r}")
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"压缩包包含路径穿越片段: {name!r}")
    if norm != "manifest.json" and not any(norm.startswith(pref) for pref in ALLOWED_PREFIXES if pref.endswith("/")):
        raise ValueError(f"压缩包包含未授权目录文件: {name!r}")
    if len(parts) > 2:
        raise ValueError(f"压缩包目录层级过深: {name!r}")
    return norm


def _safe_read_zip_entries(zip_bytes: bytes) -> dict[str, bytes]:
    """Safely read an .agypack.zip into memory with Zip-Slip and Zip-Bomb guards."""
    if not zip_bytes:
        raise ValueError("世界线整合包文件为空")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("文件不是有效的 .agypack.zip 压缩包") from exc

    entries: dict[str, bytes] = {}
    total_bytes = 0
    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError(f"整合包内文件数量过多（上限 {MAX_ZIP_FILES}）")
        for info in infos:
            # Block symlinks inside zip
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ValueError(f"压缩包禁止包含符号链接: {info.filename!r}")
            norm_name = _safe_zip_member_name(info.filename)
            if info.file_size > MAX_SINGLE_FILE_BYTES:
                raise ValueError(f"文件过大（超 12 MB）: {norm_name}")
            # Stream-read with explicit byte counter to defeat spoofed file_size headers
            chunks: list[bytes] = []
            read_for_file = 0
            with zf.open(info, "r") as fh:
                while True:
                    block = fh.read(65536)
                    if not block:
                        break
                    read_for_file += len(block)
                    total_bytes += len(block)
                    if read_for_file > MAX_SINGLE_FILE_BYTES:
                        raise ValueError(f"解压后单文件超出 12 MB 上限: {norm_name}")
                    if total_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
                        raise ValueError("解压后总体积超出 40 MB 安全上限（已拦截异常压缩包）")
                    chunks.append(block)
            entries[norm_name] = b"".join(chunks)

    if "manifest.json" not in entries:
        raise ValueError("整合包缺少 manifest.json，不是有效的 AGY-Tavern 世界线包")
    return entries


def export_world_pack(store: TavernStore, scenario_id: str) -> tuple[str, bytes]:
    """Bundle a scenario and all linked characters/avatars/lorebooks/persona/preset/world directives.

    Strictly excludes raw novel source texts (`data/novels/`), personal sessions, and API keys.
    """
    sc = dict(store.get_scenario(scenario_id))
    # Strip local novel IDs & cached source text; preserve/emit lightweight BYOB book_binding hint
    src_nid = str(sc.pop("source_novel_id", "") or sc.pop("source_novel", "") or "").strip()
    sc.pop("source_novel", None)
    sc.pop("cached_raw_chapters", None)
    if src_nid or sc.get("direct_read_mode"):
        rec_title = ""
        if src_nid:
            nm = store.data_dir / "novels" / src_nid / "manifest.json"
            if nm.is_file():
                try:
                    rec_title = str(json.loads(nm.read_text(encoding="utf-8")).get("title") or "").strip()
                except Exception:
                    rec_title = ""
        existing_bb = sc.get("book_binding") if isinstance(sc.get("book_binding"), dict) else {}
        sc["book_binding"] = {
            "recommended_book_title": rec_title or str(existing_bb.get("recommended_book_title") or sc.get("name") or "").strip(),
            "direct_read_supported": True,
            "note": str(existing_bb.get("note") or "仅含蒸馏骨架，不含原著正文；玩家可在本地小说工坊导入自有原著并一键挂载。"),
        }

    char_ids: list[str] = []
    rec_char = str(sc.get("recommended_char") or "").strip()
    if rec_char:
        char_ids.append(rec_char)
    for cid in sc.get("recommended_cast") or []:
        cid_s = str(cid or "").strip()
        if cid_s and cid_s not in char_ids:
            char_ids.append(cid_s)

    lore_ids = [str(bid).strip() for bid in (sc.get("recommended_lorebooks") or []) if str(bid).strip()]
    persona_id = str(sc.get("recommended_persona") or "").strip()
    preset_id = str(sc.get("recommended_preset") or "").strip()

    buf = io.BytesIO()
    items_manifest: dict[str, list[dict[str, str]]] = {
        "scenarios": [],
        "characters": [],
        "avatars": [],
        "lorebooks": [],
        "personas": [],
        "presets": [],
        "directives": [],
    }

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        def _put_json(arcname: str, obj: Any) -> None:
            zf.writestr(arcname, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))

        # 1. Scenario
        _put_json(f"scenarios/{sc['id']}.json", sc)
        items_manifest["scenarios"].append({"id": sc["id"], "name": str(sc.get("name") or sc["id"])})

        # 2. Characters & Avatars
        included_char_ids: set[str] = set()
        for cid in char_ids:
            try:
                card = store.get_character(cid)
            except Exception:
                continue
            _put_json(f"characters/{card['id']}.json", card)
            items_manifest["characters"].append({"id": card["id"], "name": str(card.get("name") or card["id"])})
            included_char_ids.add(card["id"])
            try:
                for av_ext in (".png", ".webp", ".jpg", ".gif"):
                    av_p = safe_id_path(store.avatars_dir, card["id"], av_ext)
                    if av_p.exists() and av_p.is_file():
                        av_bytes = av_p.read_bytes()
                        if _detect_pack_avatar_ext(av_bytes):
                            zf.writestr(f"avatars/{card['id']}{av_ext}", av_bytes)
                            items_manifest["avatars"].append({"id": card["id"], "name": f"{card['id']}{av_ext}"})
                            break
            except Exception:
                pass

        # 3. Lorebooks
        for bid in lore_ids:
            try:
                book = store.get_lorebook(bid)
            except Exception:
                continue
            _put_json(f"lorebooks/{book['id']}.json", book)
            items_manifest["lorebooks"].append({"id": book["id"], "name": str(book.get("name") or book["id"])})

        # 4. Persona (skip generic default_user unless explicitly customized? include if exists)
        if persona_id:
            try:
                persona = store.get_persona(persona_id)
                _put_json(f"personas/{persona['id']}.json", persona)
                items_manifest["personas"].append({"id": persona["id"], "name": str(persona.get("name") or persona["id"])})
            except Exception:
                pass

        # 5. Preset
        if preset_id:
            try:
                preset = store.get_preset(preset_id)
                _put_json(f"presets/{preset['id']}.json", preset)
                items_manifest["presets"].append({"id": preset["id"], "name": str(preset.get("name") or preset["id"])})
            except Exception:
                pass

        # 6. World-scoped directives targeting this scenario or any included character
        match_targets = {sc["id"]} | included_char_ids
        world_dirs = [
            d
            for d in store.list_directives()
            if str(d.get("scope") or "").lower() == "world"
            and str(d.get("target") or "").strip() in match_targets
        ]
        if world_dirs:
            _put_json("directives/world_directives.json", world_dirs)
            for d in world_dirs:
                items_manifest["directives"].append({"id": str(d.get("id") or ""), "name": str(d.get("title") or "")})

        manifest = {
            "format": PACK_FORMAT,
            "pack_version": PACK_VERSION,
            "created_at": _now_iso(),
            "scenario_id": sc["id"],
            "name": str(sc.get("name") or sc["id"]),
            "world": str(sc.get("world") or "通用世界观"),
            "summary": str(sc.get("summary") or ""),
            "counts": {k: len(v) for k, v in items_manifest.items()},
            "items": items_manifest,
        }
        _put_json("manifest.json", manifest)

    safe_name = slugify(sc.get("name") or sc["id"])
    return f"{safe_name}.agypack.zip", buf.getvalue()


def _parse_pack_payload(zip_bytes: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    entries = _safe_read_zip_entries(zip_bytes)
    try:
        manifest = json.loads(entries["manifest.json"].decode("utf-8"))
    except Exception as exc:
        raise ValueError("整合包 manifest.json 解析失败") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != PACK_FORMAT:
        raise ValueError("不是有效的 AGY-Tavern 世界线整合包（format 不匹配）")
    return manifest, entries


def _existing_ids_map(store: TavernStore) -> dict[str, set[str]]:
    tpl_cfg = load_codex_templates_config(store.root)
    return {
        "scenarios": {p.stem for p in store.scenarios_dir.glob("*.json")},
        "characters": {p.stem for p in store.chars_dir.glob("*.json")},
        "lorebooks": {p.stem for p in store.lore_dir.glob("*.json")},
        "personas": {p.stem for p in store.personas_dir.glob("*.json")},
        "presets": {p.stem for p in store.presets_dir.glob("*.json")},
        "directives": {str(d.get("id") or "") for d in store.list_directives()},
        "codex_templates": set((tpl_cfg.get("templates") or {}).keys()),
    }


def inspect_world_pack(store: TavernStore, zip_bytes: bytes) -> dict[str, Any]:
    """Preview an .agypack.zip contents and detect local ID conflicts before installing."""
    manifest, entries = _parse_pack_payload(zip_bytes)
    existing = _existing_ids_map(store)

    preview_items: dict[str, list[dict[str, Any]]] = {
        "scenarios": [],
        "characters": [],
        "lorebooks": [],
        "personas": [],
        "presets": [],
        "directives": [],
        "codex_templates": [],
        "avatars": [],
    }
    conflicts: list[dict[str, str]] = []

    for arcname, raw in sorted(entries.items()):
        if arcname == "manifest.json":
            continue
        folder, filename = arcname.split("/", 1)
        if folder == "avatars":
            det_ext = _detect_pack_avatar_ext(raw)
            if Path(filename).suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg", ".gif") or not det_ext:
                continue
            aid = Path(filename).stem
            has_conflict = any((store.avatars_dir / f"{aid}{e}").exists() for e in (".png", ".webp", ".jpg", ".gif"))
            preview_items["avatars"].append({"id": aid, "name": filename, "conflict": has_conflict})
            continue

        if not filename.lower().endswith(".json"):
            continue
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"整合包内 JSON 损坏: {arcname}") from exc

        if folder == "directives":
            dlist = obj if isinstance(obj, list) else []
            for d in dlist:
                if not isinstance(d, dict):
                    continue
                did = str(d.get("id") or "").strip()
                title = str(d.get("title") or did)
                is_conf = bool(did and did in existing["directives"])
                preview_items["directives"].append({"id": did, "name": title, "conflict": is_conf})
                if is_conf:
                    conflicts.append({"kind": "directives", "id": did, "name": title})
        elif folder in preview_items and isinstance(obj, dict):
            item_id = str(obj.get("id") or Path(filename).stem).strip()
            item_name = str(obj.get("name") or item_id)
            is_conf = item_id in existing.get(folder, set())
            preview_items[folder].append({"id": item_id, "name": item_name, "conflict": is_conf})
            if is_conf:
                conflicts.append({"kind": folder, "id": item_id, "name": item_name})

    return {
        "name": str(manifest.get("name") or "未命名世界线包"),
        "world": str(manifest.get("world") or "通用世界观"),
        "summary": str(manifest.get("summary") or ""),
        "pack_version": str(manifest.get("pack_version") or "1.0"),
        "created_at": str(manifest.get("created_at") or ""),
        "scenario_id": str(manifest.get("scenario_id") or ""),
        "items": preview_items,
        "counts": {k: len(v) for k, v in preview_items.items()},
        "conflicts": conflicts,
        "has_conflicts": bool(conflicts),
    }


def _pick_unique_id(base_id: str, used: set[str]) -> str:
    idx = 2
    while True:
        cand = f"{base_id}_pack{idx}"
        if cand not in used:
            return cand
        idx += 1


def import_world_pack(
    store: TavernStore,
    zip_bytes: bytes,
    conflict_policy: str = "skip",
) -> dict[str, Any]:
    """Install an .agypack.zip bundle safely with conflict resolution (skip | overwrite | rename)."""
    policy = str(conflict_policy or "skip").strip().lower()
    if policy not in ("skip", "overwrite", "rename"):
        raise ValueError(f"不支持的冲突策略: {conflict_policy!r}")

    manifest, entries = _parse_pack_payload(zip_bytes)

    raw_assets: dict[str, list[tuple[str, Any]]] = {
        "characters": [],
        "lorebooks": [],
        "personas": [],
        "presets": [],
        "scenarios": [],
        "directives": [],
        "codex_templates": [],
    }
    raw_avatars: dict[str, tuple[str, bytes]] = {}

    for arcname, raw in sorted(entries.items()):
        if arcname == "manifest.json":
            continue
        folder, filename = arcname.split("/", 1)
        if folder == "avatars":
            det_ext = _detect_pack_avatar_ext(raw)
            if Path(filename).suffix.lower() in (".png", ".webp", ".jpg", ".jpeg", ".gif") and det_ext:
                raw_avatars[Path(filename).stem] = (det_ext, raw)
            continue
        if not filename.lower().endswith(".json"):
            continue
        obj = json.loads(raw.decode("utf-8"))
        if folder == "directives":
            if isinstance(obj, list):
                for d in obj:
                    if isinstance(d, dict):
                        raw_assets["directives"].append((str(d.get("id") or ""), d))
        elif folder in raw_assets and isinstance(obj, dict):
            oid = str(obj.get("id") or Path(filename).stem).strip()
            raw_assets[folder].append((oid, obj))

    report: dict[str, Any] = {
        "name": str(manifest.get("name") or "世界线整合包"),
        "policy": policy,
        "installed": [],
        "overwritten": [],
        "skipped": [],
        "renamed": {},
        "scenario_id": "",
    }

    with store._store_lock():
        existing = _existing_ids_map(store)
        id_remap: dict[str, dict[str, str]] = {
            "characters": {},
            "lorebooks": {},
            "personas": {},
            "presets": {},
            "scenarios": {},
        }

        def _resolve_target_id(kind: str, orig_id: str) -> tuple[str | None, str]:
            safe_id_path(store.data_dir, orig_id, ".json")  # Validate characters
            is_conf = orig_id in existing[kind]
            if not is_conf:
                existing[kind].add(orig_id)
                return orig_id, "installed"
            if policy == "skip":
                return None, "skipped"
            if policy == "overwrite":
                return orig_id, "overwritten"
            new_id = _pick_unique_id(orig_id, existing[kind])
            existing[kind].add(new_id)
            id_remap[kind][orig_id] = new_id
            report["renamed"][f"{kind}:{orig_id}"] = new_id
            return new_id, "installed"

        # 1. Characters + Avatars
        for orig_id, obj in raw_assets["characters"]:
            tid, action = _resolve_target_id("characters", orig_id)
            if tid is None:
                report["skipped"].append(f"characters:{orig_id}")
                continue
            card = normalize_character_card(obj, card_id=tid)
            store._write_json(safe_id_path(store.chars_dir, tid, ".json"), card)
            report[action].append(f"characters:{tid}")
            if orig_id in raw_avatars:
                av_ext, av_raw = raw_avatars[orig_id]
                for old_e in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
                    if old_e != av_ext:
                        try:
                            safe_id_path(store.avatars_dir, tid, old_e).unlink(missing_ok=True)
                        except Exception:
                            pass
                av_dest = safe_id_path(store.avatars_dir, tid, av_ext)
                av_dest.write_bytes(av_raw)

        # 2. Lorebooks
        for orig_id, obj in raw_assets["lorebooks"]:
            tid, action = _resolve_target_id("lorebooks", orig_id)
            if tid is None:
                report["skipped"].append(f"lorebooks:{orig_id}")
                continue
            book = normalize_lorebook(obj, default_name=str(obj.get("name") or tid))
            book["id"] = tid
            store._write_json(safe_id_path(store.lore_dir, tid, ".json"), book)
            report[action].append(f"lorebooks:{tid}")

        # 3. Presets (import BEFORE Personas so id_remap["presets"] is ready for default_preset)
        for orig_id, obj in raw_assets["presets"]:
            tid, action = _resolve_target_id("presets", orig_id)
            if tid is None:
                report["skipped"].append(f"presets:{orig_id}")
                continue
            preset = dict(obj)
            preset["id"] = tid
            preset["custom"] = True
            store._write_json(safe_id_path(store.presets_dir, tid, ".json"), preset)
            report[action].append(f"presets:{tid}")

        # 4. Personas
        for orig_id, obj in raw_assets["personas"]:
            tid, action = _resolve_target_id("personas", orig_id)
            if tid is None:
                report["skipped"].append(f"personas:{orig_id}")
                continue
            persona = dict(obj)
            persona["id"] = tid
            if isinstance(persona.get("default_lorebooks"), list):
                persona["default_lorebooks"] = [
                    id_remap["lorebooks"].get(str(b), str(b)) for b in persona["default_lorebooks"]
                ]
            if persona.get("default_preset"):
                pr = str(persona["default_preset"])
                persona["default_preset"] = id_remap["presets"].get(pr, pr)
            store._write_json(safe_id_path(store.personas_dir, tid, ".json"), persona)
            report[action].append(f"personas:{tid}")

        # 5. Scenarios (rewrite remapped refs if policy == "rename")
        for orig_id, obj in raw_assets["scenarios"]:
            tid, action = _resolve_target_id("scenarios", orig_id)
            if tid is None:
                report["skipped"].append(f"scenarios:{orig_id}")
                if not report["scenario_id"]:
                    report["scenario_id"] = orig_id
                continue
            sc = dict(obj)
            sc["id"] = tid
            if sc.get("recommended_char"):
                rc = str(sc["recommended_char"])
                sc["recommended_char"] = id_remap["characters"].get(rc, rc)
            if isinstance(sc.get("recommended_cast"), list):
                sc["recommended_cast"] = [
                    id_remap["characters"].get(str(c), str(c)) for c in sc["recommended_cast"]
                ]
            if isinstance(sc.get("recommended_lorebooks"), list):
                sc["recommended_lorebooks"] = [
                    id_remap["lorebooks"].get(str(b), str(b)) for b in sc["recommended_lorebooks"]
                ]
            if sc.get("recommended_persona"):
                rp = str(sc["recommended_persona"])
                sc["recommended_persona"] = id_remap["personas"].get(rp, rp)
            if sc.get("recommended_preset"):
                rpr = str(sc["recommended_preset"])
                sc["recommended_preset"] = id_remap["presets"].get(rpr, rpr)
            store._write_json(safe_id_path(store.scenarios_dir, tid, ".json"), sc)
            report[action].append(f"scenarios:{tid}")
            report["scenario_id"] = tid

        # 6. World Directives
        if raw_assets["directives"]:
            cur_dirs = store.list_directives()
            dir_by_id = {str(d.get("id") or ""): d for d in cur_dirs}
            changed_dirs = False
            for orig_id, d in raw_assets["directives"]:
                title = str(d.get("title") or "").strip()
                content = str(d.get("content") or "").strip()
                if not title or not content:
                    continue
                target = str(d.get("target") or "").strip()
                target = id_remap["scenarios"].get(target, id_remap["characters"].get(target, target))
                did = orig_id or f"dir_{slugify(title)[:12]}"
                is_conf = did in dir_by_id
                if is_conf and policy == "skip":
                    report["skipped"].append(f"directives:{did}")
                    continue
                if is_conf and policy == "rename":
                    did = _pick_unique_id(did, set(dir_by_id.keys()))
                rec = {
                    "id": did,
                    "title": title,
                    "content": content,
                    "scope": "world",
                    "target": target,
                    "category": str(d.get("category") or "剧情"),
                    "enabled": bool(d.get("enabled", True)),
                    "order": int(d.get("order", 100)),
                    "updated_at": _now_iso(),
                }
                if is_conf and policy == "overwrite":
                    dir_by_id[did].update(rec)
                    report["overwritten"].append(f"directives:{did}")
                else:
                    cur_dirs.append(rec)
                    dir_by_id[did] = rec
                    report["installed"].append(f"directives:{did}")
                changed_dirs = True
            if changed_dirs:
                store._save_directives(cur_dirs)

        # 7. Codex custom templates
        if raw_assets["codex_templates"]:
            tpl_cfg = load_codex_templates_config(store.root)
            templates_map = tpl_cfg.setdefault("templates", {})
            changed_tpls = False
            for orig_id, tpl_obj in raw_assets["codex_templates"]:
                if not isinstance(tpl_obj, dict):
                    continue
                norm_tpl = normalize_codex_template({**tpl_obj, "id": orig_id or tpl_obj.get("id") or "custom"})
                tid_raw = str(norm_tpl["id"]).strip()
                tid, action = _resolve_target_id("codex_templates", tid_raw)
                if tid is None:
                    report["skipped"].append(f"codex_templates:{tid_raw}")
                    continue
                norm_tpl["id"] = tid
                templates_map[tid] = norm_tpl
                report[action].append(f"codex_templates:{tid}")
                changed_tpls = True
            if changed_tpls:
                save_codex_templates_config(store.root, tpl_cfg)

    return report
