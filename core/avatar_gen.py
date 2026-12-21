"""Universal Character / Entity / Persona Avatar Upload & Multi-Provider AI Avatar Generator.

100% pure Python stdlib (urllib.request, json, base64, hashlib, os, uuid).
Supports:
- Local avatar upload (PNG) for Character Cards, Codex Entities (NPC/Companion/Offspring), and Player Personas.
- AI Avatar generation via OpenAI-compatible (/images/generations), Gemini Native Image
  (:generateContent responseModalities=["IMAGE"]), and Gemini Imagen (:predict).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .llm_api import LLMApiManager, _SafeRedirectHandler, mask_api_key
from .models import PNG_SIGNATURE, safe_id_path, slugify

if TYPE_CHECKING:
    from .session import TavernStore
from .win_subproc import hidden_subprocess_kwargs

MAX_AVATAR_BYTES = 8 * 1024 * 1024
MAX_GENERATED_DOWNLOAD_BYTES = 15 * 1024 * 1024

DEFAULT_IMAGE_API_CONFIG: dict[str, Any] = {
    "provider": "openai_compat",
    "base_url": "https://api.siliconflow.cn/v1",
    "api_key": "",
    "model": "Kwai-Kolors/Kolors",
    "size": "1024x1024",
    "use_active_profile": False,
}

AVATAR_STYLE_PRESETS: dict[str, str] = {
    "anime": "high quality anime character portrait illustration, crisp cel shading, expressive eyes, clean background, head and shoulders avatar composition, no text, no watermark",
    "painterly": "refined semi-realistic painterly fantasy character portrait, luminous lighting, rich brushstroke detail, atmospheric bokeh background, centered bust portrait, no text, no watermark",
    "watercolor": "delicate Japanese watercolor and colored pencil anime portrait, soft dreamy palette, translucent washes, gentle rim light, centered bust avatar, no text, no watermark",
    "cyber": "sleek sci-fi tactical anime operator portrait, Arknights-inspired sharp aesthetic, cool rim lighting, clean minimalist backdrop, bust avatar framing, no text, no watermark",
    "cinematic": "cinematic realistic portrait photography, shallow depth of field, natural dramatic lighting, detailed facial features, centered head and shoulders framing, no text, no watermark",
}


def detect_image_mime(raw: bytes) -> str | None:
    if not raw or len(raw) < 12:
        return None
    if raw.startswith(PNG_SIGNATURE):
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def entity_avatar_key(session_id: str, entity_id: str) -> str:
    digest = hashlib.sha1(f"{session_id}:{entity_id}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"ent_{digest}"


def persona_avatar_key(persona_id: str) -> str:
    safe_id_path(Path("."), persona_id, ".json")
    return f"persona_{persona_id}"


def avatar_url_if_exists(avatars_dir: Path, avatar_key: str) -> str | None:
    if not avatar_key:
        return None
    for ext in (".png", ".webp", ".jpg", ".gif"):
        try:
            p = safe_id_path(avatars_dir, avatar_key, ext)
        except ValueError:
            return None
        if p.exists() and p.is_file():
            try:
                ver = p.stat().st_mtime_ns // 1_000_000
            except OSError:
                ver = 1
            return f"/api/avatars/{p.name}?v={ver}"
    return None


_AVATAR_ALL_EXTS = (".png", ".webp", ".jpg", ".jpeg", ".gif")


def _cleanup_avatar_exts(avatars_dir: Path, av_key: str, *, keep_ext: str | None = None) -> None:
    """Remove all (or non-kept) avatar image extensions for a key to prevent ghost avatars."""
    for ext in _AVATAR_ALL_EXTS:
        if keep_ext and ext == keep_ext:
            continue
        try:
            safe_id_path(avatars_dir, av_key, ext).unlink(missing_ok=True)
        except Exception:
            pass


def save_target_avatar(
    store: TavernStore,
    target_type: str,
    target_id: str,
    png_bytes: bytes,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Validate and save a PNG avatar for a character card, codex entity, or player persona."""
    ttype = str(target_type or "").strip().lower()
    tid = str(target_id or "").strip()
    if ttype not in ("character", "entity", "persona"):
        raise ValueError(f"不支持的头像目标类型: {target_type!r}")
    if not tid:
        raise ValueError("缺少目标 ID")
    if not png_bytes or len(png_bytes) > MAX_AVATAR_BYTES:
        raise ValueError("头像文件为空或超过 8 MB 上限")
    if not png_bytes.startswith(PNG_SIGNATURE):
        raise ValueError("保存头像仅支持有效的 PNG 图片数据")

    with store._store_lock():
        if ttype == "character":
            card = store.get_character(tid)
            av_key = card["id"]
            dest = safe_id_path(store.avatars_dir, av_key, ".png")
            _atomic_write_bytes(dest, png_bytes)
            _cleanup_avatar_exts(store.avatars_dir, av_key, keep_ext=".png")
        elif ttype == "persona":
            persona = store.get_persona(tid)
            av_key = persona_avatar_key(persona["id"])
            dest = safe_id_path(store.avatars_dir, av_key, ".png")
            _atomic_write_bytes(dest, png_bytes)
            _cleanup_avatar_exts(store.avatars_dir, av_key, keep_ext=".png")
        else:
            sess = store.get_session(session_id=session_id)
            ents = sess.get("entities") or {}
            if tid not in ents:
                raise ValueError(f"当前剧场图鉴中不存在该人物: {tid}")
            av_key = str(ents[tid].get("avatar_key") or "").strip() or entity_avatar_key(sess["id"], tid)
            dest = safe_id_path(store.avatars_dir, av_key, ".png")
            _atomic_write_bytes(dest, png_bytes)
            _cleanup_avatar_exts(store.avatars_dir, av_key, keep_ext=".png")
            ents[tid]["avatar_key"] = av_key
            ents[tid].pop("avatar_cleared", None)
            # If entity was already promoted to a character card, sync avatar to that card too
            prom_cid = str(ents[tid].get("promoted_card_id") or "").strip()
            if prom_cid:
                try:
                    c_dest = safe_id_path(store.avatars_dir, prom_cid, ".png")
                    _atomic_write_bytes(c_dest, png_bytes)
                    _cleanup_avatar_exts(store.avatars_dir, prom_cid, keep_ext=".png")
                except Exception:
                    pass
            try:
                head = store.current_head(sess)
                head.pop("codex_ref", None)
                head["codex_snapshot"] = store._make_codex_snapshot(sess)
            except Exception:
                pass
            store.save_session(sess)

    url = avatar_url_if_exists(store.avatars_dir, av_key) or f"/api/avatars/{av_key}.png"
    return {"avatar_key": av_key, "avatar_url": url}


