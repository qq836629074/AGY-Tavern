"""Tree-based RP session manager with branches, swipes, SL save slots, state, and author's notes."""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)

from .chapter_grounding import (
    get_chapter_grounding_for_turn,
    normalize_grounding_level,
    resolve_source_novel_id,
)
from .codex_parser import (
    clean_str,
    find_existing_entity_key,
    infer_initial_affection,
    merge_entity_record,
    merge_player_updates,
    parse_entity_spec,
)
from .codex_schema import (
    detect_genre_id,
    merge_custom_sections_values,
    normalize_custom_sections_values,
    resolve_active_codex_template,
    resolve_codex_schema,
)
from .dice import DEFAULT_DC, extract_stat_bonus, roll_check, roll_raw_d100
from .lorebook import evaluate_lorebooks
from .memory import (
    build_memoirs_from_evicted_facts,
    match_entities,
    merge_summary_safely,
    normalize_fact,
    prune_key_facts,
    prune_key_facts_with_evicted,
    quarantine_facts_for_timeline,
    recall_older_floors,
    split_facts_by_tier,
)
from .models import (
    expand_macros,
    normalize_character_card,
    normalize_lorebook,
    safe_id_path,
    slugify,
)
from .updater import record_deleted_builtin, unrecord_deleted_builtin

DEFAULT_DISTILL_PREFETCH_CONFIG: dict[str, Any] = {
    "enabled": True,
    "auto_micro_distill_on_enter": True,
    "lookahead_steps": 1,
    "workshop_initial_acts": 3,
    "cooldown_sec_on_rate_limit": 30,
}


def normalize_distill_prefetch_config(raw: Any) -> dict[str, Any]:
    """Normalize and clamp `distill_prefetch` config values safely."""
    src = raw if isinstance(raw, dict) else {}
    raw_enabled = src.get("enabled", DEFAULT_DISTILL_PREFETCH_CONFIG["enabled"])
    if isinstance(raw_enabled, str):
        enabled = raw_enabled.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        enabled = bool(raw_enabled)
    raw_auto_enter = src.get("auto_micro_distill_on_enter", DEFAULT_DISTILL_PREFETCH_CONFIG["auto_micro_distill_on_enter"])
    if isinstance(raw_auto_enter, str):
        auto_enter = raw_auto_enter.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        auto_enter = bool(raw_auto_enter)
    try:
        lookahead = int(src.get("lookahead_steps", DEFAULT_DISTILL_PREFETCH_CONFIG["lookahead_steps"]))
    except (TypeError, ValueError):
        lookahead = DEFAULT_DISTILL_PREFETCH_CONFIG["lookahead_steps"]
    lookahead = max(1, min(3, lookahead))
    try:
        initial_acts = int(src.get("workshop_initial_acts", DEFAULT_DISTILL_PREFETCH_CONFIG["workshop_initial_acts"]))
    except (TypeError, ValueError):
        initial_acts = DEFAULT_DISTILL_PREFETCH_CONFIG["workshop_initial_acts"]
    initial_acts = max(1, min(5, initial_acts))
    try:
        cooldown_sec = int(
            src.get("cooldown_sec_on_rate_limit", DEFAULT_DISTILL_PREFETCH_CONFIG["cooldown_sec_on_rate_limit"])
        )
    except (TypeError, ValueError):
        cooldown_sec = DEFAULT_DISTILL_PREFETCH_CONFIG["cooldown_sec_on_rate_limit"]
    cooldown_sec = max(10, min(300, cooldown_sec))
    return {
        "enabled": enabled,
        "auto_micro_distill_on_enter": auto_enter,
        "lookahead_steps": lookahead,
        "workshop_initial_acts": initial_acts,
        "cooldown_sec_on_rate_limit": cooldown_sec,
    }


