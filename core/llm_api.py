"""Zero-dependency multi-provider LLM API client (OpenAI-compatible / Gemini / Anthropic) for AGY-Tavern."""

from __future__ import annotations

import copy
import http.client
import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from .models import slugify
from .session import TavernStore

logger = logging.getLogger(__name__)

# Community Free Trial Proxy (Cloudflare Workers - see tools/cf_trial_proxy/)
# Leave empty until your Cloudflare Worker proxy is deployed; never embed real upstream API keys in code.
COMMUNITY_TRIAL_PROFILE_ID = "agy_free_trial"
COMMUNITY_TRIAL_KEY_TOKEN = "agy-free-trial"
COMMUNITY_TRIAL_MODEL = "agy-free-trial"
COMMUNITY_TRIAL_BASE_URL = ""


def get_community_trial_base_url() -> str:
    """Return configured community trial Worker URL (env override takes precedence)."""
    env_url = str(os.environ.get("AGY_TRIAL_BASE_URL") or "").strip().rstrip("/")
    if env_url and (env_url.startswith("http://") or env_url.startswith("https://")):
        return env_url
    raw = str(COMMUNITY_TRIAL_BASE_URL or "").strip().rstrip("/")
    if raw and (raw.startswith("http://") or raw.startswith("https://")):
        return raw
    return ""


def is_community_trial_profile(profile: dict[str, Any] | None) -> bool:
    if not isinstance(profile, dict):
        return False
    if bool(profile.get("is_trial")):
        return True
    if str(profile.get("id") or "").strip() == COMMUNITY_TRIAL_PROFILE_ID:
        return True
    if str(profile.get("api_key") or "").strip() == COMMUNITY_TRIAL_KEY_TOKEN:
        return True
    return False


def build_community_trial_profile(base_url: str) -> dict[str, Any]:
    url = str(base_url or "").strip().rstrip("/")
    if url and not url.endswith("/v1") and not url.endswith("/chat/completions"):
        url = f"{url}/v1"
    return {
        "id": COMMUNITY_TRIAL_PROFILE_ID,
        "name": "🎁 公益免费体验线（免填 Key · 每日限流）",
        "provider": "openai_compat",
        "base_url": url,
        "api_key": COMMUNITY_TRIAL_KEY_TOKEN,
        "model": COMMUNITY_TRIAL_MODEL,
        "temperature": 0.85,
        "max_tokens": 2048,
        "top_p": 0.95,
        "min_p": None,
        "frequency_penalty": None,
        "presence_penalty": None,
        "context_turns": 8,
        "timeout": 90,
        "reasoning_effort": "",
        "enable_meta_sync": True,
        "is_trial": True,
    }

DEFAULT_AI_ROLES: dict[str, dict[str, Any]] = {
    "director": {"enabled": False, "mode": "custom", "profile_id": ""},
    "writer": {"enabled": True, "mode": "primary", "profile_id": ""},
    "extractor": {"enabled": True, "mode": "follow_writer", "profile_id": ""},
    "copilot": {"enabled": True, "mode": "follow_writer", "profile_id": ""},
}


def _is_profile_usable(prof: dict[str, Any] | None) -> bool:
    """Return True if profile has an API key, points to localhost, or is the community trial profile."""
    if not isinstance(prof, dict):
        return False
    base_u = str(prof.get("base_url") or "").lower()
    is_local = any(h in base_u for h in ("127.0.0.1", "localhost", "::1"))
    return bool(str(prof.get("api_key") or "").strip()) or is_local or is_community_trial_profile(prof)


def _normalize_ai_roles(raw_roles: Any, valid_profile_ids: set[str]) -> dict[str, dict[str, Any]]:
    """Normalize ai_roles dict against valid profile IDs and per-role defaults."""
    out: dict[str, dict[str, Any]] = {}
    src_map = raw_roles if isinstance(raw_roles, dict) else {}
    for role, defaults in DEFAULT_AI_ROLES.items():
        raw_item = src_map.get(role)
        item = raw_item if isinstance(raw_item, dict) else {}
        enabled = True if role == "writer" else bool(item.get("enabled", defaults["enabled"]))
        raw_mode = str(item.get("mode") or defaults["mode"]).strip().lower()
        if role == "writer":
            mode = raw_mode if raw_mode in ("primary", "custom") else "primary"
        else:
            mode = raw_mode if raw_mode in ("follow_writer", "custom") else defaults["mode"]
        pid = str(item.get("profile_id") or "").strip()
        if pid and pid not in valid_profile_ids:
            pid = ""
        out[role] = {
            "enabled": enabled,
            "mode": mode,
            "profile_id": pid,
        }
        if role == "extractor" and isinstance(item.get("async_split"), bool):
            out[role]["async_split"] = bool(item["async_split"])
    return out


DEFAULT_API_CONFIG: dict[str, Any] = {
    "engine_mode": "api",  # "antigravity" | "api"
    "active_profile": "deepseek_official",
    "aux_profile": "",  # Optional cheaper/free profile for summary/fallback choices ("" = follow active_profile)
    "ai_roles": copy.deepcopy(DEFAULT_AI_ROLES),
    "profiles": [
        {
            "id": "openai_default",
            "name": "OpenAI / 兼容中转（通用）",
            "provider": "openai_compat",
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
            "model": "gpt-4o-mini",
            "temperature": 0.8,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 16,
            "timeout": 120,
            "enable_meta_sync": True,
        },
        {
            "id": "deepseek_official",
            "name": "DeepSeek 官方",
            "provider": "openai_compat",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "",
            "model": "deepseek-chat",
            "temperature": 0.8,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 16,
            "timeout": 120,
            "enable_meta_sync": True,
            "reasoning_effort": "",
        },
        {
            "id": "zhipu_glm",
            "name": "智谱 GLM 官方",
            "provider": "openai_compat",
            "base_url": "https://open.bigmodel.cn/api/paas/v4",
            "api_key": "",
            "model": "glm-5.3-flash",
            "temperature": 0.8,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 16,
            "timeout": 120,
            "reasoning_effort": "low",
            "enable_meta_sync": True,
        },
        {
            "id": "gemini_native",
            "name": "Google Gemini 原生",
            "provider": "gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key": "",
            "model": "gemini-2.5-flash",
            "temperature": 0.85,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 20,
            "timeout": 120,
            "enable_meta_sync": True,
        },
        {
            "id": "anthropic_native",
            "name": "Claude / Anthropic 原生",
            "provider": "anthropic",
            "base_url": "https://api.anthropic.com/v1",
            "api_key": "",
            "model": "claude-sonnet-4-20250514",
            "temperature": 0.85,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 16,
            "timeout": 120,
            "enable_meta_sync": True,
        },
        {
            "id": "ollama_local",
            "name": "本地 Ollama / LM Studio",
            "provider": "openai_compat",
            "base_url": "http://127.0.0.1:11434/v1",
            "api_key": "ollama",
            "model": "qwen2.5:14b",
            "temperature": 0.8,
            "max_tokens": 6144,
            "top_p": 0.95,
            "min_p": None,
            "frequency_penalty": None,
            "presence_penalty": None,
            "context_turns": 16,
            "timeout": 180,
            "enable_meta_sync": True,
        },
    ],
}

META_OPEN_TAG = "<tavern_meta>"
META_CLOSE_TAG = "</tavern_meta>"

META_SYNC_INSTRUCTION = """
## AGY-Tavern 后台同步尾注（系统内部协议，前端会自动隐藏）
1. 先专注写出**逻辑严谨、细节饱满、情节连贯的剧情正文**：
   - 严禁在正文中提及本协议、输出裸 JSON，也**不要在正文末尾手写 A/B/C 选项**（选项统一放进下方 JSON 的 `choices` 中）。
   - 严格尊重前文已发生的事实、时间线、地点、余额与已消耗的一次性道具，严禁失忆重复触发已演完的桥段。
   - 叙述与对白自然分段，切勿整篇套用 `*斜体*`。
2. 剧情正文完全结束后，**必须另起一行**输出一段精简合法的 `<tavern_meta>{JSON}</tavern_meta>`（不可省略）：
   - `choices`（必填且放第一位）：3 个紧贴当前局势、**100% 站在玩家主角视角**的行动选项（格式 `["A. ...", "B. ...", "C. ..."]`，严禁把主角当成 NPC 或用 NPC 口吻问主角！）。**严格执行选项三槽位法则**：A 项顺势深入当前互动；B 项引入新变数或换角度试探；**C 项必须为【推进/转场项】**（明确推动时间流动、结束当前桥段、离开当前地点或切入本幕核心目标/下一事件，绝不允许三个选项全在原地接话打转！）。
   - `title` / `time` / `location` / `mood` / `inner_thought`：本楼 4~10 字短标题与实时状态字段。**只要本轮剧情发生了地点切换、时间段推进、情绪转变、金钱/余额或技能点变动，就必须如实写出对应的 `location`、`time`、`mood`、`custom`（变动键值）与 `affection_delta`/`char_aff`，切勿偷懒省略已变动的字段**（仅真正完全未变的字段可省略）。
   - `npcs`（有新真实人物登场或重大变动时填）：`["姓名|身份=...|背景=...|外貌=...|态度=...|好感=-100~100整数|动向=...|技能=...|评级=...|事件=..."]`（按真实关系定好感，严禁一律默认 40；退场/死亡用 `remove_npcs`）。
   - 其他按需可选字段（仅实际发生时填，平时省略）：`char_aff`（如 `["角色名:+2"]`）、`affection_delta`、`custom`（如 `{"银行卡余额":"230元","核心技能":"绘画34 / 唱歌37 / 书法54"}`）、`inventory_add`、`inventory_remove`、`companions`、`marry`、`children`、`player_info`、`player_abilities`、`act_next`（仅当前幕核心目标完成时填 `true`）、`summary`（更新长期摘要）、`facts`（新增不可逆关键事实/已消耗底牌）。
<tavern_meta>
{
  "choices": ["A. 选项一", "B. 选项二", "C. 选项三"],
  "title": "本楼短标题",
  "time": "当前时间",
  "location": "当前地点",
  "mood": "当前核心情绪",
  "inner_thought": "简短内心独白"
}
</tavern_meta>
""".strip()


def mask_api_key(key: str) -> str:
    k = str(key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}****{k[-4:]}"


