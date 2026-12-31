"""External Image Engine Socket (ComfyUI + SD Forge / A1111) — v0.5.0 Pillar 5.

100% pure Python 3.10+ stdlib (`urllib`, `threading`, `json`, `base64`). Zero external deps.
- Strictly OFF by default; when disabled or unreachable, AGY-Tavern's existing 11-source
  keyless image search & lightweight API image gen remain completely untouched.
- Supports:
  * Auto-fetching installed `.safetensors` checkpoints (ComfyUI & SD Forge)
  * ComfyUI API workflow placeholder templates (`{{prompt}}`, `{{negative_prompt}}`,
    `{{ckpt_name}}`, `{{width}}`, `{{height}}`, `{{seed}}`) with 2 built-in minimal templates
    (portrait sprite & 16:9 story CG) + custom user-exported API JSON
  * Pure-urllib ComfyUI POST /prompt -> poll GET /history/{prompt_id} -> GET /view
  * SD Forge POST /sdapi/v1/txt2img + base64 PNG decode
  * Neural background removal (SD Forge /sdapi/v1/extra-single-image or ComfyUI RMBG node)
    with graceful fallback (`rembg_fallback: True`, raw PNG returned, NEVER crashes)
  * Non-blocking async background job queue for 6-expression consistent-seed sprite forging,
    single-slot reroll, mid-batch cancel, and 16:9 floor story CG generation.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .auto_sprite import (
    EMOTION_SLOTS,
    _save_sprite_slot_bytes,
    detect_ext_from_bytes,
    list_character_sprites,
)
from .ext_config import (
    DEFAULT_IMAGE_URLS,
    DEFAULT_NEGATIVE_PROMPT,
    USER_AGENT,
    build_auth_headers,
    load_ext_config,
    probe_image_engine,
)
from .models import safe_id_path, slugify

if TYPE_CHECKING:
    from .session import TavernStore


class ExtEngineDisabledError(RuntimeError):
    """Raised when an external engine call is requested while the engine is disabled."""


class ExtImageCancelledError(RuntimeError):
    """Raised when an active image generation job is cancelled."""


MAX_IMAGE_BYTES = 25 * 1024 * 1024

# 6 canonical Galgame expressions forged as a consistent-seed batch
SPRITE_FORGE_SLOTS: tuple[str, ...] = (
    "normal",
    "happy",
    "shy",
    "angry",
    "sad",
    "surprised",
)

EXPRESSION_PROMPTS: dict[str, str] = {
    "normal": "neutral calm expression, gentle gaze, relaxed posture",
    "happy": "happy warm smile, bright sparkling eyes, cheerful expression",
    "shy": "blushing cheeks, shy embarrassed expression, looking slightly away, flustered",
    "angry": "angry furrowed brows, annoyed pout, sharp glare, upset expression",
    "sad": "sad downcast eyes, slight tears, sorrowful fragile expression",
    "surprised": "wide surprised eyes, slight gasp, startled amazed expression",
    "smug": "confident smug grin, playful teasing wink, raised eyebrow",
    "serious": "serious focused expression, stern calm gaze, composed stance",
}

SPRITE_STYLE_SUFFIX = (
    "anime visual novel character sprite, upper body portrait, solo, "
    "clean solid plain white background, crisp lineart, high quality, masterpiece"
)

CG_STYLE_SUFFIX = (
    "anime visual novel event CG, cinematic 16:9 composition, rich lighting, "
    "detailed background atmosphere, high quality, masterpiece"
)

# Built-in minimal ComfyUI API Workflow Template (A): Portrait Sprite (768x1152)
DEFAULT_COMFYUI_PORTRAIT_WORKFLOW: dict[str, Any] = {
    "1": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "{{ckpt_name}}"},
    },
    "2": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "{{prompt}}", "clip": ["1", 1]},
    },
    "3": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "{{negative_prompt}}", "clip": ["1", 1]},
    },
    "4": {
        "class_type": "EmptyLatentImage",
        "inputs": {"width": "{{width}}", "height": "{{height}}", "batch_size": 1},
    },
    "5": {
        "class_type": "KSampler",
        "inputs": {
            "seed": "{{seed}}",
            "steps": 24,
            "cfg": 7.0,
            "sampler_name": "euler_ancestral",
            "scheduler": "normal",
            "denoise": 1.0,
            "model": ["1", 0],
            "positive": ["2", 0],
            "negative": ["3", 0],
            "latent_image": ["4", 0],
        },
    },
    "6": {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
    },
    "7": {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": "agy_sprite", "images": ["6", 0]},
    },
}

# Built-in minimal ComfyUI API Workflow Template (B): 16:9 Story CG (1280x720)
DEFAULT_COMFYUI_CG_WORKFLOW: dict[str, Any] = {
    "1": {
        "class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "{{ckpt_name}}"},
    },
    "2": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "{{prompt}}", "clip": ["1", 1]},
    },
    "3": {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": "{{negative_prompt}}", "clip": ["1", 1]},
    },
    "4": {
        "class_type": "EmptyLatentImage",
        "inputs": {"width": "{{width}}", "height": "{{height}}", "batch_size": 1},
    },
    "5": {
        "class_type": "KSampler",
        "inputs": {
            "seed": "{{seed}}",
            "steps": 28,
            "cfg": 7.0,
            "sampler_name": "euler_ancestral",
            "scheduler": "normal",
            "denoise": 1.0,
            "model": ["1", 0],
            "positive": ["2", 0],
            "negative": ["3", 0],
            "latent_image": ["4", 0],
        },
    },
    "6": {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
    },
    "7": {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": "agy_floor_cg", "images": ["6", 0]},
    },
}

_NUMERIC_PLACEHOLDERS = frozenset({"width", "height", "seed", "steps", "cfg"})
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def get_default_workflow_templates() -> dict[str, dict[str, Any]]:
    """Return deep copies of the 2 built-in ComfyUI minimal workflow templates."""
    return {
        "portrait": copy.deepcopy(DEFAULT_COMFYUI_PORTRAIT_WORKFLOW),
        "cg": copy.deepcopy(DEFAULT_COMFYUI_CG_WORKFLOW),
    }


def fetch_checkpoints(
    cfg_or_store: TavernStore | Path | dict[str, Any],
    *,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Auto-fetch installed `.safetensors` checkpoints from ComfyUI or SD Forge."""
    return probe_image_engine(cfg_or_store, timeout=timeout)


