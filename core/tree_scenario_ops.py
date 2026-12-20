"""Atomic Scenario Library CRUD & World Tree Node/Branch Edit Operations (v0.5.0 Pillar 3).

Operates cleanly via `TavernStore` (`store._store_lock()`, `store._read_json()`, `store._write_json()`,
`store.get_session()`, `store.save_session()`) without modifying `core/session.py`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .agy_transcript import needs_prose_recovery, recover_antigravity_prose
from .models import safe_id_path, slugify
from .session import TavernStore, now_iso


def _normalize_str_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [ln.strip() for ln in raw.replace("\r\n", "\n").split("\n") if ln.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def _normalize_act(
    raw_act: Any,
    idx: int,
    used_ids: set[str],
    preserve_status: bool = False,
) -> dict[str, Any]:
    if isinstance(raw_act, str):
        raw_act = {"title": raw_act, "goal": raw_act}
    elif not isinstance(raw_act, dict):
        raw_act = {}

    base_id = str(raw_act.get("id") or f"act{idx + 1}").strip() or f"act{idx + 1}"
    aid = base_id
    suffix = 2
    while aid in used_ids:
        aid = f"{base_id}_{suffix}"
        suffix += 1
    used_ids.add(aid)

    title = str(raw_act.get("title") or f"第{idx + 1}幕").strip() or f"第{idx + 1}幕"
    status_raw = str(raw_act.get("status") or "").strip().lower()
    if preserve_status and status_raw in ("active", "pending", "completed", "done"):
        status = "completed" if status_raw == "done" else status_raw
    else:
        status = "active" if idx == 0 else "pending"

    act_obj: dict[str, Any] = {
        "id": aid,
        "title": title,
        "goal": str(raw_act.get("goal") or "").strip(),
        "hints": str(raw_act.get("hints") or "").strip(),
        "status": status,
    }
    for opt_field in ("location", "time", "opening", "ending_condition", "butterfly_notes"):
        val = str(raw_act.get(opt_field) or "").strip()
        if val or opt_field in raw_act:
            act_obj[opt_field] = val
    if "source_chapters" in raw_act or "chapter_range_text" in raw_act:
        from .chapter_grounding import parse_chapter_range_text
        raw_chs = raw_act.get("chapter_range_text") if "chapter_range_text" in raw_act else raw_act.get("source_chapters")
        parsed_chs = parse_chapter_range_text(raw_chs)
        if parsed_chs:
            act_obj["source_chapters"] = parsed_chs
    if isinstance(raw_act.get("key_beats"), list):
        beats = [str(x).strip() for x in raw_act.get("key_beats") if str(x).strip()]
        if beats:
            act_obj["key_beats"] = beats
    if isinstance(raw_act.get("initial_choices"), list):
        ic = [str(x).strip() for x in raw_act.get("initial_choices") if str(x).strip()]
        if ic:
            act_obj["initial_choices"] = ic[:5]
    if raw_act.get("micro_distilled"):
        act_obj["micro_distilled"] = True
    return act_obj


def _calibrate_template_act_statuses(acts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for idx, act in enumerate(acts):
        act["status"] = "active" if idx == 0 else "pending"
    return acts


def get_scenario_detail(store: TavernStore, scenario_id: str) -> dict[str, Any]:
    """Read full scenario template from disk with normalized acts & director_rules."""
    raw = store.get_scenario(scenario_id)
    sc = copy.deepcopy(raw)
    used_ids: set[str] = set()
    acts = [
        _normalize_act(a, idx, used_ids, preserve_status=False)
        for idx, a in enumerate(sc.get("acts") or [])
    ]
    sc["id"] = str(sc.get("id") or scenario_id).strip()
    sc["name"] = str(sc.get("name") or sc["id"]).strip()
    sc["category"] = str(sc.get("category") or "自定义").strip()
    sc["world"] = str(sc.get("world") or "通用世界观").strip()
    sc["genre"] = str(sc.get("genre") or "").strip()
    sc["summary"] = str(sc.get("summary") or "").strip()
    sc["opening"] = str(sc.get("opening") or "").strip()
    sc["acts"] = acts
    sc["director_rules"] = _normalize_director_rules(sc.get("director_rules"))
    sc["cast_pool"] = _normalize_str_list(sc.get("cast_pool"))
    sc["initial_choices"] = _normalize_str_list(sc.get("initial_choices"))[:5]
    sc["recommended_lorebooks"] = _normalize_str_list(sc.get("recommended_lorebooks"))
    sc["recommended_cast"] = _normalize_str_list(sc.get("recommended_cast"))
    return sc


def _normalize_director_rules(raw: Any) -> list[str]:
    return _normalize_str_list(raw)


def _sync_scenario_into_active_session_unlocked(
    store: TavernStore,
    sc_id: str,
    updated_sc: dict[str, Any],
    session_id: str | None = None,
    conv_id: str | None = None,
) -> bool:
    """Non-destructively sync edited scenario metadata/acts/rules into a matching ongoing session."""
    sid = store.resolve_session_id(session_id=session_id, conv_id=conv_id)
    if not sid:
        return False
    try:
        session = store.get_session(session_id=sid)
    except Exception:
        return False
    if str(session.get("scenario_id") or "") != sc_id:
        return False
    sess_sc = session.get("scenario")
    if not isinstance(sess_sc, dict):
        return False

    old_status_by_id = {
        str(a.get("id") or ""): str(a.get("status") or "pending")
        for a in (sess_sc.get("acts") or [])
        if isinstance(a, dict) and a.get("id")
    }
    merged_acts: list[dict[str, Any]] = []
    for a in updated_sc.get("acts") or []:
        new_a = copy.deepcopy(a)
        aid = str(new_a.get("id") or "")
        if aid in old_status_by_id:
            new_a["status"] = old_status_by_id[aid]
        else:
            new_a["status"] = "pending"
        merged_acts.append(new_a)

    if merged_acts and not any(a.get("status") == "active" for a in merged_acts):
        first_pending = next((a for a in merged_acts if a.get("status") == "pending"), None)
        if first_pending is not None:
            first_pending["status"] = "active"

    for key in ("name", "world", "genre", "category", "summary", "opening", "director_rules", "cast_pool", "direct_read_mode", "book_binding"):
        if key in updated_sc:
            sess_sc[key] = copy.deepcopy(updated_sc[key])
    eff_nid = str(updated_sc.get("source_novel_id") or updated_sc.get("source_novel") or "").strip()
    if eff_nid:
        sess_sc["source_novel_id"] = eff_nid
        sess_sc["source_novel"] = eff_nid
    elif "source_novel_id" in updated_sc or "source_novel" in updated_sc:
        sess_sc.pop("source_novel_id", None)
        sess_sc.pop("source_novel", None)
    sess_sc["acts"] = merged_acts
    session["scenario"] = sess_sc
    head = store.current_head(session)
    head.pop("codex_ref", None)
    head["codex_snapshot"] = store._make_codex_snapshot(session)
    store.save_session(session)
    return True


def update_scenario(
    store: TavernStore,
    scenario_id: str | None,
    patch: dict[str, Any],
    sync_active_session: bool = False,
    session_id: str | None = None,
    conv_id: str | None = None,
) -> dict[str, Any]:
    """Create or update a scenario card cleanly without stripping rich act/novel/state metadata."""
    if not isinstance(patch, dict):
        raise ValueError("剧本数据格式必须为 JSON 对象")

    with store._store_lock():
        raw_id = str(scenario_id or patch.get("id") or "").strip()
        existing: dict[str, Any] | None = None
        if raw_id:
            try:
                existing = store.get_scenario(raw_id)
            except FileNotFoundError:
                existing = None

        sc: dict[str, Any] = copy.deepcopy(existing) if existing else {}
        sc_id = str(existing.get("id") if existing else "") or slugify(
            raw_id or str(patch.get("name") or patch.get("title") or "scenario")
        )
        sc["id"] = sc_id

        if "name" in patch or "title" in patch or not sc.get("name"):
            nm = str(patch.get("name") if "name" in patch else (patch.get("title") or sc.get("name") or sc_id)).strip()
            if not nm:
                raise ValueError("剧本名称不能为空")
            sc["name"] = nm

        for str_key, default_val in (
            ("world", "通用世界观"),
            ("summary", ""),
            ("genre", ""),
            ("category", "自定义"),
            ("opening", ""),
            ("recommended_char", ""),
            ("recommended_persona", ""),
            ("recommended_preset", ""),
        ):
            if str_key in patch:
                sc[str_key] = str(patch.get(str_key) or "").strip() or default_val
            elif str_key not in sc:
                sc[str_key] = default_val

        if "order" in patch and patch["order"] is not None:
            sc["order"] = int(patch["order"])
        elif "order" not in sc:
            sc["order"] = 99

        if "source_novel_id" in patch or "source_novel" in patch:
            raw_nid = patch.get("source_novel_id") if "source_novel_id" in patch else patch.get("source_novel")
            nid_s = str(raw_nid or "").strip()
            if nid_s:
                sc["source_novel_id"] = nid_s
                sc["source_novel"] = nid_s
                sc["direct_read_mode"] = True
                bb = sc.get("book_binding") if isinstance(sc.get("book_binding"), dict) else {}
                bb["direct_read_supported"] = True
                if not bb.get("recommended_book_title"):
                    try:
                        nm_path = safe_id_path(store.data_dir / "novels", nid_s, "") / "manifest.json"
                        if nm_path.is_file():
                            bb["recommended_book_title"] = str(json.loads(nm_path.read_text(encoding="utf-8")).get("title") or nid_s).strip()
                    except Exception:
                        pass
                sc["book_binding"] = bb
            else:
                sc.pop("source_novel_id", None)
                sc.pop("source_novel", None)

        if "direct_read_mode" in patch and patch["direct_read_mode"] is not None:
            sc["direct_read_mode"] = bool(patch["direct_read_mode"])
        if "book_binding" in patch:
            if isinstance(patch["book_binding"], dict):
                sc["book_binding"] = copy.deepcopy(patch["book_binding"])
            elif patch["book_binding"] is None:
                sc.pop("book_binding", None)

        if "clock" in patch:
            sc["clock"] = copy.deepcopy(patch["clock"]) if isinstance(patch["clock"], dict) else None

        if "initial_state" in patch and isinstance(patch["initial_state"], dict):
            sc["initial_state"] = copy.deepcopy(patch["initial_state"])

        for list_key in ("director_rules", "cast_pool", "recommended_lorebooks", "recommended_cast"):
            if list_key in patch:
                sc[list_key] = _normalize_str_list(patch.get(list_key))
            else:
                sc[list_key] = _normalize_str_list(sc.get(list_key))

        if "initial_choices" in patch:
            sc["initial_choices"] = _normalize_str_list(patch.get("initial_choices"))[:5]
        elif "initial_choices" in sc:
            sc["initial_choices"] = _normalize_str_list(sc.get("initial_choices"))[:5]

        raw_acts = patch["acts"] if "acts" in patch else (sc.get("acts") or [])
        if not isinstance(raw_acts, list) or not raw_acts:
            raise ValueError("剧本至少需要保留一幕章节 (acts)")
        used_ids: set[str] = set()
        norm_acts = [_normalize_act(a, idx, used_ids, preserve_status=False) for idx, a in enumerate(raw_acts)]
        _calibrate_template_act_statuses(norm_acts)
        sc["acts"] = norm_acts
        sc["updated_at"] = now_iso()

        store._write_json(safe_id_path(store.scenarios_dir, sc_id, ".json"), sc)
        synced = False
        if sync_active_session:
            synced = _sync_scenario_into_active_session_unlocked(
                store, sc_id, sc, session_id=session_id, conv_id=conv_id
            )
        out = copy.deepcopy(sc)
        out["_synced_active_session"] = synced
        return out


def mutate_scenario_acts(
    store: TavernStore,
    scenario_id: str,
    action: str,
    payload: dict[str, Any] | None = None,
    sync_active_session: bool = False,
    session_id: str | None = None,
    conv_id: str | None = None,
) -> dict[str, Any]:
    """Atomic act-level CRUD & reorder (`add` | `edit` | `delete` | `reorder`) on a scenario template."""
    act_op = str(action or "").strip().lower()
    data = payload if isinstance(payload, dict) else {}

    with store._store_lock():
        sc = get_scenario_detail(store, scenario_id)
        acts: list[dict[str, Any]] = list(sc.get("acts") or [])

        def _locate_index() -> int:
            aid = str(data.get("act_id") or data.get("id") or "").strip()
            if aid:
                for i, item in enumerate(acts):
                    if str(item.get("id") or "") == aid:
                        return i
            if "index" in data and data["index"] is not None:
                idx_val = int(data["index"])
                if 0 <= idx_val < len(acts):
                    return idx_val
            raise ValueError(f"未找到目标章节幕: {aid or data.get('index')}")

        if act_op == "add":
            raw_new = data.get("act") if isinstance(data.get("act"), dict) else data
            insert_at = data.get("index")
            if insert_at is None:
                pos = len(acts)
            else:
                pos = max(0, min(len(acts), int(insert_at)))
            used = {str(a.get("id") or "") for a in acts}
            new_act = _normalize_act(raw_new, pos, used, preserve_status=False)
            acts.insert(pos, new_act)

        elif act_op in ("edit", "update"):
            idx = _locate_index()
            cur = copy.deepcopy(acts[idx])
            src = data.get("act") if isinstance(data.get("act"), dict) else data
            for field in ("title", "goal", "hints", "location", "time", "opening"):
                if field in src and src[field] is not None:
                    cur[field] = str(src[field]).strip()
            new_id = str(src.get("new_id") or (src.get("id") if "act" in data else "") or "").strip()
            if new_id and new_id != cur["id"]:
                other_ids = {str(a.get("id") or "") for i, a in enumerate(acts) if i != idx}
                if new_id in other_ids:
                    raise ValueError(f"章节幕 ID 已存在: {new_id}")
                cur["id"] = new_id
            if not str(cur.get("title") or "").strip():
                raise ValueError("章节幕标题不能为空")
            acts[idx] = cur

        elif act_op == "delete":
            if len(acts) <= 1:
                raise ValueError("剧本至少需要保留一幕章节，无法删除最后一幕")
            idx = _locate_index()
            acts.pop(idx)

        elif act_op == "reorder":
            order_ids = [str(x).strip() for x in (data.get("act_ids") or data.get("order") or []) if str(x).strip()]
            if order_ids:
                by_id = {str(a.get("id") or ""): a for a in acts}
                reordered: list[dict[str, Any]] = []
                seen: set[str] = set()
                for oid in order_ids:
                    if oid in by_id and oid not in seen:
                        reordered.append(by_id[oid])
                        seen.add(oid)
                for a in acts:
                    aid = str(a.get("id") or "")
                    if aid not in seen:
                        reordered.append(a)
                        seen.add(aid)
                acts = reordered
            elif "from_index" in data and "to_index" in data:
                f_idx = int(data["from_index"])
                t_idx = int(data["to_index"])
                if not (0 <= f_idx < len(acts)):
                    raise ValueError(f"无效起始序号: {f_idx}")
                t_idx = max(0, min(len(acts) - 1, t_idx))
                moved = acts.pop(f_idx)
                acts.insert(t_idx, moved)
            else:
                raise ValueError("reorder 需要提供 act_ids 列表或 from_index/to_index")
        else:
            raise ValueError(f"不支持的章节操作: {action}")

        return update_scenario(
            store,
            scenario_id=sc["id"],
            patch={"acts": acts},
            sync_active_session=sync_active_session,
            session_id=session_id,
            conv_id=conv_id,
        )


def _candidate_branches_for_node(session: dict[str, Any], node_id: str) -> list[str]:
    """Return ordered candidate branch names whose ancestor chain contains `node_id`."""
    nodes = session.get("nodes") or {}
    branches = session.get("branches") or {}
    active = str(session.get("active_branch") or "main")

    containing: list[str] = []
    for bname, hid in branches.items():
        cur: str | None = str(hid) if hid else None
        visited: set[str] = set()
        while cur and cur in nodes and cur not in visited:
            visited.add(cur)
            if cur == node_id:
                containing.append(str(bname))
                break
            parent = nodes[cur].get("parent")
            cur = str(parent) if parent else None

    ordered: list[str] = []
    for preferred in (active, "main", *containing):
        if preferred and preferred not in ordered and (preferred in containing or preferred == active):
            ordered.append(preferred)
    for b in containing:
        if b not in ordered:
            ordered.append(b)
    return ordered or [active]


def _recover_node_prose_if_needed(
    store: TavernStore,
    session: dict[str, Any],
    node: dict[str, Any],
    brain_dir: Path | str | None = None,
) -> str | None:
    """Recover full Antigravity transcript prose for a single World Tree node across candidate branches."""
    if not needs_prose_recovery(node):
        return None
    fl_num = int(node.get("floor", 0))
    nid = str(node.get("id") or "")
    for cand_branch in _candidate_branches_for_node(session, nid):
        sess_view = dict(session)
        sess_view["active_branch"] = cand_branch
        try:
            rec = recover_antigravity_prose(store, sess_view, [node], brain_dir=brain_dir)
        except Exception:
            continue
        hit = (rec.get("prose_by_floor") or {}).get(fl_num)
        if hit and str(hit).strip():
            return str(hit).strip()
    return None


def get_tree_node_for_edit(
    store: TavernStore,
    node_id: str,
    session_id: str | None = None,
    conv_id: str | None = None,
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Fetch a World Tree node for editing, prefilling recovered Antigravity prose when summary_only/empty."""
    session = store.get_session(session_id=session_id, conv_id=conv_id)
    nodes = session.get("nodes") or {}
    if node_id not in nodes:
        raise ValueError(f"World Tree node not found: {node_id}")
    node = nodes[node_id]

    char = store.get_character(session["character_id"])
    persona = store.get_persona(session["persona_id"])
    swipes = list(node.get("swipes") or [""])
    aidx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1)
    raw_content = str(swipes[aidx] or "")

    recovered = _recover_node_prose_if_needed(store, session, node, brain_dir=brain_dir)
    prefill_content = recovered if recovered else raw_content
    branch_heads = [
        str(bname)
        for bname, hid in (session.get("branches") or {}).items()
        if str(hid) == node_id
    ]
    st_n = node.get("state") or {}
    return {
        "node_id": node_id,
        "parent": node.get("parent"),
        "floor": int(node.get("floor", 0)),
        "role": str(node.get("role") or "assistant"),
        "speaker": char["name"] if node.get("role") == "assistant" else persona["name"],
        "title": str(node.get("title") or ""),
        "content": prefill_content,
        "raw_swipe_content": raw_content,
        "brief_summary": raw_content if recovered else "",
        "summary_only": bool(node.get("summary_only", False)),
        "needs_recovery": needs_prose_recovery(node),
        "recovered_from_transcript": bool(recovered),
        "active_swipe": aidx,
        "swipe_count": len(swipes),
        "branch_heads": branch_heads,
        "location": str(st_n.get("location") or ""),
        "time": str(st_n.get("time") or ""),
    }