def _parse_optional_float(val: Any, lo: float, hi: float) -> float | None:
    """Parse an optional numeric sampling parameter; None / empty string -> None (omitted)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        val = s
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, num))


_PRIVATE_LAN_HOST_RE = re.compile(
    r"^(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|::1|\[::1\]|host\.docker\.internal|"
    r"10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+|.+\.local)$",
    re.IGNORECASE,
)


def _extract_url_host_port(base_url: str) -> tuple[str, int | None]:
    raw = str(base_url or "").strip()
    if not raw:
        return "", None
    try:
        parsed = urllib.parse.urlsplit(raw)
        return (parsed.hostname or "").lower(), parsed.port
    except ValueError:
        return "", None


def is_koboldcpp_endpoint(profile: dict[str, Any]) -> bool:
    """Detect KoboldCpp provider or endpoint URL (e.g. provider='koboldcpp', :5001, /api/extra/)."""
    provider = str(profile.get("provider") or "openai_compat").strip().lower()
    if provider == "koboldcpp":
        return True
    base_low = str(profile.get("base_url") or "").strip().lower()
    model_low = str(profile.get("model") or "").strip().lower()
    name_low = str(profile.get("name") or "").strip().lower()
    _, port = _extract_url_host_port(base_low)
    if "kobold" in base_low or "kobold" in model_low or "kobold" in name_low:
        return True
    if port == 5001 or "/api/extra/" in base_low or "/api/v1/generate" in base_low:
        return True
    return False


def _normalize_koboldcpp_v1_base(base_url: str) -> str:
    """Normalize a KoboldCpp root or /api/v1 URL onto its OpenAI-compatible /v1 root."""
    b = str(base_url or "").strip().rstrip("/")
    b_low = b.lower()
    if not b or b_low.endswith("/chat/completions"):
        return b
    for tail in ("/api/v1/generate", "/api/extra/generate/stream", "/api/v1", "/api/extra", "/api"):
        if b_low.endswith(tail):
            b = b[: len(b) - len(tail)].rstrip("/")
            b_low = b.lower()
            break
    if b_low.endswith("/v1"):
        return b
    return f"{b}/v1"


def supports_min_p(profile: dict[str, Any]) -> bool:
    """Return True ONLY when `min_p` is safe to include in the outgoing JSON payload.

    Official OpenAI, Anthropic Claude, and Google Gemini native endpoints strictly reject
    `min_p` with HTTP 400. Compatible backends include KoboldCpp, llama.cpp, vLLM, OpenRouter,
    DeepSeek, Ollama, local/LAN OpenAI-compatible servers, or explicit `force_min_p=True`
    on non-native (`openai_compat` / `koboldcpp`) endpoints.
    """
    provider = str(profile.get("provider") or "openai_compat").strip().lower()
    if provider in ("gemini", "anthropic"):
        return False
    if bool(profile.get("force_min_p")):
        return True
    if is_koboldcpp_endpoint(profile):
        return True

    base_low = str(profile.get("base_url") or "").strip().lower()
    model_low = str(profile.get("model") or "").strip().lower()
    host, _ = _extract_url_host_port(base_low)

    # Hard block official endpoints known to reject `min_p` with HTTP 400
    if any(
        blocked in base_low
        for blocked in (
            "api.openai.com",
            "api.anthropic.com",
            "generativelanguage.googleapis.com",
            "api.deepseek.com",
        )
    ):
        return False

    if host and _PRIVATE_LAN_HOST_RE.match(host):
        return True

    compat_tokens = (
        "kobold",
        "llama.cpp",
        "llamacpp",
        "vllm",
        "openrouter.ai",
        "openrouter",
        "ollama",
        "lmstudio",
        "sglang",
        "aphrodite",
        "tabby",
        "oobabooga",
        "featherless",
    )
    if any(tok in base_low for tok in compat_tokens):
        return True
    if model_low.startswith("deepseek") and "deepseek" in base_low:
        return True
    return False


class LLMApiManager:
    """Persist API profiles cleanly in data/api_config.json (isolated from Antigravity config/saves)."""

    def __init__(self, store: TavernStore):
        self.store = store
        self.config_path: Path = store.data_dir / "api_config.json"

    def get_config(self) -> dict[str, Any]:
        trial_url = get_community_trial_base_url()
        src_path = self.config_path if self.config_path.exists() else (self.store.data_dir / "api_config.default.json")
        is_fresh = not self.config_path.exists()
        if not src_path.exists():
            cfg = copy.deepcopy(DEFAULT_API_CONFIG)
            if trial_url:
                cfg["profiles"].insert(0, build_community_trial_profile(trial_url))
                cfg["active_profile"] = COMMUNITY_TRIAL_PROFILE_ID
            return cfg
        try:
            raw = self.store._read_json(src_path)
        except Exception:
            cfg = copy.deepcopy(DEFAULT_API_CONFIG)
            if trial_url:
                cfg["profiles"].insert(0, build_community_trial_profile(trial_url))
                cfg["active_profile"] = COMMUNITY_TRIAL_PROFILE_ID
            return cfg
        cfg = copy.deepcopy(DEFAULT_API_CONFIG)
        mode = str(raw.get("engine_mode") or "antigravity").lower()
        cfg["engine_mode"] = "api" if mode == "api" else "antigravity"
        profiles = raw.get("profiles")
        if isinstance(profiles, list) and profiles:
            cfg["profiles"] = profiles
        if trial_url and not any(p.get("id") == COMMUNITY_TRIAL_PROFILE_ID for p in cfg["profiles"]):
            cfg["profiles"].insert(0, build_community_trial_profile(trial_url))
        ap = str(raw.get("active_profile") or "")
        if is_fresh and trial_url and not any(
            str(p.get("api_key") or "").strip() and not is_community_trial_profile(p) and p.get("id") != "ollama_local"
            for p in cfg["profiles"]
        ):
            cfg["active_profile"] = COMMUNITY_TRIAL_PROFILE_ID
        elif any(p.get("id") == ap for p in cfg["profiles"]):
            cfg["active_profile"] = ap
        else:
            cfg["active_profile"] = cfg["profiles"][0]["id"]
        aux_p = str(raw.get("aux_profile") or "").strip()
        cfg["aux_profile"] = aux_p if (aux_p and any(p.get("id") == aux_p for p in cfg["profiles"])) else ""
        valid_ids = {str(p.get("id") or "") for p in cfg["profiles"] if isinstance(p, dict) and p.get("id")}
        cfg["ai_roles"] = _normalize_ai_roles(raw.get("ai_roles"), valid_ids)
        if isinstance(raw.get("image_api"), dict):
            cfg["image_api"] = copy.deepcopy(raw["image_api"])
        return cfg

    def is_role_enabled(self, role: str) -> bool:
        """Return whether the specified AI role is enabled."""
        r = str(role or "").strip().lower()
        if r == "writer":
            return True
        if r not in DEFAULT_AI_ROLES:
            return False
        cfg = self.get_config()
        rcfg = (cfg.get("ai_roles") or {}).get(r)
        if not isinstance(rcfg, dict):
            return bool(DEFAULT_AI_ROLES[r]["enabled"])
        return bool(rcfg.get("enabled", DEFAULT_AI_ROLES[r]["enabled"]))

    def resolve_role_client(
        self,
        role: str,
        *,
        override_profile_id: str | None = None,
        fallback_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve effective API profile for a given AI role, seamlessly falling back to writer."""
        r = str(role or "writer").strip().lower()
        cfg = self.get_config()
        profiles = cfg.get("profiles") or []
        by_id = {str(p.get("id") or ""): p for p in profiles if isinstance(p, dict) and p.get("id")}
        writer_prof = (
            fallback_profile
            if isinstance(fallback_profile, dict)
            else (by_id.get(str(cfg.get("active_profile") or "")) or profiles[0])
        )

        if override_profile_id:
            ov = by_id.get(str(override_profile_id).strip())
            if _is_profile_usable(ov):
                return ov  # type: ignore[return-value]

        roles_cfg = cfg.get("ai_roles") or {}
        rcfg = roles_cfg.get(r) if isinstance(roles_cfg, dict) else None
        rcfg = rcfg if isinstance(rcfg, dict) else DEFAULT_AI_ROLES.get(r, {})

        if r == "writer":
            if str(rcfg.get("mode") or "primary").strip().lower() == "custom":
                cand = by_id.get(str(rcfg.get("profile_id") or "").strip())
                if _is_profile_usable(cand):
                    return cand  # type: ignore[return-value]
            return writer_prof

        mode = str(rcfg.get("mode") or "follow_writer").strip().lower()
        pid = str(rcfg.get("profile_id") or "").strip()
        if mode == "custom" and pid:
            cand = by_id.get(pid)
            if _is_profile_usable(cand):
                return cand  # type: ignore[return-value]

        # Backward compatibility: legacy aux_profile applies to extractor when mode == "follow_writer"
        if r == "extractor" and mode == "follow_writer":
            aux_id = str(cfg.get("aux_profile") or "").strip()
            if aux_id:
                aux_cand = by_id.get(aux_id)
                if _is_profile_usable(aux_cand):
                    return aux_cand  # type: ignore[return-value]

        return writer_prof

    def save_ai_roles(self, roles_patch: dict[str, Any]) -> dict[str, Any]:
        """Merge and persist ai_roles configuration safely."""
        if not isinstance(roles_patch, dict):
            raise ValueError("ai_roles 配置必须是对象")
        with self.store._store_lock():
            cfg = self.get_config()
            valid_ids = {str(p.get("id") or "") for p in cfg["profiles"] if isinstance(p, dict) and p.get("id")}
            cur_roles = _normalize_ai_roles(cfg.get("ai_roles"), valid_ids)
            for rname in DEFAULT_AI_ROLES:
                patch = roles_patch.get(rname)
                if not isinstance(patch, dict):
                    continue
                entry = dict(cur_roles[rname])
                if "enabled" in patch:
                    entry["enabled"] = True if rname == "writer" else bool(patch["enabled"])
                if "mode" in patch:
                    m = str(patch["mode"] or "").strip().lower()
                    if rname == "writer":
                        entry["mode"] = m if m in ("primary", "custom") else "primary"
                    else:
                        entry["mode"] = m if m in ("follow_writer", "custom") else DEFAULT_AI_ROLES[rname]["mode"]
                if "profile_id" in patch:
                    pid = str(patch["profile_id"] or "").strip()
                    if pid and pid not in valid_ids:
                        raise ValueError(f"角色 {rname} 指定的 API 配置不存在: {pid}")
                    entry["profile_id"] = pid
                cur_roles[rname] = entry
            cfg["ai_roles"] = _normalize_ai_roles(cur_roles, valid_ids)
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def get_public_config(self) -> dict[str, Any]:
        """Return API config with API keys masked for safe frontend rendering."""
        cfg = self.get_config()
        trial_url = get_community_trial_base_url()
        pub_profiles = []
        for p in cfg["profiles"]:
            item = copy.deepcopy(p)
            raw_key = str(item.get("api_key") or "")
            is_trial = is_community_trial_profile(item)
            item["is_trial"] = is_trial
            item["has_key"] = bool(raw_key.strip()) or is_trial
            item["api_key_masked"] = "免填 Key · 公益限流" if is_trial else mask_api_key(raw_key)
            item.pop("api_key", None)
            pub_profiles.append(item)
        ai_roles = copy.deepcopy(cfg.get("ai_roles") or DEFAULT_AI_ROLES)
        resolved_roles: dict[str, dict[str, Any]] = {}
        for rname in ("director", "writer", "extractor", "copilot"):
            rcfg = ai_roles.get(rname) if isinstance(ai_roles.get(rname), dict) else DEFAULT_AI_ROLES[rname]
            eff = self.resolve_role_client(rname)
            resolved_roles[rname] = {
                "enabled": True if rname == "writer" else bool(rcfg.get("enabled", DEFAULT_AI_ROLES[rname]["enabled"])),
                "mode": str(rcfg.get("mode") or DEFAULT_AI_ROLES[rname]["mode"]),
                "profile_id": str(rcfg.get("profile_id") or ""),
                "effective_profile_id": str(eff.get("id") or ""),
                "effective_name": str(eff.get("name") or eff.get("id") or ""),
                "effective_model": str(eff.get("model") or ""),
                "has_key": _is_profile_usable(eff),
            }
        return {
            "engine_mode": cfg["engine_mode"],
            "active_profile": cfg["active_profile"],
            "aux_profile": cfg.get("aux_profile", ""),
            "ai_roles": ai_roles,
            "resolved_roles": resolved_roles,
            "trial_proxy_configured": bool(trial_url),
            "trial_proxy_base_url": trial_url,
            "profiles": pub_profiles,
        }

    def set_engine_mode(self, mode: str) -> dict[str, Any]:
        norm = "api" if str(mode).strip().lower() == "api" else "antigravity"
        with self.store._store_lock():
            cfg = self.get_config()
            cfg["engine_mode"] = norm
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def select_profile(self, profile_id: str) -> dict[str, Any]:
        with self.store._store_lock():
            cfg = self.get_config()
            if not any(p.get("id") == profile_id for p in cfg["profiles"]):
                raise ValueError(f"API 配置不存在: {profile_id}")
            cfg["active_profile"] = profile_id
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def select_aux_profile(self, profile_id: str) -> dict[str, Any]:
        pid = str(profile_id or "").strip()
        with self.store._store_lock():
            cfg = self.get_config()
            if pid and not any(p.get("id") == pid for p in cfg["profiles"]):
                raise ValueError(f"辅助模型配置不存在: {pid}")
            cfg["aux_profile"] = pid
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def save_profile(self, data: dict[str, Any], activate: bool = True) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("配置名称不能为空")
        provider = str(data.get("provider") or "openai_compat").strip().lower()
        if provider not in ("openai_compat", "gemini", "anthropic", "koboldcpp"):
            provider = "openai_compat"
        base_url = str(data.get("base_url") or "").strip().rstrip("/")
        if not base_url:
            raise ValueError("API Base URL 不能为空")
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
        model = str(data.get("model") or "").strip()
        if not model:
            raise ValueError("模型名称不能为空")

        with self.store._store_lock():
            cfg = self.get_config()
            pid = str(data.get("id") or "").strip() or slugify(name)
            existing = next((p for p in cfg["profiles"] if p.get("id") == pid), None)
            # Keep previous api_key if frontend left it empty (unless clear_key=True)
            if data.get("clear_key"):
                api_key = ""
            elif "api_key" in data and str(data.get("api_key") or "").strip():
                api_key = str(data["api_key"]).strip()
            else:
                api_key = str(existing.get("api_key") or "") if existing else ""

            min_p_val = (
                _parse_optional_float(data.get("min_p"), 0.0, 1.0)
                if "min_p" in data
                else (_parse_optional_float(existing.get("min_p"), 0.0, 1.0) if existing else None)
            )
            fp_val = (
                _parse_optional_float(data.get("frequency_penalty"), -2.0, 2.0)
                if "frequency_penalty" in data
                else (_parse_optional_float(existing.get("frequency_penalty"), -2.0, 2.0) if existing else None)
            )
            pp_val = (
                _parse_optional_float(data.get("presence_penalty"), -2.0, 2.0)
                if "presence_penalty" in data
                else (_parse_optional_float(existing.get("presence_penalty"), -2.0, 2.0) if existing else None)
            )
            force_min_p = (
                bool(data.get("force_min_p"))
                if "force_min_p" in data
                else (bool(existing.get("force_min_p", False)) if existing else False)
            )

            is_trial = bool(data.get("is_trial")) or pid == COMMUNITY_TRIAL_PROFILE_ID or (
                bool(existing.get("is_trial")) if existing else False
            )
            if is_trial and not api_key:
                api_key = COMMUNITY_TRIAL_KEY_TOKEN

            rec = {
                "id": pid,
                "name": name,
                "provider": provider,
                "base_url": base_url,
                "api_key": api_key,
                "model": model,
                "temperature": max(0.0, min(2.0, float(data.get("temperature", 0.8)))),
                "max_tokens": max(128, min(65536, int(data.get("max_tokens", 6144)))),
                "top_p": max(0.05, min(1.0, float(data.get("top_p", 0.95)))),
                "min_p": min_p_val,
                "frequency_penalty": fp_val,
                "presence_penalty": pp_val,
                "force_min_p": force_min_p,
                "context_turns": max(6, min(80, int(data.get("context_turns", 24)))),
                "timeout": max(15, min(600, int(data.get("timeout", 120)))),
                "reasoning_effort": str(data.get("reasoning_effort") or "").strip().lower(),
                "enable_meta_sync": bool(data.get("enable_meta_sync", True)),
                "is_trial": is_trial,
                "input_price_per_m": max(0.0, float(data["input_price_per_m"] if data.get("input_price_per_m") not in (None, "") else (existing.get("input_price_per_m", 0.0) if existing else 0.0))),
                "cached_price_per_m": max(0.0, float(data["cached_price_per_m"] if data.get("cached_price_per_m") not in (None, "") else (existing.get("cached_price_per_m", 0.0) if existing else 0.0))),
                "output_price_per_m": max(0.0, float(data["output_price_per_m"] if data.get("output_price_per_m") not in (None, "") else (existing.get("output_price_per_m", 0.0) if existing else 0.0))),
            }
            if existing:
                existing.update(rec)
            else:
                cfg["profiles"].append(rec)
            if activate:
                cfg["active_profile"] = pid
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def delete_profile(self, profile_id: str) -> dict[str, Any]:
        with self.store._store_lock():
            cfg = self.get_config()
            if len(cfg["profiles"]) <= 1:
                raise ValueError("至少需要保留一个 API 配置")
            cfg["profiles"] = [p for p in cfg["profiles"] if p.get("id") != profile_id]
            if cfg["active_profile"] == profile_id:
                cfg["active_profile"] = cfg["profiles"][0]["id"]
            if cfg.get("aux_profile") == profile_id:
                cfg["aux_profile"] = ""
            roles = cfg.get("ai_roles")
            if isinstance(roles, dict):
                for rcfg in roles.values():
                    if isinstance(rcfg, dict) and rcfg.get("profile_id") == profile_id:
                        rcfg["profile_id"] = ""
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def get_active_profile(self, profile_id: str | None = None) -> dict[str, Any]:
        cfg = self.get_config()
        target_id = profile_id or cfg["active_profile"]
        prof = next((p for p in cfg["profiles"] if p.get("id") == target_id), None)
        if not prof:
            prof = cfg["profiles"][0]
        return prof

    def get_aux_profile(self, fallback_profile: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return configured auxiliary profile (for summaries/fallback choices) or fall back to main profile."""
        cfg = self.get_config()
        aux_id = str(cfg.get("aux_profile") or "").strip()
        if aux_id:
            prof = next((p for p in cfg["profiles"] if p.get("id") == aux_id), None)
            if prof:
                base_u = str(prof.get("base_url") or "").lower()
                is_local = any(h in base_u for h in ("127.0.0.1", "localhost", "::1"))
                if str(prof.get("api_key") or "").strip() or is_local or is_community_trial_profile(prof):
                    return prof
        return fallback_profile if isinstance(fallback_profile, dict) else self.get_active_profile()


def _neutralize_cli_hints(text: str) -> str:
    """Replace Antigravity CLI flags in cards/scenarios/lore with API `<tavern_meta>` terminology."""
    s = str(text or "")
    if not s:
        return ""
    repls = (
        ("在 turn-commit 附带 --npc", "在 `<tavern_meta>` 的 `npcs` 字段中"),
        ("在 turn-commit 用 --npc", "在 `<tavern_meta>` 的 `npcs` 字段中"),
        ("在 turn-commit 带 `--npc", "在 `<tavern_meta>` 的 `npcs` 中填写 `"),
        ("在 turn-commit 传 `--act-next`", "在 `<tavern_meta>` 中设置 `\"act_next\": true`"),
        ("用 --npc 自动建档", "在 `<tavern_meta>` 的 `npcs` 字段中自动建档"),
        ("用 --npc 收录", "在 `<tavern_meta>` 的 `npcs` 字段中收录"),
        ("用 --npc 自动收录", "在 `<tavern_meta>` 的 `npcs` 字段中自动收录"),
        ("`--act-next`", "`\"act_next\": true`"),
        ("`--npc`", "`<tavern_meta>.npcs`"),
        ("turn-commit", "`<tavern_meta>` 状态同步"),
    )
    for old, new in repls:
        s = s.replace(old, new)
    return s


PROSE_LENGTH_MODES: dict[str, str] = {
    "short": "【本轮篇幅：紧凑精炼 500~900 字，节奏明快，及时把控制权交回主角】",
    "standard": "【本轮篇幅：标准畅读 1000~1800 字，兼顾细节描写与实质推进】",
    "long": "【本轮篇幅：沉浸长篇 2500~4000 字，充分展开对话互动、心理刻画与环境细节，但严禁注水复读】",
}


def build_chat_messages(
    prep: dict[str, Any],
    user_input: str,
    enable_meta_sync: bool = True,
    dice_check: dict[str, Any] | None = None,
    as_swipe: bool = False,
    length_mode: str = "",
    guided_instruction: str = "",
    director_outline: str = "",
) -> tuple[str, list[dict[str, str]]]:
    """Assemble cache-friendly static system prompt + multi-turn history + per-turn dynamic user context.

    Keeping `system_prompt` strictly static across turns ensures OpenAI / DeepSeek / Claude / Gemini
    Prefix Caching hits cover BOTH the system prompt AND the entire multi-turn dialogue history!
    """
    char = prep["character"]
    persona = prep["persona"]
    preset = prep["preset"]
    st = prep["current_state"]

    # ---- Strictly static system prompt (maximizes Prefix Caching across turns) ----
    persona_name = persona.get("name", "旅人")
    sys_parts: list[str] = [
        f"你正在进行沉浸式角色扮演与互动叙事。你扮演「{char['name']}」及当前世界的全部 NPC 与旁白，用户扮演主角「{persona_name}」。",
        (
            f"核心叙事纪律：1) 绝对禁止替主角「{persona_name}」做下一步重大决定、强行收尾其意愿，或在行动选项中把主角错写成第三人称/NPC（选项必须用动作短语或第二人称，禁写“{persona_name}立刻去……”）；"
            "2) 严守逻辑自洽：时间线（上下午不倒流）、物理空间、金额账目与已消耗的一次性道具/事件前后一致，绝不失忆重复演过的桥段；"
            "3) **每轮必须推进实质情节**：绝不在同一话题或站姿上原地兜圈水字数，每一轮都应带来新的对话锋芒、情绪变化、信息揭露或场景推进；"
            "4) **彻底杜绝 AI 味与鱼八股**：严禁反复堆砌“不是A，倒像B”、“说不上来”、“那点XX（那点清冷/那点弧度/那点笑意/那点较劲/那点小算盘）”、“愣了一瞬/顿了顿，还是没忍住”、“语气又恢复成那种淡的”、“说完转身就走，走了两步又停下回头/没回头丢下一句……消失在走廊尽头/拐角”、“窗外梧桐叶/光影把地板照得一块亮一块暗”等廉价复读模板；用鲜活接地气的口语对白与具体生活细节推进，忠实贴合题材基调（轻喜剧就保持机智鲜活与爽感，勿强行写成端着的文艺腔），正常分段呈现叙述与对白（勿通篇包裹 `*斜体*`）。"
        ),
    ]

    if preset.get("system_instructions"):
        sys_parts.append(f"## 写作系统设定 ({preset.get('name', 'Default')})\n{preset['system_instructions']}")
    if preset.get("style_guidelines"):
        sys_parts.append(f"## 文风要求\n{preset['style_guidelines']}")

    card_lines = [f"## 核心角色 / 世界卡：{char['name']}"]
    for key, label in (
        ("description", "设定与背景"),
        ("personality", "性格"),
        ("scenario", "场景设定"),
        ("mes_example", "对话示例"),
        ("system_prompt", "角色卡专属指令"),
    ):
        if char.get(key):
            card_lines.append(f"### {label}\n{_neutralize_cli_hints(char[key])}")
    sys_parts.append("\n".join(card_lines))

    if prep.get("group_cast"):
        grp_lines = ["## 同台群聊角色卡"]
        for co in prep["group_cast"]:
            grp_lines.append(f"### {co['name']}\n性格：{co.get('personality', '')}\n设定：{co.get('description', '')}")
        sys_parts.append("\n".join(grp_lines))

    sys_parts.append(
        f"## 玩家人设\n- 称呼：{persona.get('name', '旅人')}\n- 简介：{persona.get('description', '普通旅人')}"
    )

    if prep.get("active_directives"):
        dir_lines = ["## 全局与本世界导演准则（必须严格遵守）"]
        for d in prep["active_directives"]:
            dir_lines.append(f"- [{d.get('category', '通用')}] {d['title']}：{_neutralize_cli_hints(d['content'])}")
        sys_parts.append("\n".join(dir_lines))

    if char.get("post_history_instructions"):
        sys_parts.append(f"## 角色后置指令\n{_neutralize_cli_hints(char['post_history_instructions'])}")

    # Static scenario director rules & constant worldbook entries stay in system_prompt for 100% Prefix Caching!
    sc = prep.get("scenario")
    if isinstance(sc, dict) and sc.get("director_rules"):
        sc_static = [f"## 剧本导演规则（{sc.get('name', '')}）"]
        for r in sc["director_rules"]:
            sc_static.append(f"- {_neutralize_cli_hints(r)}")
        sys_parts.append("\n".join(sc_static))

    if "static_lore" in prep:
        static_lore = list(prep.get("static_lore") or [])
        dyn_lore = list(prep.get("overflow_dyn_lore") or [])
        if static_lore:
            sl_lines = ["## 世界书设定库（严格按当前推进幕与前文既定事实参考，严禁提前剧透未发生章节）"]
            for e in static_lore:
                sl_lines.append(f"- [{e['comment']}] {_neutralize_cli_hints(e['content'])}")
            sys_parts.append("\n".join(sl_lines))
    else:
        raw_lore = list(prep.get("triggered_lore") or [])
        const_lore = [e for e in raw_lore if e.get("constant") or e.get("trigger_reason") == "constant"]
        dyn_lore = [e for e in raw_lore if not (e.get("constant") or e.get("trigger_reason") == "constant")]
        if const_lore:
            cl_lines = ["## 世界观常驻底层法则"]
            for e in const_lore:
                cl_lines.append(f"- [{e['comment']}] {_neutralize_cli_hints(e['content'])}")
            sys_parts.append("\n".join(cl_lines))

    if enable_meta_sync:
        from .codex_schema import format_custom_sections_prompt_hint

        sys_parts.append(META_SYNC_INSTRUCTION)
        cs_hint = format_custom_sections_prompt_hint(prep.get("codex_template"))
        if cs_hint:
            sys_parts.append(cs_hint)

    system_prompt = "\n\n".join(p for p in sys_parts if p and p.strip())

    # Prepare multi-turn history slice first so we know which act briefing is already cached in history
    history = list(prep.get("recent_history") or [])
    if as_swipe and history and history[-1].get("role") == "assistant":
        history = history[:-1]

    cur_act = None
    if isinstance(sc, dict):
        acts = sc.get("acts") or []
        cur_act = next((a for a in acts if a.get("status") == "active"), None)

    cg = prep.get("chapter_grounding")
    cg_level = (
        str(cg.get("level") or "off")
        if isinstance(cg, dict) and (cg.get("excerpts") or cg.get("already_cached"))
        else "off"
    )
    act_id_key = str(cur_act.get("id") or cur_act.get("title") or "").strip() if cur_act else ""
    briefing_tag = f"[ACT_BRIEFING:{act_id_key}:{cg_level}]" if act_id_key else ""
    act_briefing_cached = False
    if briefing_tag:
        scan_hist = history[:-1] if (as_swipe and history and history[-1].get("role") == "user") else history
        for h_item in scan_hist:
            if h_item.get("role") != "user":
                continue
            h_raw = str(h_item.get("api_content") or "")
            if briefing_tag in h_raw:
                act_briefing_cached = True
                break

    # ---- Per-turn dynamic context (kept lean on latest user turn to maximize Prefix Cache hit rate!) ----
    dyn_parts: list[str] = []
    if cur_act:
        if act_briefing_cached:
            dyn_parts.append(
                f"【当前推进幕：{cur_act.get('title', '')}（同幕续写；请严格承接本幕首轮已载入的原著正文与导演提示，勿重复已演桥段，勿提前剧透后续幕）】"
            )
        else:
            sc_lines = [
                f"{briefing_tag}【当前推进幕：{cur_act.get('title', '')}】" if briefing_tag else f"【当前推进幕：{cur_act.get('title', '')}】",
                f"- 本幕目标：{cur_act.get('goal', '')}",
            ]
            if cur_act.get("hints"):
                sc_lines.append(f"- 导演提示：{_neutralize_cli_hints(cur_act['hints'])}")
            kb = cur_act.get("key_beats")
            if isinstance(kb, list) and kb:
                beats_txt = "；".join(str(x).strip() for x in kb[:5] if str(x).strip())
                if beats_txt:
                    sc_lines.append(f"- 本幕关键节拍：{beats_txt}")
            if cur_act.get("ending_condition"):
                sc_lines.append(f"- 本幕通关/转折条件：{str(cur_act['ending_condition']).strip()}")
            if cur_act.get("butterfly_notes"):
                sc_lines.append(f"- 蝴蝶效应世界线适配：{str(cur_act['butterfly_notes']).strip()}")
            dyn_parts.append("\n".join(sc_lines))

    state_lines = [
        "【当前实时状态】",
        f"- 时间：{st.get('time', '未知')} | 地点：{st.get('location', '未知')} | 天气：{st.get('weather', '未知')}",
        f"- 心情：{st.get('mood', '平静')} | 好感：{st.get('affection', 50)}/100 | 着装：{st.get('outfit', '日常')}",
        f"- 物品：{', '.join(st.get('inventory') or []) or '空'}",
    ]
    if st.get("custom"):
        state_lines.append(f"- 自定义状态：{json.dumps(st['custom'], ensure_ascii=False)}")
    # Inject compact player abilities & known character roster (parity with Antigravity mode)
    pp = prep.get("player_profile") or {}
    pp_abilities = pp.get("abilities") or []
    if pp_abilities:
        ab_str = "、".join(
            f"{a.get('name', '')}({a.get('level', '')})" if a.get("level") else str(a.get("name", ""))
            for a in pp_abilities[:10]
            if isinstance(a, dict) and a.get("name")
        )
        if ab_str:
            state_lines.append(f"- 主角「{persona_name}」已记录能力：{ab_str}")
    known_comp = prep.get("known_companions") or []
    known_off = prep.get("known_offspring") or []
    known_npcs = prep.get("known_npcs") or []
    if known_comp:
        c_roster = "、".join(
            f"{n['name']}({'💍配偶' if n.get('married') else n['bond']}·好感{n.get('affection', 65)})"
            for n in known_comp
        )
        state_lines.append(f"- 伙伴栏：{c_roster}")
    if known_off:
        o_roster = "、".join(
            f"{c['name']}({c.get('parent_name') or '双亲'}之子·{c.get('age_stage') or '幼年期'})"
            for c in known_off
        )
        state_lines.append(f"- 子嗣栏：{o_roster}")
    if known_npcs:
        n_roster = "、".join(
            f"{n['name']}({n.get('attitude', '中立')}·好感{n.get('affection', 0)})"
            for n in known_npcs[:20]
        )
        state_lines.append(f"- 已知角色栏：{n_roster}")
    dyn_parts.append("\n".join(state_lines))

    if prep.get("memory_summary"):
        dyn_parts.append(f"【前文长期剧情摘要（既定事实，必须严格衔接）】\n{prep['memory_summary']}")
    all_facts: list[str] = []
    if prep.get("pinned_facts"):
        all_facts.extend(f"- {f['text']}" for f in prep["pinned_facts"])
    if prep.get("recalled_facts"):
        all_facts.extend(f"- [F{f.get('floor', '?')}] {f['text']}" for f in prep["recalled_facts"])
    if all_facts:
        dyn_parts.append("【核心关键事实与已消耗资源（严禁违背或重复触发）】\n" + "\n".join(all_facts))
    if prep.get("chapters"):
        ch_lines = ["【已完成章节里程碑】"]
        for ch in prep["chapters"][-6:]:
            ch_lines.append(f"- [F{ch.get('floor', '?')}] {ch.get('note', '')}")
        dyn_parts.append("\n".join(ch_lines))
    if dyn_lore:
        _win_hist = list(prep.get("recent_history") or [])[-16:]
        already_in_window = "\n".join(
            str(m.get("api_content") or "")
            for m in _win_hist
            if isinstance(m, dict) and m.get("role") == "user"
        )
        fresh_lore = [
            f"- [{e['comment']}] {_neutralize_cli_hints(e['content'])}"
            for e in dyn_lore
            if f"- [{e['comment']}] " not in already_in_window
        ]
        if fresh_lore:
            lore_lines = [
                "【本轮命中的世界书词条（若含后期剧透，严格以当前推进幕与前文既定事实为准，严禁提前剧透）】",
                *fresh_lore,
            ]
            dyn_parts.append("\n".join(lore_lines))
    if prep.get("triggered_entities"):
        ent_lines = ["【相关人物/实体档案】"]
        for ent in prep["triggered_entities"]:
            ent_lines.append(
                f"- {ent['name']}（{ent.get('attitude', '中立')} · 好感{ent.get('affection', 0)}）：{ent.get('summary', '')} {ent.get('status', '')}"
            )
        dyn_parts.append("\n".join(ent_lines))
    if prep.get("recalled_memories"):
        rec_lines = ["【回捞的早期历史片段】"]
        for m in prep["recalled_memories"]:
            rec_lines.append(f"- [F{m['floor']} · {m['speaker']}] {m['snippet']}")
        dyn_parts.append("\n".join(rec_lines))

    if isinstance(cg, dict) and cg.get("excerpts") and not act_briefing_cached:
        ch_lo, ch_hi = cg.get("chapter_range") or [0, 0]
        is_full_act = bool(cg.get("is_full_act"))
        scope_lbl = "完整原文" if is_full_act else "跨章精选"
        cg_lines = [
            f"【当前幕原著参考素材（第{ch_lo}～{ch_hi}章{scope_lbl}；请严格忠实还原核心事件顺序、人物性格底色、系统掉宝规则与口癖氛围，严禁魔改关键名场面，严禁重复触发已演完的事件/道具！）】"
        ]
        cg_budget = int(cg.get("budget_chars") or 14000)
        cg_used = 0
        for ex in cg["excerpts"]:
            ch_lbl = ex.get("chapter_title") or f"第{ex.get('chapter')}章"
            txt = str(ex.get("text") or "").strip()
            if not txt:
                continue
            rem = cg_budget - cg_used
            if rem <= 120:
                break
            if len(txt) > rem:
                txt = txt[:rem].rstrip() + "……"
            cg_lines.append(f"--- {ch_lbl} ---\n{txt}")
            cg_used += len(txt)
        if len(cg_lines) > 1:
            block_txt = "\n".join(cg_lines)
            if act_id_key:
                block_txt = f'<act_source_grounding act="{act_id_key}">\n{block_txt}\n</act_source_grounding>'
            dyn_parts.append(block_txt)
        radar_alerts = cg.get("foreshadowing_radar") or []
        if isinstance(radar_alerts, list) and radar_alerts:
            r_lines = [
                "【🔭 后期重戏人物雷达（零剧透防写死预警：以下本幕新露面人物在后文高频回归，请保留身份悬念与互动钩子，切勿当一次性路人草率打发或写死）】"
            ]
            for ra in radar_alerts[:5]:
                r_lines.append(
                    f"- 「{ra.get('name', '')}」：后文共回归 {ra.get('future_hits', 0)} 次（跨越 {ra.get('future_chapters', 0)} 章）"
                )
            dyn_parts.append("\n".join(r_lines))

    if dice_check:
        sign = "+" if int(dice_check.get("stat_bonus", 0)) >= 0 else ""
        dyn_parts.append(
            "【本轮后台 d100 检定结果（请严格按此成败演绎剧情）】\n"
            f"- 行动：{dice_check.get('action')} | 属性：{dice_check.get('stat_name')} | "
            f"掷骰：d100({dice_check.get('raw_roll')}) {sign}{dice_check.get('stat_bonus')} = {dice_check.get('total')} vs DC {dice_check.get('difficulty')} → {dice_check.get('emoji', '')} {dice_check.get('label')}\n"
            f"- 演绎指导：{dice_check.get('guidance', '')}"
        )

    stall_turns = int(prep.get("stall_turns") or 0)
    if stall_turns >= 3:
        st_loc = str(st.get("location") or "当前地点").strip()
        st_time = str(st.get("time") or "当前时间").strip()
        dyn_parts.append(
            f"【⚡ 节奏推进提醒（系统防停滞检测）】\n"
            f"当前场景（{st_loc} / {st_time}）已连续停留 {stall_turns} 轮，严禁继续围绕同一细节或同一物件原地打转！"
            "本轮必须带来实质剧情推进、引入本幕合理事件或推动时间/地点向前流动（并务必在 <tavern_meta> 中如实更新新的 location 与 time）；"
            "注意：严禁为了推进而提前剧透尚未到来的后续幕人物或事件！"
            '若当前幕核心目标已达成，请在 <tavern_meta> 中输出 "act_next": true 切入下一幕。'
        )

    # Tail Ephemeral Context ONLY (strictly outside static system_prompt to preserve 97.7%~98.1% Prefix Cache)
    ts_tail = str(prep.get("time_sense_tail") or "").strip()
    if ts_tail:
        dyn_parts.append(ts_tail)

    avail_sprites = prep.get("available_sprites") or []
    if isinstance(avail_sprites, list) and len(avail_sprites) > 1:
        dyn_parts.append(
            f"[STAGE_SPRITES: 当前角色可用差分={','.join(str(x) for x in avail_sprites[:8])}；"
            "情绪变化时可在段落开头附极简标签〈立绘:情绪〉触发舞台变脸]"
        )

    # Build multi-turn messages from recent_history (replaying exact historical `api_content` for BOTH
    # user and assistant nodes aligns provider Prefix Caching all the way to the previous assistant end;
    # evict completed past-act grounding automatically in Direct-Read mode or once 2+ past acts accumulate)
    from .direct_read import evict_completed_act_grounding

    is_direct_read = bool(isinstance(sc, dict) and sc.get("direct_read_mode"))
    past_grounding_count = 0
    for h_item in history:
        if h_item.get("role") != "user":
            continue
        h_txt = str(h_item.get("api_content") or "")
        if ("<act_source_grounding" in h_txt or "【当前幕原著参考素材（第" in h_txt) and not (
            act_id_key and f"[ACT_BRIEFING:{act_id_key}:" in h_txt
        ):
            past_grounding_count += 1
    should_evict_past_acts = is_direct_read or past_grounding_count >= 2

    messages: list[dict[str, str]] = []
    for idx, item in enumerate(history):
        role = "assistant" if item.get("role") == "assistant" else "user"
        is_swipe_target_user = as_swipe and idx == len(history) - 1 and role == "user"
        if not is_swipe_target_user:
            content = str(item.get("api_content") or item.get("content") or "")
            if should_evict_past_acts and role == "user" and content.strip():
                content = evict_completed_act_grounding(content, active_act_id=act_id_key)
        else:
            content = str(item.get("content") or "")
        if not content.strip():
            continue
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})

    if not as_swipe:
        if messages and messages[-1]["role"] == "user":
            messages[-1]["content"] += "\n\n" + user_input
        else:
            messages.append({"role": "user", "content": user_input})
    elif not messages or messages[-1]["role"] != "user":
        messages.append({"role": "user", "content": user_input or "请换一种演绎方式重新书写这一楼剧情。"})

    # Ensure messages[0] is always "user" (strictly required by Anthropic/Gemini/DeepSeek-Reasoner and 100% static for caching)
    if messages and messages[0]["role"] == "assistant":
        messages.insert(0, {"role": "user", "content": "[开始故事]"})

    # Always place author_note, director_outline & single-turn guided_instruction in per-turn dyn_parts so static prefix & history stay 100% immutable for Prefix Caching
    an_text = str(prep.get("author_note") or "").strip()
    if an_text:
        dyn_parts.append(f"[作者注释（最高优先级引导）：{an_text}]")
    dir_outline_text = str(director_outline or "").strip()
    if dir_outline_text:
        dyn_parts.append(
            f"[🎬 幕后导演本轮节拍规划（仅作剧情推进骨架参考，请自然融入叙述与对白，严禁照抄提纲或暴露本提示）：\n{dir_outline_text}]"
        )
    guided_text = str(guided_instruction or "").strip()
    if guided_text:
        dyn_parts.append(f"[🎯 本轮临时导演指令（仅本轮生效·最高优先级）：{guided_text}]")

    # Attach dynamic context prefix + clearly highlighted user input + compact protocol anchor
    if messages and messages[-1]["role"] == "user":
        cur_user_text = messages[-1]["content"]
        prefix = ""
        if dyn_parts:
            prefix = "<turn_context>\n" + "\n\n".join(dyn_parts) + "\n</turn_context>\n\n"
        # Detect explicit OOC pacing / scene-advance commands so models never stay stuck on a beat
        ooc_advance_re = re.compile(
            r"(推进剧情|快进|跳过|卡在这|别卡|换场景|切换场景|下一幕|别水|不要重复|别磨蹭|离开这里|结束这段|直接进入)"
        )
        ooc_override = ""
        if ooc_advance_re.search(cur_user_text):
            ooc_override = (
                "\n[⚡ 最高优先级导演覆写：玩家已明确要求立刻推进剧情/跳出当前卡点！"
                "本轮无条件覆盖任何慢节奏限制，立刻结束当前原地对话与细节磨蹭，干脆推动进入下一个实质事件或场景！]"
            )
        length_hint = PROSE_LENGTH_MODES.get(str(length_mode or "").strip().lower(), "")
        suffix = ""
        if length_hint:
            suffix += f"\n\n{length_hint}"
        if enable_meta_sync:
            cur_floor = int(prep.get("next_floor") or prep.get("floor") or 0)
            mem_hint = (
                "请同步更新 summary 与 facts。"
                if (cur_floor >= 10 and (cur_floor % 10 in (0, 1) or not prep.get("memory_summary")))
                else ""
            )
            suffix += (
                '\n\n[协议提醒：正文结束后另起一行输出 <tavern_meta>{"choices":["A. ...","B. ...","C. ..."],...}</tavern_meta>；'
                "凡本轮发生变动的 location/time/mood/custom(余额·技能)/affection_delta/char_aff 必须如实同步，未变动字段再省略。"
                f"{mem_hint}]"
            )
        user_block = f"【玩家本轮输入（最高优先级，必须直接响应）】\n{cur_user_text}{ooc_override}"
        messages[-1]["content"] = f"{prefix}{user_block}{suffix}"

    return system_prompt, messages


_CHOICE_LINE_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:\*\*|__)?([A-E])(?:[\.。、:：\)]\s*|\s+)(?:\*\*|__)?\s*(.+?)\s*$"
)
_CHOICE_SEP_RE = re.compile(r"^\s*(?:[-*_—=]{3,}|[【\[]?\s*(?:行动选项|可选行动|接下来|选项|你的选择)\s*[】\]]?[：:]?)\s*$")


def _extract_trailing_prose_choices(prose: str) -> tuple[str, list[str]]:
    """Detect trailing A./B./C. option block at the end of prose and lift it into clickable choices."""
    lines = prose.rstrip().splitlines()
    if len(lines) < 2:
        return prose.strip(), []

    matched: list[tuple[int, str, str]] = []
    idx = len(lines) - 1
    while idx >= 0:
        line = lines[idx].strip()
        if not line:
            if matched:
                idx -= 1
                continue
            idx -= 1
            continue
        m = _CHOICE_LINE_RE.match(lines[idx])
        if m:
            letter = m.group(1).upper()
            body = re.sub(r"\*\*|__", "", m.group(2).strip()).strip()
            body = re.sub(r"^\*+|\*+$", "", body).strip()
            if body:
                matched.append((idx, letter, f"{letter}. {body}"))
                idx -= 1
                continue
        break

    if len(matched) < 2 or len(matched) > 5:
        return prose.strip(), []

    matched.reverse()
    letters = [x[1] for x in matched]
    expected = [chr(ord("A") + i) for i in range(len(letters))]
    if letters != expected:
        return prose.strip(), []

    cut_idx = matched[0][0]
    while cut_idx > 0 and (not lines[cut_idx - 1].strip() or _CHOICE_SEP_RE.match(lines[cut_idx - 1])):
        cut_idx -= 1
    cleaned = "\n".join(lines[:cut_idx]).rstrip()
    return cleaned, [x[2] for x in matched]


def _clean_choice_text(text: str) -> str:
    s = re.sub(r"\*\*|__", "", str(text or "")).strip()
    return re.sub(r"^\*+|\*+$", "", s).strip()


def extract_streaming_choices(meta_buf: str) -> tuple[list[str], str, bool]:
    """Quote-aware streaming parser for `"choices": [...]` inside partial `<tavern_meta>` JSON.

    Properly handles brackets like `[接应]` inside JSON strings and yields completed choices
    plus the currently-streaming partial choice as tokens arrive.
    Returns `(completed_choices, partial_choice, array_closed)`.
    """
    m = re.search(r'"choices"\s*:\s*\[', meta_buf)
    if not m:
        return [], "", False

    i = m.end()
    n = len(meta_buf)
    completed: list[str] = []
    partial = ""
    array_closed = False

    while i < n:
        ch = meta_buf[i]
        if ch in " \t\r\n,":
            i += 1
            continue
        if ch == "]":
            array_closed = True
            break
        if ch == '"':
            start = i
            i += 1
            escaped = False
            closed = False
            while i < n:
                c = meta_buf[i]
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    closed = True
                    i += 1
                    break
                i += 1
            if closed:
                raw_lit = meta_buf[start:i]
                try:
                    val = json.loads(raw_lit)
                except json.JSONDecodeError:
                    val = raw_lit[1:-1]
                cleaned = _clean_choice_text(val)
                if cleaned:
                    completed.append(cleaned)
            else:
                # Currently streaming inside this JSON string literal
                raw_part = meta_buf[start + 1 :]
                # Unescape common sequences safely for live preview
                raw_part = raw_part.rstrip("\\")
                try:
                    val = json.loads('"' + raw_part + '"')
                except json.JSONDecodeError:
                    val = raw_part.replace('\\"', '"').replace("\\n", " ")
                partial = _clean_choice_text(val)
                break
        else:
            # Unexpected non-string token; advance to avoid infinite loop
            i += 1

    return completed, partial, array_closed


def _escape_control_chars_in_json(raw: str) -> str:
    """Escape raw unescaped newlines/tabs/control chars inside JSON double-quoted strings."""
    if not raw:
        return raw
    out: list[str] = []
    in_str = False
    escaped = False
    for ch in raw:
        if in_str:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            elif ord(ch) < 0x20:
                out.append(f"\\u{ord(ch):04x}")
            else:
                out.append(ch)
        else:
            out.append(ch)
            if ch == '"':
                in_str = True
    return "".join(out)


def _safe_json_loads(raw: str) -> Any:
    """Parse JSON with control-character escaping and trailing-comma cleanup for long LLM outputs."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fixed = _escape_control_chars_in_json(raw)
        if fixed != raw:
            try:
                return json.loads(fixed)
            except json.JSONDecodeError:
                pass
        cleaned = re.sub(r",(\s*[}\]])", r"\1", fixed)
        if cleaned != fixed:
            return json.loads(cleaned)
        raise


def parse_tavern_meta(full_text: str) -> tuple[str, dict[str, Any]]:
    """Strip trailing <tavern_meta>...</tavern_meta> JSON block from prose and parse it safely."""
    idx = full_text.lower().find(META_OPEN_TAG)
    meta: dict[str, Any] = {}
    if idx < 0:
        prose = full_text.strip()
    else:
        prose = full_text[:idx].rstrip()
        tail = full_text[idx + len(META_OPEN_TAG):]
        end_idx = tail.lower().find(META_CLOSE_TAG)
        raw_json = (tail[:end_idx] if end_idx >= 0 else tail).strip()
        # Strip optional markdown code fences inside tag
        raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json, flags=re.IGNORECASE).strip()
        if raw_json:
            try:
                obj = _safe_json_loads(raw_json)
                if isinstance(obj, dict):
                    meta = obj
            except json.JSONDecodeError:
                # Try extracting first {...} object
                m = re.search(r"\{[\s\S]*\}", raw_json)
                if m:
                    try:
                        obj = _safe_json_loads(m.group(0))
                        if isinstance(obj, dict):
                            meta = obj
                    except json.JSONDecodeError:
                        meta = {}
                # Partial-JSON recovery (e.g. if max_tokens truncated <tavern_meta> mid-way)
                if not meta:
                    done_ch, _, _ = extract_streaming_choices(raw_json)
                    if done_ch:
                        meta["choices"] = done_ch
                    for field in ("title", "mood", "location", "time"):
                        fm = re.search(rf'"{field}"\s*:\s*"([^"]+)"', raw_json)
                        if fm:
                            meta[field] = fm.group(1).strip()

    # Fallback / deduplicate trailing plain-text A./B./C. choices so clickable choices always appear cleanly
    cleaned_prose, trailing_choices = _extract_trailing_prose_choices(prose)
    if trailing_choices:
        existing = [_clean_choice_text(c) for c in (meta.get("choices") or []) if _clean_choice_text(c)]
        if not existing:
            meta["choices"] = trailing_choices
        else:
            meta["choices"] = existing
        prose = cleaned_prose
    elif isinstance(meta.get("choices"), list):
        meta["choices"] = [_clean_choice_text(c) for c in meta["choices"] if _clean_choice_text(c)]

    return prose, meta