def _substitute_workflow_value(val: Any, variables: dict[str, Any]) -> Any:
    if isinstance(val, dict):
        return {k: _substitute_workflow_value(v, variables) for k, v in val.items()}
    if isinstance(val, list):
        return [_substitute_workflow_value(v, variables) for v in val]
    if isinstance(val, str):
        exact = _PLACEHOLDER_RE.fullmatch(val.strip())
        if exact:
            key = exact.group(1)
            if key in variables:
                v = variables[key]
                if key in _NUMERIC_PLACEHOLDERS and isinstance(v, (int, float)):
                    return v
                return str(v)

        def _repl(m: re.Match[str]) -> str:
            key = m.group(1)
            if key in variables:
                return str(variables[key])
            return m.group(0)

        return _PLACEHOLDER_RE.sub(_repl, val)
    return val


def render_workflow_template(
    template: dict[str, Any] | str,
    variables: dict[str, Any],
) -> dict[str, Any]:
    """Safely render ComfyUI API workflow JSON with `{{placeholder}}` substitution.

    Operates on the parsed JSON tree (never raw string replacement on JSON text) so
    prompts containing quotes, backslashes, or newlines can never corrupt the JSON!
    """
    if isinstance(template, str):
        raw_str = template.strip()
        if not raw_str:
            raise ValueError("工作流 JSON 为空")
        try:
            parsed = json.loads(raw_str)
        except json.JSONDecodeError as exc:
            raise ValueError(f"自定义工作流 JSON 格式无效: {exc}") from exc
    elif isinstance(template, dict):
        parsed = copy.deepcopy(template)
    else:
        raise ValueError("工作流模板必须为 JSON 对象或 JSON 字符串")

    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("工作流模板必须为非空 JSON 对象")

    rendered = _substitute_workflow_value(parsed, variables)
    if not isinstance(rendered, dict):
        raise ValueError("渲染后的工作流不是合法对象")
    return rendered


def _http_json_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {"User-Agent": USER_AGENT})
    if payload is not None and not any(k.lower() == "content-type" for k in req_headers):
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=max(1.0, float(timeout))) as resp:
        raw = resp.read(MAX_IMAGE_BYTES)
        return json.loads(raw.decode("utf-8", errors="replace"))


def _http_bytes_request(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        data=data,
        headers=headers or {"User-Agent": USER_AGENT},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=max(1.0, float(timeout))) as resp:
        raw = resp.read(MAX_IMAGE_BYTES + 1)
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("远端返回图像体积超过 25MB 安全上限")
        ctype = str(resp.headers.get("Content-Type") or "image/png")
        return raw, ctype


def _is_valid_image_bytes(raw: bytes) -> bool:
    if not raw or len(raw) < 32:
        return False
    return (
        raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw.startswith(b"\xff\xd8\xff")
        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
        or raw.startswith((b"GIF87a", b"GIF89a"))
    )


def _decode_b64_image(b64_str: str) -> bytes:
    s = str(b64_str or "").strip()
    if "," in s and s[:40].lower().startswith("data:image/"):
        s = s.split(",", 1)[1]
    raw = base64.b64decode(s)
    if not _is_valid_image_bytes(raw):
        raise ValueError("解码后的内容不是有效图像格式")
    return raw


def _comfyui_interrupt_best_effort(base_url: str, headers: dict[str, str]) -> None:
    try:
        req = urllib.request.Request(f"{base_url}/interrupt", data=b"{}", headers=headers, method="POST")
        urllib.request.urlopen(req, timeout=2.0).close()
    except Exception:
        pass


def _extract_comfyui_first_image_meta(history_entry: dict[str, Any]) -> dict[str, str] | None:
    outputs = history_entry.get("outputs")
    if not isinstance(outputs, dict):
        return None
    # Prefer SaveImage / output-type images over temp previews
    fallback_meta: dict[str, str] | None = None
    for _node_id, node_out in outputs.items():
        if not isinstance(node_out, dict):
            continue
        imgs = node_out.get("images")
        if not isinstance(imgs, list):
            continue
        for img in imgs:
            if not isinstance(img, dict) or not img.get("filename"):
                continue
            meta = {
                "filename": str(img.get("filename") or ""),
                "subfolder": str(img.get("subfolder") or ""),
                "type": str(img.get("type") or "output"),
            }
            if meta["type"] == "output":
                return meta
            if fallback_meta is None:
                fallback_meta = meta
    return fallback_meta


