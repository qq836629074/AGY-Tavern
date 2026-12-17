"""External Voice Engine Socket (GPT-SoVITS / SiliconFlow CosyVoice2 / Custom HTTP) — v0.5.0 Pillar 5.

100% pure Python 3.10+ stdlib (`urllib`, `json`, `hashlib`, `base64`). Zero external deps.
- Strictly OFF by default (`voice.enabled=False`).
- Supports:
  * Local GPT-SoVITS (:9880): modern `api_v2.py` (POST /tts) and legacy `api.py` (POST /)
    with configurable `api_mode` (`auto` | `v2` | `v1`) and automatic v2->v1 fallback.
  * Cloud SiliconFlow CosyVoice2: POST /v1/audio/speech with Bearer api_key & optional
    reference audio cloning.
  * Generic Custom HTTP TTS template: URL + method + headers + JSON body with
    `{{text}}`, `{{speaker}}`, `{{ref_audio}}`, `{{ref_audio_b64}}`, `{{prompt_text}}`,
    `{{lang}}`, `{{prompt_lang}}` placeholders (works with Fish Speech, IndexTTS, F5-TTS, etc.).
  * Quotes-only extraction helper (`“...”`, `「...」`, `『...』`, `"..."`) so narration is skipped.
  * Built-in BA / Arknights 5-second voice cache reuse (`data/sfx/online_cache/` & `voice_cues/`).
  * Deterministic audio cache under `data/voice_cache_ext/` keyed by
    sha256(engine + speaker + text + ref) so revisiting pages is instant and never double-bills.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .ext_config import (
    DEFAULT_VOICE_URLS,
    USER_AGENT,
    build_auth_headers,
    load_ext_config,
)
from .online_voices import (
    AK_FEMALE_OPERATORS,
    AK_MALE_OPERATORS,
    BA_CURATED_STARTER,
    load_ba_students,
    online_cache_dir,
)
from .voice_pack import (
    ALLOWED_AUDIO_EXTS,
    BA_ACTOR_ALIASES,
    load_voice_pack_config,
    voice_cues_dir,
)

if TYPE_CHECKING:
    from .session import TavernStore

MAX_TTS_AUDIO_BYTES = 16 * 1024 * 1024
MAX_REF_AUDIO_B64_BYTES = 4 * 1024 * 1024

# Extract dialogue enclosed in Chinese/Japanese/English quotes: “...” 「...」 『...』 "..."
_QUOTE_SPANS_RE = re.compile(
    r"“([^”\r\n]+)”|「([^」\r\n]+)」|『([^』\r\n]+)』|\"([^\"\r\n]{2,})\""
)
_MD_CLEAN_RE = re.compile(r"\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _root_of(store_or_root: TavernStore | Path | str) -> Path:
    if hasattr(store_or_root, "root"):
        return Path(getattr(store_or_root, "root"))
    return Path(store_or_root)


class _StoreAdapter:
    """Allows passing a raw `Path` root into helpers expecting `store.root`."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.data_dir = root / "data"


def _as_store(store_or_root: TavernStore | Path | str) -> Any:
    if hasattr(store_or_root, "root"):
        return store_or_root
    return _StoreAdapter(Path(store_or_root))