def _diagnose_http_error_zh(code: int, raw_msg: str) -> str:
    """Append concise, actionable Chinese diagnostics for high-frequency API HTTP errors."""
    msg = str(raw_msg or "").strip()
    low = msg.lower()
    if code == 401 or "invalid_api_key" in low or "authentication" in low or "incorrect api key" in low:
        hint = "API Key 无效或格式有误（请检查是否漏掉 sk- 前缀、多复制空格或选错服务商）"
    elif code == 402 or "insufficient balance" in low or "insufficient_quota" in low or "balance" in low and "insufficient" in low:
        hint = "服务商账号余额不足，请前往对应控制台充值（或改用智谱/硅基流动免费模型）"
    elif code == 403:
        hint = "无权访问该接口（常见于地区限制/未开代理，或该 Key 未开通此模型权限）"
    elif code == 404 or "model_not_found" in low:
        hint = "模型名称不存在或接口地址少/多写了 /v1，请点「🔍 拉取模型」选择可用模型"
    elif code == 429 or "rate limit" in low or "too many requests" in low:
        hint = "接口触发限流或并发受限，请稍等几秒重试"
    else:
        hint = ""
    base = f"HTTP {code}: {msg}" if msg else f"HTTP {code}"
    return f"{hint}（{base}）" if hint else base


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        body = ""
    raw_msg = str(exc.reason or "")
    if body:
        try:
            obj = json.loads(body)
            if isinstance(obj, dict):
                err = obj.get("error")
                if isinstance(err, dict) and err.get("message"):
                    raw_msg = str(err["message"])
                elif isinstance(err, str):
                    raw_msg = err
                elif obj.get("message"):
                    raw_msg = str(obj["message"])
                else:
                    raw_msg = body[:240]
            else:
                raw_msg = body[:240]
        except Exception:
            raw_msg = body[:240]
    return _diagnose_http_error_zh(int(exc.code), raw_msg)