def run_comfyui_prompt(
    img_cfg: dict[str, Any],
    workflow: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
    poll_interval: float = 1.0,
    timeout: float | None = None,
) -> bytes:
    """Execute a ComfyUI API workflow via POST /prompt, poll GET /history/{id}, download GET /view."""
    base_url = str(img_cfg.get("base_url") or DEFAULT_IMAGE_URLS["comfyui"]).rstrip("/")
    headers = build_auth_headers(str(img_cfg.get("api_key") or ""), img_cfg.get("headers"), json_body=True)
    get_headers = build_auth_headers(str(img_cfg.get("api_key") or ""), img_cfg.get("headers"), json_body=False)
    max_wait = float(timeout if timeout is not None else img_cfg.get("timeout_sec") or 120)
    interval = max(0.02, min(5.0, float(poll_interval)))

    if cancel_event and cancel_event.is_set():
        raise ExtImageCancelledError("图像任务已取消")

    client_id = f"agy_{uuid.uuid4().hex[:12]}"
    queued = _http_json_request(
        f"{base_url}/prompt",
        method="POST",
        payload={"prompt": workflow, "client_id": client_id},
        headers=headers,
        timeout=min(30.0, max_wait),
    )
    if not isinstance(queued, dict) or not queued.get("prompt_id"):
        node_errs = queued.get("node_errors") if isinstance(queued, dict) else queued
        raise RuntimeError(f"ComfyUI /prompt 提交失败: {str(node_errs)[:240]}")

    prompt_id = str(queued["prompt_id"]).strip()
    deadline = time.monotonic() + max_wait

    while True:
        if cancel_event and cancel_event.is_set():
            _comfyui_interrupt_best_effort(base_url, headers)
            raise ExtImageCancelledError("图像任务已取消")
        if time.monotonic() >= deadline:
            _comfyui_interrupt_best_effort(base_url, headers)
            raise TimeoutError(f"ComfyUI 出图超时（>{int(max_wait)}s）")

        hist = _http_json_request(
            f"{base_url}/history/{urllib.parse.quote(prompt_id, safe='')}",
            method="GET",
            headers=get_headers,
            timeout=min(15.0, max_wait),
        )
        entry = hist.get(prompt_id) if isinstance(hist, dict) else None
        if isinstance(entry, dict):
            status_obj = entry.get("status") if isinstance(entry.get("status"), dict) else {}
            if str(status_obj.get("status_str") or "").lower() == "error":
                raise RuntimeError(f"ComfyUI 执行出错: {str(status_obj.get('messages') or '')[:240]}")
            img_meta = _extract_comfyui_first_image_meta(entry)
            if img_meta:
                qs = urllib.parse.urlencode(img_meta)
                raw, _ctype = _http_bytes_request(
                    f"{base_url}/view?{qs}",
                    method="GET",
                    headers=get_headers,
                    timeout=min(30.0, max_wait),
                )
                if not _is_valid_image_bytes(raw):
                    raise RuntimeError("ComfyUI /view 返回了非图像数据")
                return raw

        # Sleep in small increments so cancel responds immediately
        if cancel_event:
            if cancel_event.wait(timeout=interval):
                _comfyui_interrupt_best_effort(base_url, headers)
                raise ExtImageCancelledError("图像任务已取消")
        else:
            time.sleep(interval)


def run_sd_forge_txt2img(
    img_cfg: dict[str, Any],
    *,
    prompt: str,
    negative_prompt: str,
    width: int,
    height: int,
    seed: int,
    cancel_event: threading.Event | None = None,
    timeout: float | None = None,
) -> bytes:
    """Execute SD Forge / A1111 POST /sdapi/v1/txt2img and decode base64 PNG."""
    if cancel_event and cancel_event.is_set():
        raise ExtImageCancelledError("图像任务已取消")
    base_url = str(img_cfg.get("base_url") or DEFAULT_IMAGE_URLS["sd_forge"]).rstrip("/")
    headers = build_auth_headers(str(img_cfg.get("api_key") or ""), img_cfg.get("headers"), json_body=True)
    max_wait = float(timeout if timeout is not None else img_cfg.get("timeout_sec") or 120)

    payload: dict[str, Any] = {
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "width": int(width),
        "height": int(height),
        "seed": int(seed),
        "steps": int(img_cfg.get("steps") or 24),
        "cfg_scale": float(img_cfg.get("cfg_scale") or 7.0),
        "sampler_name": str(img_cfg.get("sampler_name") or "Euler a"),
        "batch_size": 1,
        "n_iter": 1,
    }
    ckpt = str(img_cfg.get("checkpoint") or "").strip()
    if ckpt:
        payload["override_settings"] = {"sd_model_checkpoint": ckpt}
        payload["override_settings_restore_afterwards"] = False

    resp = _http_json_request(
        f"{base_url}/sdapi/v1/txt2img",
        method="POST",
        payload=payload,
        headers=headers,
        timeout=max_wait,
    )
    if cancel_event and cancel_event.is_set():
        raise ExtImageCancelledError("图像任务已取消")
    images = resp.get("images") if isinstance(resp, dict) else None
    if not isinstance(images, list) or not images:
        raise RuntimeError("SD Forge /sdapi/v1/txt2img 未返回任何图像")
    return _decode_b64_image(str(images[0]))


