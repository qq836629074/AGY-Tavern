"""High-availability TTS reader engine (v0.8.0).

Pure Python 3.10+ standard library module providing:
1. Hot-reloadable Edge DRM configuration (`data/reader/tts_edge_drm.json`).
2. 200MB disk LRU cache (`<key>.mp3` + `<key>.meta.json`) with 80% eviction watermark.
3. Per-device concurrency limit (`<= 2`) and 403 / stream-error 5-minute circuit breaker.
4. Chunk synthesis with WordBoundary/SentenceBoundary alignment and fallback estimation.
5. Custom HttpTTS (`legado_http`) and OpenAI `/v1/audio/speech` (`openai_speech`) engines.
6. Unified `synthesize_smart` facade with automatic Edge -> HttpTTS failover.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

# Defensive import of defaults and error/WS helpers from core.tts_edge
try:
    from core import tts_edge as _tts_edge  # type: ignore[attr-defined]
except Exception:  # pragma: no cover - standalone fallback
    _tts_edge = None  # type: ignore[assignment]

DEFAULT_VOICE: str = getattr(
    _tts_edge, "DEFAULT_VOICE", "zh-CN-XiaoxiaoNeural"
)
DEFAULT_TRUSTED_CLIENT_TOKEN: str = getattr(
    _tts_edge,
    "TRUSTED_CLIENT_TOKEN",
    "6A5AA1D4EAFF4E9FB37E23D68491D6F4",
)
DEFAULT_SEC_MS_GEC_VERSION: str = getattr(
    _tts_edge, "SEC_MS_GEC_VERSION", "1-130.0.2849.68"
)
DEFAULT_EDGE_USER_AGENT: str = getattr(
    _tts_edge,
    "EDGE_USER_AGENT",
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
    ),
)

_BASE_EDGE_ERROR = getattr(_tts_edge, "EdgeTtsError", RuntimeError)


class EdgeTtsError(_BASE_EDGE_ERROR):  # type: ignore[misc,valid-type]
    """Edge TTS error carrying optional circuit-breaker state."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        circuit_open: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.circuit_open = bool(circuit_open)


# ---------------------------------------------------------------------------
# 1. Hot-reloadable DRM configuration
# ---------------------------------------------------------------------------

DRM_CONFIG_REL_PATH = Path("data") / "reader" / "tts_edge_drm.json"


def _resolve_root(root: str | Path | None) -> Path:
    if root is not None:
        return Path(root).resolve()
    return Path.cwd().resolve()