def _build_stream_request(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, Any]],
) -> urllib.request.Request:
    provider = str(profile.get("provider") or "openai_compat").lower()
    base = str(profile.get("base_url") or "").rstrip("/")
    api_key = str(profile.get("api_key") or "").strip()
    model = str(profile.get("model") or "").strip()
    temperature = float(profile.get("temperature", 0.85))
    max_tokens = int(profile.get("max_tokens", 6144))
    top_p = float(profile.get("top_p", 0.95))

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Connection": "keep-alive",
        "User-Agent": "AGY-Tavern/2.0",
    }

    effort = str(profile.get("reasoning_effort") or "").strip().lower()

    if provider == "gemini":
        gem_model = model.removeprefix("models/")
        url = f"{base}/models/{gem_model}:streamGenerateContent?alt=sse"
        if api_key:
            headers["x-goog-api-key"] = api_key
        contents = []
        for m in messages:
            parts: list[dict[str, Any]] = []
            txt = str(m.get("content") or "")
            if txt:
                parts.append({"text": txt})
            for img in (m.get("images") or []):
                if isinstance(img, dict) and img.get("data"):
                    parts.append({
                        "inlineData": {
                            "mimeType": str(img.get("mime") or "image/png"),
                            "data": str(img["data"]),
                        }
                    })
            if not parts:
                parts.append({"text": ""})
            contents.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
        gen_cfg: dict[str, Any] = {
            "temperature": temperature,
            "topP": top_p,
            "maxOutputTokens": max_tokens,
        }
        if effort in ("none", "minimal", "low", "medium", "high", "max"):
            gem_budgets = {"none": 0, "minimal": 0, "low": 1024, "medium": 4096, "high": 8192, "max": 16384}
            budget = gem_budgets[effort]
            gen_cfg["thinkingConfig"] = {"thinkingBudget": budget, "includeThoughts": budget > 0}
            if budget > 0:
                gen_cfg["maxOutputTokens"] = max(max_tokens, budget + 4096)
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
            "safetySettings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_CIVIC_INTEGRITY", "threshold": "BLOCK_NONE"},
            ],
        }
    elif provider == "anthropic":
        url = base if base.endswith("/messages") else f"{base}/messages"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        ant_msgs: list[dict[str, Any]] = []
        for m in messages:
            imgs = [im for im in (m.get("images") or []) if isinstance(im, dict) and im.get("data")]
            txt = str(m.get("content") or "")
            if imgs:
                blocks: list[dict[str, Any]] = [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": str(im.get("mime") or "image/png"),
                            "data": str(im["data"]),
                        },
                    }
                    for im in imgs
                ]
                if txt:
                    blocks.append({"type": "text", "text": txt})
                ant_msgs.append({"role": m["role"], "content": blocks})
            else:
                ant_msgs.append({"role": m["role"], "content": txt})
        if ant_msgs:
            # Place explicit Anthropic cache breakpoint on the last non-empty message (maximizes incremental prefix reuse).
            for target_msg in reversed(ant_msgs):
                mc = target_msg.get("content")
                if isinstance(mc, list) and mc:
                    target_msg["content"][-1] = {
                        **mc[-1],
                        "cache_control": {"type": "ephemeral"},
                    }
                    break
                if isinstance(mc, str) and mc:
                    target_msg["content"] = [
                        {
                            "type": "text",
                            "text": mc,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ]
                    break
        payload = {
            "model": model,
            "system": [
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": ant_msgs,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        if effort in ("low", "medium", "high", "max"):
            ant_budgets = {"low": 2048, "medium": 4096, "high": 8192, "max": 16384}
            budget = ant_budgets[effort]
            if max_tokens <= budget:
                payload["max_tokens"] = budget + 2048
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            payload["temperature"] = 1.0  # Anthropic API requires temperature=1 when extended thinking is enabled
        elif effort in ("none", "minimal"):
            payload["thinking"] = {"type": "disabled"}
    else:
        is_kobold = is_koboldcpp_endpoint(profile)
        is_trial = is_community_trial_profile(profile)
        eff_base = _normalize_koboldcpp_v1_base(base) if is_kobold else base
        url = eff_base if eff_base.endswith("/chat/completions") else f"{eff_base}/chat/completions"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if is_trial:
            headers["X-AGY-Client"] = "AGY-Tavern/0.8.3"
        base_low = base.lower()
        model_low = model.lower()
        is_glm = ("bigmodel.cn" in base_low) or ("z.ai" in base_low) or model_low.startswith("glm-")
        is_deepseek = ("deepseek" in base_low) or model_low.startswith("deepseek")
        is_reasoning_model = (
            ("reasoner" in model_low)
            or ("r1" in model_low)
            or ("qwq" in model_low)
            or ("glm-5.3" in model_low)
            or model_low.startswith(("o1", "o3", "o4"))
        )

        # In OpenAI-compat / DeepSeek / GLM APIs, max_tokens is SHARED between reasoning_content and final prose!
        # Auto-boost max_tokens when high/max reasoning is enabled or on native reasoning models so thinking never starves story output.
        eff_max_tokens = min(max_tokens, 2048) if is_trial else max_tokens
        if not profile.get("_max_tokens_clamped") and not is_trial:
            if effort == "max":
                eff_max_tokens = max(max_tokens, 32768)
            elif effort == "high" or is_reasoning_model:
                eff_max_tokens = max(max_tokens, 16384)
            elif effort == "medium":
                eff_max_tokens = max(max_tokens, 8192)

        oai_msgs: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            imgs = [im for im in (m.get("images") or []) if isinstance(im, dict) and im.get("data")]
            txt = str(m.get("content") or "")
            if imgs:
                content_parts: list[dict[str, Any]] = []
                if txt:
                    content_parts.append({"type": "text", "text": txt})
                for im in imgs:
                    mime = str(im.get("mime") or "image/png")
                    content_parts.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{im['data']}"},
                    })
                oai_msgs.append({"role": m["role"], "content": content_parts})
            else:
                oai_msgs.append({"role": m["role"], "content": txt})

        payload = {
            "model": model,
            "messages": oai_msgs,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": eff_max_tokens,
            "stream": True,
        }
        if not profile.get("_no_stream_options") and not is_kobold:
            payload["stream_options"] = {"include_usage": True}

        # Safe min_p injection (ONLY when explicitly non-null AND backend supports min_p or force_min_p=True)
        min_p_val = _parse_optional_float(profile.get("min_p"), 0.0, 1.0)
        if min_p_val is not None and supports_min_p(profile):
            payload["min_p"] = min_p_val

        # Optional anti-repetition penalties (default None = omitted; preserves legacy unconfigured DeepSeek fallback)
        has_explicit_fp = "frequency_penalty" in profile
        has_explicit_pp = "presence_penalty" in profile
        fp_val = _parse_optional_float(profile.get("frequency_penalty"), -2.0, 2.0)
        pp_val = _parse_optional_float(profile.get("presence_penalty"), -2.0, 2.0)

        if fp_val is not None:
            if fp_val != 0.0:
                payload["frequency_penalty"] = fp_val
        elif not has_explicit_fp and is_deepseek and not is_reasoning_model and not profile.get("_max_tokens_clamped"):
            payload["frequency_penalty"] = 0.35

        if pp_val is not None:
            if pp_val != 0.0:
                payload["presence_penalty"] = pp_val
        elif not has_explicit_pp and is_deepseek and not is_reasoning_model and not profile.get("_max_tokens_clamped"):
            payload["presence_penalty"] = 0.25

        # KoboldCpp compatibility: forward/map rep_pen sensibly alongside min_p & OpenAI penalties
        if is_kobold:
            rep_pen_val = _parse_optional_float(profile.get("rep_pen"), 1.0, 3.0)
            if rep_pen_val is not None:
                payload["rep_pen"] = rep_pen_val
            elif fp_val is not None and fp_val > 0.0:
                payload["rep_pen"] = round(1.0 + min(0.5, fp_val * 0.25), 4)
        if is_glm and effort in ("none", "minimal", "low", "medium", "high", "max"):
            if model_low.startswith("glm-5.3"):
                # GLM-5.3 / GLM-5.3-Flash officially enforces thinking=enabled and only accepts low/high/max
                mapped = {"none": "low", "minimal": "low", "medium": "high"}.get(effort, effort)
                payload["thinking"] = {"type": "enabled"}
                payload["reasoning_effort"] = mapped
            else:
                # GLM-4.5 / GLM-5 / GLM-5.2 support thinking=disabled for none/minimal, else enabled + effort
                if effort in ("none", "minimal"):
                    payload["thinking"] = {"type": "disabled"}
                else:
                    payload["thinking"] = {"type": "enabled"}
                    payload["reasoning_effort"] = effort
        elif is_deepseek and effort in ("none", "minimal", "low", "medium", "high", "max"):
            # DeepSeek native thinking switch (prevents HTTP 400 fallback silently re-enabling default thinking).
            if effort in ("none", "minimal"):
                payload["thinking"] = {"type": "disabled"}
            else:
                payload["thinking"] = {"type": "enabled"}
                # DeepSeek thinking mode ignores/rejects temperature & penalty overrides on official API
                if not model_low.startswith("deepseek-reasoner"):
                    payload["reasoning_effort"] = effort
        elif effort in ("none", "minimal", "low", "medium", "high", "max"):
            payload["reasoning_effort"] = effort

    if profile.get("_force_non_stream") and isinstance(payload, dict):
        if "stream" in payload:
            payload["stream"] = False
        payload.pop("stream_options", None)
        if ":streamGenerateContent" in url:
            url = url.replace(":streamGenerateContent?alt=sse", ":generateContent").replace(":streamGenerateContent", ":generateContent")

    return urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )


_SSL_CTX = ssl.create_default_context()


class _KeepAliveConnPool:
    """Thread-safe pure-stdlib HTTP/HTTPS Keep-Alive connection pool keyed by (scheme, host, port, timeout)."""

    def __init__(self, max_per_key: int = 4) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str, int, int], list[http.client.HTTPConnection]] = {}
        self._max_per_key = max_per_key

    def _new_conn(self, scheme: str, host: str, port: int, timeout: int) -> http.client.HTTPConnection:
        if scheme == "https":
            return http.client.HTTPSConnection(host, port, timeout=timeout, context=_SSL_CTX)
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def acquire(
        self, scheme: str, host: str, port: int, timeout: int
    ) -> tuple[http.client.HTTPConnection, bool]:
        key = (scheme, host, port, timeout)
        with self._lock:
            bucket = self._buckets.get(key)
            while bucket:
                conn = bucket.pop()
                if conn.sock is not None:
                    return conn, True
                try:
                    conn.close()
                except Exception:
                    pass
        return self._new_conn(scheme, host, port, timeout), False

    def release(self, key: tuple[str, str, int, int], conn: http.client.HTTPConnection) -> None:
        if conn.sock is None:
            self.discard(conn)
            return
        with self._lock:
            bucket = self._buckets.setdefault(key, [])
            if len(bucket) < self._max_per_key:
                bucket.append(conn)
                return
        self.discard(conn)

    def discard(self, conn: http.client.HTTPConnection | None) -> None:
        if conn is None:
            return
        try:
            conn.close()
        except Exception:
            pass


_HTTP_POOL = _KeepAliveConnPool(max_per_key=4)


def _format_http_error(code: int, reason: str, raw_body: bytes) -> str:
    body = raw_body.decode("utf-8", errors="replace").strip() if raw_body else ""
    raw_msg = str(reason or "")
    if body:
        try:
            obj = json.loads(body)
            if isinstance(obj, dict):
                err = obj.get("error")
                if isinstance(err, dict) and err.get("message"):
                    raw_msg = str(err["message"])
                elif isinstance(err, str):
                    raw_msg = err
                elif obj.get("message"):
                    raw_msg = str(obj["message"])
                else:
                    raw_msg = body[:240]
            else:
                raw_msg = body[:240]
        except Exception:
            raw_msg = body[:240]
    return _diagnose_http_error_zh(int(code), raw_msg)


_SENSITIVE_AUTH_HEADERS = frozenset(
    {"authorization", "x-api-key", "x-goog-api-key", "api-key", "cookie", "proxy-authorization"}
)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _should_use_system_proxy(url: str) -> bool:
    """Return True when system/env proxy applies to `url` (skipping local loopback & bypass hosts)."""
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower()
    if not host or host in _LOOPBACK_HOSTS:
        return False
    proxies = urllib.request.getproxies() or {}
    if not (proxies.get(scheme) or proxies.get("all")):
        return False
    try:
        if urllib.request.proxy_bypass(host):
            return False
    except Exception:
        pass
    return True


def _strip_sensitive_headers(headers: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in _SENSITIVE_AUTH_HEADERS}


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTPS->HTTP downgrade and strip auth headers across origin changes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_p = urllib.parse.urlsplit(req.full_url)
        new_p = urllib.parse.urlsplit(newurl)
        old_scheme = (old_p.scheme or "").lower()
        new_scheme = (new_p.scheme or "").lower()
        if old_scheme == "https" and new_scheme != "https":
            raise RuntimeError("安全拦截：拒绝从 HTTPS 重定向降级到非加密 HTTP")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        old_port = old_p.port or (443 if old_scheme == "https" else 80)
        new_port = new_p.port or (443 if new_scheme == "https" else 80)
        if (
            old_scheme != new_scheme
            or (old_p.hostname or "").lower() != (new_p.hostname or "").lower()
            or old_port != new_port
        ):
            for hk in list(new_req.headers.keys()):
                if hk.lower() in _SENSITIVE_AUTH_HEADERS:
                    del new_req.headers[hk]
            for hk in list(new_req.unredirected_hdrs.keys()):
                if hk.lower() in _SENSITIVE_AUTH_HEADERS:
                    del new_req.unredirected_hdrs[hk]
        return new_req