def get_distill_prefetch_config(store: Any, session: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve effective `distill_prefetch` settings: global config merged with optional session overrides."""
    merged = dict(DEFAULT_DISTILL_PREFETCH_CONFIG)
    if store is not None and hasattr(store, "get_config"):
        try:
            gcfg = store.get_config()
            if isinstance(gcfg, dict) and isinstance(gcfg.get("distill_prefetch"), dict):
                merged.update(gcfg["distill_prefetch"])
        except Exception:
            pass
    if isinstance(session, dict):
        sc = session.get("scenario")
        if isinstance(sc, dict) and isinstance(sc.get("distill_prefetch"), dict):
            merged.update(sc["distill_prefetch"])
        if isinstance(session.get("distill_prefetch"), dict):
            merged.update(session["distill_prefetch"])
    return normalize_distill_prefetch_config(merged)


_STORE_RLOCK = threading.RLock()
_LOCK_TLS = threading.local()
_LOCK_STALE_SECONDS = 12.0
_LOCK_WAIT_SECONDS = 5.0
COMPACT_HINT_TURNS = 16
COMPACT_HINT_REPEAT = 5
_MAX_REGEX_PATTERN_LEN = 300
_MAX_REGEX_TEXT_LEN = 50000


INSPECTOR_PANEL_CATALOG: tuple[tuple[str, str], ...] = (
    ("hero", "👤 角色头图与好感"),
    ("quick_actions", "⚡ 快捷操作按钮"),
    ("scenario", "📜 当前剧本进度"),
    ("cast", "🎭 同台角色群聊"),
    ("state", "🌍 实时场景与状态"),
    ("thought", "💭 角色隐藏心声"),
    ("inventory", "🎒 物品栏"),
    ("lorebooks", "📖 挂载世界书"),
    ("memory", "🧠 长期记忆与账单"),
    ("codex", "🧭 角色图鉴"),
    ("saves", "💾 SL 存档槽位"),
)

VALID_INSPECTOR_PANEL_IDS: tuple[str, ...] = tuple(pid for pid, _ in INSPECTOR_PANEL_CATALOG)
VALID_CUSTOM_BTN_ACTIONS: tuple[str, ...] = ("send_prompt", "fill_input", "state_patch", "ui_action")
VALID_CUSTOM_BTN_STYLES: tuple[str, ...] = ("default", "primary", "gold", "green", "pink", "danger")


def default_inspector_layout() -> dict[str, Any]:
    return {
        "order": list(VALID_INSPECTOR_PANEL_IDS),
        "hidden": [],
        "custom_buttons": [],
    }


def normalize_inspector_layout(raw: Any) -> dict[str, Any]:
    """Validate and normalize right-inspector layout + safe sandboxed custom buttons."""
    base = default_inspector_layout()
    if not isinstance(raw, dict):
        return base

    seen: set[str] = set()
    order: list[str] = []
    for pid in raw.get("order") or []:
        spid = str(pid or "").strip()
        if spid in VALID_INSPECTOR_PANEL_IDS and spid not in seen:
            order.append(spid)
            seen.add(spid)
    for pid in VALID_INSPECTOR_PANEL_IDS:
        if pid not in seen:
            order.append(pid)
            seen.add(pid)

    hidden: list[str] = []
    for pid in raw.get("hidden") or []:
        spid = str(pid or "").strip()
        if spid in VALID_INSPECTOR_PANEL_IDS and spid not in hidden:
            hidden.append(spid)

    buttons: list[dict[str, Any]] = []
    seen_btn_ids: set[str] = set()
    for idx, b in enumerate(raw.get("custom_buttons") or []):
        if not isinstance(b, dict):
            continue
        label = str(b.get("label") or "").strip()[:32]
        if not label:
            continue
        bid = str(b.get("id") or "").strip() or slugify(f"btn_{idx}_{label}")
        if bid in seen_btn_ids:
            bid = f"{bid}_{idx}"
        seen_btn_ids.add(bid)
        icon = str(b.get("icon") or "⚡").strip()[:8] or "⚡"
        action_type = str(b.get("action_type") or "send_prompt").strip().lower()
        if action_type not in VALID_CUSTOM_BTN_ACTIONS:
            action_type = "send_prompt"
        style = str(b.get("style") or "default").strip().lower()
        if style not in VALID_CUSTOM_BTN_STYLES:
            style = "default"
        payload = b.get("payload")
        if action_type == "state_patch":
            clean_payload: Any = payload if isinstance(payload, dict) else {}
        else:
            clean_payload = str(payload if payload is not None else "").strip()[:1200]
        buttons.append(
            {
                "id": bid,
                "label": label,
                "icon": icon,
                "style": style,
                "action_type": action_type,
                "payload": clean_payload,
                "tooltip": str(b.get("tooltip") or "").strip()[:120],
            }
        )
        if len(buttons) >= 24:
            break

    return {
        "order": order,
        "hidden": hidden,
        "custom_buttons": buttons,
    }


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class TavernStore:
    def __init__(self, root: Path):
        self.root = root
        self.data_dir = root / "data"
        self.chars_dir = self.data_dir / "characters"
        self.lore_dir = self.data_dir / "lorebooks"
        self.personas_dir = self.data_dir / "personas"
        self.presets_dir = self.data_dir / "presets"
        self.scenarios_dir = self.data_dir / "scenarios"
        self.sessions_dir = self.data_dir / "sessions"
        self.avatars_dir = self.data_dir / "avatars"
        self.config_path = self.data_dir / "config.json"
        self.directives_path = self.data_dir / "directives.json"

        for d in (
            self.chars_dir,
            self.lore_dir,
            self.personas_dir,
            self.presets_dir,
            self.scenarios_dir,
            self.sessions_dir,
            self.avatars_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        if not self.config_path.exists():
            default_cfg = self.data_dir / "config.default.json"
            init_cfg: dict[str, Any] = {
                "tavern_mode": False,
                "active_session": None,
                "active_persona": "default_user",
                "default_preset": "galgame_sweet",
                "bindings": {},
            }
            if default_cfg.exists():
                try:
                    raw_c = self._read_json(default_cfg)
                    if isinstance(raw_c, dict):
                        init_cfg.update(raw_c)
                except Exception:
                    pass
            self._write_json(self.config_path, init_cfg)

        default_dirs = self.data_dir / "directives.default.json"
        if not self.directives_path.exists():
            init_dirs: list[Any] = []
            if default_dirs.exists():
                try:
                    raw_d = self._read_json(default_dirs)
                    if isinstance(raw_d, list):
                        init_dirs = raw_d
                except Exception:
                    init_dirs = []
            with self._store_lock():
                if not self.directives_path.exists():
                    self._write_json(self.directives_path, init_dirs)
        elif default_dirs.exists():
            try:
                with self._store_lock():
                    raw_d = self._read_json(default_dirs)
                    local_dirs = self._read_json(self.directives_path)
                    cfg_now = self.get_config()
                    deleted_ids = {str(x) for x in (cfg_now.get("deleted_directives") or []) if x}
                    if isinstance(raw_d, list) and isinstance(local_dirs, list):
                        local_by_id = {
                            str(item.get("id") or ""): item
                            for item in local_dirs
                            if isinstance(item, dict) and item.get("id")
                        }
                        changed = False
                        for def_item in raw_d:
                            if not isinstance(def_item, dict):
                                continue
                            did = str(def_item.get("id") or "").strip()
                            if not did or did in deleted_ids:
                                continue
                            if did not in local_by_id:
                                new_item = copy.deepcopy(def_item)
                                local_dirs.append(new_item)
                                local_by_id[did] = new_item
                                changed = True
                            else:
                                loc_item = local_by_id[did]
                                if loc_item.get("user_edited"):
                                    continue
                                def_ts = str(def_item.get("updated_at") or "")
                                loc_ts = str(loc_item.get("updated_at") or "")
                                if def_ts > loc_ts:
                                    preserved_enabled = (
                                        loc_item["enabled"] if "enabled" in loc_item else def_item.get("enabled", True)
                                    )
                                    for field in ("title", "content", "category", "scope", "target", "order", "updated_at"):
                                        if field in def_item:
                                            loc_item[field] = copy.deepcopy(def_item[field])
                                    loc_item["enabled"] = preserved_enabled
                                    changed = True
                        if changed:
                            self._write_json(self.directives_path, local_dirs)
            except Exception:
                pass

    @contextlib.contextmanager
    def _store_lock(self):
        """Reentrant in-process RLock + lightweight cross-process lockfile for safe concurrent writes."""
        lock_key = str(self.data_dir.resolve())
        depths: dict[str, int] = getattr(_LOCK_TLS, "depths", None)
        if depths is None:
            depths = {}
            _LOCK_TLS.depths = depths

        with _STORE_RLOCK:
            cur_depth = depths.get(lock_key, 0)
            if cur_depth > 0:
                depths[lock_key] = cur_depth + 1
                try:
                    yield
                finally:
                    depths[lock_key] = cur_depth
                return

            self.data_dir.mkdir(parents=True, exist_ok=True)
            lock_path = self.data_dir / ".tavern.lock"
            acquired_file = False
            deadline = time.monotonic() + _LOCK_WAIT_SECONDS
            while True:
                try:
                    fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    try:
                        os.write(fd, f"{os.getpid()}:{time.time():.3f}".encode("ascii"))
                    finally:
                        os.close(fd)
                    acquired_file = True
                    break
                except FileExistsError:
                    try:
                        age = time.time() - lock_path.stat().st_mtime
                        if age > _LOCK_STALE_SECONDS:
                            lock_path.unlink(missing_ok=True)
                            continue
                    except OSError:
                        continue
                    if time.monotonic() >= deadline:
                        # Last-resort stale override to prevent permanent deadlock
                        try:
                            lock_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        break
                    time.sleep(0.015)

            depths[lock_key] = 1
            try:
                yield
            finally:
                depths[lock_key] = 0
                if acquired_file:
                    try:
                        lock_path.unlink(missing_ok=True)
                    except OSError:
                        pass

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json(path: Path, data: Any) -> None:
        """Crash-safe atomic JSON write (same-dir temp file + fsync + os.replace)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            for attempt in range(4):
                try:
                    os.replace(tmp_path, path)
                    break
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        except Exception:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def get_config(self) -> dict[str, Any]:
        cfg = self._read_json(self.config_path)
        if "bindings" not in cfg or not isinstance(cfg["bindings"], dict):
            cfg["bindings"] = {}
        cfg["distill_prefetch"] = normalize_distill_prefetch_config(cfg.get("distill_prefetch"))
        cfg.setdefault("auto_archive_on_act_switch", False)
        cfg.setdefault("auto_archive_keep_recent", 3)
        cfg.setdefault("auto_opening_on_act_switch", False)
        return cfg

    def save_config(self, cfg: dict[str, Any]) -> None:
        with self._store_lock():
            self._write_json(self.config_path, cfg)

    def get_inspector_layout(self) -> dict[str, Any]:
        cfg = self.get_config()
        return normalize_inspector_layout(cfg.get("inspector_layout"))

    def save_inspector_layout(self, layout: dict[str, Any]) -> dict[str, Any]:
        norm = normalize_inspector_layout(layout)
        with self._store_lock():
            cfg = self.get_config()
            cfg["inspector_layout"] = norm
            self._write_json(self.config_path, cfg)
        return norm

    def mutate_inspector_layout(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Apply a structured mutation (reorder/move/toggle_panel/upsert_button/delete_button/reset) to right inspector."""
        act = str(action or "").strip().lower()
        p = payload if isinstance(payload, dict) else {}
        with self._store_lock():
            cfg = self.get_config()
            cur = normalize_inspector_layout(cfg.get("inspector_layout"))
            if act == "reset":
                cur = default_inspector_layout()
            elif act == "reorder":
                new_order = p.get("order")
                if isinstance(new_order, list) and new_order:
                    cur["order"] = list(new_order)
                    cur = normalize_inspector_layout(cur)
            elif act == "move":
                pid = str(p.get("panel_id") or "").strip()
                direction = str(p.get("direction") or "").strip().lower()
                if pid in cur["order"]:
                    idx = cur["order"].index(pid)
                    if direction == "up" and idx > 0:
                        cur["order"][idx - 1], cur["order"][idx] = cur["order"][idx], cur["order"][idx - 1]
                    elif direction == "down" and idx < len(cur["order"]) - 1:
                        cur["order"][idx + 1], cur["order"][idx] = cur["order"][idx], cur["order"][idx + 1]
                    elif direction == "top" and idx > 0:
                        cur["order"].insert(0, cur["order"].pop(idx))
                    elif direction == "bottom" and idx < len(cur["order"]) - 1:
                        cur["order"].append(cur["order"].pop(idx))
            elif act == "toggle_panel":
                pid = str(p.get("panel_id") or "").strip()
                if pid in VALID_INSPECTOR_PANEL_IDS:
                    hidden_set = set(cur["hidden"])
                    if "visible" in p:
                        if bool(p["visible"]):
                            hidden_set.discard(pid)
                        else:
                            hidden_set.add(pid)
                    elif "hidden" in p:
                        if bool(p["hidden"]):
                            hidden_set.add(pid)
                        else:
                            hidden_set.discard(pid)
                    else:
                        if pid in hidden_set:
                            hidden_set.remove(pid)
                        else:
                            hidden_set.add(pid)
                    cur["hidden"] = [x for x in cur["order"] if x in hidden_set]
            elif act == "upsert_button":
                btn_in = p.get("button") if isinstance(p.get("button"), dict) else p
                label = str(btn_in.get("label") or "").strip()
                if not label:
                    raise ValueError("按钮名称不能为空")
                bid = str(btn_in.get("id") or "").strip() or slugify(f"btn_{label}")
                rec = {
                    "id": bid,
                    "label": label,
                    "icon": str(btn_in.get("icon") or "⚡").strip() or "⚡",
                    "style": str(btn_in.get("style") or "default").strip().lower(),
                    "action_type": str(btn_in.get("action_type") or "send_prompt").strip().lower(),
                    "payload": btn_in.get("payload", ""),
                    "tooltip": str(btn_in.get("tooltip") or "").strip(),
                }
                btns = list(cur["custom_buttons"])
                replaced = False
                for i, ex in enumerate(btns):
                    if ex.get("id") == bid:
                        btns[i] = rec
                        replaced = True
                        break
                if not replaced:
                    btns.append(rec)
                cur["custom_buttons"] = btns
                cur = normalize_inspector_layout(cur)
            elif act == "delete_button":
                bid = str(p.get("button_id") or p.get("id") or "").strip()
                label = str(p.get("label") or "").strip()
                cur["custom_buttons"] = [
                    b for b in cur["custom_buttons"]
                    if not ((bid and b.get("id") == bid) or (label and b.get("label") == label))
                ]
            elif act == "replace":
                cur = normalize_inspector_layout(p)
            else:
                raise ValueError(f"Unsupported inspector layout action: {act}")
            cfg["inspector_layout"] = cur
            self._write_json(self.config_path, cfg)
        return cur

    def update_session_state_patch(
        self,
        state_patch: dict[str, Any],
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        """Directly patch current head node's state fields (including custom key-value add/edit/remove)."""
        if not isinstance(state_patch, dict):
            raise ValueError("state_patch 必须是对象")
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            st = copy.deepcopy(head.get("state") or {})
            for field in ("time", "weather", "location", "mood", "outfit", "inner_thought"):
                if field in state_patch and state_patch[field] is not None:
                    st[field] = str(state_patch[field]).strip()
            if "affection" in state_patch and state_patch["affection"] is not None:
                raw_aff = state_patch["affection"]
                if isinstance(raw_aff, dict):
                    cur_map = dict(st["affection"]) if isinstance(st.get("affection"), dict) else {}
                    for ak, av in raw_aff.items():
                        try:
                            cur_map[str(ak)] = max(-100, min(100, int(round(float(av)))))
                        except (TypeError, ValueError):
                            pass
                    st["affection"] = cur_map
                else:
                    try:
                        st["affection"] = max(-100, min(100, int(round(float(raw_aff)))))
                    except (TypeError, ValueError):
                        pass
            if "affection_delta" in state_patch and state_patch["affection_delta"] is not None:
                if not isinstance(st.get("affection"), dict):
                    try:
                        delta = int(round(float(state_patch["affection_delta"])))
                        st["affection"] = max(-100, min(100, int(st.get("affection", 50)) + delta))
                    except (TypeError, ValueError):
                        pass
            if isinstance(state_patch.get("custom"), dict):
                custom = dict(st.get("custom") or {})
                for k, v in state_patch["custom"].items():
                    sk = str(k or "").strip()
                    if not sk:
                        continue
                    if v is None or v == "__DELETE__":
                        custom.pop(sk, None)
                    else:
                        custom[sk] = str(v).strip()
                st["custom"] = custom
            if isinstance(state_patch.get("custom_remove"), list):
                custom = dict(st.get("custom") or {})
                for k in state_patch["custom_remove"]:
                    custom.pop(str(k or "").strip(), None)
                st["custom"] = custom
            if isinstance(state_patch.get("inventory_add"), list):
                inv = list(st.get("inventory") or [])
                for item in state_patch["inventory_add"]:
                    sitem = str(item or "").strip()
                    if sitem and sitem not in inv:
                        inv.append(sitem)
                st["inventory"] = inv
            if isinstance(state_patch.get("inventory_remove"), list):
                rm = {str(x or "").strip() for x in state_patch["inventory_remove"]}
                st["inventory"] = [x for x in (st.get("inventory") or []) if x not in rm]

            head["state"] = st
            sw_states = head.get("swipe_states")
            if isinstance(sw_states, list):
                idx = int(head.get("active_swipe", 0))
                if 0 <= idx < len(sw_states):
                    sw_states[idx] = copy.deepcopy(st)
            self.save_session(session)
            return {"session_id": session["id"], "floor": head.get("floor", 0), "state": st}

    # ---------- Global & World Directives (规则库 / 导演准则) ----------

    def list_directives(self) -> list[dict[str, Any]]:
        if not self.directives_path.exists():
            return []
        try:
            raw = json.loads(self.directives_path.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else []
        except Exception:
            items = []
        items.sort(key=lambda x: (0 if x.get("scope") == "global" else 1, int(x.get("order", 100)), x.get("id", "")))
        return items

    def _save_directives(self, items: list[dict[str, Any]]) -> None:
        self._write_json(self.directives_path, items)

    def upsert_directive(
        self,
        title: str,
        content: str,
        scope: str = "global",
        target: str = "",
        category: str = "文风",
        enabled: bool = True,
        order: int = 100,
        dir_id: str | None = None,
    ) -> dict[str, Any]:
        title = title.strip()
        content = content.strip()
        if not title or not content:
            raise ValueError("规则标题与正文不能为空")
        scope = "world" if str(scope).strip().lower() == "world" else "global"
        target = str(target or "").strip() if scope == "world" else ""
        category = str(category or "通用").strip() or "通用"

        with self._store_lock():
            items = self.list_directives()
            existing = next((x for x in items if dir_id and x.get("id") == dir_id), None)
            if existing:
                existing.update(
                    {
                        "title": title,
                        "content": content,
                        "scope": scope,
                        "target": target,
                        "category": category,
                        "enabled": bool(enabled),
                        "order": int(order),
                        "user_edited": True,
                        "updated_at": now_iso(),
                    }
                )
                rec = existing
            else:
                rec = {
                    "id": dir_id or f"dir_{uuid.uuid4().hex[:8]}",
                    "title": title,
                    "content": content,
                    "scope": scope,
                    "target": target,
                    "category": category,
                    "enabled": bool(enabled),
                    "order": int(order),
                    "updated_at": now_iso(),
                }
                items.append(rec)
            self._save_directives(items)
            return rec

    def toggle_directive(self, dir_id: str, enabled: bool | None = None) -> dict[str, Any]:
        with self._store_lock():
            items = self.list_directives()
            for item in items:
                if item.get("id") == dir_id:
                    item["enabled"] = (not bool(item.get("enabled", True))) if enabled is None else bool(enabled)
                    item["updated_at"] = now_iso()
                    self._save_directives(items)
                    return item
            raise KeyError(f"Directive not found: {dir_id}")

    def delete_directive(self, dir_id: str) -> bool:
        with self._store_lock():
            items = self.list_directives()
            new_items = [x for x in items if x.get("id") != dir_id]
            if len(new_items) == len(items):
                return False
            self._save_directives(new_items)
            # Track deleted built-in directive IDs so hot-merge will not resurrect them on restart
            default_dirs = self.data_dir / "directives.default.json"
            if default_dirs.exists():
                try:
                    raw_d = self._read_json(default_dirs)
                    if isinstance(raw_d, list) and any(
                        isinstance(d, dict) and str(d.get("id") or "") == str(dir_id) for d in raw_d
                    ):
                        cfg = self.get_config()
                        del_ids = list(cfg.get("deleted_directives") or [])
                        if str(dir_id) not in del_ids:
                            del_ids.append(str(dir_id))
                            cfg["deleted_directives"] = del_ids
                            self.save_config(cfg)
                except Exception:
                    pass
            return True

    def get_memory_settings(self, session: dict[str, Any] | None = None) -> dict[str, Any]:
        """Resolve effective auto-memory toggles and key-facts retention/injection limits.

        Supports global defaults in config.json plus optional per-session overrides.
        `auto_dossier_on_act_end` stays unified and backward-compatible with `auto_archive_on_act_switch`.
        `key_facts_retention_limit` and `key_facts_inject_limit` accept any non-negative integer (no hard upper cap).
        """
        cfg = self.get_config()
        sess = session if isinstance(session, dict) else {}

        def _pick_bool(keys: tuple[str, ...], default: bool) -> bool:
            for k in keys:
                if k in sess and sess[k] is not None:
                    return bool(sess[k])
            for k in keys:
                if k in cfg and cfg[k] is not None:
                    return bool(cfg[k])
            return default

        def _pick_nonneg_int(key: str, default: int) -> int:
            for src in (sess, cfg):
                if key in src and src[key] is not None and str(src[key]).strip() != "":
                    try:
                        return max(0, int(src[key]))
                    except (TypeError, ValueError):
                        pass
            return default

        auto_dossier = _pick_bool(("auto_dossier_on_act_end", "auto_archive_on_act_switch"), False)
        auto_summary = _pick_bool(("auto_summary_on_act_end",), True)
        auto_facts = _pick_bool(("auto_facts_on_act_end",), True)
        retention_limit = _pick_nonneg_int("key_facts_retention_limit", 120)
        inject_limit = _pick_nonneg_int("key_facts_inject_limit", 20)
        return {
            "auto_dossier_on_act_end": auto_dossier,
            "auto_archive_on_act_switch": auto_dossier,
            "auto_summary_on_act_end": auto_summary,
            "auto_facts_on_act_end": auto_facts,
            "key_facts_retention_limit": retention_limit,
            "key_facts_inject_limit": inject_limit,
        }

    def get_active_directives(self, session: dict[str, Any]) -> list[dict[str, Any]]:
        """Return enabled global directives + world directives matching current session."""
        char_id = str(session.get("character_id") or "")
        scen_id = str(session.get("scenario_id") or "")
        targets = {t for t in (char_id, scen_id) if t}
        active: list[dict[str, Any]] = []
        for d in self.list_directives():
            if not d.get("enabled", True):
                continue
            scope = d.get("scope", "global")
            if scope == "global":
                active.append(d)
            elif scope == "world":
                t = str(d.get("target") or "").strip()
                if not t or t in targets:
                    active.append(d)
        return active

    def get_binding(self, conv_id: str | None) -> dict[str, Any]:
        cfg = self.get_config()
        if conv_id and conv_id in cfg["bindings"]:
            return cfg["bindings"][conv_id]
        return {"tavern_mode": False, "session_id": None}

    def set_binding(
        self,
        conv_id: str | None,
        session_id: str | None,
        tavern_mode: bool,
        reset_turns: bool = False,
    ) -> dict[str, Any]:
        with self._store_lock():
            cfg = self.get_config()
            if conv_id:
                prev = cfg["bindings"].get(conv_id, {})
                same_sess = prev.get("session_id") == session_id
                prev_turns = 0 if (reset_turns or not same_sess) else int(prev.get("turns_in_conv", 0))
                prev_lore_map = {} if (reset_turns or not same_sess) else dict(prev.get("recent_lore_injected") or {})
                prev_dir_map = {} if (reset_turns or not same_sess) else dict(prev.get("seen_directives") or {})
                cfg["bindings"][conv_id] = {
                    "tavern_mode": bool(tavern_mode),
                    "session_id": session_id,
                    "turns_in_conv": prev_turns,
                    "recent_lore_injected": prev_lore_map,
                    "seen_directives": prev_dir_map,
                }
                if session_id:
                    cfg["active_session"] = session_id
            else:
                cfg["tavern_mode"] = bool(tavern_mode)
                if session_id is not None:
                    cfg["active_session"] = session_id
            self.save_config(cfg)
            return cfg

    def bump_conv_turns(
        self,
        conv_id: str | None,
        injected_lore_keys: list[str] | None = None,
        seen_directives: dict[str, str] | None = None,
    ) -> int:
        if not conv_id:
            return 0
        with self._store_lock():
            cfg = self.get_config()
            b = cfg["bindings"].get(conv_id)
            if not b:
                return 0
            new_turn = int(b.get("turns_in_conv", 0)) + 1
            b["turns_in_conv"] = new_turn
            lore_map = dict(b.get("recent_lore_injected") or {})
            for k in injected_lore_keys or []:
                lore_map[k] = new_turn
            # Prune stale lore dedup records older than 6 turns
            b["recent_lore_injected"] = {
                k: t for k, t in lore_map.items() if new_turn - int(t) <= 6
            }
            if seen_directives:
                d_map = dict(b.get("seen_directives") or {})
                d_map.update(seen_directives)
                b["seen_directives"] = d_map
            self.save_config(cfg)
            return new_turn

    def reset_conv_turns(self, conv_id: str | None) -> None:
        """Reset per-conversation turn counter after a full turn-prep (e.g. post-/compact)."""
        if not conv_id:
            return
        with self._store_lock():
            cfg = self.get_config()
            b = cfg["bindings"].get(conv_id)
            if not b:
                return
            b["turns_in_conv"] = 0
            b["recent_lore_injected"] = {}
            self.save_config(cfg)

    @staticmethod
    def _should_hint_compact(turns_in_conv: int, floor: int) -> bool:
        """Suggest /compact at 16 turns since last full turn-prep (then every 5 turns), or every 30 floors if unbound."""
        if turns_in_conv > 0:
            return turns_in_conv >= COMPACT_HINT_TURNS and (turns_in_conv - COMPACT_HINT_TURNS) % COMPACT_HINT_REPEAT == 0
        return floor >= 30 and floor % 30 == 0

    def resolve_session_id(self, session_id: str | None = None, conv_id: str | None = None) -> str | None:
        if session_id:
            return session_id
        cfg = self.get_config()
        if conv_id:
            b = cfg["bindings"].get(conv_id)
            if b and b.get("session_id"):
                return b["session_id"]
            return None
        return cfg.get("active_session")

    # ---- Characters, Lorebooks, Personas, Presets ----

    def list_items(self, folder: Path) -> list[dict[str, Any]]:
        items = []
        for p in sorted(folder.glob("*.json")):
            try:
                obj = self._read_json(p)
                item_id = str(obj.get("id") or p.stem)
                items.append(
                    {
                        "id": item_id,
                        "name": obj.get("name", item_id),
                        "path": str(p),
                        "tags": obj.get("tags", []),
                    }
                )
            except Exception:
                continue
        return items

    def get_character(self, char_id: str) -> dict[str, Any]:
        path = safe_id_path(self.chars_dir, char_id, ".json")
        if not path.exists():
            raise FileNotFoundError(f"Character not found: {char_id}")
        return self._read_json(path)

    def get_lorebook(self, book_id: str) -> dict[str, Any]:
        path = safe_id_path(self.lore_dir, book_id, ".json")
        if not path.exists():
            raise FileNotFoundError(f"Lorebook not found: {book_id}")
        return self._read_json(path)

    def get_persona(self, persona_id: str) -> dict[str, Any]:
        path = safe_id_path(self.personas_dir, persona_id, ".json")
        if not path.exists():
            return {"id": persona_id, "name": "旅人", "description": ""}
        return self._read_json(path)

    def get_preset(self, preset_id: str) -> dict[str, Any]:
        path = safe_id_path(self.presets_dir, preset_id, ".json")
        if not path.exists():
            return {
                "id": preset_id,
                "name": "Default",
                "system_instructions": "",
                "style_guidelines": "",
            }
        return self._read_json(path)

    def get_scenario(self, scenario_id: str) -> dict[str, Any]:
        path = safe_id_path(self.scenarios_dir, scenario_id, ".json")
        if not path.exists():
            raise FileNotFoundError(f"Scenario not found: {scenario_id}")
        return self._read_json(path)

    def save_scenario(self, data: dict[str, Any]) -> dict[str, Any]:
        sc = copy.deepcopy(data)
        sc_id = slugify(str(sc.get("id") or sc.get("name") or "scenario"))
        sc["id"] = sc_id
        sc["name"] = str(sc.get("name") or sc_id).strip()
        sc["world"] = str(sc.get("world") or "通用世界观").strip()
        sc["summary"] = str(sc.get("summary") or "").strip()
        acts = []
        for idx, raw_act in enumerate(sc.get("acts") or []):
            if isinstance(raw_act, str):
                raw_act = {"title": raw_act, "goal": raw_act}
            aid = str(raw_act.get("id") or f"act{idx + 1}")
            act_item = copy.deepcopy(raw_act) if isinstance(raw_act, dict) else {}
            act_item.update(
                {
                    "id": aid,
                    "title": str(act_item.get("title") or f"第{idx + 1}幕").strip(),
                    "goal": str(act_item.get("goal") or "").strip(),
                    "hints": str(act_item.get("hints") or "").strip(),
                    "status": "active" if idx == 0 else "pending",
                }
            )
            acts.append(act_item)
        sc["acts"] = acts
        sc["director_rules"] = [str(r).strip() for r in (sc.get("director_rules") or []) if str(r).strip()]
        sc["cast_pool"] = [str(c).strip() for c in (sc.get("cast_pool") or []) if str(c).strip()]
        with self._store_lock():
            out_path = safe_id_path(self.scenarios_dir, sc_id, ".json")
            self._write_json(out_path, sc)
        unrecord_deleted_builtin(self.root, f"data/scenarios/{out_path.name}")
        return sc

    def delete_character(self, char_id: str) -> bool:
        with self._store_lock():
            path = safe_id_path(self.chars_dir, char_id, ".json")
            existed = path.exists()
            if existed:
                path.unlink()
                record_deleted_builtin(self.root, f"data/characters/{path.name}")
            try:
                av = safe_id_path(self.avatars_dir, char_id, ".png")
                av.unlink(missing_ok=True)
            except ValueError:
                pass
            return existed

    def delete_scenario(self, scenario_id: str) -> bool:
        with self._store_lock():
            path = safe_id_path(self.scenarios_dir, scenario_id, ".json")
            existed = path.exists()
            if existed:
                path.unlink()
                record_deleted_builtin(self.root, f"data/scenarios/{path.name}")
            return existed

    def delete_lorebook(self, book_id: str) -> bool:
        with self._store_lock():
            path = safe_id_path(self.lore_dir, book_id, ".json")
            existed = path.exists()
            if existed:
                path.unlink()
                record_deleted_builtin(self.root, f"data/lorebooks/{path.name}")
            return existed

    def delete_lore_entry(self, book_id: str, uid: str) -> bool:
        with self._store_lock():
            book = self.get_lorebook(book_id)
            entries = list(book.get("entries") or [])
            new_entries = [e for e in entries if str(e.get("uid")) != str(uid)]
            if len(new_entries) == len(entries):
                return False
            book["entries"] = new_entries
            self._write_json(safe_id_path(self.lore_dir, book_id, ".json"), book)
            return True

    def save_preset(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("文风预设名称不能为空")
        pid = slugify(str(data.get("id") or name))
        with self._store_lock():
            out_path = safe_id_path(self.presets_dir, pid, ".json")
            existing: dict[str, Any] = {}
            exists = out_path.exists()
            if exists:
                try:
                    existing = self._read_json(out_path, {})
                except Exception:
                    existing = {}
            if "custom" in data:
                is_custom = bool(data.get("custom"))
            elif exists:
                is_custom = bool(existing.get("custom"))
            else:
                is_custom = True
            preset = {
                "id": pid,
                "name": name,
                "system_instructions": str(data.get("system_instructions") or "").strip(),
                "style_guidelines": str(data.get("style_guidelines") or "").strip(),
            }
            if is_custom:
                preset["custom"] = True
            self._write_json(out_path, preset)
        unrecord_deleted_builtin(self.root, f"data/presets/{out_path.name}")
        return preset

    def delete_preset(self, preset_id: str) -> bool:
        with self._store_lock():
            all_presets = list(self.presets_dir.glob("*.json"))
            if len(all_presets) <= 1:
                raise ValueError("至少需要保留一套文风预设")
            path = safe_id_path(self.presets_dir, preset_id, ".json")
            existed = path.exists()
            if existed:
                path.unlink()
                record_deleted_builtin(self.root, f"data/presets/{path.name}")
            cfg = self.get_config()
            if cfg.get("default_preset") == preset_id:
                rem = sorted(self.presets_dir.glob("*.json"))
                cfg["default_preset"] = rem[0].stem if rem else "galgame_sweet"
                self.save_config(cfg)
            return existed

    @staticmethod
    def default_player_profile(persona: dict[str, Any], genre_id: str = "urban") -> dict[str, Any]:
        pid = str(persona.get("id") or "").strip()
        pname = str(persona.get("name") or "").strip()
        if pid == "doctor" or (genre_id == "arknights" and pname == "博士"):
            return {
                "basic": {
                    "name": str(persona.get("name") or "博士"),
                    "title": str(persona.get("world") or "罗德岛战术指挥官"),
                    "race": "未知（失忆）",
                    "faction": "罗德岛制药",
                    "appearance": str(persona.get("description") or "").strip(),
                    "status": "状态正常",
                },
                "abilities": [
                    {"name": "战术指挥", "level": "EX", "desc": "极高的战场全局统筹与临机应变能力"},
                    {"name": "战场洞察", "level": "A", "desc": "快速识破敌阵弱点与局势异动"},
                ],
                "item_notes": {},
            }
        default_trait = {"urban": "普通都市人", "xianxia": "待测灵根", "fantasy": "人类", "scifi": "未改造"}.get(genre_id, "普通人")
        default_faction = {"urban": "自由职业 / 平民", "xianxia": "散修", "fantasy": "自由冒险者", "scifi": "独立佣兵"}.get(genre_id, "自由身")
        return {
            "basic": {
                "name": str(persona.get("name") or "旅人"),
                "title": str(persona.get("world") or "主角"),
                "race": default_trait,
                "faction": default_faction,
                "appearance": str(persona.get("description") or "").strip(),
                "status": "状态良好",
            },
            "abilities": [],
            "item_notes": {},
        }

    def get_session_codex_schema(self, session: dict[str, Any]) -> dict[str, Any]:
        char = None
        try:
            char = self.get_character(session["character_id"])
        except Exception:
            pass
        persona = self.get_persona(session.get("persona_id", "default_user"))
        preset = self.get_preset(session.get("preset_id", "galgame_sweet"))
        books = []
        for bid in session.get("lorebook_ids") or []:
            try:
                books.append(self.get_lorebook(bid))
            except Exception:
                pass
        return resolve_codex_schema(
            session=session,
            character=char,
            scenario=session.get("scenario"),
            persona=persona,
            preset=preset,
            lorebooks=books,
        )

    def set_codex_genre(self, genre_id: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if genre_id == "auto":
                session.pop("codex_genre", None)
            else:
                session["codex_genre"] = genre_id
            self.save_session(session)
            return self.get_session_codex_schema(session)

    def set_dice_enabled(self, enabled: bool, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Toggle d100 dice check mode for a session (default is OFF)."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            session["dice_enabled"] = bool(enabled)
            if session["dice_enabled"]:
                if not isinstance(session.get("next_raw_d100"), int):
                    session["next_raw_d100"] = roll_raw_d100()
            else:
                session.pop("pending_check", None)
                session.pop("next_raw_d100", None)
            self.save_session(session)
            out: dict[str, Any] = {"session_id": session["id"], "dice_enabled": session["dice_enabled"]}
            if session["dice_enabled"]:
                out["next_raw_d100"] = session["next_raw_d100"]
            return out

    def ensure_player_profile(self, session: dict[str, Any]) -> dict[str, Any]:
        persona = self.get_persona(session.get("persona_id", "default_user"))
        prof = session.get("player_profile")
        if not isinstance(prof, dict):
            schema = self.get_session_codex_schema(session)
            prof = self.default_player_profile(persona, genre_id=schema.get("id", "urban"))
            session["player_profile"] = prof
        prof.setdefault("basic", {})
        prof["basic"].setdefault("name", persona.get("name", "旅人"))
        prof["basic"].setdefault("title", persona.get("world", "通用世界观"))
        prof["basic"].setdefault("race", "未知")
        prof["basic"].setdefault("faction", "未知")
        prof["basic"].setdefault("appearance", persona.get("description", ""))
        prof["basic"].setdefault("status", "状态正常")
        prof.setdefault("abilities", [])
        prof.setdefault("item_notes", {})
        return prof

    @staticmethod
    def parse_npc_spec(spec: str) -> dict[str, Any]:
        return parse_entity_spec(spec, default_tier="character")

    @staticmethod
    def parse_companion_spec(spec: str) -> dict[str, Any]:
        return parse_entity_spec(spec, default_tier="companion")

    @staticmethod
    def parse_child_spec(spec: str) -> dict[str, Any]:
        return parse_entity_spec(spec, default_tier="offspring")

    def import_character(self, src_path: Path, card_id: str | None = None) -> dict[str, Any]:
        import shutil
        from .models import extract_png_character_json

        is_png = src_path.suffix.lower() == ".png"
        if is_png:
            raw = extract_png_character_json(src_path)
        else:
            raw = self._read_json(src_path)
        card = normalize_character_card(raw, card_id=card_id)
        with self._store_lock():
            if is_png:
                from .avatar_gen import avatar_url_if_exists

                existing_avatar = avatar_url_if_exists(self.avatars_dir, card["id"])
                if not existing_avatar:
                    self.avatars_dir.mkdir(parents=True, exist_ok=True)
                    avatar_dest = safe_id_path(self.avatars_dir, card["id"], ".png")
                    shutil.copy2(src_path, avatar_dest)
                    card["avatar"] = f"/api/avatars/{card['id']}.png"
                else:
                    card["avatar"] = existing_avatar
            out_path = safe_id_path(self.chars_dir, card["id"], ".json")
            self._write_json(out_path, card)
        return card

    def import_lorebook(self, src_path: Path, book_id: str | None = None) -> dict[str, Any]:
        raw = self._read_json(src_path)
        book = normalize_lorebook(raw, default_name=book_id or src_path.stem)
        if book_id:
            book["id"] = slugify(book_id)
        with self._store_lock():
            out_path = safe_id_path(self.lore_dir, book["id"], ".json")
            self._write_json(out_path, book)
        return book

    # ---- Session Tree Operations ----

    def session_path(self, session_id: str) -> Path:
        return safe_id_path(self.sessions_dir, session_id, ".json")

    @staticmethod
    def _normalize_entities_map(raw: Any) -> dict[str, dict[str, Any]]:
        """Normalize legacy list[dict] or dict entities into a clean dict[id, dict]."""
        if isinstance(raw, dict):
            out: dict[str, dict[str, Any]] = {}
            for k, v in raw.items():
                if isinstance(v, dict):
                    eid = str(v.get("id") or k or "").strip()
                    if not eid:
                        continue
                    item = dict(v)
                    item.setdefault("id", eid)
                    out[eid] = item
            return out
        if isinstance(raw, list):
            out = {}
            for idx, v in enumerate(raw):
                if not isinstance(v, dict):
                    continue
                name = str(v.get("name") or "").strip()
                eid = str(v.get("id") or (slugify(name) if name else f"ent_{idx}")).strip()
                if not eid:
                    continue
                item = dict(v)
                item.setdefault("id", eid)
                out[eid] = item
            return out
        return {}

    @staticmethod
    def _split_clean_char_name(raw_name: str) -> tuple[str, list[str]]:
        """Strip parenthetical suffixes from a character card title into (primary_name, aliases)."""
        s = str(raw_name or "").strip()
        if not s:
            return "", []
        aliases: list[str] = []
        parens = re.findall(r"[（(]([^）)]+)[）)]", s)
        base = re.sub(r"\s*[（(][^）)]*[）)]\s*", " ", s).strip()
        base = re.sub(r"\s{2,}", " ", base).strip()
        if not base:
            base = s
        if s != base and s not in aliases:
            aliases.append(s)
        for p in parens:
            pt = str(p or "").strip()
            if pt and pt != base and pt not in aliases:
                aliases.append(pt)
        return base, aliases

    def _build_initial_cast_entities(
        self,
        cast_ids: list[str],
        *,
        recommended_cast: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Pre-populate session entities from scenario recommended_cast / multi-character cast cards."""
        from .avatar_gen import avatar_url_if_exists

        seed_ids: list[str] = []
        for cid in (recommended_cast or []):
            if cid and cid not in seed_ids:
                seed_ids.append(cid)
        if len(cast_ids or []) > 1:
            for cid in cast_ids:
                if cid and cid not in seed_ids:
                    seed_ids.append(cid)
        if not seed_ids:
            return {}

        ents: dict[str, dict[str, Any]] = {}
        for idx, cid in enumerate(seed_ids):
            try:
                card = self.get_character(cid)
            except Exception:
                continue
            tags = [str(t or "").strip() for t in (card.get("tags") or [])]
            if "世界卡" in tags:
                continue
            raw_name = str(card.get("name") or cid).strip()
            base_name, aliases = self._split_clean_char_name(raw_name)
            if not base_name:
                continue
            init_st = card.get("initial_state") if isinstance(card.get("initial_state"), dict) else {}
            raw_aff = init_st.get("affection", 0)
            if isinstance(raw_aff, dict):
                aff_val = 0
            else:
                try:
                    aff_val = max(-100, min(100, int(round(float(raw_aff)))))
                except (TypeError, ValueError):
                    aff_val = 0
            av_url = str(card.get("avatar") or "").strip() or (avatar_url_if_exists(self.avatars_dir, card["id"]) or "")
            item: dict[str, Any] = {
                "id": f"npc_{slugify(base_name)}",
                "name": base_name,
                "aliases": aliases,
                "kind": "NPC",
                "tier": "companion" if idx == 0 else "character",
                "affection": aff_val,
                "summary": str(card.get("personality") or card.get("description") or "").strip()[:160],
                "promoted_card_id": card["id"],
                "avatar": av_url,
                "auto_discovered": False,
                "first_floor": 0,
                "last_floor": 0,
            }
            merge_entity_record(ents, item, target_floor=0)
        return ents

    def _enrich_entities_from_cards(self, ents: dict[str, dict[str, Any]]) -> None:
        """Backfill promoted_card_id & avatar for entities matching existing character cards."""
        if not ents:
            return
        from .avatar_gen import avatar_url_if_exists
        try:
            cards_meta = self.list_items(self.chars_dir)
        except Exception:
            return
        if not cards_meta:
            return
        by_name: dict[str, str] = {}
        for cm in cards_meta:
            cid = str(cm.get("id") or "").strip()
            cname = str(cm.get("name") or "").strip()
            if not cid:
                continue
            base, als = self._split_clean_char_name(cname)
            for candidate in [cname, base, *als]:
                key = str(candidate or "").strip().lower()
                if key and key not in by_name:
                    by_name[key] = cid
        for ent in ents.values():
            if not isinstance(ent, dict):
                continue
            pcid = str(ent.get("promoted_card_id") or "").strip()
            if not pcid:
                ename = str(ent.get("name") or "").strip()
                ebase, eals = self._split_clean_char_name(ename)
                for cand in [ename, ebase, *eals, *(ent.get("aliases") or [])]:
                    ck = str(cand or "").strip().lower()
                    if ck in by_name:
                        pcid = by_name[ck]
                        ent["promoted_card_id"] = pcid
                        break
            if pcid and not ent.get("avatar"):
                av = avatar_url_if_exists(self.avatars_dir, pcid)
                if av:
                    ent["avatar"] = av

    def get_session(self, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        sid = self.resolve_session_id(session_id=session_id, conv_id=conv_id)
        if not sid:
            raise RuntimeError("No active tavern session for this conversation. Start one with `start`.")
        path = self.session_path(sid)
        if not path.exists():
            raise FileNotFoundError(f"Session not found: {sid}")
        sess = self._read_json(path)
        if isinstance(sess, dict) and not isinstance(sess.get("entities"), dict):
            sess["entities"] = self._normalize_entities_map(sess.get("entities"))
        return sess

    def save_session(self, session: dict[str, Any]) -> None:
        with self._store_lock():
            session["updated_at"] = now_iso()
            self._write_json(self.session_path(session["id"]), session)

    def delete_session(self, session_id: str) -> bool:
        """Safely delete a session file and cascade-clean active_session & orphan bindings."""
        with self._store_lock():
            path = self.session_path(session_id)
            existed = path.exists()
            if existed:
                path.unlink()
            cfg = self.get_config()
            changed = False
            if cfg.get("active_session") == session_id:
                cfg["active_session"] = None
                changed = True
            bindings = cfg.get("bindings") or {}
            orphan_keys = [
                k for k, v in bindings.items()
                if isinstance(v, dict) and v.get("session_id") == session_id
            ]
            for k in orphan_keys:
                bindings.pop(k, None)
                changed = True
            if changed:
                cfg["bindings"] = bindings
                self.save_config(cfg)
            try:
                from .worldline import delete_session_worldlines

                delete_session_worldlines(self, session_id)
            except Exception:
                pass
            return existed

    def start_session(
        self,
        char_id: str | None = None,
        greeting_index: int = 0,
        custom_opening: str | None = None,
        custom_time: str | None = None,
        custom_location: str | None = None,
        save_as_greeting: bool = False,
        lorebook_ids: list[str] | None = None,
        cast_ids: list[str] | None = None,
        persona_id: str | None = None,
        preset_id: str | None = None,
        scenario_id: str | None = None,
        start_act: str | None = None,
        session_id: str | None = None,
        conv_id: str | None = None,
        prefer_char_greeting: bool = False,
        dice_enabled: bool = False,
    ) -> dict[str, Any]:
        cfg = self.get_config()
        live_scenario = copy.deepcopy(self.get_scenario(scenario_id)) if scenario_id else None
        selected_act_obj = None
        if live_scenario:
            acts = live_scenario.get("acts") or []
            if start_act and acts:
                found_idx = next((i for i, a in enumerate(acts) if a.get("id") == start_act), None)
                if found_idx is not None:
                    for i, a in enumerate(acts):
                        a["status"] = "done" if i < found_idx else ("active" if i == found_idx else "pending")
                    selected_act_obj = acts[found_idx]
            if selected_act_obj is None and acts:
                selected_act_obj = next((a for a in acts if a.get("status") == "active"), acts[0])

            char_id = char_id or live_scenario.get("recommended_char")
            if char_id:
                try:
                    self.get_character(char_id)
                except FileNotFoundError:
                    char_id = None
            if not char_id:
                avail_chars = self.list_items(self.chars_dir)
                if avail_chars:
                    char_id = avail_chars[0]["id"]
                else:
                    raise ValueError("剧本缺少 recommended_char 且当前没有可用的角色卡。")
            if cast_ids is None and live_scenario.get("recommended_cast"):
                cast_ids = list(live_scenario["recommended_cast"])
            if not persona_id and live_scenario.get("recommended_persona"):
                persona_id = live_scenario["recommended_persona"]
            if not preset_id and live_scenario.get("recommended_preset"):
                preset_id = live_scenario["recommended_preset"]
            if lorebook_ids is None and live_scenario.get("recommended_lorebooks"):
                lorebook_ids = list(live_scenario["recommended_lorebooks"])
            if not custom_opening and not prefer_char_greeting:
                if selected_act_obj and selected_act_obj.get("opening"):
                    custom_opening = selected_act_obj["opening"]
                elif live_scenario.get("opening"):
                    custom_opening = live_scenario["opening"]

        if not char_id:
            raise ValueError("char_id or scenario_id with recommended_char is required.")
        char = self.get_character(char_id)
        full_cast = [char["id"]]
        for extra in cast_ids or []:
            if extra and extra not in full_cast:
                try:
                    self.get_character(extra)
                    full_cast.append(extra)
                except FileNotFoundError:
                    continue
        pid = persona_id or cfg.get("active_persona", "default_user")
        prid = preset_id or cfg.get("default_preset", "galgame_sweet")
        persona = self.get_persona(pid)

        init_state = copy.deepcopy(char.get("initial_state") or {})
        if live_scenario and isinstance(live_scenario.get("initial_state"), dict):
            sc_init = copy.deepcopy(live_scenario["initial_state"])
            sc_custom = sc_init.pop("custom", None)
            init_state.update(sc_init)
            if isinstance(sc_custom, dict):
                merged_custom = dict(init_state.get("custom") or {})
                merged_custom.update(sc_custom)
                init_state["custom"] = merged_custom
        if selected_act_obj:
            if selected_act_obj.get("time"):
                init_state["time"] = selected_act_obj["time"]
            if selected_act_obj.get("location"):
                init_state["location"] = selected_act_obj["location"]
            merged_custom = dict(init_state.get("custom") or {})
            merged_custom["当前章节"] = selected_act_obj.get("title", "")
            init_state["custom"] = merged_custom
        if live_scenario and isinstance(live_scenario.get("clock"), dict):
            clk = live_scenario["clock"]
            if clk.get("label"):
                merged_custom = dict(init_state.get("custom") or {})
                merged_custom[clk["label"]] = f"{clk.get('current', 0)}{clk.get('unit', '')}"
                init_state["custom"] = merged_custom
        if custom_time and custom_time.strip():
            init_state["time"] = custom_time.strip()
        if custom_location and custom_location.strip():
            init_state["location"] = custom_location.strip()

        if custom_opening and custom_opening.strip():
            opening_raw = custom_opening.strip()
            if save_as_greeting:
                alts = list(char.get("alternate_greetings") or [])
                if opening_raw not in alts and opening_raw != char.get("first_mes"):
                    alts.append(opening_raw)
                    char["alternate_greetings"] = alts
                    with self._store_lock():
                        self._write_json(safe_id_path(self.chars_dir, char["id"], ".json"), char)
        else:
            greetings = [char["first_mes"]] + list(char.get("alternate_greetings", []))
            if greeting_index < 0 or greeting_index >= len(greetings):
                greeting_index = 0
            opening_raw = greetings[greeting_index] or f"*{char['name']}微微抬眼望向你。*"
        opening = expand_macros(opening_raw, char["name"], persona["name"], init_state)

        sid_prefix = live_scenario["id"] if live_scenario else char["id"]
        sid = session_id or f"{sid_prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        self.session_path(sid)  # Validate ID before creating session
        root_node_id = "n0"
        root_node = {
            "id": root_node_id,
            "parent": None,
            "floor": 0,
            "role": "assistant",
            "speaker_id": char["id"],
            "title": (live_scenario["name"][:14] if live_scenario else "故事序幕"),
            "swipes": [opening],
            "active_swipe": 0,
            "choices": list(
                (live_scenario.get("initial_choices") if live_scenario else None)
                or char.get("initial_choices")
                or []
            ),
            "check_result": None,
            "discovered_npcs": [],
            "promoted_companions": [],
            "married_partners": [],
            "born_children": [],
            "state": init_state,
            "timed_effects": {},
            "triggered_lore": [],
            "timestamp": now_iso(),
        }

        detected_genre = detect_genre_id(
            character=char,
            scenario=live_scenario,
            persona=persona,
            preset=self.get_preset(prid),
        )
        session = {
            "id": sid,
            "character_id": char["id"],
            "character_name": str(char.get("name") or char["id"]),
            "cast_ids": full_cast,
            "persona_id": pid,
            "preset_id": prid,
            "scenario_id": live_scenario["id"] if live_scenario else None,
            "scenario_name": str(live_scenario.get("name") or "") if live_scenario else "",
            "scenario": live_scenario,
            "codex_genre": detected_genre,
            "dice_enabled": bool(dice_enabled),
            "player_profile": self.default_player_profile(persona, genre_id=detected_genre),
            "lorebook_ids": list(lorebook_ids) if lorebook_ids is not None else [],
            "bound_conv_id": conv_id,
            "author_note": "",
            "author_note_depth": 2,
            "memory_summary": "",
            "key_facts": [],
            "entities": self._build_initial_cast_entities(
                full_cast,
                recommended_cast=(live_scenario.get("recommended_cast") if isinstance(live_scenario, dict) else None),
            ),
            "chapters": [],
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "active_branch": "main",
            "branches": {"main": root_node_id},
            "nodes": {root_node_id: root_node},
            "saves": {},
        }
        root_node["codex_snapshot"] = self._make_codex_snapshot(session)
        with self._store_lock():
            self.save_session(session)
            self.set_binding(conv_id=conv_id, session_id=sid, tavern_mode=True)
        return session

    def get_branch_chain(self, session: dict[str, Any], branch: str | None = None) -> list[dict[str, Any]]:
        bname = branch or session["active_branch"]
        head_id = session["branches"][bname]
        chain = []
        cur = head_id
        while cur is not None:
            node = session["nodes"][cur]
            chain.append(node)
            cur = node.get("parent")
        chain.reverse()
        return chain

    @staticmethod
    def node_text(node: dict[str, Any]) -> str:
        swipes = node.get("swipes") or [""]
        idx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1)
        return swipes[idx]

    def current_head(self, session: dict[str, Any]) -> dict[str, Any]:
        head_id = session["branches"][session["active_branch"]]
        return session["nodes"][head_id]

    def prepare_turn(
        self,
        user_input: str,
        session_id: str | None = None,
        conv_id: str | None = None,
        recent_turns: int = 12,
        freeze_probability: bool = False,
        as_swipe: bool = False,
    ) -> dict[str, Any]:
        """Run SillyTavern lorebook scan & assemble the full RP prompt context for the current turn."""
        session = self.get_session(session_id=session_id, conv_id=conv_id)
        char = self.get_character(session["character_id"])
        cast_ids = list(session.get("cast_ids") or [session["character_id"]])
        cast_chars: list[dict[str, Any]] = []
        for cid_item in cast_ids:
            try:
                cast_chars.append(self.get_character(cid_item))
            except FileNotFoundError:
                continue
        if not cast_chars:
            cast_chars = [char]

        persona = self.get_persona(session["persona_id"])
        preset = self.get_preset(session["preset_id"])

        chain = self.get_branch_chain(session)
        head = chain[-1]
        # On Swipe, rewind lore/state/effect baseline to parent node so old reply never pollutes scan/state.
        if as_swipe and len(chain) >= 2 and head.get("role") == "assistant":
            scan_chain = chain[:-1]
            base_node = scan_chain[-1]
        else:
            scan_chain = chain
            base_node = head
        current_state = copy.deepcopy(base_node.get("state") or {})
        next_floor = base_node["floor"] + 1

        # Collect lorebooks: ALL active cast members' character_books + session-linked lorebooks
        books: list[dict[str, Any]] = []
        seen_books: set[str] = set()
        for cobj in cast_chars:
            cb = cobj.get("character_book")
            if cb and cb.get("id") not in seen_books:
                books.append(cb)
                seen_books.add(cb.get("id", ""))
        for bid in session.get("lorebook_ids", []):
            if bid in seen_books:
                continue
            try:
                books.append(self.get_lorebook(bid))
                seen_books.add(bid)
            except FileNotFoundError:
                continue

        history_texts = [self.node_text(n) for n in scan_chain] + ([] if (as_swipe and scan_chain is not chain) else [user_input])
        cfg_lore_budget = None
        try:
            raw_lb = self.get_config().get("lore_budget_chars")
            if raw_lb is not None and int(raw_lb) >= 400:
                cfg_lore_budget = int(raw_lb)
        except Exception:
            cfg_lore_budget = None
        sid = str(session.get("id") or "")
        target_branch = str(session.get("active_branch") or "main")
        worldline_overlay: dict[str, Any] | None = None
        try:
            from .worldline import load_worldline_overlay

            if sid:
                worldline_overlay = load_worldline_overlay(self, sid, target_branch)
        except Exception:
            worldline_overlay = None
        lore_diag: dict[str, Any] = {}
        triggered, updated_effects = evaluate_lorebooks(
            lorebooks=books,
            recent_messages=history_texts,
            current_floor=next_floor,
            timed_effects=base_node.get("timed_effects") or {},
            budget_chars=cfg_lore_budget,
            freeze_probability=freeze_probability,
            state={**current_state, "entities": session.get("entities") or {}},
            diagnostics=lore_diag,
            worldline_overlay=worldline_overlay,
        )

        # Expand macros across lorebook hits (constant entries stay static for Prefix Caching)
        for entry in triggered:
            entry_state = None if (entry.get("constant") or entry.get("trigger_reason") == "constant") else current_state
            entry["content"] = expand_macros(
                entry["content"], char["name"], persona["name"], entry_state
            )

        # Build static preloaded lorebook list (up to 64,000 chars) for API Prefix Caching.
        # Respect SillyTavern delay/probability gates unconditionally; by default only `constant=True`
        # entries are preloaded so keyword/selective/delayed entries never spoil future plot beats.
        # Users can opt into `preload_all_lore=True` (session or config) for aggressive all-lore caching.
        STATIC_LORE_CHAR_BUDGET = 64000
        cfg_preload = False
        try:
            cfg_preload = bool(self.get_config().get("preload_all_lore", False))
        except Exception:
            cfg_preload = False
        is_direct_read = bool(
            isinstance(session.get("scenario"), dict) and session["scenario"].get("direct_read_mode")
        )
        sess_pl = session.get("preload_all_lore")
        preload_all_lore = False if is_direct_read else (cfg_preload if sess_pl is None else bool(sess_pl))

        raw_static_candidates: list[tuple[tuple[int, int, str, str], str, dict[str, Any]]] = []
        seen_static_keys: set[str] = set()
        for book in books:
            if not isinstance(book, dict):
                continue
            bid = str(book.get("id") or "book")
            if bid in ("__worldline_overlay__", "__character_memoirs__"):
                continue
            if is_direct_read and bid.startswith("chronicle_"):
                continue
            raw_entries = book.get("entries") or []
            if isinstance(raw_entries, dict):
                raw_entries = list(raw_entries.values())
            for entry in raw_entries:
                if not isinstance(entry, dict):
                    continue
                if entry.get("_worldline_mode"):
                    continue
                if not entry.get("enabled", True):
                    continue
                if int(entry.get("probability", 100)) <= 0:
                    continue
                if int(entry.get("delay") or 0) > 0:
                    continue
                if str(entry.get("state_condition") or "").strip():
                    continue
                if is_direct_read and (entry.get("source_act") or entry.get("_act_id") or entry.get("_dossier_id")):
                    continue
                is_const = bool(entry.get("constant", False))
                if not is_const and not preload_all_lore:
                    continue
                raw_content = str(entry.get("content") or "").strip()
                if not raw_content:
                    continue
                uid = str(entry.get("uid", ""))
                ekey = f"{bid}:{uid}"
                if ekey in seen_static_keys:
                    continue
                seen_static_keys.add(ekey)
                sort_key = (
                    0 if is_const else 1,
                    -int(entry.get("order", 100)),
                    bid,
                    uid,
                )
                raw_static_candidates.append((sort_key, ekey, entry))
        raw_static_candidates.sort(key=lambda x: x[0])

        static_lore: list[dict[str, Any]] = []
        static_lore_keys: set[str] = set()
        static_used_chars = 0
        for _, ekey, entry in raw_static_candidates:
            expanded = expand_macros(str(entry["content"]), char["name"], persona["name"], state=None).strip()
            if not expanded:
                continue
            if static_used_chars + len(expanded) > STATIC_LORE_CHAR_BUDGET:
                continue
            static_used_chars += len(expanded)
            static_lore_keys.add(ekey)
            static_lore.append(
                {
                    "entry_key": ekey,
                    "comment": str(entry.get("comment") or entry.get("uid") or "世界书"),
                    "content": expanded,
                    "constant": bool(entry.get("constant", False)),
                }
            )
        static_override_directives: list[dict[str, Any]] = []
        if isinstance(worldline_overlay, dict):
            ov_entries = [
                oe
                for oe in (worldline_overlay.get("entries") or [])
                if isinstance(oe, dict)
                and oe.get("enabled", True)
                and str(oe.get("mode") or "").lower() in ("suppress", "override", "append")
                and str(oe.get("target_base_uid") or "").strip()
            ]
            if ov_entries:
                ov_by_target: dict[str, list[dict[str, Any]]] = {}
                for oe in ov_entries:
                    tgt = str(oe.get("target_base_uid") or "").strip()
                    ov_by_target.setdefault(tgt, []).append(oe)
                for se in static_lore:
                    se_key = str(se.get("entry_key") or "")
                    se_uid = se_key.split(":", 1)[-1] if ":" in se_key else se_key
                    matched_ovs = list(ov_by_target.get(se_key) or [])
                    if se_uid != se_key:
                        matched_ovs.extend(ov_by_target.get(se_uid) or [])
                    for oe in matched_ovs:
                        ov_mode = str(oe.get("mode") or "").lower()
                        ov_uid = str(oe.get("uid") or se_uid)
                        ov_title = str(oe.get("title") or se.get("comment") or ov_uid)
                        ov_content = str(oe.get("content") or "").strip()
                        if ov_mode == "suppress":
                            dir_txt = f"[世界线演化覆写 · 以此为准，废止原设定「{se.get('comment') or se_uid}」] {ov_content or '该原著设定在当前世界线中已失效，请勿再遵循。'}"
                        elif ov_mode == "override":
                            dir_txt = f"[世界线演化覆写 · 以此为准，覆盖原设定「{se.get('comment') or se_uid}」] {ov_content}"
                        else:
                            dir_txt = f"[世界线演化覆写 · 补充原设定「{se.get('comment') or se_uid}」] {ov_content}"
                        static_override_directives.append(
                            {
                                "entry_key": f"__worldline_override__:{ov_uid}",
                                "book_id": "__worldline_overlay__",
                                "comment": ov_title,
                                "content": dir_txt,
                                "constant": False,
                                "_worldline_mode": ov_mode,
                            }
                        )
        overflow_dyn_lore = static_override_directives + [
            e for e in triggered if e.get("entry_key") not in static_lore_keys
        ]

        # Chunked eviction: align window start to stride=16 (8 turns) and land on a `user` node for clean Prefix Caching
        window_nodes = max(8, int(recent_turns) * 2)
        stride = 16
        if len(scan_chain) <= window_nodes + stride:
            sliced_chain = scan_chain
        else:
            raw_start = len(scan_chain) - window_nodes
            aligned_start = (raw_start // stride) * stride
            if aligned_start > 0 and aligned_start < len(scan_chain) - 1 and scan_chain[aligned_start].get("role") == "assistant":
                aligned_start += 1
            sliced_chain = scan_chain[aligned_start:]

        recovered_recent: dict[int, str] = {}
        if (conv_id or session.get("bound_conv_id")) and any(
            n.get("role") == "assistant" and not self.node_text(n).strip()
            for n in sliced_chain
        ):
            try:
                from .agy_transcript import recover_antigravity_prose_cached

                rec_win = recover_antigravity_prose_cached(self, session, sliced_chain)
                recovered_recent = rec_win.get("prose_by_floor") or {}
            except Exception:
                recovered_recent = {}

        def _effective_text(node: dict[str, Any]) -> str:
            raw = self.node_text(node)
            if raw.strip():
                return raw
            return recovered_recent.get(int(node.get("floor", 0)), "")

        recent_window = [
            {
                "floor": n["floor"],
                "role": n["role"],
                "speaker": char["name"] if n["role"] == "assistant" else persona["name"],
                "content": _effective_text(n),
                "api_content": n.get("api_content") or _effective_text(n),
            }
            for n in sliced_chain
            if not n.get("archived_dossier_id")
        ]

        entities = self._normalize_entities_map(session.get("entities"))
        raw_facts = session.get("key_facts") or []
        mem_cfg = self.get_memory_settings(session)
        inject_limit = int(mem_cfg["key_facts_inject_limit"])

        # Tier-2/3: Split importance/pinned facts & match dynamic Entity Memory Cards
        pinned_facts, recalled_cold_facts = split_facts_by_tier(raw_facts, query_text=user_input, max_pinned=inject_limit)
        entity_scan = user_input + "\n" + (_effective_text(base_node) if base_node else "")
        triggered_entities = match_entities(entities, entity_scan)

        # Tier-3 Memory Recall (alias-aware BM25 over ALL floors not present in recent_window,
        # including archived floors that fell inside sliced_chain)
        recent_floors = {int(item["floor"]) for item in recent_window}
        recalled_memories = recall_older_floors(
            chain=scan_chain,
            query_text=user_input,
            exclude_recent=0,
            exclude_floors=recent_floors,
            top_k=5,
            entities=entities,
            raw_facts=raw_facts,
        )
        for hit in recalled_memories:
            hit["speaker"] = char["name"] if hit["role"] == "assistant" else persona["name"]

        binding = self.get_binding(conv_id) if conv_id else {}
        turns_in_conv = int(binding.get("turns_in_conv", 0))
        recent_lore_map = dict(binding.get("recent_lore_injected") or {})
        seen_dir_map = dict(binding.get("seen_directives") or {})

        # Delta Lorebook Deduplication: separate freshly needed lore from recently injected lore
        fresh_lore: list[dict[str, Any]] = []
        carried_over_lore: list[dict[str, Any]] = []
        for e in triggered:
            ekey = e["entry_key"]
            last_t = recent_lore_map.get(ekey)
            if last_t is not None and (turns_in_conv - int(last_t)) < 4:
                carried_over_lore.append(e)
            else:
                fresh_lore.append(e)

        # Delta Directive Freshness: surface any newly added/edited directives in full even in --delta mode
        active_dirs = self.get_active_directives(session)
        fresh_directives: list[dict[str, Any]] = []
        carried_directives: list[dict[str, Any]] = []
        for d in active_dirs:
            did = str(d.get("id") or "")
            ver = str(d.get("updated_at") or "")
            if seen_dir_map.get(did) == ver and turns_in_conv > 0:
                carried_directives.append(d)
            else:
                fresh_directives.append(d)

        needs_summary_reminder = next_floor >= 10 and (next_floor % 10 in (0, 1))
        compact_hint = turns_in_conv >= COMPACT_HINT_TURNS

        dice_on = bool(session.get("dice_enabled", False))
        next_raw_d100: int | None = None
        if dice_on:
            cur_pre = session.get("next_raw_d100")
            if isinstance(cur_pre, int) and 1 <= cur_pre <= 100:
                next_raw_d100 = cur_pre
            else:
                with self._store_lock():
                    fresh_sess = self.get_session(session_id=session["id"])
                    if isinstance(fresh_sess.get("next_raw_d100"), int) and 1 <= fresh_sess["next_raw_d100"] <= 100:
                        next_raw_d100 = fresh_sess["next_raw_d100"]
                    else:
                        next_raw_d100 = roll_raw_d100()
                        fresh_sess["next_raw_d100"] = next_raw_d100
                        self.save_session(fresh_sess)

        # Detect scene stagnation: count consecutive trailing player-interacted assistant turns
        # (skip floor <= 0 opening prologue) stuck in the same location & chapter (immune to minor time wording tweaks,
        # while respecting genuine day/date jumps like 5月20日 -> 5月21日)
        def _extract_day_token(t_str: str) -> str:
            m_day = re.search(r"(\d+\s*月\s*\d+\s*[日号]|第\s*\d+\s*天)", t_str)
            return re.sub(r"\s+", "", m_day.group(1)) if m_day else ""

        cur_loc = str(current_state.get("location") or "").strip()
        cur_time = str(current_state.get("time") or "").strip()
        cur_day = _extract_day_token(cur_time)
        cur_chapter = str((current_state.get("custom") or {}).get("当前章节") or "").strip()
        stall_turns = 0
        if cur_loc or cur_time:
            for n in reversed(scan_chain):
                if n.get("role") != "assistant":
                    continue
                if int(n.get("floor", 0)) <= 0:
                    continue
                nst = n.get("state") or {}
                n_loc = str(nst.get("location") or "").strip()
                n_time = str(nst.get("time") or "").strip()
                n_day = _extract_day_token(n_time)
                n_chapter = str((nst.get("custom") or {}).get("当前章节") or "").strip()
                if cur_day and n_day and cur_day != n_day:
                    break
                if cur_loc:
                    same_scene = n_loc == cur_loc and n_chapter == cur_chapter
                else:
                    same_scene = n_time == cur_time and n_chapter == cur_chapter
                if same_scene:
                    stall_turns += 1
                else:
                    break

        from .auto_sprite import list_character_sprites
        from .time_sense import build_tail_time_sense_block

        cfg_now = self.get_config()
        last_ts = head.get("timestamp") or session.get("updated_at")
        time_sense_tail = build_tail_time_sense_block(
            cfg_now.get("time_sense"),
            persona=persona,
            last_node_ts=last_ts,
        )
        avail_sprites = list_character_sprites(self.avatars_dir, char["id"]).get("available_emotions") or []

        return {
            "session_id": session["id"],
            "branch": session["active_branch"],
            "next_floor": next_floor,
            "turns_in_conv": turns_in_conv,
            "dice_enabled": dice_on,
            "next_raw_d100": next_raw_d100,
            "needs_summary_reminder": needs_summary_reminder,
            "compact_hint": compact_hint,
            "character": {
                "id": char["id"],
                "name": char["name"],
                "description": expand_macros(char["description"], char["name"], persona["name"], state=None),
                "personality": expand_macros(char["personality"], char["name"], persona["name"], state=None),
                "scenario": expand_macros(char["scenario"], char["name"], persona["name"], state=None),
                "mes_example": expand_macros(char["mes_example"], char["name"], persona["name"], state=None),
                "system_prompt": expand_macros(char["system_prompt"], char["name"], persona["name"], state=None),
                "post_history_instructions": expand_macros(
                    char["post_history_instructions"], char["name"], persona["name"], state=None
                ),
            },
            "group_cast": [
                {
                    "id": cobj["id"],
                    "name": cobj["name"],
                    "personality": expand_macros(cobj["personality"], cobj["name"], persona["name"], state=None),
                    "description": expand_macros(cobj["description"], cobj["name"], persona["name"], state=None),
                    "mes_example": expand_macros(cobj["mes_example"], cobj["name"], persona["name"], state=None),
                }
                for cobj in cast_chars
                if cobj["id"] != char["id"]
            ],
            "persona": persona,
            "preset": preset,
            "scenario": session.get("scenario"),
            "codex_schema": self.get_session_codex_schema(session),
            "codex_template": resolve_active_codex_template(self.root, session.get("id")),
            "player_profile": self.ensure_player_profile(session),
            "known_companions": [
                {
                    "name": e["name"],
                    "role": e.get("role", ""),
                    "bond": (e.get("relations") or {}).get("bond") or e.get("attitude", "伙伴"),
                    "affection": int(e.get("affection", 65)),
                    "married": bool((e.get("relations") or {}).get("married", False)),
                }
                for e in entities.values()
                if e.get("kind", "NPC") == "NPC" and e.get("tier") == "companion"
            ],
            "known_offspring": [
                {
                    "name": e["name"],
                    "parent_name": e.get("parent_name", ""),
                    "age_stage": e.get("age_stage", "幼年期"),
                }
                for e in entities.values()
                if e.get("tier") == "offspring"
            ],
            "known_npcs": [
                {
                    "name": e["name"],
                    "role": e.get("role", ""),
                    "attitude": e.get("attitude", "中立"),
                    "affection": int(e.get("affection", 0)),
                }
                for e in entities.values()
                if e.get("kind", "NPC") == "NPC" and e.get("tier", "character") not in ("companion", "offspring")
            ],
            "current_state": current_state,
            "stall_turns": stall_turns,
            "memory_summary": session.get("memory_summary", ""),
            "pinned_facts": pinned_facts,
            "recalled_facts": recalled_cold_facts,
            "triggered_entities": triggered_entities,
            "chapters": session.get("chapters", []),
            "recalled_memories": recalled_memories,
            "active_directives": active_dirs,
            "fresh_directives": fresh_directives,
            "carried_directives": carried_directives,
            "author_note": expand_macros(
                session.get("author_note", ""), char["name"], persona["name"], current_state
            ),
            "author_note_depth": session.get("author_note_depth", 2),
            "lore_diagnostics": lore_diag,
            "preload_all_lore": preload_all_lore,
            "triggered_lore": triggered,
            "static_lore": static_lore,
            "overflow_dyn_lore": overflow_dyn_lore,
            "fresh_lore": fresh_lore,
            "carried_over_lore": carried_over_lore,
            "pending_timed_effects": updated_effects,
            "chapter_grounding": get_chapter_grounding_for_turn(
                self.root, session, recent_window, user_input, ignore_last_user=as_swipe
            ),
            "time_sense_tail": time_sense_tail,
            "available_sprites": avail_sprites,
            "recent_history": recent_window,
            "user_input": user_input,
        }

    def commit_turn(
        self,
        user_input: str,
        assistant_reply: str,
        state_patch: dict[str, Any] | None = None,
        summary_update: str | None = None,
        facts_add: list[Any] | None = None,
        entities_upsert: list[dict[str, Any]] | None = None,
        chapter_note: str | None = None,
        choices: list[str] | None = None,
        check_result: dict[str, Any] | None = None,
        preroll_check: dict[str, Any] | None = None,
        node_title: str | None = None,
        npcs_spec: list[str] | None = None,
        remove_npcs: list[str] | None = None,
        companions_spec: list[str] | None = None,
        marry_spec: list[str] | None = None,
        children_spec: list[str] | None = None,
        char_aff_spec: list[str] | None = None,
        player_abilities: list[str] | None = None,
        player_info: list[str] | None = None,
        act_next: bool = False,
        act_done: str | None = None,
        clock_delta: int | None = None,
        session_id: str | None = None,
        conv_id: str | None = None,
        as_swipe: bool = False,
        summary_only: bool = False,
        prep: dict[str, Any] | None = None,
        user_api_content: str | None = None,
        assistant_api_content: str | None = None,
        usage: dict[str, Any] | None = None,
        _pending_online_extend: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Commit user message + assistant reply + updated RPG state into the session tree."""
        pending_online: dict[str, Any] = {}
        with self._store_lock():
            result = self._commit_turn_unlocked(
                user_input=user_input,
                assistant_reply=assistant_reply,
                state_patch=state_patch,
                summary_update=summary_update,
                facts_add=facts_add,
                entities_upsert=entities_upsert,
                chapter_note=chapter_note,
                choices=choices,
                check_result=check_result,
                preroll_check=preroll_check,
                node_title=node_title,
                npcs_spec=npcs_spec,
                remove_npcs=remove_npcs,
                companions_spec=companions_spec,
                marry_spec=marry_spec,
                children_spec=children_spec,
                char_aff_spec=char_aff_spec,
                player_abilities=player_abilities,
                player_info=player_info,
                act_next=act_next,
                act_done=act_done,
                clock_delta=clock_delta,
                session_id=session_id,
                conv_id=conv_id,
                as_swipe=as_swipe,
                summary_only=summary_only,
                prep=prep,
                user_api_content=user_api_content,
                assistant_api_content=assistant_api_content,
                usage=usage,
                _pending_online_extend=pending_online,
            )
        if pending_online.get("novel_id") and pending_online.get("session_id"):
            self._complete_deferred_online_extend(pending_online)
        return result

    def _complete_deferred_online_extend(self, pending: dict[str, Any]) -> None:
        """Fetch missing online-bridge chapters OUTSIDE `_store_lock()`, then briefly lock to slice & persist."""
        sid = str(pending.get("session_id") or "").strip()
        nid = str(pending.get("novel_id") or "").strip()
        if not sid or not nid:
            return
        after_ch = int(pending.get("after_chapter") or 0)
        batch_size = int(pending.get("batch_size") or 40)
        fetched_warning = ""
        added_chapters = 0
        try:
            from .reader_bridge import extend_online_bridge_novel
            from .reader_db import get_reader_db

            db = get_reader_db(self.root)
            br_res = extend_online_bridge_novel(
                self.root,
                db,
                nid,
                after_one_based_index=after_ch,
                batch_chapters=max(35, batch_size),
                fetch_online=True,
            )
            added_chapters = int(br_res.get("added_chapters") or 0)
            fetched_warning = str(br_res.get("warning") or "").strip()
        except Exception as exc:
            fetched_warning = f"书源在线续拉失败：{exc}"
            _logger.warning("Deferred online extend failed for session=%s novel=%s: %s", sid, nid, exc)

        with self._store_lock():
            try:
                session = self.get_session(sid)
            except Exception:
                return
            if not isinstance(session, dict):
                return
            sc = session.get("scenario")
            if not isinstance(sc, dict):
                return
            acts = sc.get("acts") or []
            changed = False
            if added_chapters > 0:
                try:
                    from .direct_read import extend_direct_read_acts

                    ext_res = extend_direct_read_acts(
                        self,
                        sc,
                        nid,
                        batch_size=batch_size,
                        fetch_online=False,
                    )
                    if isinstance(ext_res, list) and ext_res:
                        acts = sc.get("acts") or acts
                        cur_act = next((a for a in acts if a.get("status") == "active"), None)
                        if cur_act is None:
                            for a in acts:
                                if a.get("status") == "pending":
                                    a["status"] = "active"
                                    break
                        changed = True
                except Exception as exc:
                    sc["last_extend_error"] = f"在线续拉后切幕失败：{exc}"
                    changed = True
            elif fetched_warning:
                sc["last_extend_error"] = fetched_warning
                changed = True

            # If still no active act after online attempt and all acts are done, allow AI free-continue fallback
            cur_act = next((a for a in acts if a.get("status") == "active"), None)
            if cur_act is None and acts and all(a.get("status") == "done" for a in acts) and pending.get("allow_free_fallback"):
                try:
                    from .direct_read import append_free_continue_act

                    append_free_continue_act(
                        self,
                        sc,
                        goal=str(pending.get("free_goal") or ""),
                        hints=str(pending.get("free_hints") or ""),
                        location=str(pending.get("location") or ""),
                        time=str(pending.get("time") or ""),
                        activate=True,
                    )
                    changed = True
                except Exception as exc:
                    _logger.warning("Deferred AI free-continue fallback failed: %s", exc)
            if changed:
                self.save_session(session)

    def _commit_turn_unlocked(
        self,
        user_input: str,
        assistant_reply: str,
        state_patch: dict[str, Any] | None = None,
        summary_update: str | None = None,
        facts_add: list[Any] | None = None,
        entities_upsert: list[dict[str, Any]] | None = None,
        chapter_note: str | None = None,
        choices: list[str] | None = None,
        check_result: dict[str, Any] | None = None,
        preroll_check: dict[str, Any] | None = None,
        node_title: str | None = None,
        npcs_spec: list[str] | None = None,
        remove_npcs: list[str] | None = None,
        companions_spec: list[str] | None = None,
        marry_spec: list[str] | None = None,
        children_spec: list[str] | None = None,
        char_aff_spec: list[str] | None = None,
        player_abilities: list[str] | None = None,
        player_info: list[str] | None = None,
        act_next: bool = False,
        act_done: str | None = None,
        clock_delta: int | None = None,
        session_id: str | None = None,
        conv_id: str | None = None,
        as_swipe: bool = False,
        summary_only: bool = False,
        prep: dict[str, Any] | None = None,
        user_api_content: str | None = None,
        assistant_api_content: str | None = None,
        usage: dict[str, Any] | None = None,
        _pending_online_extend: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self.get_session(session_id=session_id, conv_id=conv_id)
        pending_chk = session.pop("pending_check", None)
        char = self.get_character(session["character_id"])
        prep_branch = str(prep.get("branch") or "").strip() if isinstance(prep, dict) else ""
        branch = prep_branch if (prep_branch and prep_branch in (session.get("branches") or {})) else session["active_branch"]
        head_id = session["branches"][branch]
        head = session["nodes"][head_id]
        if check_result is None and pending_chk:
            check_result = pending_chk
        elif check_result is None and isinstance(preroll_check, dict):
            raw_pre = session.pop("next_raw_d100", None)
            if not isinstance(raw_pre, int) or not (1 <= raw_pre <= 100):
                raw_pre = roll_raw_d100()
            p_stat = str(preroll_check.get("stat") or "综合").strip() or "综合"
            p_dc = int(preroll_check.get("dc") or DEFAULT_DC)
            p_act = str(preroll_check.get("action") or (user_input.strip()[:24] if user_input else "自由行动")).strip()
            is_wc = bool(session.get("scenario_id") or ("世界卡" in (char.get("tags") or [])))
            p_bonus = extract_stat_bonus(
                head.get("state") or {},
                p_stat,
                player_profile=session.get("player_profile"),
                is_world_card=is_wc,
            )
            check_result = roll_check(
                action=p_act,
                stat_name=p_stat,
                stat_bonus=p_bonus,
                difficulty=p_dc,
                raw_roll=raw_pre,
            )

        # Apply SillyTavern regex_scripts (respect disabled, AI-output placement=2, and /pattern/flags).
        preset = self.get_preset(session.get("preset_id") or "galgame_sweet")
        reply_clean = assistant_reply
        if len(reply_clean) <= _MAX_REGEX_TEXT_LEN:
            all_regex_rules = list(char.get("regex_scripts") or []) + list((preset.get("regex_scripts") or []) if isinstance(preset, dict) else [])
            for rule in all_regex_rules:
                if not isinstance(rule, dict) or rule.get("disabled"):
                    continue
                placement = rule.get("placement")
                if isinstance(placement, list) and placement and 2 not in placement and "2" not in placement:
                    continue
                raw_pat = rule.get("findRegex") or rule.get("pattern")
                repl = rule.get("replaceString", rule.get("replace", ""))
                if not raw_pat or len(str(raw_pat)) > _MAX_REGEX_PATTERN_LEN:
                    continue
                pat_str = str(raw_pat)
                re_flags = 0
                global_replace = True
                m_slash = re.match(r"^/(.*)/([gimsuy]*)$", pat_str, flags=re.DOTALL)
                if m_slash:
                    pat_str = m_slash.group(1)
                    fl = m_slash.group(2)
                    if "i" in fl:
                        re_flags |= re.IGNORECASE
                    if "m" in fl:
                        re_flags |= re.MULTILINE
                    if "s" in fl:
                        re_flags |= re.DOTALL
                    global_replace = "g" in fl
                try:
                    reply_clean = re.sub(pat_str, str(repl), reply_clean, count=0 if global_replace else 1, flags=re_flags)
                except (re.error, TypeError):
                    pass

        # Reuse precomputed prep when supplied (avoids redundant disk/lore/BM25 work in API stream path)
        if prep is None:
            prep = self.prepare_turn(
                user_input,
                session_id=session["id"],
                conv_id=conv_id,
                freeze_probability=True,
            )
        swipe_parent_node = (
            session["nodes"].get(head.get("parent"))
            if (as_swipe and head.get("role") == "assistant" and head.get("parent"))
            else None
        )
        base_state_node = swipe_parent_node if isinstance(swipe_parent_node, dict) else head
        prev_state = copy.deepcopy(base_state_node.get("state") or {})
        new_state = copy.deepcopy(prev_state)
        affection_delta = 0

        if state_patch:
            for k, v in state_patch.items():
                if k == "affection_delta":
                    raw_cur = new_state.get("affection", 50)
                    if isinstance(raw_cur, dict):
                        continue
                    try:
                        affection_delta = int(v)
                        cur_aff = int(raw_cur)
                        new_state["affection"] = max(-100, min(100, cur_aff + affection_delta))
                    except (TypeError, ValueError):
                        pass
                elif k == "affection":
                    if isinstance(v, dict):
                        cur_map = dict(new_state["affection"]) if isinstance(new_state.get("affection"), dict) else {}
                        for ak, av in v.items():
                            try:
                                cur_map[str(ak)] = max(-100, min(100, int(av)))
                            except (TypeError, ValueError):
                                pass
                        new_state["affection"] = cur_map
                    else:
                        raw_cur = new_state.get("affection", 50)
                        try:
                            new_val = max(-100, min(100, int(v)))
                            affection_delta = (new_val - int(raw_cur)) if not isinstance(raw_cur, dict) else 0
                            new_state["affection"] = new_val
                        except (TypeError, ValueError):
                            pass
                elif k == "inventory_add":
                    inv = list(new_state.get("inventory", []))
                    items = v if isinstance(v, list) else [v]
                    for it in items:
                        if it not in inv:
                            inv.append(it)
                    new_state["inventory"] = inv
                elif k == "inventory_remove":
                    inv = list(new_state.get("inventory", []))
                    items = v if isinstance(v, list) else [v]
                    new_state["inventory"] = [x for x in inv if x not in items]
                elif k == "custom" and isinstance(v, dict):
                    custom = dict(new_state.get("custom", {}))
                    custom.update(v)
                    new_state["custom"] = custom
                else:
                    new_state[k] = v

        target_fact_node_id = head["id"] if (as_swipe and head["role"] == "assistant") else f"n_{uuid.uuid4().hex[:8]}"
        target_fact_floor = head["floor"] if (as_swipe and head["role"] == "assistant") else (head["floor"] + 2)

        # On Swipe, snapshot the outgoing active swipe's memory first, then rewind entities/facts to parent baseline
        # so an earlier rejected swipe never leaks newly discovered NPCs/affection/facts into the new swipe.
        prev_swipe_memory_snap: dict[str, Any] | None = None
        if as_swipe and head["role"] == "assistant":
            prev_swipe_memory_snap = {
                "entities": copy.deepcopy(self._normalize_entities_map(session.get("entities"))),
                "memory_summary": str(session.get("memory_summary") or ""),
                "key_facts": copy.deepcopy(session.get("key_facts") or []),
                "player_profile": copy.deepcopy(self.ensure_player_profile(session)),
                "timed_effects": copy.deepcopy(head.get("timed_effects") or {}),
            }
            if isinstance(swipe_parent_node, dict):
                self._restore_codex_from_node(session, swipe_parent_node)
                # Strip facts that originated solely from the replaced floor
                head_id_str = str(head.get("id") or "")
                head_fl = int(head.get("floor", 0))
                kept_base_facts = []
                for f in (session.get("key_facts") or []):
                    nf = normalize_fact(f)
                    if nf.get("node_id") == head_id_str or int(nf.get("floor", 0)) >= head_fl:
                        continue
                    kept_base_facts.append(nf)
                session["key_facts"] = kept_base_facts

        mem_cfg = self.get_memory_settings(session)
        if summary_update is not None and str(summary_update).strip() and mem_cfg["auto_summary_on_act_end"]:
            session["memory_summary"] = merge_summary_safely(
                session.get("memory_summary", ""),
                str(summary_update),
            )
            session["summary_stale"] = False

        if facts_add and mem_cfg["auto_facts_on_act_end"]:
            cur_facts = [normalize_fact(f) for f in (session.get("key_facts") or [])]
            new_norm = [
                normalize_fact(raw_f, default_floor=target_fact_floor, default_node_id=target_fact_node_id)
                for raw_f in facts_add
            ]
            kept_facts, evicted_facts = prune_key_facts_with_evicted(
                cur_facts + new_norm, max_total=int(mem_cfg["key_facts_retention_limit"])
            )
            session["key_facts"] = kept_facts
            if evicted_facts:
                try:
                    from .worldline import add_character_memoirs

                    memoirs = build_memoirs_from_evicted_facts(evicted_facts, entities=session.get("entities"))
                    if memoirs:
                        add_character_memoirs(
                            self,
                            session["id"],
                            str(session.get("active_branch") or "main"),
                            memoirs,
                        )
                except Exception:
                    pass

        all_entities_to_upsert = list(entities_upsert or [])
        for spec in npcs_spec or []:
            if spec and spec.strip():
                parsed_npc = self.parse_npc_spec(spec)
                if parsed_npc.get("name"):
                    all_entities_to_upsert.append(parsed_npc)
        for cspec in companions_spec or []:
            if cspec and cspec.strip():
                parsed_comp = self.parse_companion_spec(cspec)
                if parsed_comp.get("name"):
                    all_entities_to_upsert.append(parsed_comp)
        for mspec in marry_spec or []:
            if mspec and mspec.strip():
                mparts = [p.strip() for p in mspec.split("|")]
                mname = mparts[0]
                mnote = mparts[1] if len(mparts) > 1 and mparts[1] else "与主角正式缔结誓约，结为伴侣"
                if mname:
                    all_entities_to_upsert.append(
                        {
                            "name": mname,
                            "kind": "NPC",
                            "tier": "companion",
                            "attitude": "挚爱伴侣",
                            "affection": 95,
                            "relations": {"bond": "配偶 / 伴侣", "married": True, "to_player": mnote, "others": []},
                            "events": [f"💍 {mnote}"],
                            "auto_discovered": True,
                        }
                    )
        for chspec in children_spec or []:
            if chspec and chspec.strip():
                parsed_child = self.parse_child_spec(chspec)
                if parsed_child.get("name"):
                    all_entities_to_upsert.append(parsed_child)

        newly_discovered_npcs: list[str] = []
        promoted_companions: list[str] = []
        married_partners: list[str] = []
        born_children: list[str] = []
        updated_entity_ids: set[str] = set()
        if all_entities_to_upsert:
            ents = self._normalize_entities_map(session.get("entities"))
            target_floor = target_fact_floor
            for item in all_entities_to_upsert:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                rec, flags = merge_entity_record(ents, item, target_floor=target_floor)
                if rec.get("id"):
                    updated_entity_ids.add(str(rec["id"]))
                if rec.get("kind") == "NPC":
                    if flags["newly_born"]:
                        born_children.append(rec["name"])
                    elif flags["newly_married"]:
                        married_partners.append(rec["name"])
                    elif flags["promoted_companion"]:
                        promoted_companions.append(rec["name"])
                    elif flags["is_new"]:
                        newly_discovered_npcs.append(rec["name"])
            self._enrich_entities_from_cards(ents)
            session["entities"] = ents

        # Auto-remove dead / permanently departed NPCs from Codex (supports exact ID, name, or alias)
        removed_npcs: list[str] = []
        if remove_npcs:
            ents = self._normalize_entities_map(session.get("entities"))
            for raw_rm in remove_npcs:
                target_name = str(raw_rm or "").strip()
                if not target_name:
                    continue
                if target_name in ents:
                    removed_npcs.append(ents[target_name].get("name") or target_name)
                    ents.pop(target_name, None)
                    continue
                matched_id = find_existing_entity_key(ents, name=target_name)
                if matched_id and matched_id in ents:
                    removed_npcs.append(ents[matched_id].get("name") or matched_id)
                    ents.pop(matched_id, None)
            session["entities"] = ents

        # Per-character affection updates (-100..100):
        # "角色名:+5" / "角色名:-3" (relative delta), "角色名:80" or "角色名=-40" or "角色名:=-40" (absolute value)
        affection_changes: list[dict[str, Any]] = []
        aff_only_names: list[str] = []
        if char_aff_spec:
            ents = self._normalize_entities_map(session.get("entities"))
            target_floor = target_fact_floor
            for raw_ca in char_aff_spec:
                s = raw_ca.strip()
                if not s:
                    continue
                m = re.match(r"^(.+?)\s*([:：]?=|[:：])\s*([+-]?\d+)$", s)
                if not m:
                    continue
                cname, sep, val_str = m.group(1).strip(), m.group(2), m.group(3).strip()
                is_abs = ("=" in sep) or (not val_str.startswith(("+", "-")))
                matched_id = find_existing_entity_key(ents, name=cname)
                if matched_id is None:
                    init_a = max(-100, min(100, int(val_str))) if is_abs else 0
                    rec, _ = merge_entity_record(ents, {"name": cname, "tier": "character", "affection": init_a}, target_floor=target_floor)
                    matched_id = rec["id"]
                    newly_discovered_npcs.append(rec["name"])
                ent_t = ents[matched_id]
                cur_a = int(ent_t.get("affection", 0))
                if is_abs:
                    new_a = max(-100, min(100, int(val_str)))
                else:
                    new_a = max(-100, min(100, cur_a + int(val_str)))
                actual_delta = new_a - cur_a
                ent_t["affection"] = new_a
                ent_t["last_floor"] = target_floor
                affection_changes.append({"name": ent_t["name"], "affection": new_a, "delta": actual_delta})
                if str(matched_id) not in updated_entity_ids and ent_t["name"] not in aff_only_names:
                    aff_only_names.append(ent_t["name"])
            session["entities"] = ents

        # Update player profile abilities / basic info uniformly via codex_parser
        p_prof = self.ensure_player_profile(session)
        merge_player_updates(p_prof, player_info=player_info, player_abilities=player_abilities)
        # Auto-sync numeric skill levels from state.custom (e.g. "绘画38 / 唱歌45 / 书法55") into matching player abilities
        custom_now = new_state.get("custom") or {}
        if isinstance(custom_now, dict) and p_prof.get("abilities"):
            ab_by_name = {a.get("name"): a for a in p_prof["abilities"] if isinstance(a, dict) and a.get("name")}
            for cv in custom_now.values():
                for tok in re.split(r"[/／,，、]", str(cv or "")):
                    m_sk = re.match(r"^\s*([\u4e00-\u9fffA-Za-z]+?)\s*(?:Lv\.?)?(\d+)\s*$", tok.strip())
                    if m_sk and m_sk.group(1) in ab_by_name:
                        ab_by_name[m_sk.group(1)]["level"] = f"Lv.{m_sk.group(2)}"

        # Advance live Scenario Spine (acts & world clock)
        sc = session.get("scenario")
        scenario_progress = None
        act_clear_snapshot: dict[str, Any] | None = None
        if isinstance(sc, dict):
            acts = sc.get("acts") or []
            cleared_act: dict[str, Any] | None = None
            if act_done:
                for a in acts:
                    if a.get("id") == act_done:
                        if a.get("status") != "done":
                            cleared_act = a
                        a["status"] = "done"
                if not any(a.get("status") == "active" for a in acts):
                    for a in acts:
                        if a.get("status") == "pending":
                            a["status"] = "active"
                            break
            elif act_next:
                advanced = False
                for idx, a in enumerate(acts):
                    if a.get("status") == "active":
                        a["status"] = "done"
                        cleared_act = a
                        if idx + 1 < len(acts):
                            acts[idx + 1]["status"] = "active"
                        advanced = True
                        break
                if not advanced:
                    for a in acts:
                        if a.get("status") == "pending":
                            a["status"] = "active"
                            break
            if clock_delta is not None and isinstance(sc.get("clock"), dict):
                clk = sc["clock"]
                mx = int(clk.get("max", 100))
                cur = int(clk.get("current", 0))
                clk["current"] = max(0, min(mx, cur + int(clock_delta)))
                if clk.get("label"):
                    custom_map = dict(new_state.get("custom") or {})
                    custom_map[clk["label"]] = f"{clk['current']}{clk.get('unit', '')}"
                    new_state["custom"] = custom_map
            cur_act = next((a for a in acts if a.get("status") == "active"), None)
            extend_warning = ""
            # Lazy-extend direct-read / workshop-prefetch / online-bridge novel acts when advancing
            # to the 2nd-to-last or last act, OR whenever all current acts have just been cleared.
            src_novel_ref = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
            if (
                (bool(sc.get("direct_read_mode")) or bool(sc.get("workshop_prefetch_enabled")) or src_novel_ref.startswith("rdr_"))
                and src_novel_ref
                and acts
                and (sc.get("has_more_acts", True) or cur_act is None)
            ):
                active_idx = next((i for i, a in enumerate(acts) if a.get("status") == "active"), len(acts) - 1)
                if cur_act is None or active_idx >= max(0, len(acts) - 2):
                    try:
                        from .direct_read import extend_direct_read_acts

                        # Never perform blocking online HTTP fetch while holding `_store_lock()`.
                        ext_res = extend_direct_read_acts(
                            self,
                            sc,
                            src_novel_ref,
                            batch_size=40,
                            fetch_online=False,
                        )
                        if isinstance(ext_res, list) and ext_res:
                            acts = sc.get("acts") or acts
                            if cur_act is None:
                                cur_act = next((a for a in acts if a.get("status") == "active"), None)
                                if cur_act is None:
                                    for a in acts:
                                        if a.get("status") == "pending":
                                            a["status"] = "active"
                                            cur_act = a
                                            break
                        else:
                            if sc.get("last_extend_error"):
                                extend_warning = str(sc.get("last_extend_error") or "").strip()
                            if (
                                _pending_online_extend is not None
                                and src_novel_ref.startswith("rdr_")
                                and bool(sc.get("has_more_acts", False))
                            ):
                                _pending_online_extend.update(
                                    {
                                        "session_id": session["id"],
                                        "novel_id": src_novel_ref,
                                        "after_chapter": int(sc.get("sliced_until_chapter") or 0),
                                        "batch_size": 40,
                                        "allow_free_fallback": bool(sc.get("allow_free_continue", True)),
                                        "free_goal": (
                                            f"承接近期剧情进展：{str(summary_update).strip()[:140]}"
                                            if summary_update and str(summary_update).strip()
                                            else (
                                                f"承接「{cleared_act.get('title')}」收束后的局势，按当前蝴蝶效应自由演进。"
                                                if cleared_act and cleared_act.get("title")
                                                else ""
                                            )
                                        ),
                                        "free_hints": str(chapter_note or "").strip()[:120],
                                        "location": str(new_state.get("location") or "").strip(),
                                        "time": str(new_state.get("time") or "").strip(),
                                    }
                                )
                    except Exception as exc:
                        extend_warning = f"自动续幕异常：{exc}"
                        sc["last_extend_error"] = extend_warning
                        _logger.warning(
                            "Auto-extend direct_read acts failed for scenario=%s novel=%s: %s",
                            sc.get("id") or session.get("scenario_id"),
                            src_novel_ref,
                            exc,
                        )
            # If all existing acts are done and the story continues advancing (just cleared last act,
            # or user/director keeps playing after completion), automatically create & activate an AI free-continue act.
            if (
                cur_act is None
                and acts
                and all(a.get("status") == "done" for a in acts)
                and not (_pending_online_extend and _pending_online_extend.get("novel_id"))
            ):
                allow_auto_free = bool(sc.get("allow_free_continue", True))
                if allow_auto_free and (cleared_act is not None or bool(act_next) or bool(act_done) or bool(str(assistant_reply or "").strip())):
                    try:
                        from .direct_read import append_free_continue_act

                        free_goal = ""
                        if summary_update and str(summary_update).strip():
                            free_goal = f"承接近期剧情进展：{str(summary_update).strip()[:140]}"
                        elif cleared_act and cleared_act.get("title"):
                            free_goal = f"承接「{cleared_act.get('title')}」收束后的局势，按当前蝴蝶效应自由演进。"
                        free_act = append_free_continue_act(
                            self,
                            sc,
                            goal=free_goal,
                            hints=str(chapter_note or "").strip()[:120],
                            location=str(new_state.get("location") or "").strip(),
                            time=str(new_state.get("time") or "").strip(),
                            activate=True,
                        )
                        acts = sc.get("acts") or acts
                        cur_act = free_act
                    except Exception as exc:
                        _logger.warning("Auto-append AI free-continue act failed: %s", exc)
                        if not extend_warning:
                            extend_warning = f"自动自由续幕失败：{exc}"
                            sc["last_extend_error"] = extend_warning
            if cleared_act is not None and cur_act is not None:
                next_idx = next((i for i, a in enumerate(acts) if a is cur_act), -1)
                if next_idx >= 0:
                    try:
                        from .direct_read import commit_pending_act_if_ready

                        commit_pending_act_if_ready(self, session, next_idx)
                    except Exception:
                        pass
            if cur_act:
                custom_map = dict(new_state.get("custom") or {})
                custom_map["当前章节"] = cur_act.get("title", "")
                new_state["custom"] = custom_map
            if cleared_act is not None:
                consolidated_info = None
                try:
                    from .direct_read import consolidate_cleared_act_to_lore

                    consolidated_info = consolidate_cleared_act_to_lore(
                        self,
                        session,
                        cleared_act,
                        summary_update=str(summary_update or ""),
                        facts_added=[str(x) for x in (facts_add or []) if x],
                        discovered_npcs=list(newly_discovered_npcs),
                        floor=head["floor"] if as_swipe else (head["floor"] + 2),
                    )
                except Exception:
                    consolidated_info = None
                try:
                    self.maybe_trigger_worldline_diff_check(
                        session["id"],
                        branch_id=str(session.get("active_branch") or "main"),
                        current_floor=int(head["floor"] if as_swipe else (head["floor"] + 2)),
                        act_cleared=True,
                    )
                except Exception:
                    pass
                act_clear_snapshot = {
                    "cleared_id": str(cleared_act.get("id") or ""),
                    "cleared_title": str(cleared_act.get("title") or "阶段章节"),
                    "cleared_goal": str(cleared_act.get("goal") or ""),
                    "next_id": str(cur_act.get("id") or "") if cur_act else "",
                    "next_title": str(cur_act.get("title") or "") if cur_act else "全章完结",
                    "done_count": sum(1 for a in acts if a.get("status") == "done"),
                    "total_acts": len(acts),
                    "scenario_name": str(sc.get("name") or ""),
                    "all_done": cur_act is None,
                    "next_micro_distilled": bool(cur_act.get("micro_distilled")) if cur_act else True,
                    "direct_read_mode": bool(sc.get("direct_read_mode")),
                    "floor": head["floor"] if as_swipe else (head["floor"] + 2),
                    "consolidated": consolidated_info,
                }
            scenario_progress = {
                "active_act": cur_act["title"] if cur_act else "全章完结",
                "clock": sc.get("clock"),
                "act_clear": act_clear_snapshot,
                "extend_warning": extend_warning,
            }

        if chapter_note:
            chapters = list(session.get("chapters") or [])
            chapters.append(
                {
                    "floor": head["floor"] + 2,
                    "note": chapter_note.strip(),
                    "recorded_at": now_iso(),
                }
            )
            session["chapters"] = chapters[-25:]

        triggered_names: list[str] = []
        _seen_lore_names: set[str] = set()
        for _e in (prep.get("triggered_lore") or []):
            _cname = str(_e.get("comment") or "").strip() if isinstance(_e, dict) else ""
            if _cname and _cname not in _seen_lore_names:
                _seen_lore_names.add(_cname)
                triggered_names.append(_cname)
        for _e in (prep.get("static_lore") or []):
            _cname = str(_e.get("comment") or "").strip() if isinstance(_e, dict) else ""
            if _cname and _cname not in _seen_lore_names:
                _seen_lore_names.add(_cname)
                triggered_names.append(_cname)
        recalled_floors = [f"F{m['floor']}" for m in prep.get("recalled_memories", [])]

        fresh_keys = [e["entry_key"] for e in prep.get("fresh_lore", [])]
        seen_dirs = {
            str(d.get("id") or ""): str(d.get("updated_at") or "")
            for d in prep.get("active_directives", [])
            if d.get("id")
        }

        if bool(session.get("dice_enabled", False)):
            if not isinstance(session.get("next_raw_d100"), int) or not (1 <= session["next_raw_d100"] <= 100):
                session["next_raw_d100"] = roll_raw_d100()
        else:
            session.pop("next_raw_d100", None)

        clean_usage: dict[str, Any] | None = None
        if isinstance(usage, dict):
            pt_u = int(usage.get("prompt_tokens") or 0)
            if pt_u > 0:
                ct_u = max(0, int(usage.get("cached_tokens") or 0))
                mt_u = max(0, int(usage.get("miss_tokens") if usage.get("miss_tokens") is not None else (pt_u - ct_u)))
                clean_usage = {
                    "prompt_tokens": pt_u,
                    "cached_tokens": ct_u,
                    "miss_tokens": mt_u,
                    "hit_rate": min(100, round(ct_u * 100 / pt_u)),
                }
                ot_u = int(usage.get("completion_tokens") or 0)
                if ot_u > 0:
                    clean_usage["completion_tokens"] = ot_u
                rt_u = int(usage.get("reasoning_tokens") or 0)
                if rt_u > 0:
                    clean_usage["reasoning_tokens"] = rt_u
                if usage.get("model"):
                    clean_usage["model"] = str(usage["model"])

        if as_swipe and head["role"] == "assistant":
            # Add an alternate swipe on the current assistant floor (preserving per-swipe choices, states, memory, api_content & usage)
            gen_token = uuid.uuid4().hex[:12]
            prev_len = len(head.get("swipes") or [])
            prev_active = int(head.get("active_swipe", 0))
            sw_choices = list(head.get("swipe_choices") or [])
            sw_states = list(head.get("swipe_states") or [])
            sw_api = list(head.get("swipe_api_contents") or [])
            sw_usages = list(head.get("swipe_usages") or [])
            sw_mems = list(head.get("swipe_memory_snapshots") or [])
            sw_tokens = list(head.get("swipe_generation_tokens") or [])
            sw_ext_statuses = list(head.get("swipe_extract_statuses") or [])
            while len(sw_choices) < prev_len:
                sw_choices.append(list(head.get("choices") or []))
            while len(sw_states) < prev_len:
                sw_states.append(copy.deepcopy(head.get("state") or {}))
            while len(sw_api) < prev_len:
                sw_api.append(str(head.get("api_content") or "") if len(sw_api) == prev_active else "")
            while len(sw_usages) < prev_len:
                sw_usages.append(copy.deepcopy(head.get("usage")) if len(sw_usages) == prev_active else None)
            while len(sw_mems) < prev_len:
                sw_mems.append(copy.deepcopy(prev_swipe_memory_snap) if (len(sw_mems) == prev_active and prev_swipe_memory_snap) else None)
            while len(sw_tokens) < prev_len:
                sw_tokens.append(str(head.get("generation_token") or "") if len(sw_tokens) == prev_active else "")
            while len(sw_ext_statuses) < prev_len:
                sw_ext_statuses.append(str(head.get("extract_status") or "") if len(sw_ext_statuses) == prev_active else "")
            if prev_swipe_memory_snap is not None and 0 <= prev_active < len(sw_mems) and sw_mems[prev_active] is None:
                sw_mems[prev_active] = copy.deepcopy(prev_swipe_memory_snap)

            new_choices = [str(c).strip() for c in (choices or []) if str(c).strip()]
            new_mem_snap = {
                "entities": copy.deepcopy(self._normalize_entities_map(session.get("entities"))),
                "memory_summary": str(session.get("memory_summary") or ""),
                "key_facts": copy.deepcopy(session.get("key_facts") or []),
                "player_profile": copy.deepcopy(self.ensure_player_profile(session)),
                "timed_effects": copy.deepcopy(prep["pending_timed_effects"]),
            }
            head["swipes"].append(reply_clean)
            sw_choices.append(new_choices)
            sw_states.append(copy.deepcopy(new_state))
            sw_api.append(str(assistant_api_content) if assistant_api_content else "")
            sw_usages.append(copy.deepcopy(clean_usage))
            sw_mems.append(new_mem_snap)
            sw_tokens.append(gen_token)
            sw_ext_statuses.append("")
            head["swipe_choices"] = sw_choices
            head["swipe_states"] = sw_states
            head["swipe_api_contents"] = sw_api
            head["swipe_usages"] = sw_usages
            head["swipe_memory_snapshots"] = sw_mems
            head["swipe_generation_tokens"] = sw_tokens
            head["swipe_extract_statuses"] = sw_ext_statuses
            head["generation_token"] = gen_token
            head.pop("extract_status", None)
            head.pop("extract_error", None)
            head["active_swipe"] = len(head["swipes"]) - 1
            if assistant_api_content:
                head["api_content"] = str(assistant_api_content)
            else:
                head.pop("api_content", None)
            if clean_usage:
                head["usage"] = clean_usage
            else:
                head.pop("usage", None)
            head["state"] = new_state
            head["timed_effects"] = prep["pending_timed_effects"]
            head["choices"] = new_choices
            if node_title:
                head["title"] = node_title
            if triggered_names:
                head["triggered_lore"] = triggered_names
            if check_result is not None:
                head["check_result"] = check_result
            if act_clear_snapshot is not None:
                head["act_clear"] = act_clear_snapshot
            head["timestamp"] = now_iso()
            parent_node = session["nodes"].get(head.get("parent")) if head.get("parent") else None
            if user_api_content and isinstance(parent_node, dict) and parent_node.get("role") == "user":
                parent_node["api_content"] = str(user_api_content)
            self._attach_codex_snapshot(session, head, parent_node)
            self.save_session(session)
            turns_in_conv = self.bump_conv_turns(
                conv_id,
                injected_lore_keys=fresh_keys,
                seen_directives=seen_dirs,
            )
            c_hint = self._should_hint_compact(turns_in_conv, head["floor"])
            out_sw: dict[str, Any] = {
                "session_id": session["id"],
                "node_id": head["id"],
                "branch": branch,
                "floor": head["floor"],
                "turns_in_conv": turns_in_conv,
                "compact_hint": c_hint,
                "dice_enabled": bool(session.get("dice_enabled", False)),
                "next_raw_d100": session.get("next_raw_d100"),
                "check_result": check_result,
                "swipe_idx": head["active_swipe"],
                "swipe_index": head["active_swipe"],
                "swipe_count": len(head["swipes"]),
                "generation_token": gen_token,
                "state": new_state,
                "affection_delta": affection_delta,
                "triggered_lore": triggered_names,
            }
            if c_hint:
                out_sw["compact_tip"] = (
                    f"当前对话已累计 {turns_in_conv or head['floor'] // 2} 轮，请在回复末尾附一行轻提示建议用户使用 /compact 省流（本地引擎保记忆）。"
                )
            return out_sw

        # Append user node then assistant node
        u_id = f"n_{uuid.uuid4().hex[:8]}"
        a_id = target_fact_node_id
        u_floor = head["floor"] + 1
        a_floor = head["floor"] + 2

        u_node: dict[str, Any] = {
            "id": u_id,
            "parent": head_id,
            "floor": u_floor,
            "role": "user",
            "title": (user_input.strip()[:16] + ("…" if len(user_input.strip()) > 16 else "")),
            "swipes": [user_input],
            "active_swipe": 0,
            "check_result": check_result,
            "state": prev_state,
            "timed_effects": head.get("timed_effects") or {},
            "triggered_lore": [],
            "timestamp": now_iso(),
        }
        if user_api_content:
            u_node["api_content"] = str(user_api_content)
        session["nodes"][u_id] = u_node
        auto_title = node_title or (
            f"{check_result['emoji']}{check_result['label']} · {new_state.get('mood', '推进')}"
            if check_result
            else f"{new_state.get('location', '剧情')[:8]} · {new_state.get('mood', '')}".strip(" ·")
        )
        gen_token = uuid.uuid4().hex[:12]
        a_node = {
            "id": a_id,
            "parent": u_id,
            "floor": a_floor,
            "role": "assistant",
            "title": auto_title,
            "swipes": [reply_clean],
            "active_swipe": 0,
            "generation_token": gen_token,
            "swipe_generation_tokens": [gen_token],
            "summary_only": bool(summary_only),
            "choices": [str(c).strip() for c in (choices or []) if str(c).strip()],
            "check_result": check_result,
            "discovered_npcs": newly_discovered_npcs,
            "removed_npcs": removed_npcs,
            "act_clear": act_clear_snapshot,
            "promoted_companions": promoted_companions,
            "married_partners": married_partners,
            "born_children": born_children,
            "affection_changes": affection_changes,
            "state": new_state,
            "timed_effects": prep["pending_timed_effects"],
            "triggered_lore": triggered_names,
            "timestamp": now_iso(),
        }
        if assistant_api_content:
            a_node["api_content"] = str(assistant_api_content)
            a_node["swipe_api_contents"] = [str(assistant_api_content)]
        if clean_usage:
            a_node["usage"] = clean_usage
            a_node["swipe_usages"] = [clean_usage]
        self._attach_codex_snapshot(session, a_node, head)
        session["nodes"][a_id] = a_node
        session["branches"][branch] = a_id
        self.save_session(session)
        if act_clear_snapshot is not None and isinstance(session.get("scenario"), dict):
            _sc_pf = session["scenario"]
            if _sc_pf.get("direct_read_mode") and (_sc_pf.get("source_novel_id") or _sc_pf.get("source_novel")):
                try:
                    from .direct_read import trigger_act_prefetch

                    trigger_act_prefetch(self, session["id"])
                except Exception:
                    pass
        turns_in_conv = self.bump_conv_turns(
            conv_id,
            injected_lore_keys=fresh_keys,
            seen_directives=seen_dirs,
        )

        c_hint = self._should_hint_compact(turns_in_conv, a_floor)
        out_res: dict[str, Any] = {
            "session_id": session["id"],
            "node_id": a_id,
            "branch": branch,
            "floor": a_floor,
            "turns_in_conv": turns_in_conv,
            "compact_hint": c_hint,
            "dice_enabled": bool(session.get("dice_enabled", False)),
            "next_raw_d100": session.get("next_raw_d100"),
            "check_result": check_result,
            "swipe_idx": 0,
            "swipe_index": 0,
            "swipe_count": 1,
            "generation_token": gen_token,
            "state": new_state,
            "affection_delta": affection_delta,
            "triggered_lore": triggered_names,
            "recalled_floors": recalled_floors,
            "triggered_entities": [e["name"] for e in prep.get("triggered_entities", [])],
            "newly_discovered_npcs": newly_discovered_npcs,
            "removed_npcs": removed_npcs,
            "promoted_companions": promoted_companions,
            "married_partners": married_partners,
            "born_children": born_children,
            "affection_changes": affection_changes,
            "scenario_progress": scenario_progress,
        }
        if c_hint:
            out_res["compact_tip"] = (
                f"当前对话已累计 {turns_in_conv or a_floor // 2} 轮，请在回复末尾附一行轻提示建议用户使用 /compact 省流（本地引擎保记忆）。"
            )
        if out_res["dice_enabled"] and check_result is None:
            dry_turns = self._turns_since_last_dice(session, branch)
            if dry_turns >= 4:
                out_res["dice_tip"] = (
                    f"🎲 已连续 {dry_turns} 轮未触发检定（当前预掷点数 next_raw_d100={out_res['next_raw_d100']}）。"
                    "下轮遇到关键说服、试探套话、才艺/专业发挥或场面博弈时，请果断在 turn-commit 加 "
                    "--use-preroll --roll-action \"...\" --roll-stat \"...\" --roll-dc 45 一步核销；"
                    "严禁因点数偏低而找借口跳过检定（低点翻车与代价成功同样精彩）！"
                )
        if aff_only_names:
            ents_now = session.get("entities") or {}
            missing_meta = []
            for nm in aff_only_names:
                e_chk = ents_now.get(find_existing_entity_key(ents_now, name=nm) or "")
                if not e_chk:
                    continue
                miss_flds = []
                if not e_chk.get("race"):
                    miss_flds.append("背景=")
                if not (e_chk.get("combat") or {}).get("power"):
                    miss_flds.append("评级=")
                if not (e_chk.get("combat") or {}).get("skills"):
                    miss_flds.append("技能=")
                if miss_flds:
                    missing_meta.append(f"{nm}({'/'.join(miss_flds)})")
            extra_m = f"（其中 {'、'.join(missing_meta)} 仍为空，若剧情已揭晓请一并补齐）" if missing_meta else ""
            out_res["codex_tip"] = (
                f"本轮仅更新了 {'、'.join(aff_only_names)} 的好感数值，下轮涉及关键互动时请顺手加 --npc / --companion 刷新其 动向= 与 事件={extra_m}。"
            )
        return out_res

    def _turns_since_last_dice(self, session: dict[str, Any], branch: str, max_scan: int = 24) -> int:
        """Count consecutive assistant turns on `branch` since the last recorded dice check."""
        nodes = session.get("nodes") or {}
        cur = (session.get("branches") or {}).get(branch)
        dry = 0
        steps = 0
        while cur and cur in nodes and steps < max_scan * 3:
            node = nodes[cur]
            if node.get("role") == "assistant" and (node.get("floor") or 0) > 0:
                if node.get("check_result"):
                    break
                dry += 1
                if dry >= max_scan:
                    break
            cur = node.get("parent")
            steps += 1
        return dry

    def update_player_profile(
        self,
        patch: dict[str, Any],
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            prof = self.ensure_player_profile(session)
            if isinstance(patch.get("basic"), dict):
                prof["basic"].update(patch["basic"])
            if isinstance(patch.get("abilities"), list):
                prof["abilities"] = patch["abilities"]
            if isinstance(patch.get("item_notes"), dict):
                prof["item_notes"].update(patch["item_notes"])
            if isinstance(patch.get("inventory"), list):
                head = self.current_head(session)
                head.setdefault("state", {})["inventory"] = [str(x).strip() for x in patch["inventory"] if str(x).strip()]
            session["player_profile"] = prof
            self.save_session(session)
            return prof

    def set_entity_tier(
        self,
        entity_id: str,
        tier: str,
        bond: str | None = None,
        to_player: str | None = None,
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            ents = session.get("entities") or {}
            if entity_id not in ents:
                raise ValueError(f"Entity not found: {entity_id}")
            ent = ents[entity_id]
            ent["tier"] = tier if tier in ("character", "companion", "offspring") else "character"
            ent["manual_tier_lock"] = (ent["tier"] == "character")
            rel = dict(ent.get("relations") or {})
            if bond is not None:
                rel["bond"] = bond
            elif ent["tier"] == "companion" and not rel.get("bond"):
                rel["bond"] = "信赖伙伴"
            if to_player is not None:
                rel["to_player"] = to_player
            ent["relations"] = rel
            ent.setdefault("combat", {"class": ent.get("role") or "待探明", "power": "未知", "skills": "待观察", "condition": "良好"})
            ent.setdefault("events", [])
            ent.setdefault("items", [])
            self.save_session(session)
            return ent

    def marry_companion(
        self,
        entity_id: str,
        vow: str = "与主角正式缔结誓约，结为伴侣",
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            ents = session.get("entities") or {}
            if entity_id not in ents:
                raise ValueError(f"Entity not found: {entity_id}")
            ent = ents[entity_id]
            ent["tier"] = "companion"
            ent["attitude"] = "挚爱伴侣"
            ent["affection"] = max(95, int(ent.get("affection", 95)))
            rel = dict(ent.get("relations") or {})
            rel["bond"] = "配偶 / 伴侣"
            rel["married"] = True
            if vow:
                rel["to_player"] = vow
            ent["relations"] = rel
            evs = list(ent.get("events") or [])
            tag_ev = f"F{head['floor']} · 💍 {vow}"
            if tag_ev not in evs:
                evs.append(tag_ev)
            ent["events"] = evs[-30:]
            self.save_session(session)
            return ent

    def promote_entity_to_character(
        self,
        entity_id: str,
        add_to_cast: bool = True,
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        """Promote an auto-discovered NPC entity into a permanent SillyTavern Character Card."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            ents = session.get("entities") or {}
            if entity_id not in ents:
                raise ValueError(f"Entity not found: {entity_id}")
            ent = ents[entity_id]
            card_id = slugify(f"npc_{ent['name']}")
            sc_name = (session.get("scenario") or {}).get("name") or session["id"]
            card = normalize_character_card(
                {
                    "name": ent["name"],
                    "personality": ent.get("attitude") or "在剧情中自然邂逅的角色",
                    "description": f"身份/阵营：{ent.get('role') or '未知'}\n外貌与印象：{ent.get('summary') or '暂无'}\n最新动向：{ent.get('status') or '无'}",
                    "scenario": f"出自剧本《{sc_name}》第 F{ent.get('first_floor', 0)} 楼。",
                    "first_mes": f"*{ent['name']}朝你投来一道审视的目光。*「又见面了，{{{{user}}}}。」",
                    "tags": ["剧情收录", sc_name[:12], ent.get("kind") or "NPC"],
                },
                card_id=card_id,
            )
            self._write_json(safe_id_path(self.chars_dir, card["id"], ".json"), card)
            ent["promoted_card_id"] = card["id"]
            # Carry over custom entity avatar to the newly promoted character card
            av_key = str(ent.get("avatar_key") or "").strip()
            if av_key:
                try:
                    src_av = safe_id_path(self.avatars_dir, av_key, ".png")
                    if src_av.exists() and src_av.is_file():
                        dst_av = safe_id_path(self.avatars_dir, card["id"], ".png")
                        dst_av.write_bytes(src_av.read_bytes())
                except Exception:
                    pass
            self.save_session(session)
            if add_to_cast:
                self.add_cast_member(card["id"], session_id=session["id"])
            return card

    def upsert_entity(self, entity: dict[str, Any], session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            ents = dict(session.get("entities") or {})
            raw_name = str(entity.get("name") or "").strip()
            existing_key = find_existing_entity_key(ents, name=raw_name, explicit_id=entity.get("id"))
            eid = existing_key or slugify(str(entity.get("id") or raw_name))
            prev_e = ents.get(eid, {})
            aliases = entity.get("aliases") or []
            if isinstance(aliases, str):
                aliases = [a.strip() for a in aliases.split(",") if a.strip()]
            merged_aliases = list(dict.fromkeys((prev_e.get("aliases") or []) + aliases))
            prev_combat = dict(prev_e.get("combat") or {})
            in_combat = entity.get("combat") if isinstance(entity.get("combat"), dict) else {}
            combat = {
                "class": str(in_combat.get("class") if "class" in in_combat else prev_combat.get("class") or entity.get("role") or "待探明").strip(),
                "power": str(in_combat.get("power") if "power" in in_combat else prev_combat.get("power") or "未知").strip(),
                "skills": str(in_combat.get("skills") if "skills" in in_combat else prev_combat.get("skills") or "待观察").strip(),
                "condition": str(in_combat.get("condition") if "condition" in in_combat else prev_combat.get("condition") or "良好").strip(),
            }
            prev_rel = dict(prev_e.get("relations") or {})
            in_rel = entity.get("relations") if isinstance(entity.get("relations"), dict) else {}
            relations = {
                "bond": str(in_rel.get("bond") if "bond" in in_rel else prev_rel.get("bond") or "初识").strip(),
                "married": bool(in_rel.get("married", prev_rel.get("married", False))),
                "to_player": str(in_rel.get("to_player") if "to_player" in in_rel else prev_rel.get("to_player") or "").strip(),
                "others": list(in_rel["others"]) if isinstance(in_rel.get("others"), list) else list(prev_rel.get("others") or []),
            }
            events = list(entity["events"]) if isinstance(entity.get("events"), list) else list(prev_e.get("events") or [])
            items = list(entity["items"]) if isinstance(entity.get("items"), list) else list(prev_e.get("items") or [])
            record = {
                "id": eid,
                "name": str(entity["name"]).strip(),
                "kind": str(entity.get("kind") or prev_e.get("kind") or "NPC"),
                "tier": str(entity.get("tier") or prev_e.get("tier") or "character"),
                "role": str(entity.get("role") if "role" in entity else prev_e.get("role") or "").strip(),
                "race": str(entity.get("race") if "race" in entity else prev_e.get("race") or "未知").strip(),
                "parent_name": str(entity.get("parent_name") if "parent_name" in entity else prev_e.get("parent_name") or "").strip(),
                "age_stage": str(entity.get("age_stage") if "age_stage" in entity else prev_e.get("age_stage") or "").strip(),
                "talent": str(entity.get("talent") if "talent" in entity else prev_e.get("talent") or "").strip(),
                "affection": max(
                    -100,
                    min(
                        100,
                        int(entity["affection"])
                        if entity.get("affection") is not None
                        else (
                            int(prev_e["affection"])
                            if prev_e.get("affection") is not None
                            else infer_initial_affection(
                                attitude=str(entity.get("attitude") or ""),
                                bond=str(in_rel.get("bond") or ""),
                                tier=str(entity.get("tier") or "character"),
                            )
                        ),
                    ),
                ),
                "aliases": merged_aliases,
                "summary": str(entity.get("summary") if "summary" in entity else prev_e.get("summary") or "").strip(),
                "attitude": str(entity.get("attitude") or prev_e.get("attitude") or "中立").strip(),
                "status": str(entity.get("status") if "status" in entity else prev_e.get("status") or "").strip(),
                "combat": combat,
                "events": events,
                "relations": relations,
                "items": items,
                "custom_sections": (
                    normalize_custom_sections_values(entity.get("custom_sections"))
                    if "custom_sections" in entity
                    else normalize_custom_sections_values(prev_e.get("custom_sections"))
                ),
                "auto_discovered": bool(entity.get("auto_discovered", prev_e.get("auto_discovered", False))),
                "promoted_card_id": prev_e.get("promoted_card_id"),
                "avatar_key": entity.get("avatar_key") or prev_e.get("avatar_key"),
                "manual_tier_lock": bool(entity.get("manual_tier_lock", prev_e.get("manual_tier_lock", False))),
                "first_floor": prev_e.get("first_floor", head["floor"]),
                "last_floor": head["floor"],
            }
            ents[eid] = record
            session["entities"] = ents
            head.pop("codex_ref", None)
            head["codex_snapshot"] = self._make_codex_snapshot(session)
            self.save_session(session)
            return record

    def delete_entity(self, entity_id: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Remove an entity from the active session's Codex (and refresh head snapshot)."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            ents = dict(session.get("entities") or {})
            target_key = entity_id if entity_id in ents else find_existing_entity_key(ents, name=entity_id)
            if not target_key or target_key not in ents:
                raise ValueError(f"Entity not found: {entity_id}")
            removed_name = ents[target_key].get("name") or target_key
            ents.pop(target_key, None)
            session["entities"] = ents
            head = self.current_head(session)
            head.pop("codex_ref", None)
            head["codex_snapshot"] = self._make_codex_snapshot(session)
            self.save_session(session)
            return {"removed_id": target_key, "removed_name": removed_name}

    def delete_tree_node(self, node_id: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Delete a World Tree node and all its descendants; safely re-anchor affected branches to parent."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            nodes = session.get("nodes") or {}
            if node_id not in nodes:
                raise ValueError(f"World Tree node not found: {node_id}")
            target = nodes[node_id]
            parent_id = target.get("parent")
            if not parent_id or parent_id not in nodes:
                raise ValueError("序幕根节点 (F0) 不可删除；如需重新开始请新建会话或删除整个存档。")

            # Collect target + all descendants
            to_delete: set[str] = {node_id}
            changed = True
            while changed:
                changed = False
                for nid, nobj in nodes.items():
                    if nid not in to_delete and nobj.get("parent") in to_delete:
                        to_delete.add(nid)
                        changed = True

            # Preserve codex snapshots for any surviving node whose codex_ref pointed into deleted subtree
            for nid, nobj in nodes.items():
                if nid not in to_delete and nobj.get("codex_ref") in to_delete:
                    _, resolved = self._resolve_node_codex_snapshot(session, nobj)
                    if isinstance(resolved, dict):
                        nobj["codex_snapshot"] = copy.deepcopy(resolved)
                        nobj.pop("codex_ref", None)

            for nid in to_delete:
                nodes.pop(nid, None)

            # Re-anchor any branch whose head was inside the deleted subtree to parent_id
            for bname, hid in list((session.get("branches") or {}).items()):
                if hid in to_delete:
                    session["branches"][bname] = parent_id

            # Remove any SL save slots whose target node was deleted so load_slot can never corrupt the session
            removed_saves: list[str] = []
            for sname, sobj in list((session.get("saves") or {}).items()):
                if isinstance(sobj, dict) and sobj.get("node_id") in to_delete:
                    session["saves"].pop(sname, None)
                    removed_saves.append(sname)

            head = self.current_head(session)
            self._restore_codex_from_node(session, head)
            self._sync_timeline_memory(session, head)
            self.save_session(session)
            return {
                "deleted_count": len(to_delete),
                "removed_saves": removed_saves,
                "branch": session["active_branch"],
                "head_id": head["id"],
                "floor": head["floor"],
            }

    def search_memory(self, query: str, session_id: str | None = None, conv_id: str | None = None, top_k: int = 5) -> list[dict[str, Any]]:
        session = self.get_session(session_id=session_id, conv_id=conv_id)
        char = self.get_character(session["character_id"])
        persona = self.get_persona(session["persona_id"])
        chain = self.get_branch_chain(session)
        hits = recall_older_floors(
            chain=chain,
            query_text=query,
            exclude_recent=0,
            top_k=top_k,
            min_score=1.0,
            entities=session.get("entities") or {},
            raw_facts=session.get("key_facts") or [],
        )
        for h in hits:
            h["speaker"] = char["name"] if h["role"] == "assistant" else persona["name"]
        return hits

    # ---- SL Save / Load / Rewind / Branch / Swipe ----

    def _make_codex_snapshot(self, session: dict[str, Any]) -> dict[str, Any]:
        sc = session.get("scenario")
        sc_progress: dict[str, Any] | None = None
        if isinstance(sc, dict):
            sc_progress = {
                "id": sc.get("id"),
                "act_status": [
                    {"id": a.get("id"), "status": a.get("status")}
                    for a in (sc.get("acts") or [])
                    if isinstance(a, dict)
                ],
                "clock_current": (
                    (sc.get("clock") or {}).get("current")
                    if isinstance(sc.get("clock"), dict)
                    else None
                ),
                "extra_acts": [
                    copy.deepcopy(a)
                    for a in (sc.get("acts") or [])
                    if isinstance(a, dict) and a.get("_dynamic")
                ],
            }
        return {
            "entities": copy.deepcopy(session.get("entities") or {}),
            "player_profile": copy.deepcopy(self.ensure_player_profile(session)),
            "scenario_progress": sc_progress,
            "memory_summary": str(session.get("memory_summary") or ""),
        }

    @staticmethod
    def _resolve_node_codex_snapshot(
        session: dict[str, Any], node: dict[str, Any] | None
    ) -> tuple[str | None, dict[str, Any] | None]:
        """Resolve a node's effective Codex snapshot (supports CoW `codex_ref` & user-node parent fallback)."""
        nodes = session.get("nodes") or {}
        cur = node
        visited: set[str] = set()
        while isinstance(cur, dict):
            nid = str(cur.get("id") or "")
            if nid in visited:
                break
            visited.add(nid)
            snap = cur.get("codex_snapshot")
            if isinstance(snap, dict):
                return nid, snap
            ref_id = cur.get("codex_ref")
            if ref_id and ref_id in nodes:
                cur = nodes[ref_id]
                continue
            # User nodes don't store snapshots; inherit from immediate parent assistant node
            if cur.get("role") == "user" and cur.get("parent") in nodes:
                cur = nodes[cur["parent"]]
                continue
            break
        return None, None

    def _attach_codex_snapshot(
        self,
        session: dict[str, Any],
        node: dict[str, Any],
        prev_node: dict[str, Any] | None,
    ) -> None:
        """Copy-on-Write Codex snapshot: store lightweight `codex_ref` if unchanged vs ancestor."""
        snap = self._make_codex_snapshot(session)
        ref_id, prev_snap = self._resolve_node_codex_snapshot(session, prev_node)
        if prev_snap is not None and ref_id and prev_snap == snap:
            node.pop("codex_snapshot", None)
            node["codex_ref"] = ref_id
        else:
            node.pop("codex_ref", None)
            node["codex_snapshot"] = snap

    def _restore_codex_from_node(self, session: dict[str, Any], target_node: dict[str, Any]) -> None:
        """Keep Codex (entities/player/scenario) strictly synchronized with the chosen World Tree node."""
        _, snap = self._resolve_node_codex_snapshot(session, target_node)
        if isinstance(snap, dict):
            if isinstance(snap.get("entities"), dict):
                prev_ents = session.get("entities") or {}
                restored_ents = copy.deepcopy(snap["entities"])
                for eid, ent in restored_ents.items():
                    if isinstance(ent, dict) and not ent.get("avatar_key"):
                        prev_av = (prev_ents.get(eid) or {}).get("avatar_key") if isinstance(prev_ents.get(eid), dict) else None
                        if prev_av:
                            ent["avatar_key"] = prev_av
                session["entities"] = restored_ents
            if isinstance(snap.get("player_profile"), dict):
                session["player_profile"] = copy.deepcopy(snap["player_profile"])
            if snap.get("scenario") is not None:
                session["scenario"] = copy.deepcopy(snap["scenario"])
            elif isinstance(snap.get("scenario_progress"), dict):
                sp = snap["scenario_progress"]
                sp_id = str(sp.get("id") or "").strip()
                sc = session.get("scenario")
                if not isinstance(sc, dict) and sp_id:
                    try:
                        sc = copy.deepcopy(self.get_scenario(sp_id))
                        session["scenario"] = sc
                        session["scenario_id"] = sp_id
                    except Exception:
                        sc = None
                if isinstance(sc, dict):
                    sc_id = str(sc.get("id") or "").strip()
                    if not sp_id or not sc_id or sp_id == sc_id:
                        status_list = [a for a in (sp.get("act_status") or []) if isinstance(a, dict)]
                        status_by_id = {
                            str(a.get("id")): a.get("status")
                            for a in status_list
                            if a.get("id") is not None
                        }
                        base_acts = [
                            a for a in (sc.get("acts") or [])
                            if isinstance(a, dict) and not a.get("_dynamic")
                        ]
                        extra_acts = [
                            copy.deepcopy(a) for a in (sp.get("extra_acts") or [])
                            if isinstance(a, dict)
                        ]
                        restored_acts = base_acts + extra_acts
                        for idx, act in enumerate(restored_acts):
                            aid = act.get("id")
                            if aid is not None and str(aid) in status_by_id:
                                act["status"] = status_by_id[str(aid)]
                            elif idx < len(status_list) and status_list[idx].get("status") is not None:
                                act["status"] = status_list[idx]["status"]
                        sc["acts"] = restored_acts
                        if sp.get("clock_current") is not None and isinstance(sc.get("clock"), dict):
                            sc["clock"]["current"] = sp["clock_current"]
            return
        # Legacy fallback for older nodes created before per-node codex snapshots:
        # prune entities & events from floors strictly after target_node['floor']
        t_floor = int(target_node.get("floor", 0))
        cleaned_ents: dict[str, Any] = {}
        for eid, ent in (session.get("entities") or {}).items():
            ff = int(ent.get("first_floor", 0))
            if ff > t_floor:
                continue
            ent_copy = copy.deepcopy(ent)
            kept_evs = []
            for ev in ent_copy.get("events") or []:
                m = re.match(r"^F(\d+)\b", str(ev).strip())
                if m and int(m.group(1)) > t_floor:
                    continue
                kept_evs.append(ev)
            ent_copy["events"] = kept_evs
            cleaned_ents[eid] = ent_copy
        session["entities"] = cleaned_ents

    def _find_node_at_floor(self, session: dict[str, Any], floor: int) -> dict[str, Any]:
        chain = self.get_branch_chain(session)
        for node in chain:
            if node["floor"] == floor:
                return node
        raise ValueError(f"Floor {floor} not found in branch '{session['active_branch']}'")

    def _sync_timeline_memory(
        self,
        session: dict[str, Any],
        target_node: dict[str, Any],
        *,
        prev_floor: int | None = None,
        branch_changed: bool = False,
        preserve_summary: bool = False,
    ) -> None:
        """Quarantine future/off-branch facts and sync/clear memory_summary cleanly on rewind or branch switch."""
        target_floor = int(target_node.get("floor", 0))
        chain = self.get_branch_chain(session)
        mem_cfg = self.get_memory_settings(session)
        kept, quarantined = quarantine_facts_for_timeline(
            session.get("key_facts") or [],
            session.get("quarantined_facts") or [],
            chain,
            target_floor=target_floor,
            max_total=int(mem_cfg["key_facts_retention_limit"]),
        )
        session["key_facts"] = kept
        session["quarantined_facts"] = quarantined

        last_auto = int(session.get("last_auto_summary_floor", -1))
        rewound = (prev_floor is not None and target_floor < prev_floor) or (last_auto > target_floor)
        if not preserve_summary:
            _, snap = self._resolve_node_codex_snapshot(session, target_node)
            if isinstance(snap, dict) and "memory_summary" in snap:
                session["memory_summary"] = str(snap.get("memory_summary") or "")
                session["summary_stale"] = bool(rewound and not session["memory_summary"].strip())
            elif rewound or branch_changed:
                # Legacy save without memory_summary snapshot: clear to prevent future plot spoilers
                session["memory_summary"] = ""
                session["summary_stale"] = True

        if last_auto > target_floor:
            session["last_auto_summary_floor"] = max(-1, target_floor)
            if not preserve_summary and not str(session.get("memory_summary") or "").strip():
                session["summary_stale"] = True
        session.pop("auto_summary_failures", None)

    def rewind(self, floor: int, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            prev_floor = int((self.current_head(session) or {}).get("floor", 0))
            target = self._find_node_at_floor(session, floor)
            session["branches"][session["active_branch"]] = target["id"]
            self._restore_codex_from_node(session, target)
            self._sync_timeline_memory(session, target, prev_floor=prev_floor)
            self.save_session(session)
            return {
                "branch": session["active_branch"],
                "floor": target["floor"],
                "state": target["state"],
                "quarantined_count": len(session.get("quarantined_facts") or []),
            }

    def create_branch(self, branch_name: str, from_floor: int | None = None, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            bname = slugify(branch_name)
            if bname in session["branches"]:
                raise ValueError(f"Branch already exists: {bname}")
            prev_floor = int((self.current_head(session) or {}).get("floor", 0))
            target = (
                self._find_node_at_floor(session, from_floor)
                if from_floor is not None
                else self.current_head(session)
            )
            old_branch = str(session.get("active_branch") or "main")
            session["branches"][bname] = target["id"]
            session["active_branch"] = bname
            self._restore_codex_from_node(session, target)
            self._sync_timeline_memory(session, target, prev_floor=prev_floor, branch_changed=(bname != old_branch))
            self.save_session(session)
            try:
                from .worldline import copy_branch_worldline

                copy_branch_worldline(
                    self,
                    session["id"],
                    old_branch,
                    bname,
                    max_floor=target.get("floor"),
                )
            except Exception:
                pass
            return {"branch": bname, "floor": target["floor"], "state": target["state"]}

    def checkout_branch(self, branch_name: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if branch_name not in session["branches"]:
                raise ValueError(f"Unknown branch: {branch_name}. Available: {list(session['branches'])}")
            prev_branch = str(session.get("active_branch") or "main")
            prev_floor = int((self.current_head(session) or {}).get("floor", 0))
            session["active_branch"] = branch_name
            head = self.current_head(session)
            self._restore_codex_from_node(session, head)
            self._sync_timeline_memory(session, head, prev_floor=prev_floor, branch_changed=(branch_name != prev_branch))
            self.save_session(session)
            return {"branch": branch_name, "floor": head["floor"], "state": head["state"]}

    def save_slot(self, slot_name: str, note: str = "", session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            slot = {
                "slot": slot_name,
                "note": note,
                "branch": session["active_branch"],
                "node_id": head["id"],
                "floor": head["floor"],
                "memory_summary": session.get("memory_summary", ""),
                "key_facts": copy.deepcopy(session.get("key_facts") or []),
                "quarantined_facts": copy.deepcopy(session.get("quarantined_facts") or []),
                "author_note": session.get("author_note", ""),
                "state": copy.deepcopy(head.get("state") or {}),
                "entities": copy.deepcopy(self._normalize_entities_map(session.get("entities"))),
                "player_profile": copy.deepcopy(self.ensure_player_profile(session)),
                "scenario": copy.deepcopy(session.get("scenario")),
                "saved_at": now_iso(),
            }
            session["saves"][slot_name] = slot
            self.save_session(session)
            return slot

    def load_slot(self, slot_name: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if slot_name not in session["saves"]:
                raise ValueError(f"Save slot not found: {slot_name}. Available: {list(session['saves'])}")
            slot = session["saves"][slot_name]
            target_nid = slot.get("node_id")
            if not target_nid or target_nid not in (session.get("nodes") or {}):
                raise ValueError(f"存档槽「{slot_name}」指向的楼层节点已被删除，无法读取（建议清理该旧存档槽）。")
            session["active_branch"] = slot["branch"]
            session["branches"][slot["branch"]] = target_nid
            session["memory_summary"] = slot.get("memory_summary", "")
            session["author_note"] = slot.get("author_note", "")
            if "key_facts" in slot and isinstance(slot["key_facts"], list):
                session["key_facts"] = copy.deepcopy(slot["key_facts"])
            if "quarantined_facts" in slot and isinstance(slot["quarantined_facts"], list):
                session["quarantined_facts"] = copy.deepcopy(slot["quarantined_facts"])
            if "entities" in slot and isinstance(slot["entities"], (dict, list)):
                session["entities"] = copy.deepcopy(self._normalize_entities_map(slot["entities"]))
            if "player_profile" in slot and isinstance(slot["player_profile"], dict):
                session["player_profile"] = copy.deepcopy(slot["player_profile"])
            if "scenario" in slot and slot["scenario"] is not None:
                session["scenario"] = copy.deepcopy(slot["scenario"])
            target_node = session["nodes"][target_nid]
            self._sync_timeline_memory(session, target_node, preserve_summary=True)
            self.save_session(session)
            return slot

    def select_swipe(self, index: int, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            swipes = head.get("swipes") or []
            if index < 0 or index >= len(swipes):
                raise ValueError(f"Swipe index {index} out of range (0..{len(swipes)-1})")
            head["active_swipe"] = index
            sw_choices = head.get("swipe_choices")
            if isinstance(sw_choices, list) and index < len(sw_choices):
                head["choices"] = list(sw_choices[index] or [])
            sw_states = head.get("swipe_states")
            if isinstance(sw_states, list) and index < len(sw_states) and isinstance(sw_states[index], dict):
                head["state"] = copy.deepcopy(sw_states[index])
            sw_api = head.get("swipe_api_contents")
            if isinstance(sw_api, list) and index < len(sw_api) and sw_api[index]:
                head["api_content"] = str(sw_api[index])
            else:
                head.pop("api_content", None)
            sw_usages = head.get("swipe_usages")
            if isinstance(sw_usages, list) and index < len(sw_usages) and isinstance(sw_usages[index], dict):
                head["usage"] = copy.deepcopy(sw_usages[index])
            elif isinstance(sw_usages, list):
                head.pop("usage", None)
            sw_mems = head.get("swipe_memory_snapshots")
            if isinstance(sw_mems, list) and index < len(sw_mems) and isinstance(sw_mems[index], dict):
                ms = sw_mems[index]
                if isinstance(ms.get("entities"), (dict, list)):
                    session["entities"] = copy.deepcopy(self._normalize_entities_map(ms["entities"]))
                if "memory_summary" in ms:
                    session["memory_summary"] = str(ms.get("memory_summary") or "")
                if isinstance(ms.get("key_facts"), list):
                    session["key_facts"] = copy.deepcopy(ms["key_facts"])
                if isinstance(ms.get("player_profile"), dict):
                    session["player_profile"] = copy.deepcopy(ms["player_profile"])
                if isinstance(ms.get("timed_effects"), dict):
                    head["timed_effects"] = copy.deepcopy(ms["timed_effects"])
            sw_tokens = head.get("swipe_generation_tokens")
            if isinstance(sw_tokens, list) and index < len(sw_tokens) and sw_tokens[index]:
                head["generation_token"] = str(sw_tokens[index])
            sw_ext = head.get("swipe_extract_statuses")
            if isinstance(sw_ext, list) and index < len(sw_ext):
                if sw_ext[index]:
                    head["extract_status"] = str(sw_ext[index])
                else:
                    head.pop("extract_status", None)
            self.save_session(session)
            return {"floor": head["floor"], "active_swipe": index, "content": swipes[index]}

    def _record_role_usage_unlocked(
        self,
        session: dict[str, Any],
        role: str,
        usage: dict[str, Any] | None,
        *,
        profile_id: str = "",
        model: str = "",
        node_id: str | None = None,
        swipe_idx: int | None = None,
    ) -> dict[str, Any]:
        role_key = str(role or "writer").strip().lower()
        if role_key not in ("director", "writer", "extractor", "copilot"):
            role_key = "writer"
        u = usage if isinstance(usage, dict) else {}
        pt = max(0, int(u.get("prompt_tokens") or 0))
        ct = max(0, int(u.get("cached_tokens") or 0))
        ot = max(0, int(u.get("completion_tokens") or 0))
        rt = max(0, int(u.get("reasoning_tokens") or 0))
        calls = max(1, int(u.get("calls") or 1)) if (u or profile_id or model) else 0
        eff_model = str(model or u.get("model") or "").strip()
        eff_pid = str(profile_id or "").strip()

        totals = session.setdefault("role_usage_totals", {})
        if not isinstance(totals, dict):
            totals = {}
            session["role_usage_totals"] = totals
        bucket = totals.get(role_key)
        if not isinstance(bucket, dict):
            bucket = {
                "prompt_tokens": 0,
                "cached_tokens": 0,
                "completion_tokens": 0,
                "reasoning_tokens": 0,
                "calls": 0,
                "model": "",
                "profile_id": "",
            }
            totals[role_key] = bucket
        bucket["prompt_tokens"] = int(bucket.get("prompt_tokens") or 0) + pt
        bucket["cached_tokens"] = int(bucket.get("cached_tokens") or 0) + ct
        bucket["completion_tokens"] = int(bucket.get("completion_tokens") or 0) + ot
        bucket["reasoning_tokens"] = int(bucket.get("reasoning_tokens") or 0) + rt
        bucket["calls"] = int(bucket.get("calls") or 0) + calls
        if eff_model:
            bucket["model"] = eff_model
        if eff_pid:
            bucket["profile_id"] = eff_pid

        if node_id:
            node = (session.get("nodes") or {}).get(node_id)
            if isinstance(node, dict):
                node_ru = node.setdefault("role_usages", {})
                if not isinstance(node_ru, dict):
                    node_ru = {}
                    node["role_usages"] = node_ru
                nb = node_ru.get(role_key)
                if not isinstance(nb, dict):
                    nb = {
                        "prompt_tokens": 0,
                        "cached_tokens": 0,
                        "completion_tokens": 0,
                        "reasoning_tokens": 0,
                        "calls": 0,
                        "model": "",
                        "profile_id": "",
                    }
                    node_ru[role_key] = nb
                nb["prompt_tokens"] = int(nb.get("prompt_tokens") or 0) + pt
                nb["cached_tokens"] = int(nb.get("cached_tokens") or 0) + ct
                nb["completion_tokens"] = int(nb.get("completion_tokens") or 0) + ot
                nb["reasoning_tokens"] = int(nb.get("reasoning_tokens") or 0) + rt
                nb["calls"] = int(nb.get("calls") or 0) + calls
                if eff_model:
                    nb["model"] = eff_model
                if eff_pid:
                    nb["profile_id"] = eff_pid
                if swipe_idx is not None:
                    nb["swipe_idx"] = int(swipe_idx)
        return copy.deepcopy(bucket)

    def record_role_usage(
        self,
        session_id: str,
        role: str,
        usage: dict[str, Any],
        *,
        profile_id: str = "",
        model: str = "",
        node_id: str | None = None,
        swipe_idx: int | None = None,
    ) -> dict[str, Any]:
        """Accumulate per-role token & call usage onto session['role_usage_totals'] and optional node['role_usages']."""
        with self._store_lock():
            session = self.get_session(session_id=session_id)
            bucket = self._record_role_usage_unlocked(
                session,
                role,
                usage,
                profile_id=profile_id,
                model=model,
                node_id=node_id,
                swipe_idx=swipe_idx,
            )
            self.save_session(session)
            return bucket

    def mark_node_extract_status(
        self,
        session_id: str,
        *,
        expected_node_id: str,
        expected_swipe_idx: int,
        expected_generation_token: str,
        status: str,
        error: str = "",
    ) -> bool:
        """Update extraction status on a specific node swipe only if generation_token matches."""
        with self._store_lock():
            session = self.get_session(session_id=session_id)
            node = (session.get("nodes") or {}).get(expected_node_id)
            if not isinstance(node, dict):
                return False
            swipes = node.get("swipes") or []
            idx = int(expected_swipe_idx)
            if idx < 0 or idx >= len(swipes):
                return False
            sw_tokens = node.get("swipe_generation_tokens") or []
            slot_token = (
                str(sw_tokens[idx])
                if idx < len(sw_tokens)
                else (str(node.get("generation_token") or "") if idx == int(node.get("active_swipe", 0)) else "")
            )
            if not expected_generation_token or slot_token != str(expected_generation_token):
                return False
            sw_ext = list(node.get("swipe_extract_statuses") or [])
            while len(sw_ext) < len(swipes):
                sw_ext.append("")
            sw_ext[idx] = str(status or "").strip()
            node["swipe_extract_statuses"] = sw_ext
            if int(node.get("active_swipe", 0)) == idx:
                node["extract_status"] = str(status or "").strip()
                if error:
                    node["extract_error"] = str(error)[:400]
                else:
                    node.pop("extract_error", None)
            self.save_session(session)
            return True

    def apply_extracted_turn_meta(
        self,
        session_id: str,
        *,
        expected_branch: str,
        expected_node_id: str,
        expected_swipe_idx: int,
        expected_generation_token: str,
        meta: dict[str, Any],
        usage: dict[str, Any] | None = None,
        extractor_profile_id: str = "",
        extractor_model: str = "",
    ) -> dict[str, Any]:
        """Atomically apply asynchronously extracted turn meta only if branch/node/swipe/token all match."""
        with self._store_lock():
            session = self.get_session(session_id=session_id)
            cur_branch = session.get("active_branch")
            if cur_branch != expected_branch:
                _logger.info(
                    "Discard stale extractor meta: branch changed (%s != %s) session=%s",
                    cur_branch,
                    expected_branch,
                    session_id,
                )
                return {"applied": False, "stale": True, "reason": "branch_changed"}
            cur_head_id = (session.get("branches") or {}).get(expected_branch)
            if cur_head_id != expected_node_id:
                _logger.info(
                    "Discard stale extractor meta: head node changed (%s != %s) session=%s",
                    cur_head_id,
                    expected_node_id,
                    session_id,
                )
                return {"applied": False, "stale": True, "reason": "head_node_changed"}
            node = (session.get("nodes") or {}).get(expected_node_id)
            if not isinstance(node, dict):
                return {"applied": False, "stale": True, "reason": "node_missing"}
            idx = int(expected_swipe_idx)
            if int(node.get("active_swipe", 0)) != idx:
                _logger.info(
                    "Discard stale extractor meta: active_swipe changed (%s != %s) node=%s",
                    node.get("active_swipe"),
                    idx,
                    expected_node_id,
                )
                return {"applied": False, "stale": True, "reason": "active_swipe_changed"}
            sw_tokens = node.get("swipe_generation_tokens") or []
            slot_token = (
                str(sw_tokens[idx])
                if 0 <= idx < len(sw_tokens)
                else str(node.get("generation_token") or "")
            )
            if not expected_generation_token or slot_token != str(expected_generation_token):
                _logger.info(
                    "Discard stale extractor meta: generation_token mismatch node=%s swipe=%s",
                    expected_node_id,
                    idx,
                )
                return {"applied": False, "stale": True, "reason": "generation_token_mismatch"}

            m = meta if isinstance(meta, dict) else {}

            def _as_str_list(val: Any) -> list[str]:
                if isinstance(val, list):
                    return [str(x).strip() for x in val if str(x).strip()]
                return []

            new_state = copy.deepcopy(node.get("state") or {})
            for sk in ("mood", "location", "time", "weather", "outfit", "inner_thought"):
                if m.get(sk) not in (None, ""):
                    new_state[sk] = str(m[sk]).strip()
            if m.get("affection_delta") not in (None, "", 0):
                raw_cur = new_state.get("affection", 50)
                if not isinstance(raw_cur, dict):
                    try:
                        new_state["affection"] = max(-100, min(100, int(raw_cur) + int(m["affection_delta"])))
                    except (TypeError, ValueError):
                        pass
            if isinstance(m.get("custom"), dict) and m["custom"]:
                custom = dict(new_state.get("custom") or {})
                for ck, cv in m["custom"].items():
                    if str(ck).strip():
                        custom[str(ck).strip()] = str(cv).strip()
                new_state["custom"] = custom
            if m.get("inventory_add"):
                inv = list(new_state.get("inventory") or [])
                items = m["inventory_add"] if isinstance(m["inventory_add"], list) else [m["inventory_add"]]
                for it in items:
                    it_s = str(it).strip()
                    if it_s and it_s not in inv:
                        inv.append(it_s)
                new_state["inventory"] = inv
            if m.get("inventory_remove"):
                inv = list(new_state.get("inventory") or [])
                items = m["inventory_remove"] if isinstance(m["inventory_remove"], list) else [m["inventory_remove"]]
                rm_set = {str(it).strip() for it in items if str(it).strip()}
                new_state["inventory"] = [x for x in inv if str(x).strip() not in rm_set]

            title_val = str(m.get("title") or "").strip()
            if title_val:
                node["title"] = title_val

            choices_list = _as_str_list(m.get("choices"))
            if choices_list:
                node["choices"] = choices_list

            mem_cfg = self.get_memory_settings(session)
            summary_val = str(m.get("summary") or "").strip()
            if summary_val and mem_cfg["auto_summary_on_act_end"]:
                session["memory_summary"] = merge_summary_safely(session.get("memory_summary", ""), summary_val)
                session["summary_stale"] = False

            custom_sec_map = m.get("entity_custom_sections")
            if isinstance(custom_sec_map, dict) and custom_sec_map:
                ents_mut = dict(session.get("entities") or {})
                active_tpl = resolve_active_codex_template(self.root, session.get("id"))
                changed_cs = False
                for ent_name, sec_updates in custom_sec_map.items():
                    if not isinstance(sec_updates, dict):
                        continue
                    ekey = find_existing_entity_key(ents_mut, name=str(ent_name))
                    if ekey and ekey in ents_mut:
                        rec_cs = dict(ents_mut[ekey])
                        rec_cs["custom_sections"] = merge_custom_sections_values(
                            rec_cs.get("custom_sections"),
                            sec_updates,
                            template=active_tpl,
                        )
                        ents_mut[ekey] = rec_cs
                        changed_cs = True
                if changed_cs:
                    session["entities"] = ents_mut

            target_floor = int(node.get("floor", 0))
            facts_list = _as_str_list(m.get("facts"))
            if facts_list and mem_cfg["auto_facts_on_act_end"]:
                cur_facts = [normalize_fact(f) for f in (session.get("key_facts") or [])]
                new_norm = [
                    normalize_fact(raw_f, default_floor=target_floor, default_node_id=expected_node_id)
                    for raw_f in facts_list
                ]
                kept_facts, evicted_facts = prune_key_facts_with_evicted(
                    cur_facts + new_norm, max_total=int(mem_cfg["key_facts_retention_limit"])
                )
                session["key_facts"] = kept_facts
                if evicted_facts:
                    try:
                        from .worldline import add_character_memoirs

                        memoirs = build_memoirs_from_evicted_facts(evicted_facts, entities=session.get("entities"))
                        if memoirs:
                            add_character_memoirs(
                                self,
                                session["id"],
                                str(session.get("active_branch") or "main"),
                                memoirs,
                            )
                    except Exception:
                        pass

            all_entities_to_upsert: list[dict[str, Any]] = []
            for spec in _as_str_list(m.get("npcs")):
                parsed_npc = self.parse_npc_spec(spec)
                if parsed_npc.get("name"):
                    all_entities_to_upsert.append(parsed_npc)
            for cspec in _as_str_list(m.get("companions")):
                parsed_comp = self.parse_companion_spec(cspec)
                if parsed_comp.get("name"):
                    all_entities_to_upsert.append(parsed_comp)
            for mspec in _as_str_list(m.get("marry")):
                mparts = [p.strip() for p in mspec.split("|")]
                mname = mparts[0]
                mnote = mparts[1] if len(mparts) > 1 and mparts[1] else "与主角正式缔结誓约，结为伴侣"
                if mname:
                    all_entities_to_upsert.append(
                        {
                            "name": mname,
                            "kind": "NPC",
                            "tier": "companion",
                            "attitude": "挚爱伴侣",
                            "affection": 95,
                            "relations": {"bond": "配偶 / 伴侣", "married": True, "to_player": mnote, "others": []},
                            "events": [f"💍 {mnote}"],
                            "auto_discovered": True,
                        }
                    )
            for chspec in _as_str_list(m.get("children")):
                parsed_child = self.parse_child_spec(chspec)
                if parsed_child.get("name"):
                    all_entities_to_upsert.append(parsed_child)

            newly_discovered_npcs: list[str] = list(node.get("discovered_npcs") or [])
            promoted_companions: list[str] = list(node.get("promoted_companions") or [])
            married_partners: list[str] = list(node.get("married_partners") or [])
            born_children: list[str] = list(node.get("born_children") or [])
            if all_entities_to_upsert:
                ents = self._normalize_entities_map(session.get("entities"))
                for item in all_entities_to_upsert:
                    rec, flags = merge_entity_record(ents, item, target_floor=target_floor)
                    if rec.get("kind") == "NPC":
                        if flags["newly_born"] and rec["name"] not in born_children:
                            born_children.append(rec["name"])
                        elif flags["newly_married"] and rec["name"] not in married_partners:
                            married_partners.append(rec["name"])
                        elif flags["promoted_companion"] and rec["name"] not in promoted_companions:
                            promoted_companions.append(rec["name"])
                        elif flags["is_new"] and rec["name"] not in newly_discovered_npcs:
                            newly_discovered_npcs.append(rec["name"])
                self._enrich_entities_from_cards(ents)
                session["entities"] = ents

            removed_npcs: list[str] = list(node.get("removed_npcs") or [])
            rm_list = _as_str_list(m.get("remove_npcs"))
            if rm_list:
                ents = self._normalize_entities_map(session.get("entities"))
                for target_name in rm_list:
                    if target_name in ents:
                        nm = ents[target_name].get("name") or target_name
                        if nm not in removed_npcs:
                            removed_npcs.append(nm)
                        ents.pop(target_name, None)
                        continue
                    matched_id = find_existing_entity_key(ents, name=target_name)
                    if matched_id and matched_id in ents:
                        nm = ents[matched_id].get("name") or matched_id
                        if nm not in removed_npcs:
                            removed_npcs.append(nm)
                        ents.pop(matched_id, None)
                session["entities"] = ents

            affection_changes: list[dict[str, Any]] = list(node.get("affection_changes") or [])
            char_aff_list = _as_str_list(m.get("char_aff"))
            if char_aff_list:
                ents = self._normalize_entities_map(session.get("entities"))
                for raw_ca in char_aff_list:
                    mm = re.match(r"^(.+?)\s*([:：]?=|[:：])\s*([+-]?\d+)$", raw_ca)
                    if not mm:
                        continue
                    cname, sep, val_str = mm.group(1).strip(), mm.group(2), mm.group(3).strip()
                    is_abs = ("=" in sep) or (not val_str.startswith(("+", "-")))
                    matched_id = find_existing_entity_key(ents, name=cname)
                    if matched_id is None:
                        init_a = max(-100, min(100, int(val_str))) if is_abs else 0
                        rec, _ = merge_entity_record(ents, {"name": cname, "tier": "character", "affection": init_a}, target_floor=target_floor)
                        matched_id = rec["id"]
                        if rec["name"] not in newly_discovered_npcs:
                            newly_discovered_npcs.append(rec["name"])
                    ent_t = ents[matched_id]
                    cur_a = int(ent_t.get("affection", 0))
                    new_a = max(-100, min(100, int(val_str))) if is_abs else max(-100, min(100, cur_a + int(val_str)))
                    ent_t["affection"] = new_a
                    ent_t["last_floor"] = target_floor
                    affection_changes.append({"name": ent_t["name"], "affection": new_a, "delta": new_a - cur_a})
                session["entities"] = ents

            p_prof = self.ensure_player_profile(session)
            merge_player_updates(
                p_prof,
                player_info=_as_str_list(m.get("player_info")) or None,
                player_abilities=_as_str_list(m.get("player_abilities")) or None,
            )
            custom_now = new_state.get("custom") or {}
            if isinstance(custom_now, dict) and p_prof.get("abilities"):
                ab_by_name = {a.get("name"): a for a in p_prof["abilities"] if isinstance(a, dict) and a.get("name")}
                for cv in custom_now.values():
                    for tok in re.split(r"[/／,，、]", str(cv or "")):
                        m_sk = re.match(r"^\s*([\u4e00-\u9fffA-Za-z]+?)\s*(?:Lv\.?)?(\d+)\s*$", tok.strip())
                        if m_sk and m_sk.group(1) in ab_by_name:
                            ab_by_name[m_sk.group(1)]["level"] = f"Lv.{m_sk.group(2)}"

            sc = session.get("scenario")
            act_next = bool(m.get("act_next", False))
            clock_delta_val: int | None = None
            if m.get("clock_delta") not in (None, ""):
                try:
                    clock_delta_val = int(m["clock_delta"])
                except (TypeError, ValueError):
                    clock_delta_val = None
            dual_pending_online: dict[str, Any] = {}
            dual_should_prefetch = False
            if isinstance(sc, dict) and (act_next or clock_delta_val is not None):
                acts = sc.get("acts") or []
                cleared_act: dict[str, Any] | None = None
                if act_next:
                    advanced = False
                    for a_idx, a in enumerate(acts):
                        if a.get("status") == "active":
                            a["status"] = "done"
                            cleared_act = a
                            if a_idx + 1 < len(acts):
                                acts[a_idx + 1]["status"] = "active"
                            advanced = True
                            break
                    if not advanced:
                        for a in acts:
                            if a.get("status") == "pending":
                                a["status"] = "active"
                                break
                if clock_delta_val is not None and isinstance(sc.get("clock"), dict):
                    clk = sc["clock"]
                    mx = int(clk.get("max", 100))
                    cur = int(clk.get("current", 0))
                    clk["current"] = max(0, min(mx, cur + clock_delta_val))
                    if clk.get("label"):
                        custom_map = dict(new_state.get("custom") or {})
                        custom_map[clk["label"]] = f"{clk['current']}{clk.get('unit', '')}"
                        new_state["custom"] = custom_map
                cur_act = next((a for a in acts if a.get("status") == "active"), None)
                extend_warning = ""
                src_novel_ref = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
                if (
                    (bool(sc.get("direct_read_mode")) or bool(sc.get("workshop_prefetch_enabled")) or src_novel_ref.startswith("rdr_"))
                    and src_novel_ref
                    and acts
                    and (sc.get("has_more_acts", True) or cur_act is None)
                ):
                    active_idx = next((i for i, a in enumerate(acts) if a.get("status") == "active"), len(acts) - 1)
                    if cur_act is None or active_idx >= max(0, len(acts) - 2):
                        try:
                            from .direct_read import extend_direct_read_acts

                            ext_res = extend_direct_read_acts(
                                self,
                                sc,
                                src_novel_ref,
                                batch_size=40,
                                fetch_online=False,
                            )
                            if isinstance(ext_res, list) and ext_res:
                                acts = sc.get("acts") or acts
                                if cur_act is None:
                                    cur_act = next((a for a in acts if a.get("status") == "active"), None)
                                    if cur_act is None:
                                        for a in acts:
                                            if a.get("status") == "pending":
                                                a["status"] = "active"
                                                cur_act = a
                                                break
                            else:
                                if sc.get("last_extend_error"):
                                    extend_warning = str(sc.get("last_extend_error") or "").strip()
                                if src_novel_ref.startswith("rdr_") and bool(sc.get("has_more_acts", False)):
                                    dual_pending_online.update(
                                        {
                                            "session_id": session["id"],
                                            "novel_id": src_novel_ref,
                                            "after_chapter": int(sc.get("sliced_until_chapter") or 0),
                                            "batch_size": 40,
                                            "allow_free_fallback": bool(sc.get("allow_free_continue", True)),
                                            "free_goal": (
                                                f"承接近期剧情进展：{str(summary_val).strip()[:140]}"
                                                if summary_val and str(summary_val).strip()
                                                else (
                                                    f"承接「{cleared_act.get('title')}」收束后的局势，按当前蝴蝶效应自由演进。"
                                                    if cleared_act and cleared_act.get("title")
                                                    else ""
                                                )
                                            ),
                                            "free_hints": str(m.get("chapter_note") or "").strip()[:120],
                                            "location": str(new_state.get("location") or "").strip(),
                                            "time": str(new_state.get("time") or "").strip(),
                                        }
                                    )
                        except Exception as exc:
                            extend_warning = f"自动续幕异常：{exc}"
                            sc["last_extend_error"] = extend_warning
                            _logger.warning("Dual-channel auto-extend failed for scenario=%s: %s", sc.get("id"), exc)
                if (
                    cur_act is None
                    and acts
                    and all(a.get("status") == "done" for a in acts)
                    and not dual_pending_online.get("novel_id")
                ):
                    if bool(sc.get("allow_free_continue", True)):
                        try:
                            from .direct_read import append_free_continue_act

                            free_goal = ""
                            if summary_val and str(summary_val).strip():
                                free_goal = f"承接近期剧情进展：{str(summary_val).strip()[:140]}"
                            elif cleared_act and cleared_act.get("title"):
                                free_goal = f"承接「{cleared_act.get('title')}」收束后的局势，按当前蝴蝶效应自由演进。"
                            free_act = append_free_continue_act(
                                self,
                                sc,
                                goal=free_goal,
                                hints=str(m.get("chapter_note") or "").strip()[:120],
                                location=str(new_state.get("location") or "").strip(),
                                time=str(new_state.get("time") or "").strip(),
                                activate=True,
                            )
                            acts = sc.get("acts") or acts
                            cur_act = free_act
                        except Exception as exc:
                            _logger.warning("Dual-channel auto-append AI free-continue act failed: %s", exc)
                            if not extend_warning:
                                extend_warning = f"自动自由续幕失败：{exc}"
                                sc["last_extend_error"] = extend_warning
                if cleared_act is not None and cur_act is not None:
                    next_idx = next((i for i, a in enumerate(acts) if a is cur_act), -1)
                    if next_idx >= 0:
                        try:
                            from .direct_read import commit_pending_act_if_ready

                            commit_pending_act_if_ready(self, session, next_idx)
                        except Exception:
                            pass
                if cur_act:
                    custom_map = dict(new_state.get("custom") or {})
                    custom_map["当前章节"] = cur_act.get("title", "")
                    new_state["custom"] = custom_map
                if cleared_act is not None:
                    consolidated_info = None
                    try:
                        from .direct_read import consolidate_cleared_act_to_lore

                        consolidated_info = consolidate_cleared_act_to_lore(
                            self,
                            session,
                            cleared_act,
                            summary_update=summary_val,
                            facts_added=facts_list,
                            discovered_npcs=newly_discovered_npcs,
                            floor=target_floor,
                        )
                    except Exception:
                        consolidated_info = None
                    try:
                        self.maybe_trigger_worldline_diff_check(
                            session["id"],
                            branch_id=str(session.get("active_branch") or "main"),
                            current_floor=int(target_floor),
                            act_cleared=True,
                        )
                    except Exception:
                        pass
                    if sc.get("direct_read_mode") and (sc.get("source_novel_id") or sc.get("source_novel")):
                        dual_should_prefetch = True
                    node["act_clear"] = {
                        "cleared_id": str(cleared_act.get("id") or ""),
                        "cleared_title": str(cleared_act.get("title") or "阶段章节"),
                        "cleared_goal": str(cleared_act.get("goal") or ""),
                        "next_id": str(cur_act.get("id") or "") if cur_act else "",
                        "next_title": str(cur_act.get("title") or "") if cur_act else "全章完结",
                        "done_count": sum(1 for a in acts if a.get("status") == "done"),
                        "total_acts": len(acts),
                        "scenario_name": str(sc.get("name") or ""),
                        "all_done": cur_act is None,
                        "next_micro_distilled": bool(cur_act.get("micro_distilled")) if cur_act else True,
                        "direct_read_mode": bool(sc.get("direct_read_mode")),
                        "floor": target_floor,
                        "consolidated": consolidated_info,
                    }

            node["state"] = new_state
            node["discovered_npcs"] = newly_discovered_npcs
            node["removed_npcs"] = removed_npcs
            node["promoted_companions"] = promoted_companions
            node["married_partners"] = married_partners
            node["born_children"] = born_children
            node["affection_changes"] = affection_changes

            n_swipes = len(node.get("swipes") or [])
            sw_states = list(node.get("swipe_states") or [])
            while len(sw_states) < n_swipes:
                sw_states.append(copy.deepcopy(node.get("state") or {}))
            if 0 <= idx < len(sw_states):
                sw_states[idx] = copy.deepcopy(new_state)
            node["swipe_states"] = sw_states

            sw_choices = list(node.get("swipe_choices") or [])
            while len(sw_choices) < n_swipes:
                sw_choices.append(list(node.get("choices") or []))
            if 0 <= idx < len(sw_choices):
                sw_choices[idx] = list(node.get("choices") or [])
            node["swipe_choices"] = sw_choices

            sw_mems = list(node.get("swipe_memory_snapshots") or [])
            while len(sw_mems) < n_swipes:
                sw_mems.append(None)
            if 0 <= idx < len(sw_mems):
                sw_mems[idx] = {
                    "entities": copy.deepcopy(self._normalize_entities_map(session.get("entities"))),
                    "memory_summary": str(session.get("memory_summary") or ""),
                    "key_facts": copy.deepcopy(session.get("key_facts") or []),
                    "player_profile": copy.deepcopy(self.ensure_player_profile(session)),
                    "timed_effects": copy.deepcopy(node.get("timed_effects") or {}),
                }
            node["swipe_memory_snapshots"] = sw_mems

            sw_ext = list(node.get("swipe_extract_statuses") or [])
            while len(sw_ext) < n_swipes:
                sw_ext.append("")
            if 0 <= idx < len(sw_ext):
                sw_ext[idx] = "done"
            node["swipe_extract_statuses"] = sw_ext
            node["extract_status"] = "done"
            node.pop("extract_error", None)

            parent_node = session["nodes"].get(node.get("parent")) if node.get("parent") else None
            self._attach_codex_snapshot(session, node, parent_node)

            if usage is not None or extractor_profile_id or extractor_model:
                self._record_role_usage_unlocked(
                    session,
                    "extractor",
                    usage or {},
                    profile_id=extractor_profile_id,
                    model=extractor_model,
                    node_id=expected_node_id,
                    swipe_idx=idx,
                )

            self.save_session(session)
            if dual_should_prefetch:
                try:
                    from .direct_read import trigger_act_prefetch

                    trigger_act_prefetch(self, session["id"])
                except Exception:
                    pass
            res_payload = {
                "applied": True,
                "stale": False,
                "node_id": expected_node_id,
                "swipe_idx": idx,
                "state": new_state,
                "choices": list(node.get("choices") or []),
            }
        if dual_pending_online.get("novel_id") and dual_pending_online.get("session_id"):
            self._complete_deferred_online_extend(dual_pending_online)
        return res_payload

    def update_session_memory(
        self,
        *,
        action: str = "set_summary",
        memory_summary: str | None = None,
        fact_text: str = "",
        fact_index: int | None = None,
        fact_id: str = "",
        pinned: bool | None = None,
        importance: int | None = None,
        facts_list: list[Any] | None = None,
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        """In-place edit & batch management of long-term memory summary and key facts."""
        act = str(action or "set_summary").strip().lower()
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            head = self.current_head(session)
            facts = [normalize_fact(f) for f in (session.get("key_facts") or [])]
            mem_cfg = self.get_memory_settings(session)
            retention_limit = int(mem_cfg["key_facts_retention_limit"])

            if memory_summary is not None and act in ("set_summary", "save_all"):
                session["memory_summary"] = str(memory_summary).strip()
                session["summary_stale"] = False
                # Refresh active head snapshot so future World Tree rollbacks know the edited summary
                head.pop("codex_ref", None)
                head["codex_snapshot"] = self._make_codex_snapshot(session)

            if act == "add_fact":
                txt = str(fact_text or "").strip()
                if not txt:
                    raise ValueError("关键事实内容不能为空")
                new_f = normalize_fact(
                    {
                        "text": txt,
                        "pinned": bool(pinned) if pinned is not None else True,
                        "importance": int(importance) if importance is not None else 3,
                    },
                    default_floor=int(head.get("floor", 0)),
                    default_node_id=str(head.get("id") or ""),
                )
                facts.append(new_f)
                kept_facts, evicted_facts = prune_key_facts_with_evicted(facts, max_total=retention_limit)
                session["key_facts"] = kept_facts
                if evicted_facts:
                    try:
                        from .worldline import add_character_memoirs

                        memoirs = build_memoirs_from_evicted_facts(evicted_facts, entities=session.get("entities"))
                        if memoirs:
                            add_character_memoirs(
                                self,
                                session["id"],
                                str(session.get("active_branch") or "main"),
                                memoirs,
                            )
                    except Exception:
                        pass
            elif act == "batch_update_facts":
                if not isinstance(facts_list, list):
                    raise ValueError("facts_list 必须为列表")
                norm_batch: list[dict[str, Any]] = []
                def_floor = int(head.get("floor", 0))
                def_nid = str(head.get("id") or "")
                for raw_item in facts_list:
                    nf = normalize_fact(raw_item, default_floor=def_floor, default_node_id=def_nid)
                    if nf["text"]:
                        norm_batch.append(nf)
                kept_facts, evicted_facts = prune_key_facts_with_evicted(norm_batch, max_total=retention_limit)
                session["key_facts"] = kept_facts
                if evicted_facts:
                    try:
                        from .worldline import add_character_memoirs

                        memoirs = build_memoirs_from_evicted_facts(evicted_facts, entities=session.get("entities"))
                        if memoirs:
                            add_character_memoirs(
                                self,
                                session["id"],
                                str(session.get("active_branch") or "main"),
                                memoirs,
                            )
                    except Exception:
                        pass
            elif act in ("edit_fact", "delete_fact", "toggle_pin"):
                target_idx: int | None = None
                if fact_id:
                    for i, f in enumerate(facts):
                        if str(f.get("id") or "") == str(fact_id):
                            target_idx = i
                            break
                if target_idx is None and fact_index is not None:
                    try:
                        idx_i = int(fact_index)
                        if 0 <= idx_i < len(facts):
                            target_idx = idx_i
                    except (TypeError, ValueError):
                        target_idx = None
                if target_idx is None:
                    raise ValueError("未找到指定的关键事实条目")
                if act == "delete_fact":
                    facts.pop(target_idx)
                elif act == "toggle_pin":
                    facts[target_idx]["pinned"] = not bool(facts[target_idx].get("pinned")) if pinned is None else bool(pinned)
                elif act == "edit_fact":
                    txt = str(fact_text or "").strip()
                    if not txt:
                        raise ValueError("关键事实内容不能为空")
                    facts[target_idx]["text"] = txt
                    if pinned is not None:
                        facts[target_idx]["pinned"] = bool(pinned)
                    if importance is not None:
                        facts[target_idx]["importance"] = max(1, min(5, int(importance)))
                session["key_facts"] = facts

            self.save_session(session)
            return {
                "session_id": session["id"],
                "memory_summary": session.get("memory_summary", ""),
                "key_facts": session.get("key_facts") or [],
            }

    def set_chapter_grounding(
        self,
        level: str,
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        """Set per-session chapter grounding level ('off' | 'compact' | 'rich')."""
        norm = normalize_grounding_level(level)
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            session["chapter_grounding"] = norm
            self.save_session(session)
            return {"session_id": session["id"], "chapter_grounding": norm}

    def count_syncable_scenario_acts(self, session: dict[str, Any]) -> int:
        """Count how many new acts exist in the disk scenario template that aren't yet in this session."""
        sid = session.get("scenario_id")
        sc_cur = session.get("scenario")
        if not sid or not isinstance(sc_cur, dict):
            return 0
        try:
            tpl = self.get_scenario(str(sid))
        except Exception:
            return 0
        cur_ids = {str(a.get("id") or "") for a in (sc_cur.get("acts") or []) if isinstance(a, dict)}
        return sum(1 for a in (tpl.get("acts") or []) if isinstance(a, dict) and str(a.get("id") or "") not in cur_ids)

    def sync_scenario_acts(
        self,
        session_id: str | None = None,
        conv_id: str | None = None,
    ) -> dict[str, Any]:
        """Non-destructively merge newly added acts & source_novel from the disk scenario template into an ongoing save."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            sc_id = session.get("scenario_id")
            sc_cur = session.get("scenario")
            if not sc_id or not isinstance(sc_cur, dict):
                raise ValueError("当前剧场未绑定剧本，无法同步章节。")
            tpl = self.get_scenario(str(sc_id))
            cur_acts = list(sc_cur.get("acts") or [])
            cur_ids = {str(a.get("id") or "") for a in cur_acts if isinstance(a, dict)}
            has_active = any(isinstance(a, dict) and a.get("status") == "active" for a in cur_acts)

            added = 0
            for a in tpl.get("acts") or []:
                if not isinstance(a, dict):
                    continue
                aid = str(a.get("id") or "")
                if not aid or aid in cur_ids:
                    continue
                new_act = copy.deepcopy(a)
                if not has_active:
                    new_act["status"] = "active"
                    has_active = True
                else:
                    new_act["status"] = "pending"
                cur_acts.append(new_act)
                cur_ids.add(aid)
                added += 1

            sc_cur["acts"] = cur_acts
            tpl_nid = str(tpl.get("source_novel_id") or tpl.get("source_novel") or "").strip()
            cur_nid = str(sc_cur.get("source_novel_id") or sc_cur.get("source_novel") or "").strip()
            if tpl_nid and not cur_nid:
                sc_cur["source_novel"] = tpl_nid
                sc_cur["source_novel_id"] = tpl_nid
            elif not cur_nid:
                inferred = resolve_source_novel_id(self.root, sc_cur, scenario_id=str(sc_id))
                if inferred:
                    sc_cur["source_novel"] = inferred
                    sc_cur["source_novel_id"] = inferred
            else:
                sc_cur["source_novel"] = cur_nid
                sc_cur["source_novel_id"] = cur_nid
            if tpl.get("name"):
                sc_cur["name"] = tpl["name"]
            if tpl.get("summary"):
                sc_cur["summary"] = tpl["summary"]
            session["scenario"] = sc_cur
            head = self.current_head(session)
            head.pop("codex_ref", None)
            head["codex_snapshot"] = self._make_codex_snapshot(session)
            self.save_session(session)
            return {
                "session_id": session["id"],
                "scenario_id": sc_id,
                "added_acts": added,
                "total_acts": len(cur_acts),
                "source_novel": sc_cur.get("source_novel"),
            }

    def edit_floor(self, floor: int, new_content: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Edit the active text of any floor in-place without destroying branches or swipes."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            node = self._find_node_at_floor(session, floor)
            swipes = list(node.get("swipes") or [""])
            idx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1)
            swipes[idx] = new_content
            node["swipes"] = swipes
            node.pop("api_content", None)
            sw_api = node.get("swipe_api_contents")
            if isinstance(sw_api, list) and idx < len(sw_api):
                sw_api[idx] = ""
            node["edited_at"] = now_iso()
            session["summary_stale"] = True
            self.save_session(session)
            return {"floor": floor, "role": node["role"], "content": new_content}

    def add_cast_member(self, char_id: str, session_id: str | None = None, conv_id: str | None = None) -> list[str]:
        """Invite an additional Character Card into the active group RP session."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            self.get_character(char_id)
            cast = list(session.get("cast_ids") or [session["character_id"]])
            if char_id not in cast:
                cast.append(char_id)
                session["cast_ids"] = cast
                self.save_session(session)
            return cast

    def remove_cast_member(self, char_id: str, session_id: str | None = None, conv_id: str | None = None) -> list[str]:
        """Remove a co-starring Character Card from the active group RP session (primary card stays)."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if char_id == session["character_id"]:
                raise ValueError("Cannot remove the primary character card of this session.")
            cast = [c for c in (session.get("cast_ids") or [session["character_id"]]) if c != char_id]
            session["cast_ids"] = cast
            self.save_session(session)
            return cast

    def jump_to_node(self, node_id: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Jump active branch head directly to any node ID on the World Tree."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if node_id not in session["nodes"]:
                raise ValueError(f"World Tree node not found: {node_id}")
            prev_branch = str(session.get("active_branch") or "main")
            prev_floor = int((self.current_head(session) or {}).get("floor", 0))
            node = session["nodes"][node_id]
            for bname, head_id in session["branches"].items():
                if head_id == node_id:
                    session["active_branch"] = bname
                    self._restore_codex_from_node(session, node)
                    self._sync_timeline_memory(
                        session, node, prev_floor=prev_floor, branch_changed=(bname != prev_branch)
                    )
                    self.save_session(session)
                    return {
                        "branch": bname,
                        "switched_branch": (bname != prev_branch),
                        "node_id": node_id,
                        "floor": node["floor"],
                        "state": node["state"],
                    }
            session["branches"][session["active_branch"]] = node_id
            self._restore_codex_from_node(session, node)
            self._sync_timeline_memory(session, node, prev_floor=prev_floor, branch_changed=False)
            self.save_session(session)
            return {
                "branch": session["active_branch"],
                "switched_branch": False,
                "node_id": node_id,
                "floor": node["floor"],
                "state": node["state"],
            }

    def fork_from_node(self, branch_name: str, node_id: str, session_id: str | None = None, conv_id: str | None = None) -> dict[str, Any]:
        """Fork a brand-new World Tree timeline branch starting from any historical node ID."""
        with self._store_lock():
            session = self.get_session(session_id=session_id, conv_id=conv_id)
            if node_id not in session["nodes"]:
                raise ValueError(f"World Tree node not found: {node_id}")
            bname = slugify(branch_name)
            if bname in session["branches"]:
                raise ValueError(f"Branch already exists: {bname}")
            old_branch = str(session.get("active_branch") or "main")
            prev_floor = int((self.current_head(session) or {}).get("floor", 0))
            node = session["nodes"][node_id]
            session["branches"][bname] = node_id
            session["active_branch"] = bname
            self._restore_codex_from_node(session, node)
            self._sync_timeline_memory(session, node, prev_floor=prev_floor, branch_changed=(bname != old_branch))
            self.save_session(session)
            try:
                from .worldline import copy_branch_worldline

                copy_branch_worldline(
                    self,
                    session["id"],
                    old_branch,
                    bname,
                    max_floor=node.get("floor"),
                )
            except Exception:
                pass
            return {"branch": bname, "node_id": node_id, "floor": node["floor"], "state": node["state"]}

    def maybe_trigger_worldline_diff_check(
        self,
        session_id: str,
        *,
        branch_id: str = "",
        current_floor: int = 0,
        force: bool = False,
        act_cleared: bool = False,
        interval_k: int = 10,
    ) -> dict[str, Any]:
        """Asynchronously trigger a lightweight canon-divergence check when appropriate."""
        should_run = bool(
            force
            or act_cleared
            or (current_floor > 0 and interval_k > 0 and current_floor % interval_k == 0)
        )
        if not should_run:
            return {"ok": True, "skipped": True, "reason": "interval_not_reached"}
        try:
            session = self.get_session(session_id=session_id)
        except Exception:
            return {"ok": False, "skipped": True, "reason": "session_not_found"}
        branch = str(branch_id or session.get("active_branch") or "main")
        try:
            from .llm_api import LLMApiManager

            profile = LLMApiManager(self).resolve_role_client("extractor")
        except Exception:
            profile = None
        if not isinstance(profile, dict) or not str(profile.get("api_key") or "").strip():
            return {"ok": True, "skipped": True, "reason": "no_api_key"}

        def _worker() -> dict[str, Any]:
            from .worldline import propose_worldline_diffs_llm

            sess = self.get_session(session_id=session_id)
            mem_cfg_wl = self.get_memory_settings(sess)
            wl_fact_cap = max(24, int(mem_cfg_wl["key_facts_inject_limit"])) if int(mem_cfg_wl["key_facts_retention_limit"]) > 0 else 0
            recent_facts = list(sess.get("key_facts") or [])[-wl_fact_cap:] if wl_fact_cap > 0 else []
            base_entries: list[dict[str, Any]] = []
            seen_bids: set[str] = set()
            for cid_item in list(sess.get("cast_ids") or [sess.get("character_id")]):
                if not cid_item:
                    continue
                try:
                    cb = self.get_character(cid_item).get("character_book")
                    if isinstance(cb, dict) and cb.get("id") not in seen_bids:
                        seen_bids.add(str(cb.get("id") or ""))
                        for ent in (cb.get("entries") or []):
                            if isinstance(ent, dict) and ent.get("enabled", True):
                                base_entries.append({**ent, "book_id": cb.get("id", "")})
                except Exception:
                    continue
            for bid in list(sess.get("lorebook_ids") or []):
                if bid in seen_bids:
                    continue
                try:
                    bk = self.get_lorebook(bid)
                    seen_bids.add(bid)
                    for ent in (bk.get("entries") or []):
                        if isinstance(ent, dict) and ent.get("enabled", True):
                            base_entries.append({**ent, "book_id": bid})
                except Exception:
                    continue
            added, usage = propose_worldline_diffs_llm(
                self,
                profile,
                sess,
                recent_facts=recent_facts,
                base_canon_entries=base_entries,
                current_floor=current_floor,
                branch_id=branch,
            )
            return {"added_count": len(added), "usage": usage}

        try:
            from .task_manager import TASK_MANAGER

            task = TASK_MANAGER.start_or_attach_task(
                "worldline_diff",
                _worker,
                task_key=f"wldiff:{session_id}:{branch}:{current_floor}",
            )
            return {"ok": True, "skipped": False, "task": task}
        except Exception:
            return {"ok": True, "skipped": True, "reason": "task_start_failed"}

    def perform_check(
        self,
        action: str,
        stat_name: str = "综合",
        difficulty: int = DEFAULT_DC,
        session_id: str | None = None,
        conv_id: str | None = None,
        save_pending: bool = True,
    ) -> dict[str, Any]:
        """Roll a true d100 attribute check using the active session's current RPG state."""
        with self._store_lock():
            state: dict[str, Any] = {}
            player_profile: dict[str, Any] | None = None
            is_wc = False
            sess = None
            try:
                sess = self.get_session(session_id=session_id, conv_id=conv_id)
                state = self.current_head(sess).get("state") or {}
                player_profile = sess.get("player_profile")
                char_tags: list[str] = []
                try:
                    char_tags = list((self.get_character(sess["character_id"]).get("tags")) or [])
                except Exception:
                    pass
                is_wc = bool(sess.get("scenario_id") or ("世界卡" in char_tags))
            except (RuntimeError, FileNotFoundError, KeyError, ValueError):
                pass
            bonus = extract_stat_bonus(
                state,
                stat_name,
                player_profile=player_profile,
                is_world_card=is_wc,
            )
            res = roll_check(action=action, stat_name=stat_name, stat_bonus=bonus, difficulty=difficulty)
            if save_pending and sess is not None:
                sess["pending_check"] = res
                self.save_session(sess)
            return res
