"""Player-customizable asset grouping & folder persistence (pure Python stdlib)."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

ASSET_GROUPS_REL = "data/asset_groups.json"
MAX_GROUPS_PER_VIEW = 50
MAX_ASSIGNMENTS_PER_VIEW = 5000
MAX_LABEL_LEN = 24
MAX_ICON_LEN = 8
_VIEW_ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_LOCK = threading.RLock()


def _asset_groups_path(root: Path) -> Path:
    return Path(root) / "data" / "asset_groups.json"


def _normalize_view_id(view_id: Any) -> str:
    vid = str(view_id or "").strip().lower()
    if not _VIEW_ID_RE.match(vid):
        raise ValueError(f"无效的视图标识：{vid or '(空)'}")
    return vid


def _sanitize_label(label: Any) -> str:
    s = re.sub(r"\s+", " ", str(label or "")).strip()
    if not s:
        raise ValueError("分组名称不能为空")
    if len(s) > MAX_LABEL_LEN:
        s = s[:MAX_LABEL_LEN].strip()
    return s


def _sanitize_icon(icon: Any) -> str:
    s = str(icon or "").strip()
    if not s:
        return "📁"
    return s[:MAX_ICON_LEN]


def _normalize_store(raw: Any) -> dict[str, Any]:
    views_out: dict[str, Any] = {}
    raw_views = raw.get("views") if isinstance(raw, dict) else {}
    if isinstance(raw_views, dict):
        for raw_vid, vdata in raw_views.items():
            vid = str(raw_vid or "").strip().lower()
            if not _VIEW_ID_RE.match(vid) or not isinstance(vdata, dict):
                continue
            groups_out: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            raw_groups = vdata.get("groups")
            if isinstance(raw_groups, list):
                for idx, g in enumerate(raw_groups):
                    if not isinstance(g, dict):
                        continue
                    gid = str(g.get("id") or "").strip()
                    if not gid or gid in seen_ids:
                        continue
                    try:
                        label = _sanitize_label(g.get("label"))
                    except ValueError:
                        continue
                    icon = _sanitize_icon(g.get("icon"))
                    order_raw = g.get("order")
                    try:
                        order = int(order_raw) if order_raw is not None else idx
                    except (TypeError, ValueError):
                        order = idx
                    seen_ids.add(gid)
                    groups_out.append({
                        "id": gid,
                        "label": label,
                        "icon": icon,
                        "order": order,
                    })
                    if len(groups_out) >= MAX_GROUPS_PER_VIEW:
                        break
            groups_out.sort(key=lambda x: (x["order"], x["label"]))
            for idx, g in enumerate(groups_out):
                g["order"] = idx

            assignments_out: dict[str, str] = {}
            raw_assign = vdata.get("assignments")
            if isinstance(raw_assign, dict) and seen_ids:
                for k, v in raw_assign.items():
                    iid = str(k or "").strip()
                    gid = str(v or "").strip()
                    if not iid or gid not in seen_ids:
                        continue
                    assignments_out[iid] = gid
                    if len(assignments_out) >= MAX_ASSIGNMENTS_PER_VIEW:
                        break

            if groups_out or assignments_out:
                views_out[vid] = {
                    "groups": groups_out,
                    "assignments": assignments_out,
                }
    return {"version": 1, "views": views_out}


def load_asset_groups(root: Path) -> dict[str, Any]:
    """Load and normalize data/asset_groups.json; safe on missing/corrupt files."""
    path = _asset_groups_path(root)
    with _LOCK:
        if not path.exists():
            return {"version": 1, "views": {}}
        try:
            text = path.read_text(encoding="utf-8-sig")
            raw = json.loads(text) if text.strip() else {}
        except Exception:
            return {"version": 1, "views": {}}
        return _normalize_store(raw)


def save_asset_groups(root: Path, data: dict[str, Any]) -> dict[str, Any]:
    """Normalize and atomically write data/asset_groups.json."""
    normalized = _normalize_store(data)
    path = _asset_groups_path(root)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(normalized, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)
    return normalized


def _ensure_view(data: dict[str, Any], view_id: str) -> dict[str, Any]:
    views = data.setdefault("views", {})
    if view_id not in views or not isinstance(views[view_id], dict):
        views[view_id] = {"groups": [], "assignments": {}}
    return views[view_id]


def mutate_asset_groups(
    root: Path,
    action: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform a validated mutation on data/asset_groups.json and return updated state."""
    body = payload if isinstance(payload, dict) else {}
    act = str(action or "").strip().lower()
    if not act:
        raise ValueError("缺少操作类型 action")

    view_id = _normalize_view_id(body.get("view_id"))

    with _LOCK:
        data = load_asset_groups(root)
        view = _ensure_view(data, view_id)
        groups: list[dict[str, Any]] = view["groups"]
        assignments: dict[str, str] = view["assignments"]
        affected_group: dict[str, Any] | None = None

        if act == "create_group":
            if len(groups) >= MAX_GROUPS_PER_VIEW:
                raise ValueError(f"单个页面的自定义分组最多支持 {MAX_GROUPS_PER_VIEW} 个")
            label = _sanitize_label(body.get("label"))
            if any(g["label"].lower() == label.lower() for g in groups):
                raise ValueError(f"分组「{label}」已存在，请换个名称")
            icon = _sanitize_icon(body.get("icon"))
            gid = f"cg_{uuid.uuid4().hex[:8]}"
            while any(g["id"] == gid for g in groups):
                gid = f"cg_{uuid.uuid4().hex[:8]}"
            new_group = {
                "id": gid,
                "label": label,
                "icon": icon,
                "order": len(groups),
            }
            groups.append(new_group)
            item_ids = body.get("item_ids")
            if isinstance(item_ids, list):
                for raw_id in item_ids:
                    iid = str(raw_id or "").strip()
                    if iid and len(assignments) < MAX_ASSIGNMENTS_PER_VIEW:
                        assignments[iid] = gid
            affected_group = dict(new_group)

        elif act == "rename_group":
            gid = str(body.get("group_id") or "").strip()
            target = next((g for g in groups if g["id"] == gid), None)
            if target is None:
                raise ValueError("未找到要编辑的自定义分组")
            if "label" in body:
                label = _sanitize_label(body.get("label"))
                if any(g["id"] != gid and g["label"].lower() == label.lower() for g in groups):
                    raise ValueError(f"分组「{label}」已存在，请换个名称")
                target["label"] = label
            if "icon" in body:
                target["icon"] = _sanitize_icon(body.get("icon"))
            affected_group = dict(target)

        elif act == "delete_group":
            gid = str(body.get("group_id") or "").strip()
            before = len(groups)
            view["groups"] = [g for g in groups if g["id"] != gid]
            if len(view["groups"]) == before:
                raise ValueError("未找到要删除的自定义分组")
            for idx, g in enumerate(view["groups"]):
                g["order"] = idx
            view["assignments"] = {k: v for k, v in assignments.items() if v != gid}
            if not view["groups"] and not view["assignments"]:
                data["views"].pop(view_id, None)

        elif act == "reorder_groups":
            raw_ids = body.get("group_ids")
            if not isinstance(raw_ids, list):
                raise ValueError("group_ids 必须是列表")
            by_id = {g["id"]: g for g in groups}
            reordered: list[dict[str, Any]] = []
            seen: set[str] = set()
            for raw_gid in raw_ids:
                gid = str(raw_gid or "").strip()
                if gid in by_id and gid not in seen:
                    reordered.append(by_id[gid])
                    seen.add(gid)
            for g in groups:
                if g["id"] not in seen:
                    reordered.append(g)
            for idx, g in enumerate(reordered):
                g["order"] = idx
            view["groups"] = reordered

        elif act == "assign_items":
            gid = str(body.get("group_id") or "").strip()
            if gid and not any(g["id"] == gid for g in groups):
                raise ValueError("目标自定义分组不存在")
            raw_list = body.get("item_ids")
            item_ids: list[str] = []
            if isinstance(raw_list, list):
                item_ids.extend(str(x or "").strip() for x in raw_list)
            single = body.get("item_id")
            if single is not None:
                item_ids.append(str(single).strip())
            item_ids = [x for x in dict.fromkeys(item_ids) if x]
            if not item_ids:
                raise ValueError("请选择至少一个条目")
            if not gid:
                for iid in item_ids:
                    assignments.pop(iid, None)
            else:
                for iid in item_ids:
                    if iid not in assignments and len(assignments) >= MAX_ASSIGNMENTS_PER_VIEW:
                        raise ValueError(f"单个页面的分类分配已达上限（{MAX_ASSIGNMENTS_PER_VIEW}）")
                    assignments[iid] = gid

        elif act == "reset_view":
            data["views"].pop(view_id, None)

        else:
            raise ValueError(f"不支持的操作类型：{act}")

        saved = save_asset_groups(root, data)
        result: dict[str, Any] = {"ok": True, "asset_groups": saved}
        if affected_group is not None:
            result["group"] = affected_group
        return result