def _open_via_system_proxy(req: urllib.request.Request, timeout: int) -> Any:
    """Open request through urllib so Windows system proxy / HTTP(S)_PROXY works seamlessly."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(),
        urllib.request.HTTPSHandler(context=_SSL_CTX),
        _SafeRedirectHandler(),
    )
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as err:
        return err


def _open_keepalive_stream(
    req: urllib.request.Request,
    timeout: int,
    max_redirects: int = 5,
) -> tuple[tuple[str, str, int, int] | None, http.client.HTTPConnection | None, Any]:
    """Send a Request over Keep-Alive pool (or system proxy fallback) with safe redirects & no timeout retry."""
    cur_url = req.full_url
    if _should_use_system_proxy(cur_url):
        return None, None, _open_via_system_proxy(req, timeout=timeout)

    method = req.get_method()
    body = req.data if isinstance(req.data, (bytes, bytearray)) else (req.data.encode("utf-8") if req.data else None)
    base_headers = dict(req.header_items())

    for _ in range(max_redirects + 1):
        parsed = urllib.parse.urlsplit(cur_url)
        scheme = (parsed.scheme or "https").lower()
        if scheme not in ("http", "https"):
            raise RuntimeError(f"不支持的协议：{scheme}")
        host = parsed.hostname
        if not host:
            raise RuntimeError(f"无效的 API 地址：{cur_url}")
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        req_headers = {k: v for k, v in base_headers.items() if k.lower() != "host"}
        req_headers.setdefault("Connection", "keep-alive")
        if body is not None:
            req_headers["Content-Length"] = str(len(body))

        key = (scheme, host, port, timeout)
        conn, from_pool = _HTTP_POOL.acquire(scheme, host, port, timeout)
        try:
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
        except TimeoutError:
            _HTTP_POOL.discard(conn)
            raise
        except (
            http.client.RemoteDisconnected,
            http.client.BadStatusLine,
            BrokenPipeError,
            ConnectionResetError,
            ConnectionAbortedError,
            OSError,
        ):
            _HTTP_POOL.discard(conn)
            if not from_pool:
                raise
            # Stale pooled socket: transparently retry once on a fresh TCP/TLS connection
            conn = _HTTP_POOL._new_conn(scheme, host, port, timeout)
            try:
                conn.request(method, path, body=body, headers=req_headers)
                resp = conn.getresponse()
            except Exception:
                _HTTP_POOL.discard(conn)
                raise

        if resp.status in (301, 302, 307, 308):
            location = resp.getheader("Location")
            try:
                resp.read()
            except Exception:
                _HTTP_POOL.discard(conn)
            else:
                if resp.will_close or (resp.getheader("Connection") or "").lower() == "close":
                    _HTTP_POOL.discard(conn)
                else:
                    _HTTP_POOL.release(key, conn)
            if not location:
                raise RuntimeError(f"HTTP {resp.status}: 缺少重定向 Location")
            next_url = urllib.parse.urljoin(cur_url, location)
            next_p = urllib.parse.urlsplit(next_url)
            next_scheme = (next_p.scheme or "").lower()
            if scheme == "https" and next_scheme != "https":
                raise RuntimeError("安全拦截：拒绝从 HTTPS 重定向降级到非加密 HTTP")
            next_host = (next_p.hostname or "").lower()
            next_port = next_p.port or (443 if next_scheme == "https" else 80)
            if (next_scheme, next_host, next_port) != (scheme, host.lower(), port):
                base_headers = _strip_sensitive_headers(base_headers)
            cur_url = next_url
            continue

        return key, conn, resp

    raise RuntimeError("API 重定向次数过多")


def _normalize_finish_reason(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    up = s.upper()
    if up in ("LENGTH", "MAX_TOKENS", "MAX_TOKEN", "MODEL_CONTEXT_WINDOW_EXCEEDED"):
        return "LENGTH"
    if up in ("STOP", "END_TURN", "STOP_SEQUENCE"):
        return "STOP"
    if up in ("CONTENT_FILTER", "SAFETY", "PROHIBITED_CONTENT"):
        return up
    return up


def _update_usage_from_chunk(
    provider: str,
    chunk: dict[str, Any],
    usage_out: dict[str, Any] | None,
) -> None:
    """Extract prompt/cache token counts and unified finish_reason from OpenAI/DeepSeek/GLM, Anthropic, or Gemini chunks."""
    if usage_out is None or not isinstance(chunk, dict):
        return
    if provider == "gemini":
        pf = chunk.get("promptFeedback")
        if isinstance(pf, dict):
            br = str(pf.get("blockReason") or "").strip()
            if br:
                usage_out["block_reason"] = br
            brm = str(pf.get("blockReasonMessage") or "").strip()
            if brm:
                usage_out["block_reason_message"] = brm
        cands = chunk.get("candidates")
        if isinstance(cands, list) and cands and isinstance(cands[0], dict):
            fr = str(cands[0].get("finishReason") or "").strip()
            if fr:
                usage_out["finish_reason"] = _normalize_finish_reason(fr)
            fm = str(cands[0].get("finishMessage") or "").strip()
            if fm:
                usage_out["finish_message"] = fm
        u = chunk.get("usageMetadata")
        if isinstance(u, dict):
            pt = u.get("promptTokenCount")
            if isinstance(pt, (int, float)) and int(pt) > 0:
                usage_out["prompt_tokens"] = int(pt)
            ct = u.get("cachedContentTokenCount")
            if isinstance(ct, (int, float)) and int(ct) >= 0:
                if int(ct) > 0 or "cached_tokens" not in usage_out:
                    usage_out["cached_tokens"] = int(ct)
            ot = u.get("candidatesTokenCount")
            if isinstance(ot, (int, float)) and int(ot) > 0:
                usage_out["completion_tokens"] = int(ot)
            rt = u.get("thoughtsTokenCount")
            if isinstance(rt, (int, float)) and int(rt) > 0:
                usage_out["reasoning_tokens"] = int(rt)
        return
    if provider == "anthropic":
        sr = ""
        if isinstance(chunk.get("delta"), dict) and chunk["delta"].get("stop_reason"):
            sr = str(chunk["delta"].get("stop_reason") or "").strip()
        elif isinstance(chunk.get("message"), dict) and chunk["message"].get("stop_reason"):
            sr = str(chunk["message"].get("stop_reason") or "").strip()
        elif chunk.get("stop_reason"):
            sr = str(chunk.get("stop_reason") or "").strip()
        if sr:
            usage_out["finish_reason"] = _normalize_finish_reason(sr)
        u = None
        if chunk.get("type") == "message_start" and isinstance(chunk.get("message"), dict):
            u = chunk["message"].get("usage")
        elif isinstance(chunk.get("usage"), dict):
            u = chunk.get("usage")
        if isinstance(u, dict):
            inp = int(u.get("input_tokens") or 0)
            c_read = int(u.get("cache_read_input_tokens") or 0)
            c_create = int(u.get("cache_creation_input_tokens") or 0)
            total_pt = inp + c_read + c_create
            if total_pt > 0:
                usage_out["prompt_tokens"] = total_pt
            if c_read > 0 or ("cache_read_input_tokens" in u and "cached_tokens" not in usage_out):
                usage_out["cached_tokens"] = c_read
            ot = u.get("output_tokens")
            if isinstance(ot, (int, float)) and int(ot) > 0:
                usage_out["completion_tokens"] = int(ot)
        return
    # OpenAI / DeepSeek / GLM compatible
    choices = chunk.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        fr = str(choices[0].get("finish_reason") or "").strip()
        if fr:
            usage_out["finish_reason"] = _normalize_finish_reason(fr)
    u = chunk.get("usage")
    if isinstance(u, dict):
        pt = u.get("prompt_tokens")
        if isinstance(pt, (int, float)) and int(pt) > 0:
            usage_out["prompt_tokens"] = int(pt)
        ct = u.get("prompt_cache_hit_tokens")
        if ct is None and isinstance(u.get("prompt_tokens_details"), dict):
            ct = u["prompt_tokens_details"].get("cached_tokens")
        if isinstance(ct, (int, float)) and int(ct) >= 0:
            if int(ct) > 0 or "cached_tokens" not in usage_out:
                usage_out["cached_tokens"] = int(ct)
        ot = u.get("completion_tokens")
        if isinstance(ot, (int, float)) and int(ot) > 0:
            usage_out["completion_tokens"] = int(ot)
        ct_det = u.get("completion_tokens_details")
        rt = ct_det.get("reasoning_tokens") if isinstance(ct_det, dict) else u.get("reasoning_tokens")
        if isinstance(rt, (int, float)) and int(rt) > 0:
            usage_out["reasoning_tokens"] = int(rt)


def _estimate_tokens_fast(text: str) -> int:
    """Zero-dependency token estimator (~0.62 tok/CJK char, ~0.28 tok/ASCII char)."""
    s = str(text or "")
    if not s:
        return 0
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    other = len(s) - cjk
    return max(1, int(round(cjk * 0.65 + other * 0.28)))


def build_prompt_inspection(
    system_prompt: str,
    messages: list[dict[str, Any]],
    prep: dict[str, Any] | None = None,
    usage_out: dict[str, Any] | None = None,
    *,
    guided_instruction: str = "",
    model: str = "",
) -> dict[str, Any]:
    """Build a read-only Prompt & Prefix-Cache Inspector breakdown without mutating prompts."""
    sys_txt = str(system_prompt or "")
    hist_msgs = messages[:-1] if len(messages) > 1 else []
    tail_msg = str(messages[-1].get("content") or "") if messages else ""
    hist_chars = sum(len(str(m.get("content") or "")) for m in hist_msgs)
    sys_chars = len(sys_txt)
    tail_chars = len(tail_msg)

    sys_tok = _estimate_tokens_fast(sys_txt)
    hist_tok = sum(_estimate_tokens_fast(str(m.get("content") or "")) for m in hist_msgs)
    tail_tok = _estimate_tokens_fast(tail_msg)

    triggered_lore: list[dict[str, Any]] = []
    seen_lore_keys: set[str] = set()
    if isinstance(prep, dict):
        for item in list(prep.get("triggered_lore") or []) + list(prep.get("static_lore") or []):
            if not isinstance(item, dict):
                continue
            comment = str(item.get("comment") or "未命名词条")
            dedup_key = str(item.get("entry_key") or comment)
            if dedup_key in seen_lore_keys or comment in seen_lore_keys:
                continue
            seen_lore_keys.add(dedup_key)
            seen_lore_keys.add(comment)
            triggered_lore.append(
                {
                    "comment": comment,
                    "constant": bool(item.get("constant")),
                    "chars": len(str(item.get("content") or "")),
                    "est_tokens": _estimate_tokens_fast(str(item.get("content") or "")),
                }
            )

    u = usage_out if isinstance(usage_out, dict) else {}
    pt = int(u.get("prompt_tokens") or 0)
    ct = int(u.get("cached_tokens") or 0)
    ot = int(u.get("completion_tokens") or 0)
    hit_pct = round(ct * 100.0 / pt, 1) if pt > 0 else 0.0

    return {
        "model": str(model or ""),
        "system_chars": sys_chars,
        "system_est_tokens": sys_tok,
        "history_turns": len(hist_msgs),
        "history_chars": hist_chars,
        "history_est_tokens": hist_tok,
        "tail_chars": tail_chars,
        "tail_est_tokens": tail_tok,
        "total_chars": sys_chars + hist_chars + tail_chars,
        "total_est_tokens": sys_tok + hist_tok + tail_tok,
        "prompt_tokens": pt,
        "cached_tokens": ct,
        "miss_tokens": max(0, pt - ct) if pt > 0 else 0,
        "completion_tokens": ot,
        "cache_hit_pct": hit_pct,
        "triggered_lore": triggered_lore,
        "guided_instruction": str(guided_instruction or "").strip(),
        "system_preview": sys_txt[:600],
        "tail_preview": tail_msg[:1200],
        "system_full": sys_txt[:500000],
        "tail_full": tail_msg[:500000],
    }


def _empty_diag_suffix(info: dict[str, Any]) -> str:
    parts: list[str] = []
    if "stream_chunks" in info:
        parts.append(f"收到数据块 {int(info.get('stream_chunks') or 0)} 个")
    if info.get("input_tokens_est"):
        parts.append(f"输入约 {int(info.get('input_tokens_est') or 0)} tokens")
    fr = str(info.get("finish_reason") or "").strip()
    parts.append(f"finish_reason={fr or '无'}")
    if info.get("empty_retry"):
        parts.append(f"已自动重试（{info.get('empty_retry')}）")
    return "（诊断：" + "，".join(parts) + "）"


def format_empty_response_reason(
    usage_out: dict[str, Any] | None,
    *,
    thinking_chars: int = 0,
) -> str:
    """Produce an accurate human-readable diagnostic when an LLM returns empty prose."""
    info = usage_out if isinstance(usage_out, dict) else {}
    block_reason = str(info.get("block_reason") or "").strip()
    block_msg = str(info.get("block_reason_message") or "").strip()
    finish_reason = str(info.get("finish_reason") or "").strip()
    finish_msg = str(info.get("finish_message") or "").strip()

    if block_reason:
        reason_map = {
            "SAFETY": "输入内容触发了模型安全拦截（SAFETY）",
            "PROHIBITED_CONTENT": "输入内容触发了平台禁止内容策略（PROHIBITED_CONTENT）",
            "BLOCKLIST": "输入命中了模型关键词屏蔽表（BLOCKLIST）",
            "OTHER": "输入被模型服务端策略拦截（OTHER）",
        }
        human = reason_map.get(block_reason.upper(), f"输入被模型拦截（promptFeedback.blockReason={block_reason}）")
        extra = f"：{block_msg}" if block_msg else ""
        return f"模型拒绝生成：{human}{extra}"

    fr_up = finish_reason.upper()
    if fr_up in ("SAFETY", "PROHIBITED_CONTENT", "SPII", "BLOCKLIST"):
        extra = f"（{finish_msg}）" if finish_msg else ""
        return f"模型输出被安全策略拦截（finishReason={finish_reason}）{extra}，请尝试调整表述或更换模型后重试。"
    if fr_up == "RECITATION":
        return "模型触发了原著版权/复述拦截（finishReason=RECITATION），建议在右侧「📖 原著细节」适当调低原著注入档位或换个切入点重试。"
    if fr_up in ("MAX_TOKENS", "LENGTH"):
        tag = "LENGTH/MAX_TOKENS" if fr_up == "LENGTH" else finish_reason
        if thinking_chars > 0:
            return f"模型思考过程已耗尽全部 max_tokens（finishReason={tag}，共思考 {thinking_chars} 字）导致未输出正文，请在「🔌 API 接入」中将「最大输出 Tokens」调大至 8192 或调低思考深度后重试！"
        return f"模型在输出正文前即达到上限（finishReason={tag}），请在「🔌 API 接入」中调大「最大输出 Tokens」后重试。"
    if finish_reason and fr_up not in ("STOP", "END_TURN"):
        extra = f"（{finish_msg}）" if finish_msg else ""
        return f"模型异常中断且未输出正文（finishReason={finish_reason}）{extra}。"
    if thinking_chars > 0:
        return f"推理模型思考过程已消耗全部 max_tokens（共思考 {thinking_chars} 字）导致未输出正文，请在「🔌 API 接入」中将「最大输出 Tokens」调大至 6144 或 8192 后重试！"
    hint = ""
    if "stream_chunks" in info and int(info.get("stream_chunks") or 0) == 0:
        hint = "；服务端未推送任何数据，多为中转商额度/模型名错误或输入过长被静默丢弃"
    return "模型返回了空内容，请检查 API 配置或模型名称" + hint + _empty_diag_suffix(info)


def _resp_header(resp: Any, name: str) -> str:
    if hasattr(resp, "getheader"):
        val = resp.getheader(name)
        return str(val) if val is not None else ""
    hdrs = getattr(resp, "headers", None)
    if hdrs is not None:
        val = hdrs.get(name)
        return str(val) if val is not None else ""
    return ""


def _raise_embedded_stream_error(chunk: Any) -> None:
    """Raise the real upstream error when an HTTP 200 SSE stream carries an inline error object."""
    if not isinstance(chunk, dict):
        return
    err = chunk.get("error")
    if not err and str(chunk.get("type") or "").lower() == "error":
        err = chunk.get("message") or chunk
    if err:
        if isinstance(err, dict):
            msg = err.get("message") or err.get("msg") or err.get("error") or json.dumps(err, ensure_ascii=False)[:400]
            code = err.get("code") or err.get("type") or err.get("status") or ""
        else:
            msg, code = str(err), ""
        tag = f"[{code}] " if code else ""
        raise RuntimeError(f"API 流式返回错误（HTTP 200 内嵌）：{tag}{msg}")
    base_resp = chunk.get("base_resp")
    if isinstance(base_resp, dict):
        try:
            sc = int(base_resp.get("status_code") or 0)
        except (TypeError, ValueError):
            sc = 0
        if sc != 0:
            raise RuntimeError(f"API 流式返回错误（HTTP 200 内嵌）：[{sc}] {base_resp.get('status_msg') or ''}")


def _is_safety_empty(info: dict[str, Any]) -> bool:
    if str(info.get("block_reason") or "").strip():
        return True
    fr = str(info.get("finish_reason") or "").strip().upper()
    return fr in ("SAFETY", "PROHIBITED_CONTENT", "SPII", "BLOCKLIST", "RECITATION", "CONTENT_FILTER", "LENGTH", "MAX_TOKENS")


def stream_llm_events(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, str]],
    usage_out: dict[str, Any] | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield ('thinking'|'content', delta) events; silently retry once when the stream yields 0 chars.

    Retry strategy (only when nothing was yielded and no safety/length stop was reported):
    1) OpenAI-compatible endpoints still sending stream_options -> strip stream_options and retry streaming;
    2) otherwise -> retry once as a non-streaming request.
    On a still-empty result, usage_out carries stream_chunks / input_tokens_est / finish_reason for diagnosis.
    """
    info: dict[str, Any] = usage_out if isinstance(usage_out, dict) else {}
    try:
        input_est = _estimate_tokens_fast(system_prompt or "") + sum(
            _estimate_tokens_fast(str(m.get("content") or "")) for m in (messages or []) if isinstance(m, dict)
        )
    except Exception:
        input_est = 0
    info["input_tokens_est"] = input_est
    yielded = 0
    for ev in _stream_llm_events_once(profile, system_prompt, messages, info):
        yielded += 1
        yield ev
    if yielded or _is_safety_empty(info):
        return
    provider = str(profile.get("provider") or "openai_compat").lower()
    retry_prof = copy.deepcopy(profile)
    if provider not in ("gemini", "anthropic") and not profile.get("_no_stream_options") and not is_koboldcpp_endpoint(profile):
        retry_prof["_no_stream_options"] = True
        info["empty_retry"] = "剥离 stream_options"
    else:
        retry_prof["_force_non_stream"] = True
        info["empty_retry"] = "切非流式"
    first_chunks = int(info.get("stream_chunks") or 0)
    info.pop("finish_reason", None)
    logger.warning("LLM stream returned 0 chars (chunks=%s, input~%s tok); retrying once via %s", first_chunks, input_est, info["empty_retry"])
    for ev in _stream_llm_events_once(retry_prof, system_prompt, messages, info):
        yield ev
    info["stream_chunks"] = first_chunks + int(info.get("stream_chunks") or 0)


def _stream_llm_events_once(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, str]],
    usage_out: dict[str, Any] | None = None,
) -> Iterator[tuple[str, str]]:
    """Yield ('thinking'|'content', delta) events from OpenAI-compat, Gemini, or Anthropic SSE streams."""
    provider = str(profile.get("provider") or "openai_compat").lower()
    if isinstance(usage_out, dict):
        usage_out["stream_chunks"] = 0
    timeout = int(profile.get("timeout", 120))
    active_prof = profile
    conn_key: tuple[str, str, int, int] | None = None
    conn: http.client.HTTPConnection | None = None
    resp: Any = None
    stripped_reasoning = False
    clamped_tokens = False
    stripped_stream_options = False

    for attempt in range(4):
        req = _build_stream_request(active_prof, system_prompt, messages)
        req_max_tokens = int(active_prof.get("max_tokens", 8192))
        if req.data:
            try:
                req_body_obj = json.loads(req.data.decode("utf-8"))
                if isinstance(req_body_obj, dict):
                    mt_val = req_body_obj.get("max_tokens") or (
                        (req_body_obj.get("generationConfig") or {}).get("maxOutputTokens")
                        if isinstance(req_body_obj.get("generationConfig"), dict)
                        else None
                    )
                    if isinstance(mt_val, int) and mt_val > 0:
                        req_max_tokens = mt_val
            except Exception:
                pass

        try:
            conn_key, conn, resp = _open_keepalive_stream(req, timeout=timeout)
        except TimeoutError as exc:
            raise RuntimeError(f"网络连接超时（>{timeout}s，常见于海外接口未走代理或切后台断连；草稿已保留，可安全重试）：{exc}") from exc
        except urllib.error.URLError as exc:
            low_u = str(exc.reason or exc).lower()
            if isinstance(exc.reason, TimeoutError) or "timed out" in low_u or "errno 110" in low_u:
                raise RuntimeError(f"网络连接超时（>{timeout}s，常见于海外接口未走代理或手机切后台/切网断连；草稿已保留，可安全重试）：{exc.reason}") from exc
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise RuntimeError(f"无法连接 API 地址（请检查网络/代理或 Base URL 是否正确）：{exc}") from exc
        except (OSError, http.client.HTTPException) as exc:
            low_o = str(exc).lower()
            if "timed out" in low_o or "errno 110" in low_o:
                raise RuntimeError(f"网络连接超时（常见于海外接口未走代理或手机切后台/切网断连；草稿已保留，可安全重试）：{exc}") from exc
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise RuntimeError(f"无法连接 API 地址（请检查网络/代理或 Base URL 是否正确）：{exc}") from exc

        status_code = int(getattr(resp, "status", getattr(resp, "code", 200)))
        if status_code >= 400:
            code = status_code
            reason = str(getattr(resp, "reason", ""))
            try:
                raw_err = resp.read()
            except Exception:
                raw_err = b""
                if conn is not None:
                    _HTTP_POOL.discard(conn)
                else:
                    try:
                        resp.close()
                    except Exception:
                        pass
            else:
                if conn is None or conn_key is None:
                    try:
                        resp.close()
                    except Exception:
                        pass
                elif (
                    not resp.isclosed()
                    or resp.will_close
                    or _resp_header(resp, "Connection").lower() == "close"
                ):
                    _HTTP_POOL.discard(conn)
                else:
                    _HTTP_POOL.release(conn_key, conn)
            conn = None
            conn_key = None
            resp = None
            detail = _format_http_error(code, reason, raw_err)
            det_low = detail.lower()
            # Auto-fallback if an endpoint rejects auto-boosted max_tokens with HTTP 400
            if (
                code == 400
                and not clamped_tokens
                and ("max_tokens" in det_low or "max_completion_tokens" in det_low or "output token" in det_low)
            ):
                clamped_tokens = True
                active_prof = copy.deepcopy(active_prof)
                # Exclude echoed request values (>= req_max_tokens) so we always clamp strictly downward
                nums = [
                    int(x)
                    for x in re.findall(r"\b(\d{4,5})\b", detail)
                    if 1024 <= int(x) <= 65536 and int(x) < req_max_tokens
                ]
                if nums:
                    cap = min(nums)
                else:
                    cap = min(8192, max(2048, req_max_tokens // 2))
                    if cap >= req_max_tokens:
                        cap = max(1024, req_max_tokens - 1024)
                active_prof["max_tokens"] = cap
                active_prof["_max_tokens_clamped"] = True
                continue
            # Auto-fallback if an older relay rejects stream_options with HTTP 400
            if (
                code == 400
                and not stripped_stream_options
                and ("stream_options" in det_low or "include_usage" in det_low)
            ):
                stripped_stream_options = True
                active_prof = copy.deepcopy(active_prof)
                active_prof["_no_stream_options"] = True
                continue
            # Auto-fallback if an endpoint rejects reasoning_effort / thinking parameter with HTTP 400
            if (
                code == 400
                and not stripped_reasoning
                and str(active_prof.get("reasoning_effort") or "").strip()
                and any(k in det_low for k in ("reasoning", "thinking", "budget_tokens", "reasoning_effort"))
            ):
                stripped_reasoning = True
                active_prof = copy.deepcopy(active_prof)
                # Keep explicit disable intent marker if user asked to turn thinking off; only strip rejected param
                active_prof["reasoning_effort"] = ""
                continue
            if attempt == 0 and code in (429, 502, 503, 504):
                time.sleep(1.2)
                continue
            raise RuntimeError(detail)

        break

    if resp is None:
        raise RuntimeError("API 连接失败")

    fully_read = False
    try:
        ctype = _resp_header(resp, "Content-Type").lower()
        if "application/json" in ctype and "text/event-stream" not in ctype:
            raw = resp.read().decode("utf-8", errors="replace")
            fully_read = True
            obj = json.loads(raw)
            if isinstance(usage_out, dict):
                usage_out["stream_chunks"] = int(usage_out.get("stream_chunks") or 0) + 1
            _raise_embedded_stream_error(obj)
            if isinstance(obj, dict) and obj.get("error"):
                err = obj["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"API 返回错误：{msg or err}")
            _update_usage_from_chunk(provider, obj, usage_out)
            t_txt, c_txt = _extract_non_stream_parts(provider, obj)
            if t_txt:
                yield ("thinking", t_txt)
            if c_txt:
                yield ("content", c_txt)
            return

        while True:
            raw_line = resp.readline()
            if not raw_line:
                resp.read()  # Trigger HTTPResponse._close_conn() so resp.isclosed() becomes True
                fully_read = True
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
            elif line.startswith("{"):
                # Some relays send a bare JSON error line inside an HTTP 200 event-stream
                data_str = line
            else:
                continue
            if not data_str or data_str == "[DONE]":
                continue
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if isinstance(usage_out, dict):
                usage_out["stream_chunks"] = int(usage_out.get("stream_chunks") or 0) + 1
            _raise_embedded_stream_error(chunk)
            if isinstance(chunk, dict) and chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"API 流式返回错误：{msg or err}")
            _update_usage_from_chunk(provider, chunk, usage_out)
            t_delta, c_delta = _extract_stream_parts(provider, chunk)
            if t_delta:
                yield ("thinking", t_delta)
            if c_delta:
                yield ("content", c_delta)
    finally:
        if conn is None or conn_key is None:
            try:
                resp.close()
            except Exception:
                pass
        elif (
            fully_read
            and resp.isclosed()
            and not resp.will_close
            and _resp_header(resp, "Connection").lower() != "close"
        ):
            _HTTP_POOL.release(conn_key, conn)
        else:
            _HTTP_POOL.discard(conn)


def stream_llm_completion(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, str]],
) -> Iterator[str]:
    """Yield incremental content text deltas (filtering out reasoning tokens)."""
    for kind, text in stream_llm_events(profile, system_prompt, messages):
        if kind == "content" and text:
            yield text