def edit_tree_node(
    store: TavernStore,
    node_id: str,
    title: str | None = None,
    content: str | None = None,
    session_id: str | None = None,
    conv_id: str | None = None,
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Edit a World Tree node's title & active swipe prose permanently (clearing summary_only on prose save)."""
    with store._store_lock():
        session = store.get_session(session_id=session_id, conv_id=conv_id)
        nodes = session.get("nodes") or {}
        if node_id not in nodes:
            raise ValueError(f"World Tree node not found: {node_id}")
        node = nodes[node_id]

        swipes = list(node.get("swipes") or [""])
        aidx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1)

        if title is not None:
            clean_title = str(title).strip()
            if clean_title:
                node["title"] = clean_title
            else:
                node.pop("title", None)

        content_modified = False
        if content is not None:
            new_text = str(content)
            swipes[aidx] = new_text
            node["swipes"] = swipes
            node["summary_only"] = False
            node.pop("api_content", None)
            sw_api = node.get("swipe_api_contents")
            if isinstance(sw_api, list) and aidx < len(sw_api):
                sw_api[aidx] = ""
            content_modified = True
        elif needs_prose_recovery(node):
            recovered = _recover_node_prose_if_needed(store, session, node, brain_dir=brain_dir)
            if recovered:
                swipes[aidx] = recovered
                node["swipes"] = swipes
                node["summary_only"] = False
                content_modified = True

        if content_modified:
            session["summary_stale"] = True

        node["edited_at"] = now_iso()
        store.save_session(session)
        return {
            "node_id": node_id,
            "floor": int(node.get("floor", 0)),
            "role": str(node.get("role") or "assistant"),
            "title": str(node.get("title") or ""),
            "content": str((node.get("swipes") or [""])[aidx]),
            "summary_only": bool(node.get("summary_only", False)),
            "active_swipe": aidx,
            "summary_stale": bool(session.get("summary_stale", False)),
        }