def _build_multipart_image_body(filename: str, raw: bytes) -> tuple[bytes, str]:
    boundary = f"----AGYTavernBoundary{uuid.uuid4().hex[:12]}"
    parts = [
        f"--{boundary}\r\n".encode("ascii"),
        f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'.encode("utf-8"),
        b"Content-Type: image/png\r\n\r\n",
        raw,
        f"\r\n--{boundary}\r\n".encode("ascii"),
        b'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n',
        f"--{boundary}--\r\n".encode("ascii"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


_COMFY_RMBG_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("RMBG", "image"),
    ("BRIA_RMBG_Zho", "image"),
    ("ImageRembg", "images"),
    ("RembgByBiRefNet", "image"),
    ("Image Remove Background (rembg)", "image"),
)


def apply_neural_rembg(
    img_cfg: dict[str, Any],
    raw_png: bytes,
    *,
    cancel_event: threading.Event | None = None,
    poll_interval: float = 0.5,
    timeout: float = 35.0,
) -> tuple[bytes, dict[str, Any]]:
    """Apply neural background removal if enabled; gracefully fall back to raw image on any failure.

    NEVER raises on missing extension/node/timeout — returns `(raw_png, {"rembg_applied": False,
    "rembg_fallback": True, "rembg_reason": ...})` so the frontend cutout can seamlessly take over.
    """
    if not bool(img_cfg.get("neural_rembg")):
        return raw_png, {"rembg_applied": False, "rembg_fallback": False, "rembg_reason": "disabled"}

    provider = str(img_cfg.get("provider") or "comfyui").strip().lower()
    base_url = str(img_cfg.get("base_url") or DEFAULT_IMAGE_URLS.get(provider, "")).rstrip("/")
    headers = build_auth_headers(str(img_cfg.get("api_key") or ""), img_cfg.get("headers"), json_body=True)
    get_headers = build_auth_headers(str(img_cfg.get("api_key") or ""), img_cfg.get("headers"), json_body=False)

    if provider == "sd_forge":
        try:
            b64_in = base64.b64encode(raw_png).decode("ascii")
            payload = {
                "image": b64_in,
                "rembg_model": str(img_cfg.get("rembg_model") or "isnet-anime"),
                "rembg_return_mask": False,
                "rembg_alpha_matting": False,
                "resize_mode": 0,
                "upscaling_resize": 1,
            }
            resp = _http_json_request(
                f"{base_url}/sdapi/v1/extra-single-image",
                method="POST",
                payload=payload,
                headers=headers,
                timeout=timeout,
            )
            img_b64 = resp.get("image") if isinstance(resp, dict) else None
            if not img_b64:
                return raw_png, {
                    "rembg_applied": False,
                    "rembg_fallback": True,
                    "rembg_reason": "sd_forge_rembg_empty_response",
                }
            cutout = _decode_b64_image(str(img_b64))
            return cutout, {"rembg_applied": True, "rembg_fallback": False, "rembg_reason": "sd_forge_rembg"}
        except Exception as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            return raw_png, {
                "rembg_applied": False,
                "rembg_fallback": True,
                "rembg_reason": f"sd_forge_rembg_unavailable: {str(exc)[:120]}",
            }

    if provider == "comfyui":
        try:
            chosen_node = ""
            chosen_input = "image"
            for node_name, in_key in _COMFY_RMBG_CANDIDATES:
                try:
                    info = _http_json_request(
                        f"{base_url}/object_info/{urllib.parse.quote(node_name, safe='')}",
                        method="GET",
                        headers=get_headers,
                        timeout=4.0,
                    )
                    if isinstance(info, dict) and node_name in info:
                        chosen_node = node_name
                        chosen_input = in_key
                        break
                except Exception as exc:
                    if isinstance(exc, urllib.error.HTTPError):
                        exc.close()
                    continue
            if not chosen_node:
                return raw_png, {
                    "rembg_applied": False,
                    "rembg_fallback": True,
                    "rembg_reason": "comfyui_rmbg_node_not_installed",
                }

            fname = f"agy_rembg_in_{uuid.uuid4().hex[:8]}.png"
            mp_body, mp_ctype = _build_multipart_image_body(fname, raw_png)
            up_headers = dict(get_headers)
            up_headers["Content-Type"] = mp_ctype
            up_raw, _ = _http_bytes_request(
                f"{base_url}/upload/image",
                method="POST",
                data=mp_body,
                headers=up_headers,
                timeout=15.0,
            )
            up_json = json.loads(up_raw.decode("utf-8", errors="replace"))
            uploaded_name = str(up_json.get("name") or fname)
            rmbg_workflow: dict[str, Any] = {
                "1": {"class_type": "LoadImage", "inputs": {"image": uploaded_name}},
                "2": {"class_type": chosen_node, "inputs": {chosen_input: ["1", 0]}},
                "3": {"class_type": "SaveImage", "inputs": {"filename_prefix": "agy_rembg", "images": ["2", 0]}},
            }
            cutout = run_comfyui_prompt(
                img_cfg,
                rmbg_workflow,
                cancel_event=cancel_event,
                poll_interval=poll_interval,
                timeout=timeout,
            )
            return cutout, {"rembg_applied": True, "rembg_fallback": False, "rembg_reason": f"comfyui:{chosen_node}"}
        except ExtImageCancelledError:
            raise
        except Exception as exc:
            return raw_png, {
                "rembg_applied": False,
                "rembg_fallback": True,
                "rembg_reason": f"comfyui_rmbg_unavailable: {str(exc)[:120]}",
            }

    return raw_png, {"rembg_applied": False, "rembg_fallback": True, "rembg_reason": "unsupported_provider"}


def generate_single_image(
    store_or_root: TavernStore | Path | str,
    *,
    mode: str = "sprite",
    prompt: str,
    negative_prompt: str = "",
    width: int | None = None,
    height: int | None = None,
    seed: int | None = None,
    apply_rembg: bool | None = None,
    cfg_override: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """Generate a single image using the configured external engine (ComfyUI or SD Forge)."""
    cfg = cfg_override if isinstance(cfg_override, dict) else load_ext_config(store_or_root)
    img_cfg = dict(cfg.get("image") if "image" in cfg else cfg)
    if not bool(img_cfg.get("enabled")):
        raise ExtEngineDisabledError("外部图像引擎未启用（默认关闭），将继续使用内置搜图/轻量化生图")

    provider = str(img_cfg.get("provider") or "comfyui").strip().lower()
    is_cg = str(mode or "sprite").strip().lower() == "cg"
    w = int(width or (1280 if is_cg else 768))
    h = int(height or (720 if is_cg else 1152))
    actual_seed = int(seed) if seed is not None and int(seed) >= 0 else random.randint(1, 2_147_483_647)
    neg = str(negative_prompt or img_cfg.get("negative_prompt") or DEFAULT_NEGATIVE_PROMPT).strip()
    ckpt = str(img_cfg.get("checkpoint") or "").strip()

    if provider == "comfyui":
        custom_str = (
            str(img_cfg.get("custom_cg_workflow_json") or "").strip()
            if is_cg
            else str(img_cfg.get("custom_workflow_json") or "").strip()
        )
        # Allow a single custom_workflow_json to serve both modes if custom_cg_workflow_json isn't set
        if not custom_str and is_cg:
            custom_str = str(img_cfg.get("custom_workflow_json") or "").strip()
        template: dict[str, Any] | str = (
            custom_str
            if custom_str
            else (DEFAULT_COMFYUI_CG_WORKFLOW if is_cg else DEFAULT_COMFYUI_PORTRAIT_WORKFLOW)
        )
        variables = {
            "prompt": prompt,
            "negative_prompt": neg,
            "ckpt_name": ckpt or "model.safetensors",
            "width": w,
            "height": h,
            "seed": actual_seed,
            "steps": int(img_cfg.get("steps") or (28 if is_cg else 24)),
            "cfg": float(img_cfg.get("cfg_scale") or 7.0),
        }
        workflow = render_workflow_template(template, variables)
        raw = run_comfyui_prompt(
            img_cfg,
            workflow,
            cancel_event=cancel_event,
            poll_interval=poll_interval,
        )
    elif provider == "sd_forge":
        raw = run_sd_forge_txt2img(
            img_cfg,
            prompt=prompt,
            negative_prompt=neg,
            width=w,
            height=h,
            seed=actual_seed,
            cancel_event=cancel_event,
        )
    else:
        raise ValueError(f"不支持的外部图像引擎: {provider}")

    want_rembg = (not is_cg) if apply_rembg is None else bool(apply_rembg)
    if want_rembg and bool(img_cfg.get("neural_rembg")):
        final_bytes, rembg_meta = apply_neural_rembg(
            img_cfg,
            raw,
            cancel_event=cancel_event,
            poll_interval=min(0.5, poll_interval),
        )
    else:
        final_bytes = raw
        rembg_meta = {"rembg_applied": False, "rembg_fallback": False, "rembg_reason": "skipped"}

    return {
        "bytes": final_bytes,
        "seed": actual_seed,
        "width": w,
        "height": h,
        "provider": provider,
        "checkpoint": ckpt,
        **rembg_meta,
    }


def _root_of(store_or_root: TavernStore | Path | str) -> Path:
    if hasattr(store_or_root, "root"):
        return Path(getattr(store_or_root, "root"))
    return Path(store_or_root)


def _avatars_dir_of(store_or_root: TavernStore | Path | str) -> Path:
    if hasattr(store_or_root, "avatars_dir"):
        return Path(getattr(store_or_root, "avatars_dir"))
    return _root_of(store_or_root) / "data" / "avatars"


def cg_dir_for(store_or_root: TavernStore | Path | str) -> Path:
    d = _root_of(store_or_root) / "data" / "cg"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cg_index_path(store_or_root: TavernStore | Path | str) -> Path:
    return cg_dir_for(store_or_root) / "index.json"


_CG_INDEX_LOCK = threading.Lock()


def _load_cg_index(store_or_root: TavernStore | Path | str) -> dict[str, Any]:
    p = _cg_index_path(store_or_root)
    if not p.is_file():
        return {"version": 1, "items": []}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
            return obj
    except Exception:
        pass
    return {"version": 1, "items": []}


def _save_cg_index_record(store_or_root: TavernStore | Path | str, record: dict[str, Any]) -> None:
    with _CG_INDEX_LOCK:
        idx = _load_cg_index(store_or_root)
        items: list[dict[str, Any]] = [
            it for it in idx.get("items", [])
            if isinstance(it, dict)
            and not (
                it.get("session_id") == record.get("session_id")
                and str(it.get("floor")) == str(record.get("floor"))
                and it.get("filename") == record.get("filename")
            )
        ]
        items.insert(0, record)
        idx["items"] = items[:500]
        p = _cg_index_path(store_or_root)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)


def list_floor_cgs(
    store_or_root: TavernStore | Path | str,
    *,
    session_id: str = "",
) -> list[dict[str, Any]]:
    """List saved 16:9 floor story CG records (optionally filtered by session_id)."""
    idx = _load_cg_index(store_or_root)
    cdir = cg_dir_for(store_or_root)
    out: list[dict[str, Any]] = []
    sid_filter = str(session_id or "").strip()
    for it in idx.get("items", []):
        if not isinstance(it, dict):
            continue
        if sid_filter and str(it.get("session_id") or "") != sid_filter:
            continue
        fname = str(it.get("filename") or "")
        if fname and (cdir / fname).is_file():
            out.append(it)
    return out


def delete_floor_cg(
    store_or_root: TavernStore | Path | str,
    *,
    cg_id: str = "",
    filename: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    """Delete a saved 16:9 floor story CG record and remove its local image file."""
    want_id = str(cg_id or "").strip()
    want_fname = str(filename or "").strip()
    want_sid = str(session_id or "").strip()
    if not want_id and not want_fname:
        return {"ok": False, "error": "请提供要删除的 CG id 或文件名"}

    removed: list[dict[str, Any]] = []
    remaining_fnames: set[str] = set()
    with _CG_INDEX_LOCK:
        idx = _load_cg_index(store_or_root)
        kept: list[dict[str, Any]] = []
        for it in idx.get("items", []):
            if not isinstance(it, dict):
                continue
            item_sid = str(it.get("session_id") or "").strip()
            if want_sid and item_sid != want_sid:
                kept.append(it)
                continue
            hit_id = bool(want_id and str(it.get("id") or "") == want_id)
            hit_fn = bool(want_fname and str(it.get("filename") or "") == want_fname)
            if want_id and want_fname:
                matched = hit_id and hit_fn
            else:
                matched = hit_id or hit_fn
            if matched:
                removed.append(it)
            else:
                kept.append(it)
        remaining_fnames = {str(it.get("filename") or "").strip() for it in kept if it.get("filename")}
        if removed:
            idx["items"] = kept
            p = _cg_index_path(store_or_root)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)

    deleted_files = 0
    fnames_to_unlink = {str(it.get("filename") or "").strip() for it in removed if it.get("filename")}
    if not removed and not want_sid and not want_id and want_fname and want_fname not in remaining_fnames:
        fnames_to_unlink.add(want_fname)
    for fn in fnames_to_unlink:
        if fn in remaining_fnames:
            continue
        target = resolve_cg_file(store_or_root, fn)
        if target is not None:
            try:
                target.unlink(missing_ok=True)
                deleted_files += 1
            except OSError:
                pass

    if not removed and deleted_files == 0:
        return {"ok": False, "error": "未找到对应的剧情 CG 记录"}
    return {
        "ok": True,
        "deleted": len(removed),
        "deleted_files": deleted_files,
        "id": want_id,
        "filename": want_fname or (removed[0].get("filename") if removed else ""),
    }


def resolve_cg_file(store_or_root: TavernStore | Path | str, filename: str) -> Path | None:
    """Safely resolve a CG file inside `data/cg/` (strictly rejects traversal)."""
    clean = str(filename or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,160}\.(?:png|webp|jpg|jpeg|gif)", clean, re.IGNORECASE):
        return None
    root = cg_dir_for(store_or_root).resolve()
    target = (root / clean).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target if target.is_file() else None


def save_floor_cg_bytes(
    store_or_root: TavernStore | Path | str,
    *,
    session_id: str,
    floor: int | str,
    raw: bytes,
    prompt: str = "",
    seed: int = 0,
    width: int = 1280,
    height: int = 720,
    provider: str = "",
    checkpoint: str = "",
) -> dict[str, Any]:
    """Save generated 16:9 story CG under `data/cg/` and record floor binding metadata."""
    ext = detect_ext_from_bytes(raw, fallback=".png")
    sid_clean = slugify(str(session_id or "global"))[:32] or "global"
    try:
        floor_int = max(0, int(floor)) if floor is not None and not isinstance(floor, bool) else 0
    except (TypeError, ValueError):
        floor_int = 0
    floor_str = str(floor_int)
    short_hash = hashlib.sha1(f"{sid_clean}:{floor_str}:{seed}:{time.time_ns()}".encode("utf-8")).hexdigest()[:8]
    fname = f"cg_{sid_clean}_f{floor_str}_{short_hash}{ext}"
    cdir = cg_dir_for(store_or_root)
    dest = cdir / fname
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dest)
    ver = dest.stat().st_mtime_ns // 1_000_000
    record = {
        "id": f"{sid_clean}_f{floor_str}_{short_hash}",
        "session_id": str(session_id or ""),
        "floor": floor_int,
        "filename": fname,
        "url": f"/api/ext/cg/{urllib.parse.quote(fname)}?v={ver}",
        "prompt": str(prompt or "")[:1200],
        "seed": int(seed),
        "width": int(width),
        "height": int(height),
        "provider": str(provider or ""),
        "checkpoint": str(checkpoint or ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_cg_index_record(store_or_root, record)
    return record


# ── Asynchronous Background Job Queue (Never Blocks Web UI) ──────────────────

_JOBS_LOCK = threading.RLock()
_IMAGE_JOBS: dict[str, dict[str, Any]] = {}
_IMAGE_JOB_CANCEL: dict[str, threading.Event] = {}
_MAX_RETAINED_JOBS = 60


def _prune_old_jobs_locked() -> None:
    if len(_IMAGE_JOBS) <= _MAX_RETAINED_JOBS:
        return
    finished = [
        (jid, float(job.get("updated_ts") or 0.0))
        for jid, job in _IMAGE_JOBS.items()
        if job.get("status") not in ("queued", "running")
    ]
    finished.sort(key=lambda x: x[1])
    for jid, _ in finished[: max(0, len(_IMAGE_JOBS) - _MAX_RETAINED_JOBS)]:
        _IMAGE_JOBS.pop(jid, None)
        _IMAGE_JOB_CANCEL.pop(jid, None)


def _snapshot_job_locked(job_id: str) -> dict[str, Any] | None:
    job = _IMAGE_JOBS.get(job_id)
    if not job:
        return None
    return copy.deepcopy(job)


def get_image_job_status(job_id: str) -> dict[str, Any]:
    """Return a snapshot of an async image forging/CG job."""
    with _JOBS_LOCK:
        snap = _snapshot_job_locked(str(job_id or "").strip())
    if not snap:
        return {"ok": False, "error": "任务不存在或已过期", "job_id": str(job_id or "")}
    return {"ok": True, **snap}


def list_image_jobs(limit: int = 20) -> list[dict[str, Any]]:
    """List recent async image jobs newest-first."""
    with _JOBS_LOCK:
        jobs = [copy.deepcopy(j) for j in _IMAGE_JOBS.values()]
    jobs.sort(key=lambda x: float(x.get("created_ts") or 0.0), reverse=True)
    return jobs[: max(1, min(100, int(limit)))]


def cancel_image_job(job_id: str) -> dict[str, Any]:
    """Request cancellation of a running/queued image job (interrupts active ComfyUI poll too)."""
    jid = str(job_id or "").strip()
    with _JOBS_LOCK:
        job = _IMAGE_JOBS.get(jid)
        ev = _IMAGE_JOB_CANCEL.get(jid)
        if not job:
            return {"ok": False, "error": "任务不存在", "job_id": jid}
        if ev:
            ev.set()
        if job.get("status") in ("queued", "running"):
            job["cancel_requested"] = True
            job["updated_ts"] = time.time()
        snap = copy.deepcopy(job)
    return {"ok": True, **snap}


def _build_sprite_slot_prompt(character_prompt: str, slot: str) -> str:
    base = str(character_prompt or "").strip().rstrip(",，")
    expr = EXPRESSION_PROMPTS.get(slot, EXPRESSION_PROMPTS["normal"])
    parts = [p for p in (base, expr, SPRITE_STYLE_SUFFIX) if p]
    return ", ".join(parts)


def start_sprite_forge_job(
    store_or_root: TavernStore | Path | str,
    *,
    avatar_key: str,
    character_prompt: str,
    slots: list[str] | tuple[str, ...] | None = None,
    base_seed: int | None = None,
    negative_prompt: str = "",
    width: int = 768,
    height: int = 1152,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """Launch a non-blocking 6-expression (or custom subset) sprite forging job."""
    clean_key = str(avatar_key or "").strip()
    if not clean_key:
        raise ValueError("缺少角色标识 avatar_key")
    avatars_dir = _avatars_dir_of(store_or_root)
    # Validate avatar_key against path traversal right away
    safe_id_path(avatars_dir, clean_key, ".png")

    cfg = load_ext_config(store_or_root)
    if not bool(cfg.get("image", {}).get("enabled")):
        raise ExtEngineDisabledError("外部图像引擎未启用（默认关闭），请先在扩展中心开启并测试连接")

    chosen_slots: list[str] = []
    raw_slots = list(slots) if slots else list(SPRITE_FORGE_SLOTS)
    for s in raw_slots:
        cs = str(s or "").strip().lower()
        if cs in EMOTION_SLOTS and cs not in chosen_slots:
            chosen_slots.append(cs)
    if not chosen_slots:
        chosen_slots = list(SPRITE_FORGE_SLOTS)

    actual_seed = int(base_seed) if base_seed is not None and int(base_seed) >= 0 else random.randint(1, 2_147_483_647)
    job_id = f"sprite_{uuid.uuid4().hex[:12]}"
    cancel_ev = threading.Event()
    now = time.time()

    slot_states = {
        s: {
            "slot": s,
            "status": "pending",
            "url": "",
            "seed": actual_seed,
            "rembg_applied": False,
            "rembg_fallback": False,
            "error": "",
        }
        for s in chosen_slots
    }

    job_record: dict[str, Any] = {
        "job_id": job_id,
        "kind": "sprite_forge",
        "avatar_key": clean_key,
        "character_prompt": str(character_prompt or "").strip(),
        "base_seed": actual_seed,
        "provider": str(cfg["image"].get("provider") or "comfyui"),
        "checkpoint": str(cfg["image"].get("checkpoint") or ""),
        "status": "running",
        "cancel_requested": False,
        "total": len(chosen_slots),
        "done": 0,
        "succeeded": 0,
        "failed": 0,
        "percent": 0,
        "current_slot": chosen_slots[0],
        "rembg_fallback": False,
        "slots": slot_states,
        "error": "",
        "created_ts": now,
        "updated_ts": now,
    }

    with _JOBS_LOCK:
        _prune_old_jobs_locked()
        _IMAGE_JOBS[job_id] = job_record
        _IMAGE_JOB_CANCEL[job_id] = cancel_ev

    def _worker() -> None:
        any_rembg_fallback = False
        succeeded = 0
        failed = 0
        completed = 0
        try:
            for slot in chosen_slots:
                if cancel_ev.is_set():
                    with _JOBS_LOCK:
                        job_record["slots"][slot]["status"] = "cancelled"
                    continue

                with _JOBS_LOCK:
                    job_record["current_slot"] = slot
                    job_record["slots"][slot]["status"] = "running"
                    job_record["updated_ts"] = time.time()

                slot_prompt = _build_sprite_slot_prompt(character_prompt, slot)
                try:
                    res = generate_single_image(
                        store_or_root,
                        mode="sprite",
                        prompt=slot_prompt,
                        negative_prompt=negative_prompt,
                        width=width,
                        height=height,
                        seed=actual_seed,
                        apply_rembg=True,
                        cfg_override=cfg,
                        cancel_event=cancel_ev,
                        poll_interval=poll_interval,
                    )
                    dest = _save_sprite_slot_bytes(avatars_dir, clean_key, slot, res["bytes"], fallback_ext=".png")
                    ver = dest.stat().st_mtime_ns // 1_000_000
                    url = f"/api/avatars/{clean_key}/sprites/{dest.name}?v={ver}"
                    succeeded += 1
                    completed += 1
                    if res.get("rembg_fallback"):
                        any_rembg_fallback = True
                    with _JOBS_LOCK:
                        job_record["slots"][slot].update({
                            "status": "done",
                            "url": url,
                            "seed": res["seed"],
                            "rembg_applied": bool(res.get("rembg_applied")),
                            "rembg_fallback": bool(res.get("rembg_fallback")),
                            "rembg_reason": str(res.get("rembg_reason") or ""),
                            "error": "",
                        })
                except ExtImageCancelledError:
                    with _JOBS_LOCK:
                        job_record["slots"][slot]["status"] = "cancelled"
                    break
                except Exception as exc:
                    failed += 1
                    completed += 1
                    with _JOBS_LOCK:
                        job_record["slots"][slot].update({
                            "status": "error",
                            "error": str(exc)[:220],
                        })

                with _JOBS_LOCK:
                    job_record["done"] = completed
                    job_record["succeeded"] = succeeded
                    job_record["failed"] = failed
                    job_record["rembg_fallback"] = any_rembg_fallback
                    job_record["percent"] = int(round((completed / max(1, len(chosen_slots))) * 100))
                    job_record["updated_ts"] = time.time()

            # Mark any remaining pending slots as cancelled if aborted
            with _JOBS_LOCK:
                if cancel_ev.is_set():
                    for st in job_record["slots"].values():
                        if st["status"] in ("pending", "running"):
                            st["status"] = "cancelled"
                    job_record["status"] = "cancelled"
                elif succeeded == 0 and failed > 0:
                    job_record["status"] = "error"
                    job_record["error"] = "所有表情槽位均生成失败"
                else:
                    job_record["status"] = "done"
                job_record["current_slot"] = ""
                job_record["sprite_manifest"] = list_character_sprites(avatars_dir, clean_key)
                job_record["updated_ts"] = time.time()
        except Exception as exc:
            with _JOBS_LOCK:
                job_record["status"] = "error"
                job_record["error"] = str(exc)[:240]
                job_record["updated_ts"] = time.time()

    t = threading.Thread(target=_worker, name=f"agy-{job_id}", daemon=True)
    t.start()
    return get_image_job_status(job_id)


def start_sprite_slot_reroll(
    store_or_root: TavernStore | Path | str,
    *,
    avatar_key: str,
    slot: str,
    character_prompt: str,
    seed: int | None = None,
    negative_prompt: str = "",
    width: int = 768,
    height: int = 1152,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """Reroll a single emotion slot (uses a fresh random seed unless explicitly supplied)."""
    cs = str(slot or "normal").strip().lower()
    if cs not in EMOTION_SLOTS:
        raise ValueError(f"无效的表情槽位: {slot}")
    return start_sprite_forge_job(
        store_or_root,
        avatar_key=avatar_key,
        character_prompt=character_prompt,
        slots=[cs],
        base_seed=seed,
        negative_prompt=negative_prompt,
        width=width,
        height=height,
        poll_interval=poll_interval,
    )


def start_floor_cg_job(
    store_or_root: TavernStore | Path | str,
    *,
    session_id: str,
    floor: int | str,
    scene_prompt: str,
    negative_prompt: str = "",
    width: int = 1280,
    height: int = 720,
    seed: int | None = None,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    """Launch an async 16:9 floor story CG generation job saved under `data/cg/`."""
    cfg = load_ext_config(store_or_root)
    if not bool(cfg.get("image", {}).get("enabled")):
        raise ExtEngineDisabledError("外部图像引擎未启用（默认关闭），请先在扩展中心开启并测试连接")

    actual_seed = int(seed) if seed is not None and int(seed) >= 0 else random.randint(1, 2_147_483_647)
    job_id = f"cg_{uuid.uuid4().hex[:12]}"
    cancel_ev = threading.Event()
    now = time.time()

    full_prompt = ", ".join(p for p in (str(scene_prompt or "").strip().rstrip(",，"), CG_STYLE_SUFFIX) if p)

    try:
        norm_floor = max(0, int(floor)) if floor is not None and not isinstance(floor, bool) else 1
    except (TypeError, ValueError):
        norm_floor = 1

    job_record: dict[str, Any] = {
        "job_id": job_id,
        "kind": "floor_cg",
        "session_id": str(session_id or ""),
        "floor": norm_floor,
        "prompt": str(scene_prompt or "").strip(),
        "seed": actual_seed,
        "width": int(width or 1280),
        "height": int(height or 720),
        "provider": str(cfg["image"].get("provider") or "comfyui"),
        "checkpoint": str(cfg["image"].get("checkpoint") or ""),
        "status": "running",
        "cancel_requested": False,
        "total": 1,
        "done": 0,
        "percent": 0,
        "result": None,
        "error": "",
        "created_ts": now,
        "updated_ts": now,
    }

    with _JOBS_LOCK:
        _prune_old_jobs_locked()
        _IMAGE_JOBS[job_id] = job_record
        _IMAGE_JOB_CANCEL[job_id] = cancel_ev

    def _worker() -> None:
        try:
            res = generate_single_image(
                store_or_root,
                mode="cg",
                prompt=full_prompt,
                negative_prompt=negative_prompt,
                width=int(width or 1280),
                height=int(height or 720),
                seed=actual_seed,
                apply_rembg=False,
                cfg_override=cfg,
                cancel_event=cancel_ev,
                poll_interval=poll_interval,
            )
            cg_rec = save_floor_cg_bytes(
                store_or_root,
                session_id=str(session_id or ""),
                floor=norm_floor,
                raw=res["bytes"],
                prompt=str(scene_prompt or "").strip(),
                seed=res["seed"],
                width=res["width"],
                height=res["height"],
                provider=res["provider"],
                checkpoint=res["checkpoint"],
            )
            with _JOBS_LOCK:
                job_record["done"] = 1
                job_record["percent"] = 100
                job_record["status"] = "done"
                job_record["result"] = cg_rec
                job_record["updated_ts"] = time.time()
        except ExtImageCancelledError:
            with _JOBS_LOCK:
                job_record["status"] = "cancelled"
                job_record["updated_ts"] = time.time()
        except Exception as exc:
            with _JOBS_LOCK:
                job_record["status"] = "error"
                job_record["error"] = str(exc)[:240]
                job_record["updated_ts"] = time.time()

    t = threading.Thread(target=_worker, name=f"agy-{job_id}", daemon=True)
    t.start()
    return get_image_job_status(job_id)