def _extract_stream_parts(provider: str, chunk: dict[str, Any]) -> tuple[str, str]:
    if provider == "gemini":
        cands = chunk.get("candidates") or []
        if cands:
            parts = ((cands[0].get("content") or {}).get("parts")) or []
            t_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("thought"))
            c_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
            return t_out, c_out
        return "", ""
    if provider == "anthropic":
        if chunk.get("type") == "content_block_delta":
            d = chunk.get("delta") or {}
            if d.get("type") == "thinking_delta":
                return str(d.get("thinking") or ""), ""
            if d.get("type") == "text_delta":
                return "", str(d.get("text") or "")
        return "", ""
    choices = chunk.get("choices") or []
    if choices:
        delta = choices[0].get("delta") or {}
        t_out = str(delta.get("reasoning_content") or delta.get("reasoning") or "")
        c_out = str(delta.get("content") or "")
        if not c_out:
            msg = choices[0].get("message") or {}
            c_out = str(msg.get("content") or "")
            if not t_out:
                t_out = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
        return t_out, c_out
    return "", ""


def _extract_stream_delta(provider: str, chunk: dict[str, Any]) -> str:
    return _extract_stream_parts(provider, chunk)[1]


def _extract_non_stream_parts(provider: str, obj: dict[str, Any]) -> tuple[str, str]:
    if provider == "gemini":
        cands = obj.get("candidates") or []
        if cands:
            parts = ((cands[0].get("content") or {}).get("parts")) or []
            t_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("thought"))
            c_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
            return t_out, c_out
        return "", ""
    if provider == "anthropic":
        content = obj.get("content") or []
        t_out = "".join(str(b.get("thinking") or "") for b in content if isinstance(b, dict) and b.get("type") == "thinking")
        c_out = "".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        return t_out, c_out
    choices = obj.get("choices") or []
    if choices:
        msg = choices[0].get("message") or {}
        return str(msg.get("reasoning_content") or msg.get("reasoning") or ""), str(msg.get("content") or "")
    return "", ""


def _extract_non_stream_text(provider: str, obj: dict[str, Any]) -> str:
    return _extract_non_stream_parts(provider, obj)[1]


def fetch_available_models(profile: dict[str, Any]) -> list[str]:
    """Fetch available model IDs from provider's /models endpoint."""
    provider = str(profile.get("provider") or "openai_compat").lower()
    base = str(profile.get("base_url") or "").rstrip("/")
    api_key = str(profile.get("api_key") or "").strip()
    headers = {"User-Agent": "AGY-Tavern/2.0"}

    if provider == "gemini":
        url = f"{base}/models"
        if api_key:
            headers["x-goog-api-key"] = api_key
    elif provider == "anthropic":
        url = f"{base}/models"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    else:
        eff_base = _normalize_koboldcpp_v1_base(base) if is_koboldcpp_endpoint(profile) else base
        url = f"{eff_base}/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if is_community_trial_profile(profile):
            headers["X-AGY-Client"] = "AGY-Tavern/0.8.3"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            obj = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = _http_error_detail(exc)
        exc.close()
        raise RuntimeError(detail) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法拉取模型列表：{exc.reason}") from exc

    models: list[str] = []
    if provider == "gemini":
        for m in obj.get("models") or []:
            name = str(m.get("name") or "")
            if name.startswith("models/"):
                name = name[len("models/"):]
            if name:
                models.append(name)
    else:
        for m in obj.get("data") or []:
            mid = str(m.get("id") or "")
            if mid:
                models.append(mid)
    return sorted(set(models))


def _make_fast_aux_profile(profile: dict[str, Any], max_tokens: int = 512, temperature: float = 0.4, timeout: int = 25) -> dict[str, Any]:
    """Clone active API profile tuned for fast, low-cost auxiliary calls (meta fallback / rolling summary)."""
    fast_prof = copy.deepcopy(profile)
    fast_prof["max_tokens"] = max_tokens
    fast_prof["temperature"] = temperature
    fast_prof["min_p"] = None
    fast_prof["timeout"] = min(timeout, int(profile.get("timeout", timeout)))
    if str(fast_prof.get("provider") or "openai_compat").lower() == "openai_compat":
        m_low = str(fast_prof.get("model") or "").lower()
        fast_prof["reasoning_effort"] = "low" if m_low.startswith("glm-5.3") else "none"
    elif str(fast_prof.get("provider") or "").lower() in ("gemini", "anthropic"):
        fast_prof["reasoning_effort"] = "none"
    return fast_prof


def generate_director_beat(
    profile: dict[str, Any],
    prep: dict[str, Any],
    user_input: str,
    *,
    timeout_sec: int = 18,
) -> tuple[str, dict[str, Any], str]:
    """Generate a compact 80~150 char hidden plot beat outline (no prose) for the Writer role.

    Returns `(outline_text, usage_dict, err_reason)`. Gracefully returns `("", usage, reason)` on error/timeout.
    """
    usage_out: dict[str, Any] = {}
    try:
        raw_temp = float(profile.get("temperature", 0.6))
    except (TypeError, ValueError):
        raw_temp = 0.6
    temp = max(0.5, min(0.7, raw_temp))
    eff_timeout = max(5, int(timeout_sec or 18))
    dir_prof = _make_fast_aux_profile(profile, max_tokens=360, temperature=temp, timeout=eff_timeout)
    dir_prof["timeout"] = eff_timeout
    dir_prof["frequency_penalty"] = 0.0
    dir_prof["presence_penalty"] = 0.0

    char = prep.get("character") if isinstance(prep.get("character"), dict) else {}
    persona = prep.get("persona") if isinstance(prep.get("persona"), dict) else {}
    st = prep.get("current_state") if isinstance(prep.get("current_state"), dict) else {}
    sc = prep.get("scenario") if isinstance(prep.get("scenario"), dict) else None
    cur_act = None
    if isinstance(sc, dict):
        cur_act = next((a for a in (sc.get("acts") or []) if isinstance(a, dict) and a.get("status") == "active"), None)

    sys_p = (
        "你是互动叙事幕后导演（Director）。你的唯一职责是为正文作家规划本轮剧情节拍大纲。\n"
        "严格要求：\n"
        "1. 输出 80~150 字纯中文精炼节拍大纲（可用 2~3 个短分点或紧凑段落），聚焦：角色即时反应与真实动机、本轮核心信息/冲突推进、需要呼应或保留的伏笔、节奏走向；\n"
        "2. 严禁直接写剧情正文、台词描写、心理抒情或玩家选项；\n"
        "3. 严禁输出 JSON、Markdown 标题或元解释；\n"
        "4. 严禁提前剧透后续未到达的幕次，严禁替主角做决定。"
    )

    ctx_lines = [
        f"世界/角色卡：{char.get('name', '未知')} | 主角：{persona.get('name', '旅人')}",
        f"当前状态：时间={st.get('time', '未知')} | 地点={st.get('location', '未知')} | 心情={st.get('mood', '平静')} | 停留轮数={int(prep.get('stall_turns') or 0)}",
    ]
    if char.get("personality"):
        ctx_lines.append(f"角色性格动机：{str(char['personality']).strip()[:240]}")
    if cur_act:
        act_bits = [f"当前幕：{cur_act.get('title', '')}", f"目标：{cur_act.get('goal', '')}"]
        if cur_act.get("hints"):
            act_bits.append(f"导演提示：{str(cur_act['hints']).strip()[:180]}")
        if cur_act.get("ending_condition"):
            act_bits.append(f"转折条件：{str(cur_act['ending_condition']).strip()[:120]}")
        ctx_lines.append(" | ".join(act_bits))

    cg = prep.get("chapter_grounding")
    if isinstance(cg, dict) and cg.get("foreshadowing_radar"):
        r_names = [str(r.get("name") or "").strip() for r in (cg.get("foreshadowing_radar") or [])[:4] if isinstance(r, dict) and r.get("name")]
        if r_names:
            ctx_lines.append(f"伏笔防写死雷达人物：{'、'.join(r_names)}")

    facts_preview: list[str] = []
    for f in (prep.get("pinned_facts") or [])[:4]:
        if isinstance(f, dict) and f.get("text"):
            facts_preview.append(str(f["text"]).strip()[:80])
    if facts_preview:
        ctx_lines.append("核心既定事实：" + "；".join(facts_preview))

    recent = list(prep.get("recent_history") or [])[-4:]
    if recent:
        hist_lines = []
        for m in recent:
            spk = "主角" if m.get("role") == "user" else "剧情"
            txt = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()
            if txt:
                hist_lines.append(f"[{spk}] {txt[:200]}")
        if hist_lines:
            ctx_lines.append("近轮剧情：\n" + "\n".join(hist_lines))

    ctx_lines.append(f"玩家本轮输入：{str(user_input or '').strip()[:300]}")
    ctx_lines.append("请直接输出 80~150 字本轮节拍大纲：")

    chunks: list[str] = []
    try:
        for kind, delta in stream_llm_events(
            dir_prof,
            sys_p,
            [{"role": "user", "content": "\n".join(ctx_lines)}],
            usage_out=usage_out,
        ):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception as exc:
        if dir_prof.get("model"):
            usage_out.setdefault("model", str(dir_prof["model"]))
        return "", usage_out, str(exc)[:200]

    if dir_prof.get("model"):
        usage_out.setdefault("model", str(dir_prof["model"]))
    outline = re.sub(r"^```(?:\w+)?\s*|\s*```$", "", "".join(chunks).strip(), flags=re.IGNORECASE).strip()
    if not outline:
        return "", usage_out, "empty_director_outline"
    return outline, usage_out, ""