def rename_branch(
    store: TavernStore,
    old_name: str,
    new_name: str,
    session_id: str | None = None,
    conv_id: str | None = None,
) -> dict[str, Any]:
    """Rename a World Tree branch cleanly while preserving head node, active pointer, and SL slots."""
    old_b = str(old_name or "").strip()
    raw_new = str(new_name or "").strip()
    if not old_b:
        raise ValueError("原分支名称不能为空")
    if not raw_new:
        raise ValueError("新分支名称不能为空")
    if old_b == "main":
        raise ValueError("主世界线 (main) 为系统保留根分支，不可重命名")

    new_b = slugify(raw_new)
    if not new_b or new_b == "unnamed":
        raise ValueError(f"新分支名称无效: {raw_new!r}")

    with store._store_lock():
        session = store.get_session(session_id=session_id, conv_id=conv_id)
        branches = session.get("branches") or {}
        if old_b not in branches:
            raise ValueError(f"分支不存在: {old_b}")
        if new_b == old_b:
            return {
                "old_branch": old_b,
                "branch": new_b,
                "active_branch": session.get("active_branch"),
                "head_id": branches[old_b],
            }
        if new_b in branches:
            raise ValueError(f"分支名称已存在: {new_b}")

        # Rebuild dict preserving key ordering
        rebuilt: dict[str, str] = {}
        for k, v in branches.items():
            rebuilt[new_b if k == old_b else k] = v
        session["branches"] = rebuilt

        if session.get("active_branch") == old_b:
            session["active_branch"] = new_b

        for sobj in (session.get("saves") or {}).values():
            if isinstance(sobj, dict) and sobj.get("branch") == old_b:
                sobj["branch"] = new_b

        store.save_session(session)
        try:
            from .worldline import rename_branch_worldline

            sid = str(session.get("id") or session_id or "").strip()
            if sid:
                rename_branch_worldline(store, sid, old_b, new_b)
        except Exception:
            pass
        return {
            "old_branch": old_b,
            "branch": new_b,
            "active_branch": session["active_branch"],
            "head_id": rebuilt[new_b],
        }