def _strip_markdown(text: str) -> str:
    s = _HTML_TAG_RE.sub("", str(text or ""))
    s = _MD_CLEAN_RE.sub(lambda m: m.group(1) or m.group(2) or m.group(3) or "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_spoken_dialogue(text: str, *, quotes_only: bool = True) -> str:
    """Extract spoken character dialogue from Galgame/RP text.

    When `quotes_only=True`, ONLY text inside `“...”`, `「...」`, `『...』`, or `"..."` is kept
    so narration prose is skipped cleanly. Returns `""` when no quoted speech is found.
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    if not quotes_only:
        return _strip_markdown(raw)

    parts: list[str] = []
    for m in _QUOTE_SPANS_RE.finditer(raw):
        seg = m.group(1) or m.group(2) or m.group(3) or m.group(4) or ""
        cleaned = _strip_markdown(seg).strip(" \t\u3000")
        if cleaned and re.search(r"[\w\u4e00-\u9fff\u3040-\u30ff]", cleaned):
            parts.append(cleaned)

    if not parts:
        return ""

    joined: list[str] = []
    for idx, p in enumerate(parts):
        if idx > 0 and joined and not joined[-1][-1] in "。！？!?….,，;；":
            joined[-1] = joined[-1] + "。"
        joined.append(p)
    return " ".join(joined).strip()


def detect_audio_ext_and_mime(raw: bytes, content_type: str = "") -> tuple[str, str]:
    """Detect audio file extension & MIME type from magic bytes or Content-Type."""
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return ".wav", "audio/wav"
    if raw[:4] == b"OggS":
        return ".ogg", "audio/ogg"
    if raw[:4] == b"fLaC":
        return ".flac", "audio/flac"
    if raw[:3] == b"ID3" or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0):
        return ".mp3", "audio/mpeg"
    ct = str(content_type or "").lower()
    if "wav" in ct:
        return ".wav", "audio/wav"
    if "ogg" in ct:
        return ".ogg", "audio/ogg"
    if "flac" in ct:
        return ".flac", "audio/flac"
    if "mpeg" in ct or "mp3" in ct:
        return ".mp3", "audio/mpeg"
    return ".wav", "audio/wav"


def _is_valid_audio_bytes(raw: bytes, content_type: str = "") -> bool:
    if not raw or len(raw) < 64:
        return False
    head = raw[:32].lstrip()
    if head.startswith((b"{", b"[", b"<html", b"<!DOCTYPE", b"<!doctype")):
        return False
    if raw[:4] in (b"RIFF", b"OggS", b"fLaC") or raw[:3] == b"ID3":
        return True
    if len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0:
        return True
    return str(content_type or "").lower().startswith("audio/")


def voice_cache_dir(store_or_root: TavernStore | Path | str) -> Path:
    d = _root_of(store_or_root) / "data" / "voice_cache_ext"
    d.mkdir(parents=True, exist_ok=True)
    return d


def compute_voice_cache_key(
    *,
    provider: str,
    model: str = "",
    api_mode: str = "",
    speaker: str = "",
    text: str = "",
    ref_audio: str = "",
    text_lang: str = "",
    prompt_lang: str = "",
    prompt_text: str = "",
) -> str:
    """Deterministic SHA-256 cache key across engine + speaker + text + reference."""
    payload = json.dumps(
        [
            str(provider or "").strip().lower(),
            str(model or "").strip(),
            str(api_mode or "").strip().lower(),
            str(speaker or "").strip(),
            str(text or "").strip(),
            str(ref_audio or "").strip(),
            str(text_lang or "").strip().lower(),
            str(prompt_lang or "").strip().lower(),
            str(prompt_text or "").strip(),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:40]


def find_cached_voice_file(store_or_root: TavernStore | Path | str, cache_key: str) -> tuple[Path, str] | None:
    if not re.fullmatch(r"[a-f0-9]{16,64}", str(cache_key or "")):
        return None
    cdir = voice_cache_dir(store_or_root)
    for ext, mime in ((".wav", "audio/wav"), (".mp3", "audio/mpeg"), (".ogg", "audio/ogg"), (".flac", "audio/flac")):
        p = cdir / f"{cache_key}{ext}"
        if p.is_file() and p.stat().st_size >= 64:
            return p, mime
    return None


def resolve_cached_voice_file(store_or_root: TavernStore | Path | str, filename: str) -> tuple[Path, str] | None:
    """Safely resolve a cached external TTS audio file under `data/voice_cache_ext/`."""
    clean = str(filename or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        return None
    if not re.fullmatch(r"[a-f0-9]{16,64}\.(?:wav|mp3|ogg|flac)", clean):
        return None
    root = voice_cache_dir(store_or_root).resolve()
    target = (root / clean).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if not target.is_file():
        return None
    ext = target.suffix.lower()
    mime = {
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
    }.get(ext, "audio/wav")
    return target, mime


def get_voice_cache_stats(store_or_root: TavernStore | Path | str) -> dict[str, Any]:
    cdir = voice_cache_dir(store_or_root)
    files = 0
    total_bytes = 0
    for fp in cdir.iterdir():
        if fp.is_file() and fp.suffix.lower() in (".wav", ".mp3", ".ogg", ".flac"):
            files += 1
            try:
                total_bytes += fp.stat().st_size
            except OSError:
                pass
    return {
        "files": files,
        "total_kb": round(total_bytes / 1024.0, 1),
        "total_mb": round(total_bytes / (1024.0 * 1024.0), 2),
    }


def clear_voice_cache(store_or_root: TavernStore | Path | str) -> dict[str, Any]:
    cdir = voice_cache_dir(store_or_root)
    removed = 0
    for fp in cdir.iterdir():
        if fp.is_file() and fp.suffix.lower() in (".wav", ".mp3", ".ogg", ".flac"):
            try:
                fp.unlink()
                removed += 1
            except OSError:
                pass
    return {"ok": True, "removed": removed, "cache_stats": get_voice_cache_stats(store_or_root)}


# ── Built-in BA / Arknights 5-Second Voice Cache Reuse ───────────────────────

def _pick_first_audio_in_dir(directory: Path, preferred_mood: str = "normal") -> Path | None:
    if not directory.is_dir():
        return None
    mood_dir = directory / preferred_mood
    for search_dir in (mood_dir, directory / "normal", directory):
        if search_dir.is_dir():
            for fp in sorted(search_dir.iterdir()):
                if fp.is_file() and fp.suffix.lower() in ALLOWED_AUDIO_EXTS and fp.stat().st_size >= 256:
                    return fp
    # Shallow recursive fallback
    for fp in sorted(directory.rglob("*")):
        if fp.is_file() and fp.suffix.lower() in ALLOWED_AUDIO_EXTS and fp.stat().st_size >= 256:
            return fp
    return None


def _match_actor_tokens(actor: str) -> set[str]:
    raw = str(actor or "").strip().lower()
    if not raw:
        return set()
    tokens = {raw}
    # Strip prefixes like "ba:", "ak:", parentheses e.g. "日奈（泳装）" -> "日奈"
    no_prefix = re.sub(r"^(?:ba|ak|actor|char):", "", raw).strip()
    if no_prefix:
        tokens.add(no_prefix)
    no_paren = re.sub(r"[（(][^）)]+[）)]", "", no_prefix).strip()
    if no_paren:
        tokens.add(no_paren)
    return tokens


def _find_cached_ba_clip(store: Any, actor_tokens: set[str], mood: str = "normal") -> dict[str, Any] | None:
    ba_audio_root = online_cache_dir(store) / "ba" / "audio"
    if not ba_audio_root.is_dir():
        return None

    students, _ = load_ba_students(store)
    all_students = list(students) + [dict(x) for x in BA_CURATED_STARTER]
    matched_slugs: list[str] = []

    for stu in all_students:
        slug = str(stu.get("slug") or "").strip().lower()
        aliases = {slug, str(stu.get("name") or "").strip().lower()}
        for al in stu.get("aliases") or ():
            aliases.add(str(al).strip().lower())
        for al in BA_ACTOR_ALIASES.get(slug, ()):
            aliases.add(str(al).strip().lower())
        if aliases & actor_tokens:
            if slug and slug not in matched_slugs:
                matched_slugs.append(slug)
            # Check listed clips first (mood -> normal -> any)
            clips_map = stu.get("clips") or {}
            ordered_moods = [mood, "normal"] + [m for m in clips_map.keys() if m not in (mood, "normal")]
            for m in ordered_moods:
                for rel in clips_map.get(m) or ():
                    cand = (ba_audio_root / str(rel)).resolve()
                    if cand.is_file() and cand.stat().st_size >= 256:
                        return {
                            "path": str(cand),
                            "source": "online_ba",
                            "prompt_lang": "ja",
                            "actor_key": f"ba:{slug}",
                        }

    # Also check BA_ACTOR_ALIASES directly even if student wasn't in starter list
    for slug, aliases_t in BA_ACTOR_ALIASES.items():
        if ({slug} | {a.lower() for a in aliases_t}) & actor_tokens:
            if slug not in matched_slugs:
                matched_slugs.append(slug)

    # Scan `jp_<slug>/` or `<slug>/` folders inside ba/audio/
    for slug in matched_slugs or list(actor_tokens):
        clean_slug = re.sub(r"[^a-z0-9_]+", "_", slug).strip("_")
        if not clean_slug:
            continue
        for sub in (f"jp_{clean_slug}", clean_slug):
            picked = _pick_first_audio_in_dir(ba_audio_root / sub, mood)
            if picked:
                return {
                    "path": str(picked.resolve()),
                    "source": "online_ba",
                    "prompt_lang": "ja",
                    "actor_key": f"ba:{clean_slug}",
                }
    return None


def _find_cached_ak_clip(store: Any, actor_tokens: set[str], mood: str = "normal") -> dict[str, Any] | None:
    ak_root = online_cache_dir(store) / "ak"
    if not ak_root.is_dir():
        return None

    matched_char_ids: list[str] = []
    for op in (*AK_FEMALE_OPERATORS, *AK_MALE_OPERATORS):
        cid = str(op.get("id") or "").strip()
        aliases = {cid.lower(), str(op.get("slug") or "").lower(), str(op.get("name") or "").lower()}
        for al in op.get("aliases") or ():
            aliases.add(str(al).strip().lower())
        if aliases & actor_tokens and cid not in matched_char_ids:
            matched_char_ids.append(cid)

    for tok in actor_tokens:
        if tok.startswith("char_") and tok not in matched_char_ids:
            matched_char_ids.append(tok)

    # Prefer CN dub if cached (natural Chinese prompt), then JP dub
    for cid in matched_char_ids:
        for lang_dir, plang in (("cn", "zh"), ("jp", "ja")):
            picked = _pick_first_audio_in_dir(ak_root / lang_dir / cid, mood)
            if picked:
                return {
                    "path": str(picked.resolve()),
                    "source": f"online_ak_{lang_dir}",
                    "prompt_lang": plang,
                    "actor_key": f"ak:{cid}",
                }
    return None


def find_builtin_voice_ref(
    store_or_root: TavernStore | Path | str,
    actor: str = "",
    *,
    mood: str = "normal",
    explicit_ref: str = "",
) -> dict[str, Any] | None:
    """Locate an actor's cached local 5-second voice audio file from AGY's built-in caches.

    Checks in priority order:
    1. Explicit `ref_audio_path` if it points to an existing local file.
    2. Actor binding saved in `data/voice_pack.json` (`bindings[actor]`).
    3. Built-in Blue Archive cache (`data/sfx/online_cache/ba/audio/`).
    4. Built-in Arknights cache (`data/sfx/online_cache/ak/{cn|jp}/<char_id>/`).
    5. Imported voice packs (`data/sfx/voice_cues/actors/<actor>/`) & mounted `local_dirs`.
    """
    exp = str(explicit_ref or "").strip()
    if exp:
        p = Path(exp).expanduser()
        if p.is_file():
            return {
                "path": str(p.resolve()),
                "source": "explicit",
                "prompt_lang": "",
                "actor_key": str(actor or ""),
            }

    store = _as_store(store_or_root)
    actor_clean = str(actor or "").strip()
    if not actor_clean:
        return None

    vp_cfg = load_voice_pack_config(store)
    bindings = vp_cfg.get("actor_bindings") if isinstance(vp_cfg.get("actor_bindings"), dict) else {}
    tokens = _match_actor_tokens(actor_clean)

    # Include bound voice actor key (e.g. "ba:hina" or "ak:char_002_amiya")
    bound_key = str(bindings.get(actor_clean) or "").strip()
    if not bound_key:
        for bk, bv in bindings.items():
            if str(bk).strip().lower() in tokens:
                bound_key = str(bv or "").strip()
                break
    if bound_key:
        tokens |= _match_actor_tokens(bound_key)

    # 1. Online BA cache
    hit = _find_cached_ba_clip(store, tokens, mood=mood)
    if hit:
        return hit

    # 2. Online Arknights cache (CN / JP)
    hit = _find_cached_ak_clip(store, tokens, mood=mood)
    if hit:
        return hit

    # 3. Local voice_cues/actors/<actor>
    cues_actors = voice_cues_dir(store) / "actors"
    if cues_actors.is_dir():
        for d in sorted(cues_actors.iterdir()):
            if d.is_dir() and d.name.lower() in tokens:
                picked = _pick_first_audio_in_dir(d, mood)
                if picked:
                    return {
                        "path": str(picked.resolve()),
                        "source": "voice_cues",
                        "prompt_lang": "",
                        "actor_key": d.name,
                    }

    # 4. Mounted local voice dirs (top-level actor subfolders)
    for raw_dir in vp_cfg.get("local_dirs") or []:
        root = Path(str(raw_dir)).expanduser()
        if not root.is_dir():
            continue
        for sub_root in (root / "actors", root):
            if not sub_root.is_dir():
                continue
            for d in sorted(sub_root.iterdir()):
                if d.is_dir() and d.name.lower() in tokens:
                    picked = _pick_first_audio_in_dir(d, mood)
                    if picked:
                        return {
                            "path": str(picked.resolve()),
                            "source": "local_dir",
                            "prompt_lang": "",
                            "actor_key": d.name,
                        }

    return None


def _encode_ref_audio_b64(ref_path: str) -> tuple[str, str]:
    """Read local reference audio file (strict audio magic bytes check) and return (base64_str, mime_type)."""
    p = Path(str(ref_path or "").strip()).expanduser()
    if not ref_path or not p.is_file():
        return "", ""
    try:
        if p.stat().st_size > MAX_REF_AUDIO_B64_BYTES:
            return "", ""
        raw = p.read_bytes()
    except OSError:
        return "", ""
    if not _is_valid_audio_bytes(raw):
        return "", ""
    _ext, mime = detect_audio_ext_and_mime(raw)
    return base64.b64encode(raw).decode("ascii"), mime


def _http_tts_request(
    url: str,
    *,
    method: str = "POST",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 45.0,
) -> tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers or {"User-Agent": USER_AGENT},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=max(2.0, float(timeout))) as resp:
        raw = resp.read(MAX_TTS_AUDIO_BYTES + 1)
        if len(raw) > MAX_TTS_AUDIO_BYTES:
            raise ValueError("远端返回音频体积超过 16MB 安全上限")
        ctype = str(resp.headers.get("Content-Type") or "")
        return raw, ctype


def _decode_json_audio_response(raw: bytes, field_name: str = "audio") -> tuple[bytes, str]:
    obj = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(obj, dict):
        raise ValueError("TTS 接口返回了非对象 JSON")
    cand = obj.get(field_name) or obj.get("audio") or obj.get("data") or obj.get("audio_base64")
    if isinstance(cand, dict):
        cand = cand.get("audio") or cand.get("base64") or cand.get("data")
    if not isinstance(cand, str) or not cand.strip():
        raise ValueError(f"TTS JSON 响应中缺少音频字段 `{field_name}`")
    s = cand.strip()
    if "," in s and s[:40].lower().startswith("data:audio/"):
        s = s.split(",", 1)[1]
    decoded = base64.b64decode(s)
    _ext, mime = detect_audio_ext_and_mime(decoded)
    if not _is_valid_audio_bytes(decoded, mime):
        raise ValueError("TTS JSON 解码后的内容不是有效音频")
    return decoded, mime


def _call_gpt_sovits(
    vc_cfg: dict[str, Any],
    *,
    spoken_text: str,
    ref_audio_path: str,
    prompt_text: str,
    text_lang: str,
    prompt_lang: str,
    timeout: float,
) -> tuple[bytes, str, str]:
    """Call local GPT-SoVITS (:9880) supporting api_v2.py (POST /tts) and legacy api.py (POST /)."""
    base_url = str(vc_cfg.get("base_url") or DEFAULT_VOICE_URLS["gpt_sovits"]).rstrip("/")
    api_mode = str(vc_cfg.get("api_mode") or "auto").strip().lower()
    headers = build_auth_headers(str(vc_cfg.get("api_key") or ""), json_body=True)

    def _call_v2() -> tuple[bytes, str, str]:
        payload: dict[str, Any] = {
            "text": spoken_text,
            "text_lang": text_lang or "zh",
            "ref_audio_path": ref_audio_path,
            "prompt_text": prompt_text,
            "prompt_lang": prompt_lang or "ja",
            "media_type": "wav",
            "streaming_mode": False,
        }
        raw, ctype = _http_tts_request(
            f"{base_url}/tts",
            method="POST",
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            timeout=timeout,
        )
        if not _is_valid_audio_bytes(raw, ctype):
            raise RuntimeError(f"GPT-SoVITS v2 返回了非音频数据: {raw[:160]!r}")
        return raw, ctype, "v2"

    def _call_v1() -> tuple[bytes, str, str]:
        payload: dict[str, Any] = {
            "text": spoken_text,
            "text_language": text_lang or "zh",
            "refer_wav_path": ref_audio_path,
            "prompt_text": prompt_text,
            "prompt_language": prompt_lang or "ja",
        }
        raw, ctype = _http_tts_request(
            f"{base_url}/",
            method="POST",
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            timeout=timeout,
        )
        if not _is_valid_audio_bytes(raw, ctype):
            raise RuntimeError(f"GPT-SoVITS v1 返回了非音频数据: {raw[:160]!r}")
        return raw, ctype, "v1"

    if api_mode == "v2":
        return _call_v2()
    if api_mode == "v1":
        return _call_v1()

    # Auto mode: try modern api_v2.py (/tts), fall back to legacy api.py (/) on 404/405/422
    try:
        return _call_v2()
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (404, 405, 422):
            return _call_v1()
        raise


def _call_siliconflow_cosyvoice2(
    vc_cfg: dict[str, Any],
    *,
    spoken_text: str,
    voice_id: str,
    ref_audio_path: str,
    prompt_text: str,
    timeout: float,
) -> tuple[bytes, str, str]:
    """Call Cloud SiliconFlow CosyVoice2 (`POST /v1/audio/speech`)."""
    base_url = str(vc_cfg.get("base_url") or DEFAULT_VOICE_URLS["siliconflow_cosyvoice2"]).rstrip("/")
    api_key = str(vc_cfg.get("api_key") or "").strip()
    if not api_key:
        raise ValueError("未配置 SiliconFlow API Key")
    model = str(vc_cfg.get("model") or "FunAudioLLM/CosyVoice2-0.5B").strip()
    headers = build_auth_headers(api_key, json_body=True)

    payload: dict[str, Any] = {
        "model": model,
        "input": spoken_text,
        "response_format": "mp3",
    }
    if voice_id:
        payload["voice"] = voice_id
    elif ref_audio_path:
        b64, mime = _encode_ref_audio_b64(ref_audio_path)
        if b64:
            payload["voice"] = ""
            payload["references"] = [
                {
                    "audio": f"data:{mime or 'audio/mpeg'};base64,{b64}",
                    "text": prompt_text or "",
                }
            ]
        else:
            payload["voice"] = f"{model}:alex"
    else:
        payload["voice"] = f"{model}:alex"

    raw, ctype = _http_tts_request(
        base_url,
        method="POST",
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        timeout=timeout,
    )
    if not _is_valid_audio_bytes(raw, ctype):
        raise RuntimeError(f"SiliconFlow CosyVoice2 返回了非音频数据: {raw[:160]!r}")
    return raw, ctype, "siliconflow"


_TPL_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def _render_template_tree(val: Any, variables: dict[str, str]) -> Any:
    if isinstance(val, dict):
        return {k: _render_template_tree(v, variables) for k, v in val.items()}
    if isinstance(val, list):
        return [_render_template_tree(v, variables) for v in val]
    if isinstance(val, str):
        return _TPL_VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), val)
    return val


def render_custom_http_body(body_template: str, variables: dict[str, str]) -> bytes:
    """Safely render a Custom HTTP TTS body template (JSON-safe when template is valid JSON)."""
    raw_tpl = str(body_template or "").strip()
    if not raw_tpl:
        return json.dumps({"text": variables.get("text", "")}, ensure_ascii=False).encode("utf-8")
    try:
        parsed = json.loads(raw_tpl)
        rendered = _render_template_tree(parsed, variables)
        return json.dumps(rendered, ensure_ascii=False).encode("utf-8")
    except json.JSONDecodeError:
        # Non-JSON body (e.g. form-urlencoded or custom text): substitute raw strings
        rendered_str = _TPL_VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), raw_tpl)
        return rendered_str.encode("utf-8")


def _call_custom_http_tts(
    vc_cfg: dict[str, Any],
    *,
    spoken_text: str,
    speaker: str,
    ref_audio_path: str,
    prompt_text: str,
    text_lang: str,
    prompt_lang: str,
    timeout: float,
) -> tuple[bytes, str, str]:
    """Call any user-configured HTTP TTS endpoint (Fish Speech, IndexTTS, F5-TTS, etc.)."""
    tpl = vc_cfg.get("custom_http_template") if isinstance(vc_cfg.get("custom_http_template"), dict) else {}
    raw_url = str(tpl.get("url") or vc_cfg.get("base_url") or "").strip()
    if not raw_url:
        raise ValueError("未配置自定义 HTTP TTS 模板 URL")
    method = str(tpl.get("method") or "POST").strip().upper()
    if method not in ("GET", "POST", "PUT"):
        method = "POST"
    api_key = str(vc_cfg.get("api_key") or "").strip()

    ref_b64 = ""
    if ref_audio_path and "{{ref_audio_b64}}" in (str(tpl.get("body_template") or "") + raw_url):
        ref_b64, _ = _encode_ref_audio_b64(ref_audio_path)

    variables = {
        "text": spoken_text,
        "speaker": speaker,
        "ref_audio": ref_audio_path,
        "ref_audio_b64": ref_b64,
        "prompt_text": prompt_text,
        "lang": text_lang or "zh",
        "prompt_lang": prompt_lang or "ja",
        "api_key": api_key,
    }

    url_rendered = _TPL_VAR_RE.sub(
        lambda m: urllib.parse.quote(variables.get(m.group(1), ""), safe=""),
        raw_url,
    )

    raw_hdrs = tpl.get("headers") if isinstance(tpl.get("headers"), dict) else {}
    rendered_hdrs = {
        str(k): _TPL_VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), str(v))
        for k, v in raw_hdrs.items()
    }
    headers = build_auth_headers(api_key, rendered_hdrs, json_body=(method != "GET"))

    body_bytes: bytes | None = None
    if method != "GET":
        body_bytes = render_custom_http_body(str(tpl.get("body_template") or ""), variables)

    raw, ctype = _http_tts_request(
        url_rendered,
        method=method,
        body=body_bytes,
        headers=headers,
        timeout=timeout,
    )

    resp_fmt = str(tpl.get("response_format") or "audio").strip().lower()
    json_field = str(tpl.get("json_audio_field") or "audio").strip() or "audio"
    if resp_fmt == "json_base64" or (
        "json" in ctype.lower() and raw.lstrip().startswith(b"{")
    ):
        decoded, mime = _decode_json_audio_response(raw, field_name=json_field)
        return decoded, mime, "custom_http_json"

    if not _is_valid_audio_bytes(raw, ctype):
        raise RuntimeError(f"自定义 HTTP TTS 返回了非音频数据: {raw[:160]!r}")
    return raw, ctype, "custom_http"


def _resolve_speaker_entry(speaker_map: dict[str, Any], actor: str) -> dict[str, str]:
    if not isinstance(speaker_map, dict) or not actor:
        return {}
    if actor in speaker_map and isinstance(speaker_map[actor], dict):
        return dict(speaker_map[actor])
    low = actor.strip().lower()
    for k, v in speaker_map.items():
        if str(k).strip().lower() == low and isinstance(v, dict):
            return dict(v)
    return {}


def synthesize_speech(
    store_or_root: TavernStore | Path | str,
    *,
    text: str,
    actor: str = "",
    mood: str = "normal",
    speaker_override: str = "",
    ref_audio_override: str = "",
    prompt_text_override: str = "",
    text_lang: str = "",
    bypass_quotes_filter: bool = False,
    cfg_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize speech via the configured external voice engine with deterministic caching."""
    cfg = cfg_override if isinstance(cfg_override, dict) else load_ext_config(store_or_root)
    vc_cfg = dict(cfg.get("voice") if "voice" in cfg else cfg)
    if not bool(vc_cfg.get("enabled")):
        return {
            "ok": False,
            "disabled": True,
            "skipped": True,
            "reason": "voice_engine_disabled",
            "spoken_text": "",
        }

    quotes_only = bool(vc_cfg.get("quotes_only", True)) and not bool(bypass_quotes_filter)
    spoken = extract_spoken_dialogue(text, quotes_only=quotes_only)
    if not spoken:
        return {
            "ok": True,
            "skipped": True,
            "reason": "no_spoken_quotes" if quotes_only else "empty_text",
            "spoken_text": "",
        }

    provider = str(vc_cfg.get("provider") or "gpt_sovits").strip().lower()
    actor_clean = str(actor or "").strip()
    sp_entry = _resolve_speaker_entry(vc_cfg.get("speaker_map") or {}, actor_clean)

    speaker = (
        str(speaker_override or "").strip()
        or str(sp_entry.get("speaker") or sp_entry.get("voice") or "").strip()
        or actor_clean
        or str(vc_cfg.get("voice") or "").strip()
    )
    resolved_text_lang = (
        str(text_lang or "").strip()
        or str(sp_entry.get("text_lang") or "").strip()
        or str(vc_cfg.get("text_lang") or "zh").strip()
    )
    resolved_prompt_text = (
        str(prompt_text_override or "").strip()
        or str(sp_entry.get("prompt_text") or "").strip()
        or str(vc_cfg.get("default_prompt_text") or "").strip()
    )
    resolved_prompt_lang = (
        str(sp_entry.get("prompt_lang") or "").strip()
        or str(vc_cfg.get("prompt_lang") or "ja").strip()
    )

    # Resolve reference audio: explicit -> speaker_map -> built-in BA/AK cache -> default
    ref_audio_path = str(ref_audio_override or sp_entry.get("ref_audio_path") or "").strip()
    ref_source = "override" if ref_audio_override else ("speaker_map" if sp_entry.get("ref_audio_path") else "")
    if not ref_audio_path and bool(vc_cfg.get("reuse_builtin_voice_ref", True)) and actor_clean:
        ref_hit = find_builtin_voice_ref(store_or_root, actor_clean, mood=mood)
        if ref_hit:
            ref_audio_path = str(ref_hit["path"])
            ref_source = str(ref_hit["source"])
            if ref_hit.get("prompt_lang") and not sp_entry.get("prompt_lang"):
                resolved_prompt_lang = str(ref_hit["prompt_lang"])
    if not ref_audio_path:
        default_ref = str(vc_cfg.get("default_ref_audio") or "").strip()
        if default_ref:
            ref_audio_path = default_ref
            ref_source = "default_ref"

    # Build deterministic cache key (engine + speaker + text + ref)
    model_id = (
        str(vc_cfg.get("model") or "")
        if provider == "siliconflow_cosyvoice2"
        else str((vc_cfg.get("custom_http_template") or {}).get("url") or vc_cfg.get("base_url") or "")
    )
    cache_key = compute_voice_cache_key(
        provider=provider,
        model=model_id,
        api_mode=str(vc_cfg.get("api_mode") or ""),
        speaker=speaker,
        text=spoken,
        ref_audio=ref_audio_path,
        text_lang=resolved_text_lang,
        prompt_lang=resolved_prompt_lang,
        prompt_text=resolved_prompt_text,
    )

    cached = find_cached_voice_file(store_or_root, cache_key)
    if cached:
        cpath, cmime = cached
        return {
            "ok": True,
            "cached": True,
            "skipped": False,
            "provider": provider,
            "spoken_text": spoken,
            "speaker": speaker,
            "ref_audio_used": ref_audio_path,
            "ref_source": ref_source,
            "cache_key": cache_key,
            "filename": cpath.name,
            "content_type": cmime,
            "audio_url": f"/api/ext/voice/cache/{cpath.name}",
        }

    timeout = float(vc_cfg.get("timeout_sec") or 45)
    if provider == "gpt_sovits":
        raw_audio, ctype, mode_used = _call_gpt_sovits(
            vc_cfg,
            spoken_text=spoken,
            ref_audio_path=ref_audio_path,
            prompt_text=resolved_prompt_text,
            text_lang=resolved_text_lang,
            prompt_lang=resolved_prompt_lang,
            timeout=timeout,
        )
    elif provider == "siliconflow_cosyvoice2":
        raw_audio, ctype, mode_used = _call_siliconflow_cosyvoice2(
            vc_cfg,
            spoken_text=spoken,
            voice_id=str(sp_entry.get("voice") or vc_cfg.get("voice") or "").strip(),
            ref_audio_path=ref_audio_path,
            prompt_text=resolved_prompt_text,
            timeout=timeout,
        )
    elif provider == "custom_http":
        raw_audio, ctype, mode_used = _call_custom_http_tts(
            vc_cfg,
            spoken_text=spoken,
            speaker=speaker,
            ref_audio_path=ref_audio_path,
            prompt_text=resolved_prompt_text,
            text_lang=resolved_text_lang,
            prompt_lang=resolved_prompt_lang,
            timeout=timeout,
        )
    else:
        raise ValueError(f"不支持的外部语音引擎: {provider}")

    ext, mime = detect_audio_ext_and_mime(raw_audio, ctype)
    cdir = voice_cache_dir(store_or_root)
    dest = cdir / f"{cache_key}{ext}"
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(raw_audio)
    os.replace(tmp, dest)

    return {
        "ok": True,
        "cached": False,
        "skipped": False,
        "provider": provider,
        "mode_used": mode_used,
        "spoken_text": spoken,
        "speaker": speaker,
        "ref_audio_used": ref_audio_path,
        "ref_source": ref_source,
        "cache_key": cache_key,
        "filename": dest.name,
        "content_type": mime,
        "audio_url": f"/api/ext/voice/cache/{dest.name}",
    }
