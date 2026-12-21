"""Direct Antigravity CLI (`agy`) streaming bridge for AGY-Tavern (pure Python stdlib)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .session import TavernStore
from .win_subproc import hidden_subprocess_kwargs

AGY_EFFORT_LEVELS: tuple[str, ...] = ("", "none", "low", "medium", "high", "xhigh", "max")

DEFAULT_AGY_CLI_CONFIG: dict[str, Any] = {
    "direct_mode": True,  # When True & agy CLI is installed + signed in, Antigravity tab unlocks direct streaming
    "model": "",  # Empty = use agy CLI default or first available model
    "effort": "",  # "" (follow model default) | none | low | medium | high | xhigh | max
    "context_turns": 16,
    "enable_meta_sync": True,
    "timeout": 240,
    "custom_bin_path": "",
    "allow_lan_cli": False,  # In --lan mode, disallow non-loopback CLI calls by default
    "threads": {},  # "<session_id>::<branch>" -> {"conv_id", "last_node_id", "floor", "model", "effort", "turns", "updated_at"}
}

_ALLOWED_AGY_BIN_NAMES = frozenset(("agy", "agy.exe"))


def _validate_cli_arg(value: str, label: str = "参数", *, max_len: int = 128) -> str:
    s = str(value or "").strip()
    if not s:
        return ""
    if len(s) > max_len:
        raise ValueError(f"{label} 长度超出限制")
    if s.startswith("-"):
        raise ValueError(f"非法的 {label}（不能以 '-' 开头）")
    if any(ch.isspace() or ord(ch) < 32 for ch in s):
        raise ValueError(f"非法的 {label}（不能包含空白或控制字符）")
    return s


def _validate_custom_bin_path(raw_path: str) -> str:
    s = str(raw_path or "").strip()[:260]
    if not s:
        return ""
    p = Path(s)
    if p.name.lower() not in _ALLOWED_AGY_BIN_NAMES:
        raise ValueError("custom_bin_path 仅允许指向官方 agy / agy.exe 可执行文件")
    return s

_STATUS_CACHE_LOCK = threading.Lock()
_STATUS_CACHE: dict[str, Any] = {"ts": 0.0, "bin": "", "data": None}
_MODELS_CACHE_LOCK = threading.Lock()
_MODELS_CACHE: dict[str, Any] = {"ts": 0.0, "bin": "", "models": []}
_REFRESH_LOCK = threading.Lock()
_DISK_CACHE_LOCK = threading.Lock()
_REFRESH_IN_FLIGHT = False
_CACHE_GEN = 0


def get_agy_cache_generation() -> int:
    return _CACHE_GEN


def _bump_cache_gen() -> None:
    global _CACHE_GEN
    _CACHE_GEN += 1

_NO_TOOLS_GUARD = (
    "【AGY-Tavern 纯文字剧场直连协议（最高优先级）】\n"
    "你现在直接作为 AGY-Tavern 网页端/手机端的文字剧场叙事引擎运行。\n"
    "1. 严禁调用任何本地文件、终端命令、浏览器、MCP 或子智能体工具，不要读写任何文件，不要询问工具权限。\n"
    "2. 本轮只需直接输出沉浸式剧情正文，并在正文完全结束后另起一行附带合法的 `<tavern_meta>{JSON}</tavern_meta>` 同步尾注。\n"
    "3. 请彻底忽略与本剧场无关的外部代码/助手人设，完全沉浸在下方角色卡、世界书与剧场世界线中。\n"
)


def _subprocess_creationflags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def find_agy_binary(custom_path: str = "") -> str:
    """Locate official `agy` CLI binary without shelling out."""
    cand_list: list[str] = []
    if str(custom_path or "").strip():
        cp = Path(str(custom_path).strip())
        if cp.name.lower() in _ALLOWED_AGY_BIN_NAMES:
            cand_list.append(str(cp))
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            cand_list.append(str(Path(local_app) / "agy" / "bin" / "agy.exe"))
        home = Path.home()
        cand_list.append(str(home / "AppData" / "Local" / "agy" / "bin" / "agy.exe"))
    else:
        home = Path.home()
        cand_list.append(str(home / ".local" / "bin" / "agy"))
        cand_list.append("/usr/local/bin/agy")

    for c in cand_list:
        p = Path(c)
        if p.is_file() and p.name.lower() in _ALLOWED_AGY_BIN_NAMES:
            return str(p)

    which_hit = shutil.which("agy")
    if which_hit and Path(which_hit).name.lower() in _ALLOWED_AGY_BIN_NAMES:
        return which_hit
    return ""


def _run_agy_short(bin_path: str, args: list[str], timeout: int = 20, cwd: str | None = None) -> tuple[int, str, str]:
    proc = subprocess.run(
        [bin_path, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=cwd,
        **hidden_subprocess_kwargs(),
    )
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


def _parse_models_tsv(raw_stdout: str) -> list[dict[str, str]]:
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in (raw_stdout or "").splitlines():
        line = raw_line.strip()
        if not line or "\t" not in line:
            continue
        mid, _, disp = line.partition("\t")
        mid = mid.strip()
        disp = disp.strip() or mid
        if not mid or mid in seen or " " in mid:
            continue
        seen.add(mid)
        low = mid.lower()
        if "orchestrator" in low:
            group = "Gemini Orchestrator"
        elif "hydrogen" in low:
            group = "Gemini 4 Hydrogen"
        elif "neon" in low:
            group = "Gemini 4 Neon"
        elif "carbon" in low:
            group = "Gemini 4 Carbon"
        elif "claude-opus" in low:
            group = "Claude Opus"
        elif "claude-sonnet" in low:
            group = "Claude Sonnet"
        elif "claude" in low:
            group = "Claude"
        elif "gemini" in low:
            group = "Gemini"
        else:
            group = "其他模型"
        models.append({"id": mid, "name": disp, "group": group})

    def _tier_rank(m: dict[str, str]) -> int:
        lid = m["id"].lower()
        if lid.endswith("-low"):
            return 1
        if lid.endswith("-medium"):
            return 2
        if lid.endswith("-high"):
            return 3
        if lid.endswith("-xhigh"):
            return 4
        if lid.endswith("-max"):
            return 5
        return 0

    group_order = {
        "Gemini 4 Hydrogen": 1,
        "Gemini 4 Neon": 2,
        "Gemini 4 Carbon": 3,
        "Claude Sonnet": 4,
        "Claude Opus": 5,
        "Gemini Orchestrator": 6,
    }
    models.sort(key=lambda m: (group_order.get(m["group"], 99), _tier_rank(m), m["id"]))
    return models


def _parse_usage_tsv(raw_stdout: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw_line in (raw_stdout or "").splitlines():
        line = raw_line.rstrip("\r\n")
        if not line.strip() or "\t" not in line:
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        group = parts[0].strip()
        metric = parts[1].strip()
        val_text = parts[2].strip()
        reset_at = parts[3].strip() if len(parts) >= 4 else ""
        pct: int | None = None
        if val_text.endswith("%"):
            try:
                pct = int(float(val_text[:-1].strip()))
            except ValueError:
                pct = None
        rows.append({
            "group": group,
            "metric": metric,
            "remaining_text": val_text,
            "remaining_pct": pct,
            "reset_at": reset_at,
        })
    return rows


class AgyCliManager:
    """Persists `agy` CLI preferences & per-(session, branch) conversation bindings."""

    def __init__(self, store: TavernStore) -> None:
        self.store = store
        self.cfg_path = store.data_dir / "agy_cli_config.json"
        self.cache_path = store.data_dir / "agy_cli_cache.json"
        self.sandbox_dir = store.data_dir / "agy_cli_sandbox"

    def _load_disk_cache(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_disk_cache(self, *, bin_path: str, status: dict[str, Any] | None = None, models: list[dict[str, str]] | None = None) -> None:
        try:
            with _DISK_CACHE_LOCK, self.store._store_lock():
                cur = self._load_disk_cache()
                if cur.get("bin") != bin_path:
                    cur = {"bin": bin_path}
                if isinstance(status, dict):
                    cur["status"] = {
                        "installed": bool(status.get("installed")),
                        "bin_path": str(status.get("bin_path") or bin_path),
                        "version": str(status.get("version") or ""),
                        "logged_in": bool(status.get("logged_in")),
                        "account": str(status.get("account") or ""),
                        "error": str(status.get("error") or ""),
                    }
                if isinstance(models, list) and models:
                    cur["models"] = models
                cur["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.store._write_json(self.cache_path, cur)
        except Exception:
            pass

    def warm_up_async(self, *, include_models: bool = True) -> None:
        """Probe agy status (and optionally models) in a background daemon thread without blocking HTTP requests."""
        global _REFRESH_IN_FLIGHT
        with _REFRESH_LOCK:
            if _REFRESH_IN_FLIGHT:
                return
            _REFRESH_IN_FLIGHT = True

        def _worker() -> None:
            global _REFRESH_IN_FLIGHT
            try:
                st = self.get_status(force=True, non_blocking=False)
                if include_models and st.get("installed") and st.get("logged_in"):
                    self.list_models(force=False)
            except Exception:
                pass
            finally:
                with _REFRESH_LOCK:
                    _REFRESH_IN_FLIGHT = False

        threading.Thread(target=_worker, name="agy-cli-warmup", daemon=True).start()

    def _ensure_sandbox_dir(self) -> str:
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        return str(self.sandbox_dir)

    def load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_AGY_CLI_CONFIG))
        if self.cfg_path.exists():
            try:
                saved = json.loads(self.cfg_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    for k in ("direct_mode", "model", "effort", "context_turns", "enable_meta_sync", "timeout", "custom_bin_path", "allow_lan_cli"):
                        if k in saved:
                            cfg[k] = saved[k]
                    if isinstance(saved.get("threads"), dict):
                        cfg["threads"] = saved["threads"]
            except Exception:
                pass
        if str(cfg.get("effort") or "") not in AGY_EFFORT_LEVELS:
            cfg["effort"] = ""
        try:
            cfg["context_turns"] = max(4, min(60, int(cfg.get("context_turns", 16))))
        except (TypeError, ValueError):
            cfg["context_turns"] = 16
        try:
            cfg["timeout"] = max(30, min(900, int(cfg.get("timeout", 240))))
        except (TypeError, ValueError):
            cfg["timeout"] = 240
        cfg["direct_mode"] = bool(cfg.get("direct_mode", True))
        cfg["enable_meta_sync"] = bool(cfg.get("enable_meta_sync", True))
        return cfg

    def save_config(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self.store._write_json(self.cfg_path, cfg)
        return cfg

    def update_settings(self, patch: dict[str, Any], *, allow_bin_path: bool = True) -> dict[str, Any]:
        with self.store._store_lock():
            cfg = self.load_config()
            if "direct_mode" in patch:
                cfg["direct_mode"] = bool(patch["direct_mode"])
            if "model" in patch:
                cfg["model"] = _validate_cli_arg(str(patch.get("model") or ""), "model", max_len=120)
            if "effort" in patch:
                eff = str(patch.get("effort") or "").strip().lower()
                if eff not in AGY_EFFORT_LEVELS:
                    raise ValueError(f"不支持的思考深度：{eff}")
                cfg["effort"] = eff
            if "context_turns" in patch:
                try:
                    cfg["context_turns"] = max(4, min(60, int(patch["context_turns"])))
                except (TypeError, ValueError):
                    pass
            if "enable_meta_sync" in patch:
                cfg["enable_meta_sync"] = bool(patch["enable_meta_sync"])
            if "timeout" in patch:
                try:
                    cfg["timeout"] = max(30, min(900, int(patch["timeout"])))
                except (TypeError, ValueError):
                    pass
            if allow_bin_path and "custom_bin_path" in patch:
                cfg["custom_bin_path"] = _validate_custom_bin_path(str(patch.get("custom_bin_path") or ""))
            if allow_bin_path and "allow_lan_cli" in patch:
                cfg["allow_lan_cli"] = bool(patch["allow_lan_cli"])
            self.save_config(cfg)
            return cfg

    def get_status(self, force: bool = False, *, non_blocking: bool = False) -> dict[str, Any]:
        cfg = self.load_config()
        bin_path = find_agy_binary(str(cfg.get("custom_bin_path") or ""))
        now = time.monotonic()
        with _STATUS_CACHE_LOCK:
            if (
                not force
                and _STATUS_CACHE["data"] is not None
                and _STATUS_CACHE["bin"] == bin_path
                and (now - float(_STATUS_CACHE["ts"])) < 180.0
            ):
                return dict(_STATUS_CACHE["data"])

        if not bin_path:
            res = {
                "installed": False,
                "bin_path": "",
                "version": "",
                "logged_in": False,
                "account": "",
                "error": "未检测到本机官方 agy CLI（不影响手动反重力或 API 直连模式）",
            }
            with _STATUS_CACHE_LOCK:
                _STATUS_CACHE.update({"ts": now, "bin": bin_path, "data": res})
            return dict(res)

        if non_blocking and not force:
            # Never stall page load on subprocess calls; serve last known disk status and refresh asynchronously
            self.warm_up_async(include_models=True)
            disk = self._load_disk_cache()
            if disk.get("bin") == bin_path and isinstance(disk.get("status"), dict):
                cached = dict(disk["status"])
                cached["bin_path"] = bin_path
                return cached
            return {
                "installed": True,
                "bin_path": bin_path,
                "version": "",
                "logged_in": False,
                "account": "",
                "checking": True,
                "error": "",
            }

        version = ""
        logged_in = False
        account = ""
        err = ""
        try:
            rc_v, out_v, _ = _run_agy_short(bin_path, ["--version"], timeout=10)
            if rc_v == 0:
                version = out_v.strip().splitlines()[0].strip() if out_v.strip() else ""
        except Exception as exc:
            err = str(exc)

        try:
            rc_l, out_l, err_l = _run_agy_short(bin_path, ["login", "--status"], timeout=12)
            combined = (out_l + "\n" + err_l).strip()
            if rc_l == 0 and ("signed in" in combined.lower() or "@" in combined):
                logged_in = True
                for line in combined.splitlines():
                    if line.strip():
                        account = line.strip()
                        break
            else:
                logged_in = False
                if combined:
                    err = combined.splitlines()[0].strip()
        except Exception as exc:
            logged_in = False
            err = str(exc)

        res = {
            "installed": True,
            "bin_path": bin_path,
            "version": version,
            "logged_in": logged_in,
            "account": account,
            "error": err,
        }
        with _STATUS_CACHE_LOCK:
            _STATUS_CACHE.update({"ts": now, "bin": bin_path, "data": res})
        _bump_cache_gen()
        self._save_disk_cache(bin_path=bin_path, status=res)
        return dict(res)

    def list_models(self, force: bool = False) -> list[dict[str, str]]:
        cfg = self.load_config()
        bin_path = find_agy_binary(str(cfg.get("custom_bin_path") or ""))
        if not bin_path:
            return []
        now = time.monotonic()
        with _MODELS_CACHE_LOCK:
            if (
                not force
                and _MODELS_CACHE["models"]
                and _MODELS_CACHE["bin"] == bin_path
                and (now - float(_MODELS_CACHE["ts"])) < 300.0
            ):
                return list(_MODELS_CACHE["models"])

        try:
            rc, out, _ = _run_agy_short(bin_path, ["models"], timeout=25)
            models = _parse_models_tsv(out) if rc == 0 else []
        except Exception:
            models = []
        if models:
            with _MODELS_CACHE_LOCK:
                _MODELS_CACHE.update({"ts": now, "bin": bin_path, "models": models})
            _bump_cache_gen()
            self._save_disk_cache(bin_path=bin_path, models=models)
        return list(models)

    def get_usage(self) -> dict[str, Any]:
        cfg = self.load_config()
        bin_path = find_agy_binary(str(cfg.get("custom_bin_path") or ""))
        if not bin_path:
            raise RuntimeError("未检测到本机 agy CLI")
        rc, out, err = _run_agy_short(bin_path, ["usage"], timeout=25)
        if rc != 0:
            raise RuntimeError((err or out or "查询额度失败").strip()[:260])
        return {
            "ok": True,
            "items": _parse_usage_tsv(out),
            "raw": out.strip(),
            "fetched_at": datetime.now().strftime("%H:%M:%S"),
        }

    @staticmethod
    def thread_key(session_id: str, branch: str) -> str:
        return f"{str(session_id or '').strip()}::{str(branch or 'main').strip()}"

    def get_thread(self, session_id: str, branch: str) -> dict[str, Any] | None:
        cfg = self.load_config()
        t = (cfg.get("threads") or {}).get(self.thread_key(session_id, branch))
        return dict(t) if isinstance(t, dict) and t.get("conv_id") else None

    def save_thread(
        self,
        session_id: str,
        branch: str,
        *,
        conv_id: str,
        last_node_id: str,
        floor: int,
        model: str,
        effort: str,
        turns: int,
    ) -> dict[str, Any]:
        with self.store._store_lock():
            cfg = self.load_config()
            threads = cfg.setdefault("threads", {})
            rec = {
                "conv_id": str(conv_id or "").strip(),
                "last_node_id": str(last_node_id or "").strip(),
                "floor": int(floor),
                "model": str(model or "").strip(),
                "effort": str(effort or "").strip(),
                "turns": max(1, int(turns)),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            threads[self.thread_key(session_id, branch)] = rec
            # Keep thread table bounded (most recent 120 session branches)
            if len(threads) > 120:
                ordered = sorted(threads.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))
                for old_k, _ in ordered[: len(threads) - 120]:
                    threads.pop(old_k, None)
            self.save_config(cfg)
            return rec

    def reset_thread(self, session_id: str, branch: str) -> dict[str, Any]:
        with self.store._store_lock():
            cfg = self.load_config()
            threads = cfg.get("threads") or {}
            removed = threads.pop(self.thread_key(session_id, branch), None)
            cfg["threads"] = threads
            self.save_config(cfg)
            return {"ok": True, "cleared": bool(removed)}

    def compact_thread(self, session_id: str, branch: str) -> dict[str, Any]:
        rec = self.get_thread(session_id, branch)
        if not rec or not rec.get("conv_id"):
            return {"ok": True, "compacted": False, "message": "当前分支尚未建立直连线程，下一轮将自动以最新精简上下文启动"}
        cfg = self.load_config()
        bin_path = find_agy_binary(str(cfg.get("custom_bin_path") or ""))
        if not bin_path:
            raise RuntimeError("未检测到本机 agy CLI")
        conv_id = _validate_cli_arg(str(rec["conv_id"]), "conv_id", max_len=128)
        if not conv_id:
            return {"ok": True, "compacted": False, "message": "无效的直连线程 ID"}
        rc, out, err = _run_agy_short(bin_path, ["conversations", "compact", conv_id], timeout=45)
        if rc != 0:
            # Fallback: clear thread binding so next turn cleanly rebuilds from compact Tavern memory
            self.reset_thread(session_id, branch)
            return {
                "ok": True,
                "compacted": False,
                "reset_fallback": True,
                "message": "CLI 压缩接口未返回成功，已为你重置直连线程（下一轮自动无损重建干净上下文）",
                "detail": (err or out).strip()[:200],
            }
        return {
            "ok": True,
            "compacted": True,
            "conv_id": conv_id,
            "message": (out or "已压缩当前反重力直连线程上下文").strip()[:220],
        }

    def get_public_payload(
        self,
        active_session: dict[str, Any] | None = None,
        *,
        include_models: bool = False,
        non_blocking: bool = False,
    ) -> dict[str, Any]:
        cfg = self.load_config()
        st = self.get_status(force=False, non_blocking=non_blocking)
        ready = bool(st.get("installed") and st.get("logged_in"))
        active_thread = None
        if active_session and active_session.get("id"):
            sid = str(active_session.get("id"))
            br = str(active_session.get("active_branch") or "main")
            cur_head = str((active_session.get("branches") or {}).get(br) or "")
            active_thread = self.get_thread(sid, br)
            if active_thread:
                active_thread = {
                    "conv_id": active_thread.get("conv_id", ""),
                    "floor": active_thread.get("floor", 0),
                    "turns": active_thread.get("turns", 0),
                    "model": active_thread.get("model", ""),
                    "effort": active_thread.get("effort", ""),
                    "updated_at": active_thread.get("updated_at", ""),
                    "synced": bool(
                        cur_head
                        and active_thread.get("last_node_id") == cur_head
                    ),
                }
        if ready and include_models:
            models = self.list_models(force=False)
        else:
            models = list(_MODELS_CACHE.get("models") or [])
            if not models and ready:
                disk = self._load_disk_cache()
                if disk.get("bin") == st.get("bin_path") and isinstance(disk.get("models"), list):
                    models = list(disk["models"])
        return {
            "installed": bool(st.get("installed")),
            "logged_in": bool(st.get("logged_in")),
            "ready": ready,
            "version": st.get("version") or "",
            "account": st.get("account") or "",
            "error": st.get("error") or "",
            "direct_mode": bool(cfg.get("direct_mode", True)),
            "effective_direct": bool(ready and cfg.get("direct_mode", True)),
            "model": str(cfg.get("model") or ""),
            "effort": str(cfg.get("effort") or ""),
            "context_turns": int(cfg.get("context_turns", 16)),
            "enable_meta_sync": bool(cfg.get("enable_meta_sync", True)),
            "allow_lan_cli": bool(cfg.get("allow_lan_cli", False)),
            "models": models,
            "active_thread": active_thread,
        }


def build_agy_cli_prompt(
    *,
    system_prompt: str,
    messages: list[dict[str, str]],
    resume_thread: bool,
    enable_meta_sync: bool = True,
) -> str:
    """Build either a full seed prompt (new thread) or lean incremental turn prompt (resumed thread)."""
    if resume_thread and messages:
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "").strip()
                break
        tail_remind = (
            "\n\n【本轮直连提醒】严禁调用任何工具；直接输出沉浸式剧情正文，正文结束后另起一行输出合法 `<tavern_meta>{JSON}</tavern_meta>`（至少含 `choices`、`title` 与变动状态字段）。"
            if enable_meta_sync
            else "\n\n【本轮直连提醒】严禁调用任何工具；直接输出沉浸式剧情正文。"
        )
        return last_user + tail_remind

    parts: list[str] = [_NO_TOOLS_GUARD]
    if system_prompt.strip():
        parts.append("========== 剧场系统设定、世界书与演戏规则 ==========\n" + system_prompt.strip())

    hist = messages[:-1] if (messages and messages[-1].get("role") == "user") else messages
    if hist:
        lines: list[str] = ["========== 最近已发生剧场对话（承接当前世界线，严禁失忆重演） =========="]
        for msg in hist:
            role = msg.get("role")
            tag = "【玩家行动】" if role == "user" else "【剧情演出】"
            content = str(msg.get("content") or "").strip()
            if content:
                lines.append(f"{tag}\n{content}")
        parts.append("\n\n".join(lines))

    if messages and messages[-1].get("role") == "user":
        parts.append("========== 本轮动态状态、触发词条与玩家最新行动 ==========\n" + str(messages[-1].get("content") or "").strip())

    return "\n\n".join(parts)


def stream_agy_cli_events(
    *,
    bin_path: str,
    prompt_text: str,
    model: str = "",
    effort: str = "",
    conversation_id: str = "",
    cwd: str | None = None,
    timeout: int = 240,
    usage_out: dict[str, Any] | None = None,
    meta_out: dict[str, Any] | None = None,
) -> Iterator[tuple[str, str]]:
    """Stream ("thinking" | "text", delta) tuples from official `agy` CLI over stdin -> NDJSON stdout."""
    if not bin_path or not Path(bin_path).is_file():
        raise RuntimeError("未找到本机 agy CLI 可执行文件，请先安装并登录官方 Antigravity CLI。")

    clean_model = _validate_cli_arg(model, "model", max_len=120)
    clean_conv = _validate_cli_arg(conversation_id, "conv_id", max_len=128)
    cmd: list[str] = [
        bin_path,
        "--input-format",
        "text",
        "--output-format",
        "stream-json",
        "--disable-slash-commands",
    ]
    if clean_model:
        cmd.extend(["--model", clean_model])
    if str(effort or "").strip() and str(effort).strip() in AGY_EFFORT_LEVELS:
        cmd.extend(["--effort", str(effort).strip()])
    if clean_conv:
        cmd.extend(["--conversation", clean_conv])
    if timeout and int(timeout) > 0:
        cmd.extend(["--print-timeout", f"{int(timeout)}s"])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd or None,
        **hidden_subprocess_kwargs(),
    )

    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        if not proc.stderr:
            return
        try:
            for raw_b in proc.stderr:
                stderr_chunks.append(raw_b.decode("utf-8", errors="replace"))
        except Exception:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    emitted_text_parts: list[str] = []
    got_result = False
    result_error = ""

    try:
        assert proc.stdin is not None
        assert proc.stdout is not None
        try:
            proc.stdin.write(prompt_text.encode("utf-8", errors="replace"))
            proc.stdin.flush()
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

        for raw_line in iter(proc.stdout.readline, b""):
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue

            ev_type = str(ev.get("event") or "").strip().lower()
            if ev.get("conversation_id") and meta_out is not None:
                meta_out["conversation_id"] = str(ev["conversation_id"])

            if ev_type == "init":
                init_obj = ev.get("init") or {}
                if isinstance(init_obj, dict) and meta_out is not None:
                    if init_obj.get("model"):
                        meta_out["model"] = str(init_obj["model"])
                continue

            if ev_type == "step_update":
                su = ev.get("step_update") or {}
                if not isinstance(su, dict):
                    continue
                if su.get("conversation_id") and meta_out is not None:
                    meta_out["conversation_id"] = str(su["conversation_id"])
                step_type = str(su.get("step_type") or "").lower()
                think_delta = su.get("thinking_delta") or su.get("thought_delta") or ""
                if think_delta:
                    yield ("thinking", str(think_delta))
                text_delta = su.get("text_delta") or ""
                if text_delta:
                    if step_type in ("thinking", "thought", "reasoning"):
                        yield ("thinking", str(text_delta))
                    else:
                        emitted_text_parts.append(str(text_delta))
                        yield ("text", str(text_delta))
                _merge_agy_usage(usage_out, su.get("usage"))
                continue

            if ev_type == "result":
                got_result = True
                res = ev.get("result") or {}
                if isinstance(res, dict):
                    if res.get("conversation_id") and meta_out is not None:
                        meta_out["conversation_id"] = str(res["conversation_id"])
                    _merge_agy_usage(usage_out, res.get("usage"))
                    status = str(res.get("status") or "SUCCESS").upper()
                    final_resp = str(res.get("response") or "")
                    if status != "SUCCESS":
                        result_error = str(res.get("error") or res.get("message") or f"agy CLI 返回状态 {status}")
                    elif final_resp:
                        already = "".join(emitted_text_parts)
                        if not already:
                            emitted_text_parts.append(final_resp)
                            yield ("text", final_resp)
                        elif final_resp.startswith(already) and len(final_resp) > len(already):
                            rem = final_resp[len(already):]
                            emitted_text_parts.append(rem)
                            yield ("text", rem)
                continue

            if ev_type == "error":
                result_error = str(ev.get("error") or ev.get("message") or "agy CLI 流式执行报错")

        proc.wait(timeout=15)
        err_thread.join(timeout=2)
        if result_error:
            raise RuntimeError(result_error)
        if proc.returncode not in (0, None) and not (got_result and emitted_text_parts):
            err_msg = "".join(stderr_chunks).strip()
            raise RuntimeError(err_msg[:300] or f"agy CLI 异常退出（code={proc.returncode}）")
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _merge_agy_usage(usage_out: dict[str, Any] | None, raw_usage: Any) -> None:
    if usage_out is None or not isinstance(raw_usage, dict):
        return
    in_tok = int(raw_usage.get("input_tokens") or 0)
    cache_tok = int(raw_usage.get("cache_read_tokens") or 0)
    out_tok = int(raw_usage.get("output_tokens") or 0)
    think_tok = int(raw_usage.get("thinking_tokens") or 0)
    tot_tok = int(raw_usage.get("total_tokens") or 0)
    # In agy usage: input_tokens is new/uncached or total? Use max(in_tok, cache_tok) safely:
    prompt_tok = in_tok + cache_tok if (cache_tok > 0 and in_tok < cache_tok) else max(in_tok, cache_tok)
    if prompt_tok > 0:
        usage_out["prompt_tokens"] = prompt_tok
        usage_out["cached_tokens"] = min(cache_tok, prompt_tok)
        usage_out["miss_tokens"] = max(0, prompt_tok - min(cache_tok, prompt_tok))
    if out_tok > 0:
        usage_out["completion_tokens"] = out_tok
    if think_tok > 0:
        usage_out["thinking_tokens"] = think_tok
    if tot_tok > 0:
        usage_out["total_tokens"] = tot_tok