def extract_turn_meta_structured(
    profile: dict[str, Any],
    prep: dict[str, Any],
    user_input: str,
    assistant_reply: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1800,
    timeout: int = 45,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Extract complete structured turn meta JSON at low temperature (thinking off) from the latest turn.

    Returns `(meta_dict, usage_dict)`.
    """
    usage_out: dict[str, Any] = {}
    reply_txt = str(assistant_reply or "").strip()
    if not reply_txt:
        return {}, usage_out

    temp = max(0.1, min(0.3, float(temperature)))
    eff_max_tokens = max(512, int(max_tokens))
    eff_timeout = max(10, int(timeout))
    ext_prof = _make_fast_aux_profile(profile, max_tokens=eff_max_tokens, temperature=temp, timeout=eff_timeout)
    ext_prof["timeout"] = eff_timeout
    ext_prof["frequency_penalty"] = 0.0
    ext_prof["presence_penalty"] = 0.0
    if str(ext_prof.get("provider") or "openai_compat").lower() in ("openai_compat", "gemini", "anthropic"):
        m_low = str(ext_prof.get("model") or "").lower()
        ext_prof["reasoning_effort"] = "low" if m_low.startswith("glm-5.3") else "none"

    char = prep.get("character") if isinstance(prep.get("character"), dict) else {}
    persona = prep.get("persona") if isinstance(prep.get("persona"), dict) else {}
    st = prep.get("current_state") if isinstance(prep.get("current_state"), dict) else {}
    sc = prep.get("scenario") if isinstance(prep.get("scenario"), dict) else None
    cur_act = None
    if isinstance(sc, dict):
        cur_act = next((a for a in (sc.get("acts") or []) if isinstance(a, dict) and a.get("status") == "active"), None)
    p_name = str(persona.get("name") or "主角").strip() or "主角"

    sys_p = (
        "你是 AGY-Tavern 的低温结构化状态与记忆提取器（Extractor）。\n"
        "请根据最新一轮玩家输入与剧情正文，提取完整、准确、无幻觉的结构化 JSON 对象。\n"
        "铁律：只输出一个严格合法的 JSON 对象，严禁输出 Markdown 代码块或任何解释。\n"
        f"玩家扮演主角「{p_name}」：`choices` 必须提供 3 个 100% 站在主角视角的行动选项（格式 [\"A. ...\", \"B. ...\", \"C. ...\"]，A 顺势深入，B 换角度试探/引入变数，C 推进/转场），绝不可用 NPC 口吻问主角。\n"
        "支持字段（未发生变动的字段可省略或置空，已发生变动的字段必须如实输出）：\n"
        "- title: 本楼 4~10 字剧情短标题\n"
        "- time: 最新时间（无变化可省略）\n"
        "- location: 最新地点（无变化可省略）\n"
        "- mood: 当前氛围/情绪（2~6字）\n"
        "- inner_thought: 核心角色当前内心独白（1句话，无则省略）\n"
        "- affection_delta: 主角与核心角色本轮好感度变化整数（如 2 或 -3，无变化为 0 或省略）\n"
        "- char_aff: 角色好感变化数组，格式 [\"角色名:+5\", \"角色名:-2\"]\n"
        "- custom: 发生变动的自定义状态键值对象（如 {\"余额\": \"320元\"}）\n"
        "- inventory_add: 本轮新获得物品字符串数组\n"
        "- inventory_remove: 本轮消耗/失去物品字符串数组\n"
        "- npcs: 新出场或状态更新的 NPC 数组，格式 [\"姓名|身份|外貌性格或现状|态度|好感\"]\n"
        "- remove_npcs: 已死亡或永久离场需移出图鉴的 NPC 姓名数组\n"
        "- companions: 新晋升伙伴数组\n"
        "- marry: 新缔结伴侣/结婚数组，格式 [\"姓名|誓约简述\"]\n"
        "- children: 新诞生子嗣数组\n"
        "- player_info: 主角基础资料变更数组（如 [\"称号=...\"]）\n"
        "- player_abilities: 主角新增/升级能力数组\n"
        "- choices: 3 个主角视角行动选项数组（必填）\n"
        "- facts: 本轮不可逆关键事实数组（0~3条）\n"
        "- summary: 仅当本轮发生阶段性重大转折时输出简要摘要增量，否则省略\n"
        "- act_next: 布尔值，仅当当前幕核心通关/转折条件已明确达成时为 true，否则 false\n"
        "- clock_delta: 整数，世界时钟推进增量（无则省略）"
    )
    from .codex_schema import format_custom_sections_prompt_hint

    cs_ext_hint = format_custom_sections_prompt_hint(prep.get("codex_template"))
    if cs_ext_hint:
        sys_p += "\n- " + cs_ext_hint

    if len(reply_txt) > 4200:
        reply_excerpt = reply_txt[:2200] + "\n……（中段省略）……\n" + reply_txt[-1800:]
    else:
        reply_excerpt = reply_txt

    ctx_lines = [
        f"世界/角色卡：{char.get('name', '剧情舞台')} | 主角：{p_name}",
        f"上轮状态：时间={st.get('time', '未知')} | 地点={st.get('location', '未知')} | 心情={st.get('mood', '平静')} | 好感={st.get('affection', 50)}",
        f"当前物品：{', '.join(st.get('inventory') or []) or '空'}",
    ]
    if st.get("custom"):
        ctx_lines.append(f"当前自定义状态：{json.dumps(st['custom'], ensure_ascii=False)}")
    if cur_act:
        ctx_lines.append(
            f"当前幕：{cur_act.get('title', '')} | 目标：{cur_act.get('goal', '')} | 转折条件：{cur_act.get('ending_condition', '')}"
        )
    known_names = [str(n.get("name") or "") for n in (prep.get("known_companions") or []) + (prep.get("known_npcs") or []) if isinstance(n, dict) and n.get("name")]
    if known_names:
        ctx_lines.append(f"已知人物：{'、'.join(known_names[:20])}")
    if prep.get("memory_summary"):
        ctx_lines.append(f"前文摘要：{str(prep['memory_summary'])[-400:]}")
    ctx_lines.append(f"玩家本轮输入：{str(user_input or '').strip()[:400]}")
    ctx_lines.append(f"本轮剧情正文：\n{reply_excerpt}")
    ctx_lines.append("请直接输出完整结构化 JSON 对象：")

    chunks: list[str] = []
    try:
        for kind, delta in stream_llm_events(
            ext_prof,
            sys_p,
            [{"role": "user", "content": "\n".join(ctx_lines)}],
            usage_out=usage_out,
        ):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception:
        if ext_prof.get("model"):
            usage_out.setdefault("model", str(ext_prof["model"]))
        return {}, usage_out

    if ext_prof.get("model"):
        usage_out.setdefault("model", str(ext_prof["model"]))

    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", "".join(chunks).strip(), flags=re.IGNORECASE).strip()
    if not raw:
        return {}, usage_out

    obj: dict[str, Any] = {}
    m_obj = re.search(r"\{[\s\S]*\}", raw)
    if m_obj:
        try:
            parsed = _safe_json_loads(m_obj.group(0))
            if isinstance(parsed, dict):
                obj = parsed
        except json.JSONDecodeError:
            obj = {}

    if not obj:
        done_ch, _, _ = extract_streaming_choices(raw)
        if done_ch:
            obj["choices"] = done_ch
        for field in ("title", "mood", "location", "time"):
            fm = re.search(rf'"{field}"\s*:\s*"([^"]+)"', raw)
            if fm:
                obj[field] = fm.group(1).strip()

    if not obj:
        return {}, usage_out

    meta: dict[str, Any] = {}
    for sfield in ("title", "time", "location", "mood", "inner_thought", "summary"):
        val = str(obj.get(sfield) or "").strip()
        if val:
            meta[sfield] = val

    if obj.get("affection_delta") not in (None, ""):
        try:
            ad = int(obj["affection_delta"])
            if ad != 0:
                meta["affection_delta"] = max(-50, min(50, ad))
        except (TypeError, ValueError):
            pass

    if obj.get("clock_delta") not in (None, ""):
        try:
            cd = int(obj["clock_delta"])
            if cd != 0:
                meta["clock_delta"] = cd
        except (TypeError, ValueError):
            pass

    if "act_next" in obj:
        meta["act_next"] = bool(obj["act_next"])

    if isinstance(obj.get("custom"), dict) and obj["custom"]:
        meta["custom"] = {str(k).strip(): str(v).strip() for k, v in obj["custom"].items() if str(k).strip()}

    if isinstance(obj.get("choices"), list):
        ch = [_clean_choice_text(x) for x in obj["choices"] if _clean_choice_text(x)]
        if ch:
            meta["choices"] = ch[:4]

    for lfield in (
        "char_aff",
        "inventory_add",
        "inventory_remove",
        "npcs",
        "remove_npcs",
        "companions",
        "marry",
        "children",
        "player_info",
        "player_abilities",
        "facts",
    ):
        raw_list = obj.get(lfield)
        if isinstance(raw_list, list):
            cleaned_list = [str(x).strip() for x in raw_list if str(x).strip()]
            if cleaned_list:
                meta[lfield] = cleaned_list

    return meta, usage_out


def generate_fallback_meta(
    profile: dict[str, Any],
    prose: str,
    persona_name: str = "主角",
    character_name: str = "",
    current_state: dict[str, Any] | None = None,
    user_input: str = "",
    memory_summary: str = "",
    need_state: bool = True,
    need_choices: bool = True,
) -> dict[str, Any]:
    """Context-aware fast fallback when the RP model omits <tavern_meta> or choices.

    Explicitly anchors the protagonist's identity (`persona_name`) and recent facts so fallback
    choices never confuse the player with an NPC or suggest re-using already-spent items, while
    also syncing `title`/`time`/`location`/`mood` so the HUD never freezes.
    """
    tail = str(prose or "").strip()[-1100:]
    if not tail or (not need_state and not need_choices):
        return {}

    fast_prof = _make_fast_aux_profile(profile, max_tokens=520, temperature=0.45, timeout=25)
    fast_prof["frequency_penalty"] = 0.0
    fast_prof["presence_penalty"] = 0.0
    st = current_state or {}
    p_name = str(persona_name or "主角").strip() or "主角"

    want_fields = []
    if need_choices:
        want_fields.append(
            f'"choices": ["A. ...", "B. ...", "C. ..."]（必填：3个紧贴当前结尾、100%站在玩家主角「{p_name}」视角的行动选项，严禁替其他NPC对主角说话，严禁提议重复使用前文已消耗的一次性道具。严格执行选项三槽位法则：A 项顺势深入当前互动；B 项换角度试探或引入新变数；C 项必须为【推进/转场项】（推动时间流动、结束当前闲聊或切入下一地点/事件））'
        )
    if need_state:
        want_fields.extend(
            [
                '"title": "本楼4~8字剧情短标题"',
                '"time": "若本楼时间有推进则填最新时间，否则留空字符串"',
                '"location": "若本楼地点有切换则填最新地点，否则留空字符串"',
                '"mood": "当前核心氛围/情绪（2~6字）"',
                '"npcs": ["姓名|身份|外貌性格或现状简述|对主角态度(可选)|好感度数字(可选)"]（若本轮出现新具名NPC或重点互动角色则填，否则输出空数组 []）',
            ]
        )

    sys_p = (
        "你是互动叙事状态与选项提取器。只输出一个严格合法的 JSON 对象，严禁输出 Markdown 代码块或任何解释。\n"
        f"铁律：玩家扮演的主角是「{p_name}」。所有选项必须以主角「{p_name}」为行动主体（例如主角决定回应什么、去做什么、如何试探），绝对不能用其他角色口吻对「{p_name}」发问！\n"
        "需要输出的字段：\n- " + "\n- ".join(want_fields)
    )

    ctx_lines = [
        f"世界/角色卡：{character_name or '剧情舞台'}",
        f"玩家主角：{p_name}",
        f"上一轮已知状态：时间={st.get('time', '未知')} | 地点={st.get('location', '未知')} | 心情={st.get('mood', '平静')}",
    ]
    if memory_summary:
        ctx_lines.append(f"前文既定摘要（避免重复旧事件）：{memory_summary[-450:]}")
    if user_input:
        ctx_lines.append(f"主角本轮刚执行的行动：{user_input[:180]}")
    ctx_lines.append(f"本轮刚发生的剧情正文：\n{tail}")
    ctx_lines.append("请直接输出 JSON 对象：")

    chunks: list[str] = []
    try:
        for kind, delta in stream_llm_events(fast_prof, sys_p, [{"role": "user", "content": "\n".join(ctx_lines)}]):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception:
        return {}

    raw = "".join(chunks).strip()
    if not raw:
        return {}
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()

    out: dict[str, Any] = {}
    m_obj = re.search(r"\{[\s\S]*\}", raw)
    if m_obj:
        try:
            obj = _safe_json_loads(m_obj.group(0))
            if isinstance(obj, dict):
                if need_choices and isinstance(obj.get("choices"), list):
                    ch = [_clean_choice_text(x) for x in obj["choices"] if _clean_choice_text(x)]
                    if len(ch) >= 2:
                        out["choices"] = ch[:4]
                if need_state:
                    for field in ("title", "time", "location", "mood"):
                        val = str(obj.get(field) or "").strip()
                        if val:
                            out[field] = val
                    if isinstance(obj.get("npcs"), list):
                        npcs_clean = [str(x).strip() for x in obj["npcs"] if str(x).strip()]
                        if npcs_clean:
                            out["npcs"] = npcs_clean[:8]
        except json.JSONDecodeError:
            pass

    if need_choices and not out.get("choices"):
        m_arr = re.search(r"\[[\s\S]*\]", raw)
        if m_arr:
            try:
                arr = json.loads(m_arr.group(0))
                if isinstance(arr, list):
                    ch = [_clean_choice_text(x) for x in arr if _clean_choice_text(x)]
                    if len(ch) >= 2:
                        out["choices"] = ch[:4]
            except json.JSONDecodeError:
                pass
    if need_choices and not out.get("choices"):
        _, line_choices = _extract_trailing_prose_choices(raw)
        if line_choices:
            out["choices"] = line_choices[:4]
    return out


def generate_fallback_choices(
    profile: dict[str, Any],
    prose: str,
    character_name: str = "",
    persona_name: str = "主角",
    current_state: dict[str, Any] | None = None,
    user_input: str = "",
    memory_summary: str = "",
) -> list[str]:
    """Backward-compatible wrapper returning context-aware fallback choices."""
    res = generate_fallback_meta(
        profile=profile,
        prose=prose,
        persona_name=persona_name,
        character_name=character_name,
        current_state=current_state,
        user_input=user_input,
        memory_summary=memory_summary,
        need_state=False,
        need_choices=True,
    )
    return list(res.get("choices") or [])


def summarize_overflow_history(
    profile: dict[str, Any],
    existing_summary: str,
    overflow_messages: list[dict[str, Any]],
    persona_name: str = "主角",
    character_name: str = "",
    status_out: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Compress older dialogue floors about to slide out of the context window into rolling memory.

    Returns `(updated_summary, new_key_facts)` and never raises on network/parse issues.
    When `status_out` dict is provided, sets `status_out["ok"] = True/False` and optional `error`.
    """
    if not overflow_messages:
        if isinstance(status_out, dict):
            status_out["ok"] = True
        return existing_summary, []

    transcript_lines: list[str] = []
    for item in overflow_messages:
        fl = item.get("floor", "?")
        spk = persona_name if item.get("role") == "user" else (character_name or "旁白/NPC")
        txt = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if not txt:
            continue
        if len(txt) > 420:
            txt = txt[:360] + "……" + txt[-60:]
        transcript_lines.append(f"[F{fl} {spk}] {txt}")
    if not transcript_lines:
        if isinstance(status_out, dict):
            status_out["ok"] = True
        return existing_summary, []

    fast_prof = _make_fast_aux_profile(profile, max_tokens=4096, temperature=0.25, timeout=75)
    fast_prof["timeout"] = max(75, int(fast_prof.get("timeout", 75)))
    fast_prof["frequency_penalty"] = 0.0
    fast_prof["presence_penalty"] = 0.0
    sys_p = (
        "你是互动小说的长期记忆归档员。将即将滑出上下文窗口的早期剧情与已有长期摘要合并，防止长局（200+轮）失忆。\n"
        "只输出严格合法的 JSON：{\"summary\": \"...\", \"facts\": [\"...\", ...]}，严禁输出 Markdown 代码块或多余解释。\n"
        "归档原则：\n"
        "1) 滚动归并旧事实、精简琐碎流水账与重复对话细节，合并同类阶段性事件，**总输出严格控制在 1000 字以内**（`summary` 约 500~850 字），避免长剧情无限膨胀；\n"
        "2) 按时间线忠实保留：主线阶段、主角关键决定、重要人物关系与立场变化、资金/道具/技能精确数值与当前去向，绝不丢失早期主线脉络；\n"
        "3) `facts` 提取 1~5 条**不可逆硬事实**（已消耗的一次性道具/机会、已完成的作品/任务、精确资金与奖励、重大誓言/关系转折），防止后续重复触发或改写历史！"
    )
    user_parts = [f"玩家主角：{persona_name} | 世界/角色卡：{character_name}"]
    if existing_summary:
        user_parts.append(f"【已有长期剧情摘要】\n{existing_summary}")
    user_parts.append("【新增待归档的早期楼层】\n" + "\n".join(transcript_lines))
    user_parts.append("请合并输出最新 JSON：")

    chunks: list[str] = []
    try:
        for kind, delta in stream_llm_events(fast_prof, sys_p, [{"role": "user", "content": "\n\n".join(user_parts)}]):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception as exc:
        if isinstance(status_out, dict):
            status_out["ok"] = False
            status_out["error"] = str(exc)[:200]
            status_out["warning"] = f"自动摘要请求异常（保留原有摘要）：{str(exc)[:120]}"
        return existing_summary, []

    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", "".join(chunks).strip(), flags=re.IGNORECASE).strip()

    def _recover_truncated_summary(text: str) -> tuple[str, list[str]]:
        """Best-effort recovery when a summary JSON response was truncated before closing brace."""
        rec_sum = ""
        m_full = re.search(r'"summary"\s*:\s*"((?:\\.|[^"\\])*)"', text, flags=re.DOTALL)
        if m_full:
            try:
                rec_sum = json.loads('"' + m_full.group(1) + '"').strip()
            except Exception:
                rec_sum = m_full.group(1).replace("\\n", "\n").replace('\\"', '"').strip()
        else:
            m_part = re.search(r'"summary"\s*:\s*"([\s\S]{40,})', text)
            if m_part:
                frag = m_part.group(1).rstrip('\\ \t\r\n"}')
                frag = re.sub(r'",\s*"facts"[\s\S]*$', "", frag).strip()
                rec_sum = frag.replace("\\n", "\n").replace('\\"', '"').strip()
        rec_facts: list[str] = []
        m_facts = re.search(r'"facts"\s*:\s*\[([\s\S]*?)(?:\]|$)', text)
        if m_facts:
            for fm in re.finditer(r'"((?:\\.|[^"\\]){2,})"', m_facts.group(1)):
                try:
                    item = json.loads('"' + fm.group(1) + '"').strip()
                except Exception:
                    item = fm.group(1).replace('\\"', '"').strip()
                if item:
                    rec_facts.append(item)
        return rec_sum, rec_facts[:5]

    m = re.search(r"\{[\s\S]*\}", raw)
    obj: Any = None
    parse_err = ""
    if m:
        try:
            obj = _safe_json_loads(m.group(0))
        except json.JSONDecodeError as exc:
            parse_err = f"json_decode:{exc}"
    else:
        parse_err = "no_json_object"

    if not isinstance(obj, dict):
        rec_sum, rec_facts = _recover_truncated_summary(raw)
        if rec_sum:
            if isinstance(status_out, dict):
                status_out["ok"] = True
                status_out["warning"] = f"自动摘要 JSON 解析不完整（{parse_err or 'not_dict'}），已容错提取正文并继续归档"
            return rec_sum, rec_facts
        if isinstance(status_out, dict):
            status_out["ok"] = False
            status_out["error"] = parse_err or "not_dict"
            status_out["warning"] = f"自动摘要解析失败（{parse_err or 'not_dict'}），暂保留旧摘要待后续重试"
        return existing_summary, []

    new_sum = str(obj.get("summary") or "").strip() or existing_summary
    new_facts = [
        str(x).strip()
        for x in (obj.get("facts") or [])
        if str(x).strip()
    ][:5]
    if isinstance(status_out, dict):
        status_out["ok"] = True
    return new_sum, new_facts


def test_api_connection(profile: dict[str, Any]) -> dict[str, Any]:
    """Send a small completion ping (reasoning-model safe) to verify URL, Key, and Model."""
    test_prof = copy.deepcopy(profile)
    test_prof["max_tokens"] = max(512, min(1024, int(profile.get("max_tokens", 512))))
    test_prof["timeout"] = min(40, int(profile.get("timeout", 40)))
    content_chunks: list[str] = []
    thinking_chars = 0
    for kind, delta in stream_llm_events(
        test_prof,
        system_prompt="Reply with OK only.",
        messages=[{"role": "user", "content": "OK"}],
    ):
        if kind == "thinking":
            thinking_chars += len(delta)
        else:
            content_chunks.append(delta)
            if sum(len(c) for c in content_chunks) >= 40:
                break
    reply = "".join(content_chunks).strip()
    if thinking_chars > 0:
        hint = f"{reply or '连接成功'}（推理模型·思考{thinking_chars}字，建议最大输出设为 4096~8192）"
        return {"ok": True, "model": profile.get("model"), "reply": hint, "is_reasoning": True}
    return {"ok": True, "model": profile.get("model"), "reply": reply or "(连接成功)", "is_reasoning": False}