def load_edge_drm_config(root: str | Path | None = None) -> dict[str, str]:
    """Load hot-reloadable Edge DRM overrides from `data/reader/tts_edge_drm.json`."""
    cfg = {
        "TRUSTED_CLIENT_TOKEN": DEFAULT_TRUSTED_CLIENT_TOKEN,
        "SEC_MS_GEC_VERSION": DEFAULT_SEC_MS_GEC_VERSION,
        "EDGE_USER_AGENT": DEFAULT_EDGE_USER_AGENT,
    }
    drm_path = _resolve_root(root) / DRM_CONFIG_REL_PATH
    if not drm_path.is_file():
        return cfg
    try:
        raw = json.loads(drm_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key in (
                "TRUSTED_CLIENT_TOKEN",
                "SEC_MS_GEC_VERSION",
                "EDGE_USER_AGENT",
            ):
                val = raw.get(key)
                if isinstance(val, str) and val.strip():
                    cfg[key] = val.strip()
    except Exception:
        pass
    return cfg


# ---------------------------------------------------------------------------
# 2. 200MB Disk LRU Cache
# ---------------------------------------------------------------------------

DEFAULT_CACHE_REL_PATH = Path("data") / "reader" / "tts_cache"
DEFAULT_CACHE_MAX_BYTES = 200 * 1024 * 1024  # 200MB
CACHE_EVICT_WATERMARK = 0.80

_CACHE_LOCK = threading.Lock()


def _resolve_cache_dir(
    root: str | Path | None = None,
    cache_dir: Path | None = None,
) -> Path:
    target = Path(cache_dir) if cache_dir is not None else (_resolve_root(root) / DEFAULT_CACHE_REL_PATH)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _make_cache_key(
    engine: str,
    text: str,
    voice: str,
    rate: str,
    pitch: str,
) -> str:
    payload = json.dumps(
        {
            "engine": engine,
            "text": text,
            "voice": voice,
            "rate": rate,
            "pitch": pitch,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _evict_lru_cache(
    cache_dir: Path,
    max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
) -> None:
    """Evict oldest `<key>.mp3` + `<key>.meta.json` pairs until <= 80% watermark."""
    if max_bytes <= 0 or not cache_dir.is_dir():
        return
    entries: list[tuple[float, str, int, Path, Path]] = []
    total_bytes = 0
    for mp3_path in cache_dir.glob("*.mp3"):
        key = mp3_path.stem
        meta_path = cache_dir / f"{key}.meta.json"
        try:
            st = mp3_path.stat()
            size = st.st_size
            atime = max(st.st_atime, st.st_mtime)
            if meta_path.is_file():
                mst = meta_path.stat()
                size += mst.st_size
                atime = max(atime, mst.st_atime, mst.st_mtime)
            total_bytes += size
            entries.append((atime, key, size, mp3_path, meta_path))
        except OSError:
            continue

    if total_bytes <= max_bytes:
        return

    target_bytes = int(max_bytes * CACHE_EVICT_WATERMARK)
    entries.sort(key=lambda item: item[0])  # oldest first
    for _, _, size, mp3_path, meta_path in entries:
        if total_bytes <= target_bytes:
            break
        try:
            mp3_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        total_bytes -= size


def _read_cache_pair(cache_dir: Path, key: str) -> dict[str, Any] | None:
    mp3_path = cache_dir / f"{key}.mp3"
    meta_path = cache_dir / f"{key}.meta.json"
    if not (mp3_path.is_file() and meta_path.is_file()):
        return None
    try:
        audio_bytes = mp3_path.read_bytes()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        now = time.time()
        try:
            os.utime(mp3_path, (now, now))
            os.utime(meta_path, (now, now))
        except OSError:
            pass
        return {
            "audio_bytes": audio_bytes,
            "mime": str(meta.get("mime") or "audio/mpeg"),
            "boundaries": list(meta.get("boundaries") or []),
            "duration_ms": float(meta.get("duration_ms") or 0.0),
            "cached": True,
            "engine": str(meta.get("engine") or "edge"),
        }
    except Exception:
        return None


def _write_cache_pair(
    cache_dir: Path,
    key: str,
    *,
    audio_bytes: bytes,
    mime: str,
    boundaries: list[dict[str, Any]],
    duration_ms: float,
    engine: str,
    max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
) -> None:
    mp3_path = cache_dir / f"{key}.mp3"
    meta_path = cache_dir / f"{key}.meta.json"
    tmp_mp3 = cache_dir / f".{key}.{os.getpid()}.mp3.tmp"
    tmp_meta = cache_dir / f".{key}.{os.getpid()}.meta.tmp"
    meta = {
        "mime": mime,
        "boundaries": boundaries,
        "duration_ms": duration_ms,
        "engine": engine,
        "updated_at": time.time(),
    }
    with _CACHE_LOCK:
        try:
            tmp_mp3.write_bytes(audio_bytes)
            tmp_meta.write_text(
                json.dumps(meta, ensure_ascii=False), encoding="utf-8"
            )
            os.replace(tmp_mp3, mp3_path)
            os.replace(tmp_meta, meta_path)
        finally:
            try:
                tmp_mp3.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                tmp_meta.unlink(missing_ok=True)
            except OSError:
                pass
        _evict_lru_cache(cache_dir, max_bytes=max_bytes)


# ---------------------------------------------------------------------------
# 3. Concurrency cap (<= 2) + 403 / stream-error 5-minute circuit breaker
# ---------------------------------------------------------------------------

EDGE_CONCURRENCY_LIMIT = 2
EDGE_CIRCUIT_OPEN_SECONDS = 300.0
EDGE_FAILURE_THRESHOLD = 3

_EDGE_SEMAPHORE = threading.Semaphore(EDGE_CONCURRENCY_LIMIT)
_CIRCUIT_LOCK = threading.Lock()
_CIRCUIT_OPEN_UNTIL: float = 0.0
_CIRCUIT_CONSECUTIVE_FAILURES: int = 0
_CIRCUIT_LAST_REASON: str = ""


def is_edge_circuit_open() -> tuple[bool, float]:
    """Return `(is_open, remaining_seconds)` for the Edge TTS circuit breaker."""
    now = time.monotonic()
    with _CIRCUIT_LOCK:
        if _CIRCUIT_OPEN_UNTIL > now:
            return True, round(_CIRCUIT_OPEN_UNTIL - now, 3)
        return False, 0.0


def record_edge_failure(status_code: int = 0, reason: str = "") -> None:
    """Record an Edge TTS failure; opens circuit for 300s on 403 or 3 consecutive failures."""
    global _CIRCUIT_OPEN_UNTIL, _CIRCUIT_CONSECUTIVE_FAILURES, _CIRCUIT_LAST_REASON
    now = time.monotonic()
    with _CIRCUIT_LOCK:
        _CIRCUIT_CONSECUTIVE_FAILURES += 1
        _CIRCUIT_LAST_REASON = reason or f"status={status_code}"
        if status_code == 403 or _CIRCUIT_CONSECUTIVE_FAILURES >= EDGE_FAILURE_THRESHOLD:
            _CIRCUIT_OPEN_UNTIL = max(
                _CIRCUIT_OPEN_UNTIL, now + EDGE_CIRCUIT_OPEN_SECONDS
            )


def reset_edge_circuit() -> None:
    """Reset the Edge TTS circuit breaker and consecutive failure counter."""
    global _CIRCUIT_OPEN_UNTIL, _CIRCUIT_CONSECUTIVE_FAILURES, _CIRCUIT_LAST_REASON
    with _CIRCUIT_LOCK:
        _CIRCUIT_OPEN_UNTIL = 0.0
        _CIRCUIT_CONSECUTIVE_FAILURES = 0
        _CIRCUIT_LAST_REASON = ""


# ---------------------------------------------------------------------------
# 4. Sentence boundary estimation & Edge chunk synthesis
# ---------------------------------------------------------------------------

_SENTENCE_SPLIT_RE = re.compile(r"[^。！？!?\r\n]+[。！？!?]*|[\r\n]+")


def estimate_sentence_boundaries(
    text: str, total_duration_ms: float
) -> list[dict[str, Any]]:
    """Split text into sentences and estimate timing proportional to character length."""
    if not text or total_duration_ms <= 0:
        return []
    spans: list[tuple[str, int, int]] = []
    for match in _SENTENCE_SPLIT_RE.finditer(text):
        seg = match.group(0)
        if not seg.strip():
            continue
        spans.append((seg.strip(), match.start(), match.end()))
    if not spans:
        return [
            {
                "text": text.strip(),
                "offset_ms": 0.0,
                "duration_ms": round(float(total_duration_ms), 2),
                "char_start": 0,
                "char_end": len(text),
            }
        ]

    weights = [max(len(s[0]), 1) for s in spans]
    total_weight = float(sum(weights))
    boundaries: list[dict[str, Any]] = []
    cursor_ms = 0.0
    for idx, (seg_text, char_start, char_end) in enumerate(spans):
        if idx == len(spans) - 1:
            dur = max(0.0, float(total_duration_ms) - cursor_ms)
        else:
            dur = float(total_duration_ms) * (weights[idx] / total_weight)
        boundaries.append(
            {
                "text": seg_text,
                "offset_ms": round(cursor_ms, 2),
                "duration_ms": round(dur, 2),
                "char_start": char_start,
                "char_end": char_end,
            }
        )
        cursor_ms += dur
    return boundaries


def _estimate_duration_ms_from_audio(audio_bytes: bytes, text: str) -> float:
    """Rough duration estimate in ms when no boundary metadata is returned."""
    if audio_bytes:
        # Assume typical Edge MP3 bitrate (~48 kbps => 6 bytes/ms)
        return round(max(len(audio_bytes) / 6.0, 200.0), 2)
    return round(max(len(text) * 180.0, 200.0), 2)


def _parse_metadata_boundaries(raw_json: str) -> list[dict[str, Any]]:
    """Parse Edge `Path:audio.metadata` JSON payload into millisecond boundaries."""
    results: list[dict[str, Any]] = []
    try:
        payload = json.loads(raw_json)
    except Exception:
        return results
    metadata = payload.get("Metadata")
    if not isinstance(metadata, list):
        return results
    for entry in metadata:
        if not isinstance(entry, dict):
            continue
        etype = entry.get("Type")
        if etype not in ("WordBoundary", "SentenceBoundary"):
            continue
        data = entry.get("Data") or {}
        offset_ticks = float(data.get("Offset") or 0.0)
        duration_ticks = float(data.get("Duration") or 0.0)
        text_obj = data.get("text") or {}
        seg_text = str(text_obj.get("Text") or "")
        results.append(
            {
                "type": etype,
                "text": seg_text,
                "offset_ms": round(offset_ticks / 10000.0, 2),
                "duration_ms": round(duration_ticks / 10000.0, 2),
            }
        )
    return results


def _default_edge_synthesize_with_boundaries(
    text: str,
    *,
    voice: str,
    rate: str,
    pitch: str,
    root: str | Path | None = None,
    timeout: float = 20.0,
) -> tuple[bytes, list[dict[str, Any]], float]:
    """Synthesize via `core.tts_edge` if available, raising EdgeTtsError on failure."""
    _ = load_edge_drm_config(root)
    if _tts_edge is None:
        raise EdgeTtsError("core.tts_edge is unavailable", status_code=0)

    ws_client_cls = getattr(_tts_edge, "_EdgeWebSocketClient", None)
    if ws_client_cls is not None and hasattr(ws_client_cls, "synthesize"):
        try:
            client = ws_client_cls(timeout=timeout)
            audio_bytes, boundaries = client.synthesize(
                text, voice=voice, rate=rate, pitch=pitch
            )
            dur = (
                max(
                    (b.get("offset_ms", 0.0) + b.get("duration_ms", 0.0))
                    for b in boundaries
                )
                if boundaries
                else _estimate_duration_ms_from_audio(audio_bytes, text)
            )
            return audio_bytes, boundaries, float(dur)
        except Exception as exc:
            status = int(getattr(exc, "status_code", 0) or 0)
            msg = str(exc)
            if "403" in msg:
                status = 403
            raise EdgeTtsError(msg, status_code=status) from exc

    synth_fn = (
        getattr(_tts_edge, "synthesize_bytes", None)
        or getattr(_tts_edge, "synthesize", None)
        or getattr(_tts_edge, "synthesize_edge", None)
    )
    if callable(synth_fn):
        try:
            audio_bytes = synth_fn(
                text, voice=voice, rate=rate, pitch=pitch, timeout=timeout
            )
            if isinstance(audio_bytes, tuple):
                audio_bytes = audio_bytes[0]
            dur = _estimate_duration_ms_from_audio(audio_bytes, text)
            return bytes(audio_bytes), [], dur
        except Exception as exc:
            status = int(getattr(exc, "status_code", 0) or 0)
            msg = str(exc)
            if "403" in msg:
                status = 403
            raise EdgeTtsError(msg, status_code=status) from exc

    raise EdgeTtsError(
        "No compatible Edge TTS synthesizer found in core.tts_edge", status_code=0
    )


def synthesize_chunk_with_boundaries(
    text: str,
    *,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    root: str | Path | None = None,
    cache_dir: Path | None = None,
    timeout: float = 20.0,
    synthesize_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Synthesize a text chunk with boundary metadata, 200MB LRU cache, and circuit breaker."""
    if not text or not text.strip():
        return {
            "audio_bytes": b"",
            "mime": "audio/mpeg",
            "boundaries": [],
            "duration_ms": 0.0,
            "cached": False,
            "engine": "edge",
        }

    resolved_cache = _resolve_cache_dir(root=root, cache_dir=cache_dir)
    cache_key = _make_cache_key("edge", text, voice, rate, pitch)

    cached_item = _read_cache_pair(resolved_cache, cache_key)
    if cached_item is not None:
        return cached_item

    is_open, remaining = is_edge_circuit_open()
    if is_open:
        raise EdgeTtsError(
            f"Edge TTS circuit breaker is open ({remaining:.1f}s remaining)",
            status_code=403,
            circuit_open=True,
        )

    acquired = _EDGE_SEMAPHORE.acquire(timeout=timeout)
    if not acquired:
        raise EdgeTtsError("Edge TTS concurrency limit reached", status_code=429)

    try:
        if synthesize_fn is not None:
            raw_result = synthesize_fn(
                text, voice=voice, rate=rate, pitch=pitch, timeout=timeout
            )
            if isinstance(raw_result, dict):
                audio_bytes = bytes(raw_result.get("audio_bytes") or b"")
                boundaries = list(raw_result.get("boundaries") or [])
                duration_ms = float(
                    raw_result.get("duration_ms")
                    or _estimate_duration_ms_from_audio(audio_bytes, text)
                )
            elif isinstance(raw_result, tuple):
                audio_bytes = bytes(raw_result[0])
                boundaries = list(raw_result[1]) if len(raw_result) > 1 else []
                duration_ms = (
                    float(raw_result[2])
                    if len(raw_result) > 2
                    else _estimate_duration_ms_from_audio(audio_bytes, text)
                )
            else:
                audio_bytes = bytes(raw_result)
                boundaries = []
                duration_ms = _estimate_duration_ms_from_audio(audio_bytes, text)
        else:
            audio_bytes, boundaries, duration_ms = (
                _default_edge_synthesize_with_boundaries(
                    text,
                    voice=voice,
                    rate=rate,
                    pitch=pitch,
                    root=root,
                    timeout=timeout,
                )
            )
    except EdgeTtsError as exc:
        record_edge_failure(status_code=exc.status_code, reason=str(exc))
        is_now_open, _ = is_edge_circuit_open()
        if is_now_open:
            exc.circuit_open = True
        raise
    except Exception as exc:
        status = int(getattr(exc, "status_code", 0) or 0)
        msg = str(exc)
        if "403" in msg:
            status = 403
        record_edge_failure(status_code=status, reason=msg)
        is_now_open, _ = is_edge_circuit_open()
        raise EdgeTtsError(
            msg, status_code=status, circuit_open=is_now_open
        ) from exc
    finally:
        _EDGE_SEMAPHORE.release()

    reset_edge_circuit()

    if not boundaries:
        boundaries = estimate_sentence_boundaries(text, duration_ms)

    _write_cache_pair(
        resolved_cache,
        cache_key,
        audio_bytes=audio_bytes,
        mime="audio/mpeg",
        boundaries=boundaries,
        duration_ms=duration_ms,
        engine="edge",
    )

    return {
        "audio_bytes": audio_bytes,
        "mime": "audio/mpeg",
        "boundaries": boundaries,
        "duration_ms": duration_ms,
        "cached": False,
        "engine": "edge",
    }


# ---------------------------------------------------------------------------
# 5. Custom HttpTTS / OpenAI /v1/audio/speech engine
# ---------------------------------------------------------------------------


class HttpTtsConfigManager:
    """Manage custom `legado_http` and `openai_speech` TTS configs."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.config_path = self.root / "data" / "reader" / "http_tts_config.json"

    def _load_raw(self) -> list[dict[str, Any]]:
        if not self.config_path.is_file():
            return []
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            if isinstance(data, dict) and isinstance(data.get("configs"), list):
                return [item for item in data["configs"] if isinstance(item, dict)]
        except Exception:
            pass
        return []

    def list_configs(self) -> list[dict[str, Any]]:
        """Return full stored configs (including `api_key`)."""
        return self._load_raw()

    def save_configs(self, configs: list[dict[str, Any]]) -> None:
        """Persist configs atomically to `<root>/data/reader/http_tts_config.json`."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(configs, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.config_path)

    def get_public_configs(self) -> list[dict[str, Any]]:
        """Return configs with `api_key` redacted and `has_api_key` populated."""
        public: list[dict[str, Any]] = []
        for item in self._load_raw():
            entry = dict(item)
            api_key = entry.pop("api_key", "")
            entry["has_api_key"] = bool(isinstance(api_key, str) and api_key.strip())
            public.append(entry)
        return public

    def get_config(self, config_id: str | None) -> dict[str, Any] | None:
        """Find a stored HttpTTS config by id (or return None if not found)."""
        cid = str(config_id or "").strip()
        if not cid:
            return None
        for item in self._load_raw():
            if str(item.get("id") or "").strip() == cid:
                return dict(item)
        return None

    def save_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Insert or update a single HttpTTS config and persist atomically."""
        if not isinstance(cfg, dict):
            raise ValueError("config must be a JSON object")
        url = str(cfg.get("url") or "").strip()
        if not url:
            raise ValueError("HttpTTS config requires a non-empty url")
        kind = str(cfg.get("kind") or "legado_http").strip().lower()
        if kind not in ("legado_http", "openai_speech"):
            raise ValueError(f"Unsupported HttpTTS kind: {kind!r}")
        check_url = _apply_legado_template(url, "test", 1.0) if kind == "legado_http" else url
        _validate_http_url(check_url)

        configs = self._load_raw()
        cid = str(cfg.get("id") or cfg.get("config_id") or "").strip() or f"tts_{uuid.uuid4().hex[:10]}"
        existing_idx = next(
            (i for i, item in enumerate(configs) if str(item.get("id") or "").strip() == cid),
            -1,
        )
        existing = configs[existing_idx] if existing_idx >= 0 else {}

        entry: dict[str, Any] = {
            "id": cid,
            "name": str(cfg.get("name") or existing.get("name") or "Custom TTS").strip(),
            "kind": kind,
            "url": url,
            "method": str(cfg.get("method") or existing.get("method") or ("POST" if kind == "openai_speech" else "GET")).strip().upper(),
            "headers": dict(cfg.get("headers") or existing.get("headers") or {}) if isinstance(cfg.get("headers", existing.get("headers")), dict) else {},
            "body_template": str(cfg.get("body_template") if "body_template" in cfg else existing.get("body_template") or ""),
            "model": str(cfg.get("model") or existing.get("model") or "tts-1").strip(),
            "voice": str(cfg.get("voice") or existing.get("voice") or "alloy").strip(),
            "enabled": bool(cfg.get("enabled", existing.get("enabled", True))),
        }

        if cfg.get("clear_api_key"):
            entry["api_key"] = ""
        elif "api_key" in cfg and str(cfg.get("api_key") or "").strip():
            entry["api_key"] = str(cfg.get("api_key") or "").strip()
        elif existing.get("api_key"):
            entry["api_key"] = str(existing.get("api_key") or "")

        if existing_idx >= 0:
            configs[existing_idx] = entry
        else:
            configs.append(entry)
        self.save_configs(configs)
        return dict(entry)

    def delete_config(self, config_id: str) -> bool:
        """Delete a stored HttpTTS config by id and persist atomically."""
        cid = str(config_id or "").strip()
        if not cid:
            raise ValueError("Missing config id")
        configs = self._load_raw()
        kept = [item for item in configs if str(item.get("id") or "").strip() != cid]
        if len(kept) == len(configs):
            return False
        self.save_configs(kept)
        return True


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid HttpTTS URL scheme or host: {url!r}")
    return url.strip()


def _apply_legado_template(template: str, text: str, speed: float) -> str:
    encoded = urllib.parse.quote(text, safe="")
    out = template.replace("{{java.encodeURI(speakText)}}", encoded)
    out = out.replace("{{speakText}}", text)
    out = out.replace("{{speakSpeed}}", str(speed))
    return out


def synthesize_http_tts(
    text: str,
    config: dict[str, Any],
    *,
    rate: float = 1.0,
    timeout: float = 25.0,
) -> dict[str, Any]:
    """Synthesize speech via a custom `legado_http` or `openai_speech` endpoint."""
    kind = str(config.get("kind") or "legado_http").strip().lower()
    raw_url = str(config.get("url") or "").strip()
    if kind == "legado_http":
        url = _validate_http_url(_apply_legado_template(raw_url, text, rate))
        method = str(config.get("method") or "GET").strip().upper()
        headers = {
            str(k): str(v) for k, v in (config.get("headers") or {}).items()
        }
        body_bytes: bytes | None = None
        if method in ("POST", "PUT"):
            body_tpl = str(config.get("body_template") or "")
            rendered = _apply_legado_template(body_tpl, text, rate)
            body_bytes = rendered.encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
    elif kind == "openai_speech":
        url = _validate_http_url(raw_url)
        method = "POST"
        headers = {
            str(k): str(v) for k, v in (config.get("headers") or {}).items()
        }
        headers.setdefault("Content-Type", "application/json")
        api_key = str(config.get("api_key") or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": str(config.get("model") or "tts-1"),
            "input": text,
            "voice": str(config.get("voice") or "alloy"),
            "speed": float(rate),
            "response_format": "mp3",
        }
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    else:
        raise ValueError(f"Unsupported HttpTTS kind: {kind!r}")

    req = urllib.request.Request(
        url, data=body_bytes, headers=headers, method=method
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        audio_bytes = resp.read()
        content_type = (
            resp.headers.get("Content-Type") or "audio/mpeg"
        ).split(";", 1)[0].strip()

    duration_ms = _estimate_duration_ms_from_audio(audio_bytes, text)
    boundaries = estimate_sentence_boundaries(text, duration_ms)
    return {
        "audio_bytes": audio_bytes,
        "mime": content_type,
        "boundaries": boundaries,
        "duration_ms": duration_ms,
        "cached": False,
        "engine": "http_tts",
    }


# ---------------------------------------------------------------------------
# 6. Unified smart failover facade
# ---------------------------------------------------------------------------


def _parse_rate_to_float(rate: str | float) -> float:
    if isinstance(rate, (int, float)):
        return float(rate)
    s = str(rate).strip().rstrip("%")
    try:
        pct = float(s)
        return max(0.5, min(2.0, 1.0 + pct / 100.0))
    except ValueError:
        return 1.0


def synthesize_smart(
    text: str,
    *,
    engine: str = "edge",
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    http_config: dict[str, Any] | None = None,
    root: str | Path | None = None,
    cache_dir: Path | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Synthesize with automatic Edge -> HttpTTS failover when circuit is open or 403/network fails."""
    if engine == "http_tts":
        if not http_config:
            raise ValueError("http_config is required when engine='http_tts'")
        return synthesize_http_tts(
            text,
            http_config,
            rate=_parse_rate_to_float(rate),
            timeout=timeout,
        )

    http_available = bool(
        isinstance(http_config, dict)
        and http_config.get("enabled", True)
        and str(http_config.get("url") or "").strip()
    )

    is_open, _ = is_edge_circuit_open()
    if is_open and http_available:
        result = synthesize_http_tts(
            text,
            http_config,  # type: ignore[arg-type]
            rate=_parse_rate_to_float(rate),
            timeout=timeout,
        )
        result["fallback_from"] = "edge"
        return result

    try:
        return synthesize_chunk_with_boundaries(
            text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            root=root,
            cache_dir=cache_dir,
            timeout=timeout,
        )
    except EdgeTtsError:
        if http_available:
            result = synthesize_http_tts(
                text,
                http_config,  # type: ignore[arg-type]
                rate=_parse_rate_to_float(rate),
                timeout=timeout,
            )
            result["fallback_from"] = "edge"
            return result
        raise