def _convert_image_to_square_png_windows(src_path: Path, size: int = 512) -> bytes | None:
    """Best-effort pure-Windows (System.Drawing) upper-center square PNG converter with zero pip deps."""
    if os.name != "nt":
        return None
    ps_script = (
        "Add-Type -AssemblyName System.Drawing; "
        "$src = [System.Drawing.Image]::FromFile($env:AGY_SRC_IMG); "
        "try { "
        "  $sw = $src.Width; $sh = $src.Height; $side = [Math]::Min($sw, $sh); "
        "  $sx = [int][Math]::Max(0, ($sw - $side) / 2); "
        "  $sy = [int][Math]::Max(0, ($sh - $side) * 0.25); "
        f"  $bmp = New-Object System.Drawing.Bitmap({int(size)}, {int(size)}); "
        "  try { "
        "    $g = [System.Drawing.Graphics]::FromImage($bmp); "
        "    try { "
        "      $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
        "      $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality; "
        f"      $dstRect = New-Object System.Drawing.Rectangle(0, 0, {int(size)}, {int(size)}); "
        "      $srcRect = New-Object System.Drawing.Rectangle($sx, $sy, $side, $side); "
        "      $g.DrawImage($src, $dstRect, $srcRect, [System.Drawing.GraphicsUnit]::Pixel); "
        "    } finally { $g.Dispose(); } "
        "    $bmp.Save($env:AGY_DST_PNG, [System.Drawing.Imaging.ImageFormat]::Png); "
        "  } finally { $bmp.Dispose(); } "
        "} finally { $src.Dispose(); }"
    )
    fd, tmp_name = tempfile.mkstemp(suffix=".png", prefix="agy_av_")
    os.close(fd)
    tmp_out = Path(tmp_name)
    try:
        env = dict(os.environ)
        env["AGY_SRC_IMG"] = str(src_path.resolve())
        env["AGY_DST_PNG"] = str(tmp_out.resolve())
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            env=env,
            capture_output=True,
            timeout=20,
            check=False,
            **hidden_subprocess_kwargs(),
        )
        if proc.returncode == 0 and tmp_out.exists():
            data = tmp_out.read_bytes()
            if data.startswith(PNG_SIGNATURE):
                return data
    except Exception:
        return None
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass
    return None