def delete_branch(
    store: TavernStore,
    branch_name: str,
    switch_to_main: bool = False,
    session_id: str | None = None,
    conv_id: str | None = None,
) -> dict[str, Any]:
    """Safely delete a branch and prune ONLY nodes exclusively reachable by that branch.

    Guarantees:
    - `"main"` can never be deleted.
    - Active branch deletion is refused unless `switch_to_main=True` is explicitly passed.
    - Shared ancestor nodes belonging to `"main"` or ANY other surviving branch are NEVER deleted.
    """
    bname = str(branch_name or "").strip()
    if not bname:
        raise ValueError("分支名称不能为空")
    if bname == "main":
        raise ValueError("主世界线 (main) 不可删除")

    with store._store_lock():
        session = store.get_session(session_id=session_id, conv_id=conv_id)
        branches: dict[str, str] = session.get("branches") or {}
        if bname not in branches:
            raise ValueError(f"分支不存在: {bname}")
        if len(branches) <= 1:
            raise ValueError("至少需要保留一条世界线分支")

        was_active = str(session.get("active_branch") or "") == bname
        if was_active and not switch_to_main:
            raise ValueError(
                f"不能直接删除当前激活分支「{bname}」；请先切换到其他分支，或显式确认切回主世界线 (switch_to_main=True)。"
            )

        nodes: dict[str, dict[str, Any]] = session.get("nodes") or {}
        surviving_branches = {k: v for k, v in branches.items() if k != bname}

        # Collect every node reachable from ANY surviving branch (plus any root F0 node)
        protected_ids: set[str] = {
            nid for nid, nobj in nodes.items() if not nobj.get("parent") or nobj.get("parent") not in nodes
        }
        for hid in surviving_branches.values():
            cur: str | None = str(hid) if hid else None
            while cur and cur in nodes and cur not in protected_ids:
                protected_ids.add(cur)
                parent = nodes[cur].get("parent")
                cur = str(parent) if parent else None

        # Collect exclusive chain of deleted branch + any orphaned descendants of those exclusive nodes
        to_delete: set[str] = set()
        del_cur: str | None = str(branches[bname]) if branches.get(bname) else None
        while del_cur and del_cur in nodes and del_cur not in protected_ids:
            to_delete.add(del_cur)
            parent = nodes[del_cur].get("parent")
            del_cur = str(parent) if parent else None

        changed = bool(to_delete)
        while changed:
            changed = False
            for nid, nobj in nodes.items():
                if nid not in to_delete and nid not in protected_ids and nobj.get("parent") in to_delete:
                    to_delete.add(nid)
                    changed = True

        # Materialize codex snapshots for any surviving node referencing a deleted node
        for nid, nobj in nodes.items():
            if nid not in to_delete and nobj.get("codex_ref") in to_delete:
                _, resolved = store._resolve_node_codex_snapshot(session, nobj)
                if isinstance(resolved, dict):
                    nobj["codex_snapshot"] = copy.deepcopy(resolved)
                    nobj.pop("codex_ref", None)

        for nid in to_delete:
            nodes.pop(nid, None)

        branches.pop(bname, None)
        fallback_branch = "main" if "main" in branches else next(iter(branches.keys()))
        if was_active:
            session["active_branch"] = fallback_branch
            head = store.current_head(session)
            store._restore_codex_from_node(session, head)
            store._sync_timeline_memory(session, head)
        else:
            head = store.current_head(session)

        removed_saves: list[str] = []
        for sname, sobj in list((session.get("saves") or {}).items()):
            if not isinstance(sobj, dict):
                continue
            if sobj.get("node_id") in to_delete:
                session["saves"].pop(sname, None)
                removed_saves.append(sname)
            elif sobj.get("branch") == bname:
                sobj["branch"] = fallback_branch

        store.save_session(session)
        try:
            from .worldline import delete_branch_worldline

            sid = str(session.get("id") or session_id or "").strip()
            if sid:
                delete_branch_worldline(store, sid, bname)
        except Exception:
            pass
        return {
            "deleted_branch": bname,
            "switched_from_active": was_active,
            "active_branch": session["active_branch"],
            "head_id": head["id"],
            "floor": head["floor"],
            "pruned_node_ids": sorted(to_delete),
            "pruned_count": len(to_delete),
            "removed_saves": removed_saves,
        }


