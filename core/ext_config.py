"""Optional External Engine Extension Center configuration & probes (v0.5.0 Pillar 5).

100% pure Python 3.10+ stdlib. Zero external dependencies.
- Persisted to `data/ext_engines.json` (NEVER packaged into releases).
- ALL external engines are strictly OFF by default (`image.enabled=False`, `voice.enabled=False`)
  so out-of-the-box AGY-Tavern keeps using its keyless 11-source image search & built-in voice packs.
- Includes secret redaction for frontend GET responses and strict-timeout connection probes.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import TavernStore

USER_AGENT = "AGY-Tavern/0.5.0 (+https://github.com/qq836629074/AGY-Tavern)"

IMAGE_PROVIDERS: tuple[str, ...] = ("comfyui", "sd_forge")
VOICE_PROVIDERS: tuple[str, ...] = ("gpt_sovits", "siliconflow_cosyvoice2", "custom_http")
SOVITS_API_MODES: tuple[str, ...] = ("auto", "v2", "v1")

DEFAULT_IMAGE_URLS: dict[str, str] = {
    "comfyui": "http://127.0.0.1:8188",
    "sd_forge": "http://127.0.0.1:7860",
}

DEFAULT_VOICE_URLS: dict[str, str] = {
    "gpt_sovits": "http://127.0.0.1:9880",
    "siliconflow_cosyvoice2": "https://api.siliconflow.cn/v1/audio/speech",
    "custom_http": "",
}

DEFAULT_NEGATIVE_PROMPT = (
    "lowres, bad anatomy, bad hands, text, error, missing fingers, extra digit, "
    "fewer digits, cropped, worst quality, low quality, normal quality, jpeg artifacts, "
    "signature, watermark, username, blurry"
)

_SECRET_MASK_MARKER = "****"
_SENSITIVE_HEADER_KEYS = frozenset({
    "authorization",
    "x-api-key",
    "api-key",
    "apikey",
    "x-auth-token",
    "token",
    "cookie",
})

_CFG_LOCK = threading.RLock()


def _root_path(store_or_root: TavernStore | Path | str) -> Path:
    if hasattr(store_or_root, "root"):
        return Path(getattr(store_or_root, "root"))
    return Path(store_or_root)


def ext_config_path(store_or_root: TavernStore | Path | str) -> Path:
    return _root_path(store_or_root) / "data" / "ext_engines.json"


def default_ext_config() -> dict[str, Any]:
    """Return a fresh copy of the default Extension Center config (all engines OFF)."""
    return {
        "version": 1,
        "image": {
            "enabled": False,
            "provider": "comfyui",
            "base_url": DEFAULT_IMAGE_URLS["comfyui"],
            "api_key": "",
            "headers": {},
            "checkpoint": "",
            "custom_workflow_json": "",
            "custom_cg_workflow_json": "",
            "neural_rembg": False,
            "rembg_model": "isnet-anime",
            "negative_prompt": DEFAULT_NEGATIVE_PROMPT,
            "steps": 24,
            "cfg_scale": 7.0,
            "sampler_name": "euler_ancestral",
            "timeout_sec": 120,
        },
        "voice": {
            "enabled": False,
            "provider": "gpt_sovits",
            "base_url": DEFAULT_VOICE_URLS["gpt_sovits"],
            "api_key": "",
            "api_mode": "auto",
            "model": "FunAudioLLM/CosyVoice2-0.5B",
            "voice": "",
            "text_lang": "zh",
            "prompt_lang": "ja",
            "default_ref_audio": "",
            "default_prompt_text": "",
            "quotes_only": True,
            "reuse_builtin_voice_ref": True,
            "timeout_sec": 45,
            "custom_http_template": {
                "url": "",
                "method": "POST",
                "headers": {"Content-Type": "application/json"},
                "body_template": (
                    '{"text": "{{text}}", "speaker": "{{speaker}}", '
                    '"ref_audio": "{{ref_audio}}", "prompt_text": "{{prompt_text}}", '
                    '"lang": "{{lang}}"}'
                ),
                "response_format": "audio",
                "json_audio_field": "audio",
            },
            "speaker_map": {},
        },
    }


def normalize_base_url(url: str, fallback: str = "") -> str:
    """Validate an http(s) endpoint URL and strip trailing slashes."""
    raw = str(url or "").strip()
    if not raw:
        return fallback.rstrip("/") if fallback else ""
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"无效的引擎地址（需以 http:// 或 https:// 开头）: {raw[:80]}")
    return raw.rstrip("/")


def redact_secret(secret: str) -> str:
    """Mask an API key or token for safe display in frontend GET payloads."""
    val = str(secret or "").strip()
    if not val:
        return ""
    if len(val) <= 6:
        return _SECRET_MASK_MARKER
    if len(val) <= 10:
        return f"{val[:2]}{_SECRET_MASK_MARKER}{val[-2:]}"
    return f"{val[:3]}{_SECRET_MASK_MARKER}{val[-4:]}"


def _is_masked_placeholder(val: str) -> bool:
    s = str(val or "").strip()
    return bool(s) and _SECRET_MASK_MARKER in s


def _sanitize_headers_dict(raw: Any, existing: dict[str, str] | None = None) -> dict[str, str]:
    if not isinstance(raw, dict):
        return dict(existing or {})
    prev = existing or {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ck = str(k or "").strip()[:120]
        if not ck or "\r" in ck or "\n" in ck:
            continue
        cv = str(v if v is not None else "").strip()[:2048]
        if "\r" in cv or "\n" in cv:
            continue
        if ck.lower() in _SENSITIVE_HEADER_KEYS and _is_masked_placeholder(cv):
            # Preserve existing secret header when frontend echoes back masked string
            for pk, pv in prev.items():
                if pk.lower() == ck.lower():
                    cv = pv
                    break
        out[ck] = cv
    return out


def build_auth_headers(
    api_key: str = "",
    extra_headers: dict[str, str] | None = None,
    *,
    json_body: bool = False,
) -> dict[str, str]:
    """Build outbound HTTP headers with optional Bearer api_key and custom headers."""
    headers: dict[str, str] = {"User-Agent": USER_AGENT}
    if json_body:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        for k, v in extra_headers.items():
            ck = str(k or "").strip()
            cv = str(v if v is not None else "").strip()
            if ck and "\r" not in ck and "\n" not in ck and "\r" not in cv and "\n" not in cv:
                headers[ck] = cv
    key = str(api_key or "").strip()
    if key and not any(k.lower() == "authorization" for k in headers):
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _normalize_speaker_map(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for k, v in raw.items():
        ck = str(k or "").strip()[:120]
        if not ck or not isinstance(v, dict):
            continue
        entry: dict[str, str] = {}
        for fld in ("voice", "ref_audio_path", "prompt_text", "prompt_lang", "text_lang", "speaker"):
            val = str(v.get(fld) or "").strip()
            if val:
                entry[fld] = val[:1024]
        if entry:
            out[ck] = entry
    return out


def _normalize_image_section(raw: Any, prev: dict[str, Any]) -> dict[str, Any]:
    cur = copy.deepcopy(prev)
    if not isinstance(raw, dict):
        return cur
    if "enabled" in raw:
        cur["enabled"] = bool(raw["enabled"])
    if "provider" in raw:
        prov = str(raw["provider"] or "comfyui").strip().lower()
        if prov in IMAGE_PROVIDERS:
            old_prov = cur.get("provider", "comfyui")
            cur["provider"] = prov
            # If user switched provider without explicitly passing a new base_url, swap default localhost port
            if "base_url" not in raw and cur.get("base_url") == DEFAULT_IMAGE_URLS.get(old_prov):
                cur["base_url"] = DEFAULT_IMAGE_URLS[prov]
    if "base_url" in raw:
        cur["base_url"] = normalize_base_url(
            str(raw.get("base_url") or ""),
            fallback=DEFAULT_IMAGE_URLS.get(cur["provider"], DEFAULT_IMAGE_URLS["comfyui"]),
        )
    if raw.get("clear_api_key"):
        cur["api_key"] = ""
    elif "api_key" in raw:
        val = str(raw.get("api_key") or "").strip()
        if not _is_masked_placeholder(val):
            cur["api_key"] = val[:512]
    if "headers" in raw:
        cur["headers"] = _sanitize_headers_dict(raw.get("headers"), cur.get("headers"))
    for fld in ("checkpoint", "rembg_model", "sampler_name"):
        if fld in raw:
            cur[fld] = str(raw.get(fld) or "").strip()[:256]
    if "negative_prompt" in raw:
        cur["negative_prompt"] = str(raw.get("negative_prompt") or "").strip()[:4000]
    for fld in ("custom_workflow_json", "custom_cg_workflow_json"):
        if fld in raw:
            wf_val = raw.get(fld)
            if isinstance(wf_val, dict):
                cur[fld] = json.dumps(wf_val, ensure_ascii=False, indent=2)
            else:
                cur[fld] = str(wf_val or "").strip()[:120000]
    if "neural_rembg" in raw:
        cur["neural_rembg"] = bool(raw["neural_rembg"])
    if "steps" in raw:
        try:
            cur["steps"] = max(1, min(150, int(raw["steps"])))
        except (TypeError, ValueError):
            pass
    if "cfg_scale" in raw:
        try:
            cur["cfg_scale"] = max(1.0, min(30.0, round(float(raw["cfg_scale"]), 2)))
        except (TypeError, ValueError):
            pass
    if "timeout_sec" in raw:
        try:
            cur["timeout_sec"] = max(5, min(600, int(raw["timeout_sec"])))
        except (TypeError, ValueError):
            pass
    return cur


def _normalize_voice_section(raw: Any, prev: dict[str, Any]) -> dict[str, Any]:
    cur = copy.deepcopy(prev)
    if not isinstance(raw, dict):
        return cur
    if "enabled" in raw:
        cur["enabled"] = bool(raw["enabled"])
    if "provider" in raw:
        prov = str(raw["provider"] or "gpt_sovits").strip().lower()
        if prov in VOICE_PROVIDERS:
            old_prov = cur.get("provider", "gpt_sovits")
            cur["provider"] = prov
            if "base_url" not in raw and cur.get("base_url") == DEFAULT_VOICE_URLS.get(old_prov):
                cur["base_url"] = DEFAULT_VOICE_URLS[prov]
    if "base_url" in raw:
        cur["base_url"] = normalize_base_url(
            str(raw.get("base_url") or ""),
            fallback=DEFAULT_VOICE_URLS.get(cur["provider"], ""),
        )
    if raw.get("clear_api_key"):
        cur["api_key"] = ""
    elif "api_key" in raw:
        val = str(raw.get("api_key") or "").strip()
        if not _is_masked_placeholder(val):
            cur["api_key"] = val[:512]
    if "api_mode" in raw:
        m = str(raw.get("api_mode") or "auto").strip().lower()
        if m in SOVITS_API_MODES:
            cur["api_mode"] = m
    for fld in ("model", "voice", "text_lang", "prompt_lang"):
        if fld in raw:
            cur[fld] = str(raw.get(fld) or "").strip()[:256]
    for fld in ("default_ref_audio", "default_prompt_text"):
        if fld in raw:
            cur[fld] = str(raw.get(fld) or "").strip()[:1024]
    if "quotes_only" in raw:
        cur["quotes_only"] = bool(raw["quotes_only"])
    if "reuse_builtin_voice_ref" in raw:
        cur["reuse_builtin_voice_ref"] = bool(raw["reuse_builtin_voice_ref"])
    if "timeout_sec" in raw:
        try:
            cur["timeout_sec"] = max(3, min(300, int(raw["timeout_sec"])))
        except (TypeError, ValueError):
            pass
    if "custom_http_template" in raw and isinstance(raw["custom_http_template"], dict):
        tpl_in = raw["custom_http_template"]
        tpl = dict(cur.get("custom_http_template") or {})
        if "url" in tpl_in:
            tpl["url"] = normalize_base_url(str(tpl_in.get("url") or ""), fallback="")
        if "method" in tpl_in:
            meth = str(tpl_in.get("method") or "POST").strip().upper()
            if meth in ("GET", "POST", "PUT"):
                tpl["method"] = meth
        if "headers" in tpl_in:
            tpl["headers"] = _sanitize_headers_dict(tpl_in.get("headers"), tpl.get("headers"))
        if "body_template" in tpl_in:
            bt = tpl_in.get("body_template")
            tpl["body_template"] = (
                json.dumps(bt, ensure_ascii=False)
                if isinstance(bt, (dict, list))
                else str(bt or "")[:20000]
            )
        if "response_format" in tpl_in:
            rf = str(tpl_in.get("response_format") or "audio").strip().lower()
            if rf in ("audio", "json_base64"):
                tpl["response_format"] = rf
        if "json_audio_field" in tpl_in:
            tpl["json_audio_field"] = str(tpl_in.get("json_audio_field") or "audio").strip()[:64] or "audio"
        cur["custom_http_template"] = tpl
    if "speaker_map" in raw:
        cur["speaker_map"] = _normalize_speaker_map(raw.get("speaker_map"))
    return cur


def load_ext_config(store_or_root: TavernStore | Path | str) -> dict[str, Any]:
    """Load `data/ext_engines.json` merged with safe defaults (both engines OFF by default)."""
    base = default_ext_config()
    p = ext_config_path(store_or_root)
    with _CFG_LOCK:
        if not p.is_file():
            return base
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return base
    if not isinstance(raw, dict):
        return base
    try:
        base["image"] = _normalize_image_section(raw.get("image"), base["image"])
    except ValueError:
        pass
    try:
        base["voice"] = _normalize_voice_section(raw.get("voice"), base["voice"])
    except ValueError:
        pass
    return base


def save_ext_config(
    store_or_root: TavernStore | Path | str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """Validate, merge, and atomically persist config updates to `data/ext_engines.json`."""
    if not isinstance(patch, dict):
        raise ValueError("配置数据必须为 JSON 对象")
    with _CFG_LOCK:
        cur = load_ext_config(store_or_root)
        if "image" in patch:
            cur["image"] = _normalize_image_section(patch.get("image"), cur["image"])
        if "voice" in patch:
            cur["voice"] = _normalize_voice_section(patch.get("voice"), cur["voice"])
        p = ext_config_path(store_or_root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return cur


def redact_ext_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a frontend-safe deep copy with API keys and sensitive headers masked."""
    out = copy.deepcopy(cfg)
    img = out.get("image")
    if isinstance(img, dict):
        raw_key = str(img.get("api_key") or "").strip()
        img["has_api_key"] = bool(raw_key)
        img["api_key"] = redact_secret(raw_key)
        if isinstance(img.get("headers"), dict):
            img["headers"] = {
                k: (redact_secret(str(v)) if k.lower() in _SENSITIVE_HEADER_KEYS else v)
                for k, v in img["headers"].items()
            }
    vc = out.get("voice")
    if isinstance(vc, dict):
        raw_key = str(vc.get("api_key") or "").strip()
        vc["has_api_key"] = bool(raw_key)
        vc["api_key"] = redact_secret(raw_key)
        tpl = vc.get("custom_http_template")
        if isinstance(tpl, dict) and isinstance(tpl.get("headers"), dict):
            tpl["headers"] = {
                k: (redact_secret(str(v)) if k.lower() in _SENSITIVE_HEADER_KEYS else v)
                for k, v in tpl["headers"].items()
            }
    return out