def save_avatar_from_file(
    store: TavernStore,
    target_type: str,
    target_id: str,
    file_path: str | Path,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Load an image file (PNG directly, or auto-crop JPG/BMP to 512x512 PNG on Windows) and bind as avatar."""
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        raise ValueError(f"图片文件不存在: {p}")
    raw = p.read_bytes()
    if not raw or len(raw) > MAX_GENERATED_DOWNLOAD_BYTES:
        raise ValueError("图片文件为空或超过 15 MB 上限")

    png_bytes: bytes | None = None
    if os.name == "nt":
        # Prefer clean 512x512 upper-center square PNG crop on Windows (also converts JPG/BMP seamlessly)
        png_bytes = _convert_image_to_square_png_windows(p, size=512)
    if png_bytes is None:
        if raw.startswith(PNG_SIGNATURE):
            png_bytes = raw
        else:
            raise ValueError("仅支持 PNG 图片（非 Windows 环境请先将 JPG/WebP 转为 PNG）")

    return save_target_avatar(
        store,
        target_type=target_type,
        target_id=target_id,
        png_bytes=png_bytes,
        session_id=session_id,
    )


def delete_target_avatar(
    store: TavernStore,
    target_type: str,
    target_id: str,
    session_id: str | None = None,
) -> bool:
    """Remove custom avatar (all supported image extensions) for character, codex entity, or persona."""
    ttype = str(target_type or "").strip().lower()
    tid = str(target_id or "").strip()
    with store._store_lock():
        if ttype == "character":
            safe_id_path(store.avatars_dir, tid, ".png")
            _cleanup_avatar_exts(store.avatars_dir, tid)
            return True
        if ttype == "persona":
            pkey = persona_avatar_key(tid)
            safe_id_path(store.avatars_dir, pkey, ".png")
            _cleanup_avatar_exts(store.avatars_dir, pkey)
            return True
        if ttype == "entity":
            sess = store.get_session(session_id=session_id)
            ents = sess.get("entities") or {}
            if tid in ents:
                av_key = str(ents[tid].pop("avatar_key", "") or "").strip()
                ents[tid].pop("avatar", None)
                ents[tid]["avatar_cleared"] = True
                keys_to_unlink = {k for k in (av_key, entity_avatar_key(sess["id"], tid)) if k}
                for k in keys_to_unlink:
                    _cleanup_avatar_exts(store.avatars_dir, k)
                try:
                    head = store.current_head(sess)
                    head.pop("codex_ref", None)
                    head["codex_snapshot"] = store._make_codex_snapshot(sess)
                except Exception:
                    pass
                store.save_session(sess)
                return True
            return False
    raise ValueError(f"不支持的头像目标类型: {target_type!r}")


# =========================================================================
# Image API Config Helpers (stored in api_config.json["image_api"])
# =========================================================================


def get_image_api_config(store: TavernStore) -> dict[str, Any]:
    mgr = LLMApiManager(store)
    cfg = mgr.get_config()
    raw_img = cfg.get("image_api") if isinstance(cfg.get("image_api"), dict) else {}
    merged = dict(DEFAULT_IMAGE_API_CONFIG)
    for k in ("provider", "base_url", "api_key", "model", "size"):
        if raw_img.get(k) is not None:
            merged[k] = str(raw_img.get(k) or "").strip()
    if "use_active_profile" in raw_img:
        merged["use_active_profile"] = bool(raw_img["use_active_profile"])
    return merged


def get_public_image_api_config(store: TavernStore) -> dict[str, Any]:
    raw = get_image_api_config(store)
    key = str(raw.get("api_key") or "")
    pub = dict(raw)
    pub["has_key"] = bool(key.strip())
    pub["api_key_masked"] = mask_api_key(key)
    pub.pop("api_key", None)
    return pub


def save_image_api_config(store: TavernStore, data: dict[str, Any]) -> dict[str, Any]:
    mgr = LLMApiManager(store)
    with store._store_lock():
        cfg = mgr.get_config()
        cur = get_image_api_config(store)
        prov = str(data.get("provider") or cur["provider"]).strip().lower()
        if prov not in ("openai_compat", "gemini", "gemini_imagen"):
            prov = "openai_compat"
        base_url = str(data.get("base_url") if data.get("base_url") is not None else cur["base_url"]).strip().rstrip("/")
        model = str(data.get("model") if data.get("model") is not None else cur["model"]).strip()
        size = str(data.get("size") if data.get("size") is not None else cur["size"]).strip() or "1024x1024"
        use_active = bool(data.get("use_active_profile", cur["use_active_profile"]))

        new_key = str(data.get("api_key") or "").strip()
        # Preserve saved key if omitted or masked; clear explicitly if clear_key=True
        if data.get("clear_key"):
            final_key = ""
        elif new_key and "****" not in new_key:
            final_key = new_key
        else:
            final_key = cur.get("api_key", "")

        cfg["image_api"] = {
            "provider": prov,
            "base_url": base_url,
            "api_key": final_key,
            "model": model,
            "size": size,
            "use_active_profile": use_active,
        }
        store._write_json(mgr.config_path, cfg)
    return get_public_image_api_config(store)


# =========================================================================
# Multi-Provider AI Image Generation (Zero Third-Party Dependencies)
# =========================================================================


def _http_json_post(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 90) -> dict[str, Any]:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"无效的生图接口地址: {url}")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_GENERATED_DOWNLOAD_BYTES)
            return json.loads(raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(4096).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        finally:
            try:
                exc.close()
            except Exception:
                pass
        raise RuntimeError(f"生图接口返回 HTTP {exc.code}: {err_body[:260]}") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"生图请求超时（{timeout}秒），未重复扣费，请稍后再试。") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise RuntimeError(f"生图请求超时（{timeout}秒），未重复扣费，请稍后再试。") from exc
        raise RuntimeError(f"无法连接生图接口: {exc.reason}") from exc


def _http_download_image(url: str, timeout: int = 45) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("生图接口返回了非法的图片下载链接")
    req = urllib.request.Request(url, headers={"User-Agent": "AGY-Tavern/0.3"}, method="GET")
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        data = resp.read(MAX_GENERATED_DOWNLOAD_BYTES + 1)
        if len(data) > MAX_GENERATED_DOWNLOAD_BYTES:
            raise ValueError("生成的图片体积超过 15 MB 上限")
        return data


def _resolve_effective_image_cfg(store: TavernStore, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    ov = overrides or {}
    saved = get_image_api_config(store)
    mgr = LLMApiManager(store)
    active_prof = mgr.get_active_profile()

    use_active = bool(ov.get("use_active_profile", saved.get("use_active_profile", False)))
    if use_active:
        active_base = str(active_prof.get("base_url") or "").strip().rstrip("/")
        base_url = active_base or str(ov.get("base_url") or saved.get("base_url") or "").strip().rstrip("/")
        explicit_prov = str(ov.get("provider") or saved.get("provider") or "").strip().lower()
        if explicit_prov == "gemini_imagen":
            prov_hint = "gemini_imagen"
        elif str(active_prof.get("provider") or "").strip().lower() == "gemini":
            prov_hint = "gemini"
        else:
            prov_hint = "openai_compat"
        raw_ov_key = str(ov.get("api_key") or "").strip()
        if raw_ov_key and "****" not in raw_ov_key:
            api_key = raw_ov_key
        elif active_base and urlparse(base_url).netloc.lower() == urlparse(active_base).netloc.lower():
            api_key = str(active_prof.get("api_key") or "").strip()
        else:
            api_key = ""
        model = str(ov.get("model") or saved.get("model") or "").strip()
        if not model:
            if prov_hint == "gemini":
                model = "gemini-2.5-flash-image"
            elif prov_hint == "gemini_imagen":
                model = "imagen-3.0-generate-002"
            else:
                model = "dall-e-3"
        size = str(ov.get("size") or saved.get("size") or "1024x1024").strip()
        return {"provider": prov_hint, "base_url": base_url, "api_key": api_key, "model": model, "size": size}

    base_url = str(ov.get("base_url") or saved.get("base_url") or "").strip().rstrip("/")
    provider = str(ov.get("provider") or saved.get("provider") or "openai_compat").strip().lower()
    model = str(ov.get("model") or saved.get("model") or "").strip()
    size = str(ov.get("size") or saved.get("size") or "1024x1024").strip()
    raw_ov_key = str(ov.get("api_key") or "").strip()
    same_origin = urlparse(base_url).netloc.lower() == urlparse(str(saved.get("base_url") or "")).netloc.lower()
    if raw_ov_key and "****" not in raw_ov_key:
        api_key = raw_ov_key
    elif same_origin:
        api_key = str(saved.get("api_key") or "").strip()
    else:
        api_key = ""
    return {"provider": provider, "base_url": base_url, "api_key": api_key, "model": model, "size": size}


def generate_avatar_image(
    store: TavernStore,
    prompt: str,
    style: str = "anime",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a single portrait avatar image using configured OpenAI-compat / Gemini / Imagen endpoint."""
    user_prompt = str(prompt or "").strip()
    if not user_prompt:
        raise ValueError("请填写角色头像描述提示词")

    cfg = _resolve_effective_image_cfg(store, overrides=overrides)
    provider = cfg["provider"]
    base_url = cfg["base_url"]
    api_key = cfg["api_key"]
    model = cfg["model"]
    size = cfg["size"] or "1024x1024"

    if not base_url or not model:
        raise ValueError("请先填写生图 API 的 Base URL 和生图模型名称")
    host = (urlparse(base_url).hostname or "").lower()
    is_local = host in ("127.0.0.1", "localhost", "::1")
    if not api_key and not is_local:
        raise ValueError("尚未配置生图 API Key（DeepSeek 对话接口暂不支持生图，可配置 SiliconFlow / Gemini / OpenAI 兼容生图 Key）")

    style_suffix = AVATAR_STYLE_PRESETS.get(str(style or "").strip().lower(), "")
    full_prompt = f"{user_prompt}, {style_suffix}" if style_suffix else user_prompt

    img_bytes: bytes | None = None

    if provider == "gemini":
        # Gemini Native Image Generation (:generateContent)
        url = f"{base_url}/models/{model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        payload = {
            "contents": [{"role": "user", "parts": [{"text": f"Generate a square 1:1 character avatar portrait: {full_prompt}"}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE", "TEXT"],
            },
        }
        data = _http_json_post(url, headers, payload, timeout=90)
        for cand in data.get("candidates") or []:
            parts = ((cand.get("content") or {}).get("parts")) or []
            for part in parts:
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    img_bytes = base64.b64decode(inline["data"])
                    break
            if img_bytes:
                break
        if not img_bytes:
            raise RuntimeError("Gemini 生图接口未返回图片数据，请确认所选模型支持图像输出（如 gemini-2.5-flash-image）")

    elif provider == "gemini_imagen":
        # Google Imagen (:predict)
        url = f"{base_url}/models/{model}:predict"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        payload = {
            "instances": [{"prompt": full_prompt}],
            "parameters": {"sampleCount": 1, "aspectRatio": "1:1"},
        }
        data = _http_json_post(url, headers, payload, timeout=90)
        preds = data.get("predictions") or []
        if preds and isinstance(preds[0], dict) and preds[0].get("bytesBase64Encoded"):
            img_bytes = base64.b64decode(preds[0]["bytesBase64Encoded"])
        if not img_bytes:
            raise RuntimeError("Imagen 接口未返回图片数据")

    else:
        # OpenAI-compatible (/images/generations — OpenAI / SiliconFlow / CogView / Relay)
        url = base_url if base_url.endswith("/images/generations") else f"{base_url}/images/generations"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}" if api_key else "",
        }
        headers = {k: v for k, v in headers.items() if v}
        payload: dict[str, Any] = {
            "model": model,
            "prompt": full_prompt,
            "n": 1,
            "size": size,
        }
        # SiliconFlow / BigModel / OpenAI gpt-image-* reject response_format or prefer default
        if (
            "siliconflow" not in base_url.lower()
            and "bigmodel.cn" not in base_url.lower()
            and not model.lower().startswith("gpt-image")
        ):
            payload["response_format"] = "b64_json"
        try:
            data = _http_json_post(url, headers, payload, timeout=90)
        except RuntimeError as e:
            if "response_format" in str(e) and "response_format" in payload:
                payload.pop("response_format", None)
                data = _http_json_post(url, headers, payload, timeout=90)
            else:
                raise
        items = data.get("data") or data.get("images") or []
        if not items or not isinstance(items[0], dict):
            raise RuntimeError("生图接口返回格式异常（未找到 data/images 列表）")
        first = items[0]
        if first.get("b64_json"):
            img_bytes = base64.b64decode(first["b64_json"])
        elif first.get("url"):
            img_bytes = _http_download_image(str(first["url"]), timeout=45)
        else:
            raise RuntimeError("生图接口未返回 b64_json 或图片 URL")

    mime = detect_image_mime(img_bytes)
    if not mime:
        raise RuntimeError("生图接口返回的数据不是有效的 PNG/JPEG/WebP 图片")

    return {
        "mime": mime,
        "data_base64": base64.b64encode(img_bytes).decode("ascii"),
        "prompt_used": full_prompt,
        "model": model,
        "provider": provider,
    }