# ---- Thin HTTP Handler Helpers for web_ui.py Integration ----

def handle_scenario_detail_get(store: TavernStore, scenario_id: str) -> dict[str, Any]:
    sc_id = str(scenario_id or "").strip()
    if not sc_id:
        raise ValueError("缺少 scenario_id 参数")
    return {"ok": True, "scenario": get_scenario_detail(store, sc_id)}


def handle_scenario_update_post(store: TavernStore, body: dict[str, Any]) -> dict[str, Any]:
    payload = body.get("scenario") if isinstance(body.get("scenario"), dict) else body
    sc_id = str(body.get("id") or body.get("scenario_id") or payload.get("id") or "").strip() or None
    sync_flag = bool(body.get("sync_active_session", False))
    sc = update_scenario(store, sc_id, payload, sync_active_session=sync_flag)
    synced = bool(sc.pop("_synced_active_session", False))
    return {"ok": True, "scenario": sc, "synced_active_session": synced}


def handle_scenario_acts_post(store: TavernStore, body: dict[str, Any]) -> dict[str, Any]:
    sc_id = str(body.get("scenario_id") or body.get("id") or "").strip()
    if not sc_id:
        raise ValueError("缺少 scenario_id 参数")
    action = str(body.get("action") or "").strip()
    sync_flag = bool(body.get("sync_active_session", False))
    sc = mutate_scenario_acts(store, sc_id, action, body, sync_active_session=sync_flag)
    synced = bool(sc.pop("_synced_active_session", False))
    return {"ok": True, "scenario": sc, "synced_active_session": synced}