def _http_probe_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 4.0,
) -> tuple[int, Any, int]:
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers=headers or {"User-Agent": USER_AGENT}, method="GET")
    with urllib.request.urlopen(req, timeout=max(0.5, min(15.0, float(timeout)))) as resp:
        status = int(getattr(resp, "status", 200))
        body = resp.read(2 * 1024 * 1024)
        latency_ms = int((time.monotonic() - t0) * 1000)
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
        except Exception:
            data = body.decode("utf-8", errors="replace")[:300]
        return status, data, latency_ms


def _extract_comfyui_checkpoints_from_obj(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return []
    node = data.get("CheckpointLoaderSimple")
    if not isinstance(node, dict):
        return []
    req_in = (node.get("input") or {}).get("required") or {}
    ckpt_spec = req_in.get("ckpt_name")
    if isinstance(ckpt_spec, list) and ckpt_spec:
        first = ckpt_spec[0]
        if isinstance(first, list):
            return [str(x).strip() for x in first if str(x).strip()]
        if all(isinstance(x, str) for x in ckpt_spec):
            return [x.strip() for x in ckpt_spec if x.strip()]
    return []


def _extract_sd_forge_checkpoints_from_obj(data: Any) -> list[str]:
    if not isinstance(data, list):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in data:
        if isinstance(item, dict):
            name = str(item.get("title") or item.get("model_name") or item.get("filename") or "").strip()
        elif isinstance(item, str):
            name = item.strip()
        else:
            name = ""
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def probe_image_engine(
    cfg_or_store: TavernStore | Path | dict[str, Any],
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Probe the configured image engine and return installed `.safetensors` checkpoints."""
    cfg = cfg_or_store if isinstance(cfg_or_store, dict) else load_ext_config(cfg_or_store)
    img = cfg.get("image") if "image" in cfg else cfg
    provider = str(img.get("provider") or "comfyui").strip().lower()
    base_url = str(img.get("base_url") or DEFAULT_IMAGE_URLS.get(provider, "")).rstrip("/")
    headers = build_auth_headers(str(img.get("api_key") or ""), img.get("headers"))

    if not base_url:
        return {
            "ok": False,
            "reachable": False,
            "provider": provider,
            "base_url": "",
            "checkpoints": [],
            "count": 0,
            "latency_ms": 0,
            "error": "未配置图像引擎地址",
        }

    if provider == "comfyui":
        probe_url = f"{base_url}/object_info/CheckpointLoaderSimple"
    elif provider == "sd_forge":
        probe_url = f"{base_url}/sdapi/v1/sd-models"
    else:
        return {
            "ok": False,
            "reachable": False,
            "provider": provider,
            "base_url": base_url,
            "checkpoints": [],
            "count": 0,
            "latency_ms": 0,
            "error": f"未知图像引擎类型: {provider}",
        }

    try:
        status, data, latency_ms = _http_probe_json(probe_url, headers=headers, timeout=timeout)
        ckpts = (
            _extract_comfyui_checkpoints_from_obj(data)
            if provider == "comfyui"
            else _extract_sd_forge_checkpoints_from_obj(data)
        )
        return {
            "ok": 200 <= status < 300,
            "reachable": True,
            "provider": provider,
            "base_url": base_url,
            "status_code": status,
            "latency_ms": latency_ms,
            "checkpoints": ckpts,
            "count": len(ckpts),
            "error": "",
        }
    except urllib.error.HTTPError as exc:
        code = int(exc.code)
        reason = exc.reason
        exc.close()
        return {
            "ok": False,
            "reachable": True,
            "provider": provider,
            "base_url": base_url,
            "status_code": code,
            "latency_ms": 0,
            "checkpoints": [],
            "count": 0,
            "error": f"HTTP {code}: {reason}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "reachable": False,
            "provider": provider,
            "base_url": base_url,
            "latency_ms": 0,
            "checkpoints": [],
            "count": 0,
            "error": str(exc)[:180],
        }


def probe_voice_engine(
    cfg_or_store: TavernStore | Path | dict[str, Any],
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Probe the configured voice engine with a strict short timeout (never hangs)."""
    cfg = cfg_or_store if isinstance(cfg_or_store, dict) else load_ext_config(cfg_or_store)
    vc = cfg.get("voice") if "voice" in cfg else cfg
    provider = str(vc.get("provider") or "gpt_sovits").strip().lower()
    base_url = str(vc.get("base_url") or DEFAULT_VOICE_URLS.get(provider, "")).rstrip("/")
    api_key = str(vc.get("api_key") or "").strip()

    if provider == "siliconflow_cosyvoice2":
        if not api_key:
            return {
                "ok": False,
                "reachable": False,
                "provider": provider,
                "base_url": base_url,
                "latency_ms": 0,
                "error": "未填写 SiliconFlow API Key",
            }
        # Probe /v1/models on the same origin to verify auth without spending TTS quota
        parsed = urllib.parse.urlparse(base_url or DEFAULT_VOICE_URLS["siliconflow_cosyvoice2"])
        models_url = f"{parsed.scheme}://{parsed.netloc}/v1/models"
        headers = build_auth_headers(api_key)
        try:
            status, _data, latency_ms = _http_probe_json(models_url, headers=headers, timeout=timeout)
            return {
                "ok": 200 <= status < 300,
                "reachable": True,
                "provider": provider,
                "base_url": base_url,
                "status_code": status,
                "latency_ms": latency_ms,
                "error": "",
            }
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            exc.close()
            # 401/403 means reachable but invalid key; 404 on custom proxy still proves host is up
            ok_proxy = code == 404
            return {
                "ok": ok_proxy,
                "reachable": True,
                "provider": provider,
                "base_url": base_url,
                "status_code": code,
                "latency_ms": 0,
                "error": "" if ok_proxy else f"鉴权或接口错误 HTTP {code}",
            }
        except Exception as exc:
            return {
                "ok": False,
                "reachable": False,
                "provider": provider,
                "base_url": base_url,
                "latency_ms": 0,
                "error": str(exc)[:180],
            }

    if provider == "custom_http":
        tpl = vc.get("custom_http_template") if isinstance(vc.get("custom_http_template"), dict) else {}
        target_url = str(tpl.get("url") or base_url).strip()
        if not target_url:
            return {
                "ok": False,
                "reachable": False,
                "provider": provider,
                "base_url": "",
                "latency_ms": 0,
                "error": "未配置自定义 HTTP TTS URL",
            }
        parsed = urllib.parse.urlparse(target_url)
        ping_url = f"{parsed.scheme}://{parsed.netloc}/"
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(ping_url, headers={"User-Agent": USER_AGENT}, method="GET")
            with urllib.request.urlopen(req, timeout=max(0.5, min(10.0, float(timeout)))) as resp:
                return {
                    "ok": True,
                    "reachable": True,
                    "provider": provider,
                    "base_url": target_url,
                    "status_code": int(getattr(resp, "status", 200)),
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "error": "",
                }
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            exc.close()
            # Many TTS servers return 404/405 on GET / even when healthy
            return {
                "ok": True,
                "reachable": True,
                "provider": provider,
                "base_url": target_url,
                "status_code": code,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": "",
            }
        except Exception as exc:
            return {
                "ok": False,
                "reachable": False,
                "provider": provider,
                "base_url": target_url,
                "latency_ms": 0,
                "error": str(exc)[:180],
            }

    # Default: Local GPT-SoVITS (:9880) — check /tts (api_v2.py) or / (api.py)
    if not base_url:
        return {
            "ok": False,
            "reachable": False,
            "provider": provider,
            "base_url": "",
            "latency_ms": 0,
            "error": "未配置 GPT-SoVITS 地址",
        }
    t0 = time.monotonic()
    detected_mode = ""
    last_err = ""
    for suffix, mode_hint in (("/openapi.json", "v2"), ("/tts", "v2"), ("/", "v1")):
        url = f"{base_url}{suffix}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
            with urllib.request.urlopen(req, timeout=max(0.5, min(8.0, float(timeout)))) as resp:
                status = int(getattr(resp, "status", 200))
                body = resp.read(65536).decode("utf-8", errors="ignore")
                if suffix == "/openapi.json" and "/tts" in body:
                    detected_mode = "v2"
                else:
                    detected_mode = mode_hint
                return {
                    "ok": True,
                    "reachable": True,
                    "provider": provider,
                    "base_url": base_url,
                    "detected_mode": detected_mode,
                    "status_code": status,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "error": "",
                }
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            exc.close()
            # FastAPI/uvicorn returns 400/405/422 on bare GET /tts when server IS alive!
            if code in (400, 405, 422):
                return {
                    "ok": True,
                    "reachable": True,
                    "provider": provider,
                    "base_url": base_url,
                    "detected_mode": mode_hint,
                    "status_code": code,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "error": "",
                }
            if code == 404:
                last_err = f"HTTP 404 ({suffix})"
                continue
            return {
                "ok": True,
                "reachable": True,
                "provider": provider,
                "base_url": base_url,
                "detected_mode": mode_hint,
                "status_code": code,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error": "",
            }
        except Exception as exc:
            last_err = str(exc)[:180]
            break

    return {
        "ok": False,
        "reachable": False,
        "provider": provider,
        "base_url": base_url,
        "detected_mode": detected_mode,
        "latency_ms": 0,
        "error": last_err or "无法连接到语音引擎",
    }


def probe_all_engines(
    store_or_root: TavernStore | Path | str,
    *,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Probe both configured image and voice engines with strict timeouts."""
    cfg = load_ext_config(store_or_root)
    return {
        "ok": True,
        "image": probe_image_engine(cfg, timeout=timeout),
        "voice": probe_voice_engine(cfg, timeout=timeout),
    }