def handle_tree_node_get(store: TavernStore, node_id: str, session_id: str | None = None) -> dict[str, Any]:
    nid = str(node_id or "").strip()
    if not nid:
        raise ValueError("缺少 node_id 参数")
    return {"ok": True, "node": get_tree_node_for_edit(store, nid, session_id=session_id)}


def handle_tree_node_edit_post(store: TavernStore, body: dict[str, Any]) -> dict[str, Any]:
    nid = str(body.get("node_id") or body.get("id") or "").strip()
    if not nid:
        raise ValueError("缺少 node_id 参数")
    title = body["title"] if "title" in body else None
    content = body["content"] if "content" in body else None
    res = edit_tree_node(
        store,
        nid,
        title=title,
        content=content,
        session_id=body.get("session_id") or None,
    )
    return {"ok": True, **res}


def handle_branch_rename_post(store: TavernStore, body: dict[str, Any]) -> dict[str, Any]:
    old_name = str(body.get("old_name") or body.get("branch") or "").strip()
    new_name = str(body.get("new_name") or body.get("name") or "").strip()
    res = rename_branch(store, old_name, new_name, session_id=body.get("session_id") or None)
    return {"ok": True, **res}


def handle_branch_delete_post(store: TavernStore, body: dict[str, Any]) -> dict[str, Any]:
    bname = str(body.get("branch") or body.get("name") or "").strip()
    switch_to_main = bool(body.get("switch_to_main", False))
    res = delete_branch(
        store,
        bname,
        switch_to_main=switch_to_main,
        session_id=body.get("session_id") or None,
    )
    return {"ok": True, **res}
