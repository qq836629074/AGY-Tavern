"""Sandboxed tool registry for AGY-Tavern AI Copilot (operates strictly via TavernStore/NovelWorkshop)."""

from __future__ import annotations

import json
import re
import sys
from typing import Any

from .codex_parser import find_existing_entity_key
from .models import normalize_character_card, normalize_lorebook, safe_id_path, slugify
from .novel import NovelWorkshop
from .novel_distill import run_novel_distill_stream
from .session import TavernStore

TOOL_CATALOG_PROMPT = """你拥有以下酒馆全功能操作工具（每次只需输出一个或多个 `<agent_action>{"tool":"工具名","args":{...}}</agent_action>` 标签，系统会自动执行并返回真实结果）：

【查询类】
1. `get_overview` {} — 查看当前所有角色卡、剧本、世界书、人设、文风预设、规则、小说列表、存档列表及当前激活存档概览
2. `read_item` {"kind":"character|scenario|lorebook|persona|preset|session|novel","id":"对象ID(session可省略读当前局)"} — 读取完整详情

【剧场与世界树控制】
3. `start_session` {"scenario_id":"剧本ID(可选)","char_id":"角色卡ID(可选)","persona_id":"可选","preset_id":"可选","custom_opening":"可选自定义开场白"} — 开启新局
4. `switch_session` {"session_id":"存档ID"} / `delete_session` {"session_id":"存档ID"} — 切换或删除存档
5. `update_session_state` {"time":"可选","location":"可选","weather":"可选","mood":"可选","outfit":"可选","affection":数字(-100~100全局好感),"char_aff":{"角色名":好感数值(-100~100)},"custom":{},"inventory_add":[],"inventory_remove":[],"author_note":"可选","dice_enabled":true/false,"preset_id":"可选","persona_id":"可选"} — 修改当前局实时状态/批量调整多位角色好感度/作者注释/掷骰开关/文风
6. `manage_tree` {"action":"rewind|jump|branch|checkout|delete_node|save_slot|load_slot","floor":数字,"node_id":"可选","name":"分支或槽位名"} — 世界树回溯/分叉/删节点/SL存档
7. `edit_floor` {"floor":楼层号,"content":"修改后的正文"} — 修改指定楼层剧情内容

【角色图鉴（4栏）管理】
8. `upsert_entity` {"name":"姓名","tier":"character|companion|offspring(改已有角色可省略)","role":"身份","summary":"外貌与性格简介","attitude":"对主角态度","status":"现状","affection":数字(-100~100),"bond":"羁绊(可选)"} — 新增或更新当前局图鉴角色（若仅批量调整好感度，优先用 update_session_state 的 char_aff 一次搞定）
9. `delete_entity` {"entity_id":"实体ID或姓名"} — 从当前局图鉴移除角色
10. `update_player_profile` {"name":"可选","title":"称号/身份(可选)","faction":"阵营/单位(可选)","race":"背景/种族(可选)","appearance":"外貌(可选)","status":"现状(可选)","abilities":[{"name":"能力名","level":"Lv/熟练度","desc":"简介"}]} — 更新当前局玩家档案

【内容创作与管理（增删改）】
11. `save_character` {"id":"可选","name":"名称","description":"简介","personality":"性格","scenario":"背景","first_mes":"开场白","system_prompt":"导演/扮演规则","initial_choices":["A...","B...","C..."],"tags":["标签"]} — 创建或修改角色卡/世界卡
12. `delete_character` {"id":"角色卡ID"}
13. `save_scenario` {"id":"可选","name":"剧本名","world":"世界名","summary":"梗概","recommended_char":"驱动卡ID","recommended_lorebooks":["世界书ID"],"opening":"开场白","initial_choices":["A...","B...","C..."],"acts":[{"id":"act1","title":"幕标题","goal":"目标","hints":"提示","status":"active"}]} — 创建或修改剧本
14. `delete_scenario` {"id":"剧本ID"}
15. `save_lorebook` {"id":"可选","name":"世界书名","entries":[{"comment":"词条名","keys":["关键词"],"content":"内容","constant":false,"order":100}]} — 创建或覆盖整本世界书
16. `upsert_lore_entry` {"book_id":"世界书ID","uid":"修改时填","comment":"词条标题","keys":["关键词"],"content":"词条内容","constant":false,"order":100,"enabled":true} — 往已有世界书新增或更新单条词条
17. `delete_lore_entry` {"book_id":"世界书ID","uid":"词条UID"} / `delete_lorebook` {"book_id":"世界书ID"}
18. `save_directive` {"id":"可选","title":"规则标题","content":"规则正文","scope":"global|world","target":"世界ID(world时填)","category":"文风|节奏|防OOC|系统","enabled":true,"order":50} — 新增或更新导演规则
19. `delete_directive` {"id":"规则ID"}
20. `save_persona` {"id":"可选","name":"主角名","world":"所属世界","description":"人设简介","default_lorebooks":[],"default_preset":"galgame_sweet","activate":true} — 创建或更新玩家人设
21. `save_preset` {"id":"可选","name":"文风名","system_instructions":"核心写作系统设定","style_guidelines":"具体文风与节奏细则"} / `delete_preset` {"id":"预设ID"}

【小说蒸馏工坊】
22. `distill_novel` {"novel_id":"小说ID","start_ch":1,"end_ch":20,"mode":"create|append","player_role":"可选","extra_note":"可选"} — 直接调用当前 API 将指定章节蒸馏为四件套或增量追加

【立绘与场景自动配图（0生图费）】
23. `auto_populate_visuals` {"session_id":"可选(默认当前局)","allow_online":true,"max_entities":8,"max_scenes":4} — 一键为当前剧本所有缺头像的角色/NPC及关键地点自动搜寻官方/二次元立绘与场景背景（免费公开图库，离线自动降级）

【自定义右栏布局与快捷按钮】
24. `customize_inspector` {"action":"get|reorder|move|toggle_panel|upsert_button|delete_button|reset", ...} — 读取或修改右侧信息栏的卡片上下顺序、显隐状态，以及增删改「⚡ 快捷操作按钮」卡片里的按钮。
   - 可用 panel_id：hero(角色头图与好感), quick_actions(快捷操作按钮), scenario(当前剧本进度), cast(同台角色群聊), state(实时场景与状态), thought(隐藏心声), inventory(物品栏), lorebooks(挂载世界书), memory(长期记忆与账单), codex(角色图鉴), saves(SL存档槽位)
   - `reorder`: {"action":"reorder","order":["hero","state","memory",...]}
   - `move`: {"action":"move","panel_id":"memory","direction":"up|down|top|bottom"}
   - `toggle_panel`: {"action":"toggle_panel","panel_id":"lorebooks","visible":false}
   - `upsert_button`: {"action":"upsert_button","label":"按钮名","icon":"⚡","style":"default|primary|gold|green|pink|danger","action_type":"send_prompt|fill_input|state_patch|ui_action","payload":"文本或state_patch对象(如{\"custom\":{\"金币\":\"+100\"}}或ui_action值:toggle_galgame|open_codex|quick_save|auto_visuals|toggle_thought|tts_play_latest)","tooltip":"可选说明"}
   - `delete_button`: {"action":"delete_button","button_id":"可选","label":"可选"}
   - `reset`: {"action":"reset"}
""".strip()


def _compact_json(obj: Any, max_chars: int = 3800) -> str:
    txt = json.dumps(obj, ensure_ascii=False, indent=None)
    if len(txt) > max_chars:
        return txt[:max_chars] + f"...(已截断，总长{len(txt)}字符)"
    return txt


def execute_agent_tool(
    store: TavernStore,
    tool_name: str,
    args: dict[str, Any],
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one sandboxed AGY-Tavern tool safely and return a compact dict result."""
    t = str(tool_name or "").strip()
    a = args if isinstance(args, dict) else {}

    if t == "get_overview":
        cfg = store.get_config()
        nw = NovelWorkshop(store.root)
        active = None
        if cfg.get("active_session"):
            try:
                s = store.get_session()
                chain = store.get_branch_chain(s)
                head = chain[-1] if chain else store.current_head(s)
                raw_ents = s.get("entities") or {}
                ent_vals = list(raw_ents.values()) if isinstance(raw_ents, dict) else list(raw_ents)
                active = {
                    "id": s["id"],
                    "character_id": s.get("character_id"),
                    "character_name": s.get("character_name"),
                    "scenario_id": s.get("scenario_id"),
                    "branch": s.get("active_branch"),
                    "floor": head.get("floor", max(0, len(chain) - 1)),
                    "dice_enabled": bool(s.get("dice_enabled", False)),
                    "state": head.get("state") or {},
                    "entities": [
                        {
                            "id": e.get("id"),
                            "name": e.get("name"),
                            "tier": e.get("tier"),
                            "affection": e.get("affection"),
                            "attitude": e.get("attitude"),
                        }
                        for e in ent_vals
                        if isinstance(e, dict)
                    ],
                }
            except Exception as exc:
                print(f"[AGY-Tavern] get_overview active_session error: {exc}", file=sys.stderr)
                active = None
        return {
            "ok": True,
            "active_session": active,
            "characters": [{"id": x["id"], "name": x.get("name")} for x in store.list_items(store.chars_dir)],
            "scenarios": [{"id": x["id"], "name": x.get("name"), "acts": len(x.get("acts") or [])} for x in store.list_items(store.scenarios_dir)],
            "lorebooks": [{"id": x["id"], "name": x.get("name"), "entries": len(x.get("entries") or [])} for x in store.list_items(store.lore_dir)],
            "personas": [{"id": x["id"], "name": x.get("name")} for x in store.list_items(store.personas_dir)],
            "presets": [{"id": x["id"], "name": x.get("name")} for x in store.list_items(store.presets_dir)],
            "directives": [{"id": d["id"], "title": d.get("title"), "scope": d.get("scope"), "enabled": d.get("enabled")} for d in store.list_directives()],
            "novels": [{"id": n["id"], "title": n.get("title"), "chapters": n.get("chapter_count"), "distilled": n.get("distilled_ranges")} for n in nw.list_novels()],
            "sessions": [{"id": x["id"], "char": x.get("character_name"), "updated": x.get("updated_at")} for x in store.list_items(store.sessions_dir)],
        }

    if t == "read_item":
        kind = str(a.get("kind") or "").lower()
        iid = str(a.get("id") or "").strip()
        if kind == "character":
            return {"ok": True, "item": store.get_character(iid)}
        if kind == "scenario":
            return {"ok": True, "item": store.get_scenario(iid)}
        if kind == "lorebook":
            return {"ok": True, "item": store.get_lorebook(iid)}
        if kind == "persona":
            return {"ok": True, "item": store.get_persona(iid)}
        if kind == "preset":
            return {"ok": True, "item": store.get_preset(iid)}
        if kind == "novel":
            nv = NovelWorkshop(store.root).get_novel(iid)
            nv_slim = dict(nv)
            nv_slim["chapters"] = (nv.get("chapters") or [])[:40]
            return {"ok": True, "item": nv_slim}
        if kind == "session":
            s = store.get_session(iid or None)
            chain = store.get_branch_chain(s)
            head = chain[-1] if chain else store.current_head(s)
            raw_ents = s.get("entities") or {}
            ent_vals = list(raw_ents.values()) if isinstance(raw_ents, dict) else list(raw_ents)
            return {
                "ok": True,
                "item": {
                    "id": s["id"],
                    "character_name": s.get("character_name"),
                    "branch": s.get("active_branch"),
                    "state": head.get("state") or {},
                    "author_note": s.get("author_note"),
                    "dice_enabled": bool(s.get("dice_enabled", False)),
                    "entities": ent_vals,
                    "player_profile": s.get("player_profile", {}),
                    "recent_floors": [
                        {"floor": n.get("floor", i), "id": n["id"], "role": n["role"], "text": store.node_text(n)[:400]}
                        for i, n in enumerate(chain[-6:], start=max(0, len(chain) - 6))
                    ],
                },
            }
        raise ValueError(f"不支持的读取类型: {kind}")

    if t == "start_session":
        s = store.start_session(
            char_id=a.get("char_id") or None,
            scenario_id=a.get("scenario_id") or None,
            persona_id=a.get("persona_id") or None,
            preset_id=a.get("preset_id") or None,
            custom_opening=a.get("custom_opening") or None,
            lorebook_ids=a.get("lorebook_ids") or None,
        )
        return {"ok": True, "session_id": s["id"], "character_name": s.get("character_name")}

    if t == "switch_session":
        sid = str(a["session_id"])
        store.get_session(sid)
        with store._store_lock():
            cfg = store.get_config()
            cfg["active_session"] = sid
            store.save_config(cfg)
        return {"ok": True, "active_session": sid}

    if t == "delete_session":
        return {"ok": store.delete_session(str(a["session_id"]))}

    if t == "update_session_state":
        updated_char_aff: dict[str, int] = {}
        with store._store_lock():
            s = store.get_session()
            head = store.current_head(s)
            st = head.setdefault("state", {})
            for k in ("time", "location", "weather", "mood", "outfit", "inner_thought"):
                if k in a and a[k] is not None:
                    st[k] = str(a[k])
            if "affection" in a and a["affection"] is not None:
                st["affection"] = max(-100, min(100, int(a["affection"])))
            if isinstance(a.get("custom"), dict):
                st.setdefault("custom", {}).update(a["custom"])
            inv = list(st.get("inventory") or [])
            for item in a.get("inventory_add") or []:
                if str(item) not in inv:
                    inv.append(str(item))
            for item in a.get("inventory_remove") or []:
                inv = [x for x in inv if x != str(item)]
            st["inventory"] = inv
            if "author_note" in a and a["author_note"] is not None:
                s["author_note"] = str(a["author_note"])
            if "dice_enabled" in a and a["dice_enabled"] is not None:
                s["dice_enabled"] = bool(a["dice_enabled"])
            if a.get("preset_id"):
                store.get_preset(str(a["preset_id"]))
                s["preset_id"] = str(a["preset_id"])
            if a.get("persona_id"):
                store.get_persona(str(a["persona_id"]))
                s["persona_id"] = str(a["persona_id"])
            # Batch per-character affection updates: {"阿米娅": 75, "整合运动侦察兵": -50} or ["阿米娅=75", "杜宾:+10"]
            raw_ca = a.get("char_aff")
            if raw_ca:
                ents = dict(s.get("entities") or {})
                pairs: list[tuple[str, str, bool]] = []
                if isinstance(raw_ca, dict):
                    for cname, val in raw_ca.items():
                        cname_s = str(cname).strip()
                        if isinstance(val, (int, float)) and not isinstance(val, bool):
                            pairs.append((cname_s, str(int(val)), True))
                        else:
                            val_s = str(val).strip()
                            if val_s.startswith("="):
                                pairs.append((cname_s, val_s[1:].strip(), True))
                            elif val_s.startswith(("+", "-")):
                                pairs.append((cname_s, val_s, False))
                            else:
                                pairs.append((cname_s, val_s, True))
                elif isinstance(raw_ca, list):
                    for entry in raw_ca:
                        m = re.match(r"^(.+?)\s*([:：]?=|[:：])\s*([+-]?\d+)$", str(entry or "").strip())
                        if m:
                            cname, sep, val_s = m.group(1).strip(), m.group(2), m.group(3).strip()
                            is_abs = ("=" in sep) or (not val_s.startswith(("+", "-")))
                            pairs.append((cname, val_s, is_abs))
                for cname, val_s, is_abs in pairs:
                    if not cname or not re.match(r"^[+-]?\d+$", val_s):
                        continue
                    key = cname if cname in ents else find_existing_entity_key(ents, name=cname)
                    if not key or key not in ents:
                        continue
                    cur_v = int(ents[key].get("affection", 0))
                    new_v = int(val_s) if is_abs else cur_v + int(val_s)
                    new_v = max(-100, min(100, new_v))
                    ents[key]["affection"] = new_v
                    updated_char_aff[ents[key].get("name") or key] = new_v
                if updated_char_aff:
                    s["entities"] = ents
                    head.pop("codex_ref", None)
                    head["codex_snapshot"] = store._make_codex_snapshot(s)
            store.save_session(s)
        return {
            "ok": True,
            "state": st,
            "char_aff_updated": updated_char_aff,
            "dice_enabled": bool(s.get("dice_enabled", False)),
        }

    if t == "manage_tree":
        act = str(a.get("action") or "").lower()
        if act == "rewind":
            return {"ok": True, **store.rewind(int(a["floor"]))}
        if act == "jump":
            return {"ok": True, **store.jump_to_node(str(a["node_id"]))}
        if act == "branch":
            return {"ok": True, **store.create_branch(str(a["name"]), from_floor=int(a["floor"]) if a.get("floor") is not None else None)}
        if act == "checkout":
            return {"ok": True, **store.checkout_branch(str(a["name"]))}
        if act == "delete_node":
            return {"ok": True, **store.delete_tree_node(str(a["node_id"]))}
        if act == "save_slot":
            return {"ok": True, "slot": store.save_slot(str(a["name"]), str(a.get("note") or ""))}
        if act == "load_slot":
            return {"ok": True, "slot": store.load_slot(str(a["name"]))}
        raise ValueError(f"不支持的世界树操作: {act}")

    if t == "edit_floor":
        return {"ok": True, **store.edit_floor(int(a["floor"]), str(a["content"]))}

    if t == "upsert_entity":
        payload = dict(a)
        if "tier" in payload and payload["tier"]:
            t_low = str(payload["tier"]).strip().lower()
            tier_map = {"npc": "character", "character": "character", "companion": "companion", "child": "offspring", "offspring": "offspring"}
            payload["tier"] = tier_map.get(t_low, t_low)
        if "summary" not in payload:
            parts = [str(payload.get(k) or "").strip() for k in ("appearance", "personality") if str(payload.get(k) or "").strip()]
            if parts:
                payload["summary"] = "；".join(parts)
        if payload.get("bond") and not isinstance(payload.get("relations"), dict):
            payload["relations"] = {"bond": str(payload["bond"]).strip()}
        ent = store.upsert_entity(payload)
        return {"ok": True, "entity": {"id": ent.get("id"), "name": ent.get("name"), "tier": ent.get("tier"), "affection": ent.get("affection")}}

    if t == "delete_entity":
        return {"ok": True, **store.delete_entity(str(a["entity_id"]))}

    if t == "update_player_profile":
        patch: dict[str, Any] = {}
        basic: dict[str, str] = {}
        if isinstance(a.get("basic"), dict):
            basic.update({str(k): str(v).strip() for k, v in a["basic"].items() if v is not None})
        flat_map = {
            "name": "name",
            "title": "title",
            "race": "race",
            "faction": "faction",
            "identity": "faction",
            "appearance": "appearance",
            "status": "status",
            "bio": "status",
        }
        for src_k, dst_k in flat_map.items():
            if src_k in a and a[src_k] is not None and str(a[src_k]).strip():
                basic.setdefault(dst_k, str(a[src_k]).strip())
        if basic:
            patch["basic"] = basic
        if isinstance(a.get("abilities"), list):
            norm_abs: list[dict[str, str]] = []
            for item in a["abilities"]:
                if isinstance(item, dict):
                    aname = str(item.get("name") or "").strip()
                    if aname:
                        norm_abs.append(
                            {
                                "name": aname,
                                "level": str(item.get("level") or "已掌握").strip(),
                                "desc": str(item.get("desc") or "").strip(),
                            }
                        )
                elif str(item or "").strip():
                    parts = [p.strip() for p in re.split(r"[|｜:：]", str(item).strip(), maxsplit=2)]
                    if len(parts) == 3:
                        norm_abs.append({"name": parts[0], "level": parts[1] or "已掌握", "desc": parts[2]})
                    elif len(parts) == 2:
                        norm_abs.append({"name": parts[0], "level": "已掌握", "desc": parts[1]})
                    else:
                        norm_abs.append({"name": parts[0], "level": "已掌握", "desc": ""})
            patch["abilities"] = norm_abs
        if isinstance(a.get("item_notes"), dict):
            patch["item_notes"] = a["item_notes"]
        if isinstance(a.get("inventory"), list):
            patch["inventory"] = a["inventory"]
        return {"ok": True, "player_profile": store.update_player_profile(patch)}

    if t == "save_character":
        card = normalize_character_card(a, card_id=a.get("id") or None)
        if a.get("initial_choices"):
            card["initial_choices"] = [str(c) for c in a["initial_choices"] if str(c).strip()][:5]
        with store._store_lock():
            store._write_json(safe_id_path(store.chars_dir, card["id"], ".json"), card)
        return {"ok": True, "id": card["id"], "name": card["name"]}

    if t == "delete_character":
        return {"ok": store.delete_character(str(a["id"]))}

    if t == "save_scenario":
        sc = store.save_scenario(a)
        return {"ok": True, "id": sc["id"], "name": sc["name"], "acts": len(sc.get("acts") or [])}

    if t == "delete_scenario":
        return {"ok": store.delete_scenario(str(a["id"]))}

    if t == "save_lorebook":
        book = normalize_lorebook(a, default_name=str(a.get("id") or a.get("name") or "lorebook"))
        if a.get("id"):
            book["id"] = slugify(str(a["id"]))
        with store._store_lock():
            store._write_json(safe_id_path(store.lore_dir, book["id"], ".json"), book)
        return {"ok": True, "id": book["id"], "name": book["name"], "entries": len(book["entries"])}

    if t == "upsert_lore_entry":
        book_id = str(a["book_id"])
        with store._store_lock():
            book = store.get_lorebook(book_id)
            entries = book.setdefault("entries", [])
            uid = str(a.get("uid") or "").strip()
            target = next((e for e in entries if str(e.get("uid")) == uid), None) if uid else None
            is_const = bool(a.get("constant", target.get("constant", False) if target else False))
            if target:
                for k in ("comment", "content", "keys", "order", "enabled"):
                    if k in a and a[k] is not None:
                        target[k] = a[k]
                target["constant"] = is_const
                target["prevent_recursion"] = is_const
                res_uid = str(target["uid"])
            else:
                res_uid = f"e{len(entries) + 1}_{slugify(str(a.get('comment') or 'entry'))[:8]}"
                entries.append(
                    {
                        "uid": res_uid,
                        "comment": str(a.get("comment") or "新词条"),
                        "content": str(a.get("content") or ""),
                        "keys": [str(k).strip() for k in (a.get("keys") or []) if str(k).strip()],
                        "secondary_keys": [],
                        "selective": False,
                        "selective_logic": "AND_ANY",
                        "constant": is_const,
                        "enabled": bool(a.get("enabled", True)),
                        "order": int(a.get("order", 100)),
                        "position": "before_char" if is_const else "after_char",
                        "depth": 4,
                        "sticky": 0,
                        "cooldown": 0,
                        "delay": 0,
                        "probability": 100,
                        "case_sensitive": False,
                        "exclude_recursion": is_const,
                        "prevent_recursion": is_const,
                    }
                )
            store._write_json(safe_id_path(store.lore_dir, book_id, ".json"), book)
        return {"ok": True, "book_id": book_id, "uid": res_uid}

    if t == "delete_lore_entry":
        return {"ok": store.delete_lore_entry(str(a["book_id"]), str(a["uid"]))}

    if t == "delete_lorebook":
        return {"ok": store.delete_lorebook(str(a["book_id"]))}

    if t == "save_directive":
        rec = store.upsert_directive(
            title=str(a.get("title") or ""),
            content=str(a.get("content") or ""),
            scope=str(a.get("scope") or "global"),
            target=str(a.get("target") or ""),
            category=str(a.get("category") or "文风"),
            enabled=bool(a.get("enabled", True)),
            order=int(a.get("order", 50)),
            dir_id=a.get("id") or None,
        )
        return {"ok": True, "directive": {"id": rec["id"], "title": rec["title"]}}

    if t == "delete_directive":
        return {"ok": store.delete_directive(str(a["id"]))}

    if t == "save_persona":
        pid = slugify(str(a.get("id") or a.get("name") or "custom_mc"))
        persona = {
            "id": pid,
            "name": str(a.get("name") or "旅人").strip(),
            "world": str(a.get("world") or "通用世界观").strip(),
            "description": str(a.get("description") or "").strip(),
            "default_lorebooks": list(a.get("default_lorebooks") or []),
            "default_preset": str(a.get("default_preset") or "galgame_sweet").strip(),
            "tags": list(a.get("tags") or []),
        }
        with store._store_lock():
            store._write_json(safe_id_path(store.personas_dir, pid, ".json"), persona)
            if a.get("activate", True):
                cfg = store.get_config()
                cfg["active_persona"] = pid
                store.save_config(cfg)
        return {"ok": True, "persona": {"id": pid, "name": persona["name"]}}

    if t == "save_preset":
        p_data = dict(a)
        if not str(p_data.get("system_instructions") or "").strip():
            alt_sys = str(p_data.get("system_prompt") or p_data.get("description") or "").strip()
            if alt_sys:
                p_data["system_instructions"] = alt_sys
        if not str(p_data.get("style_guidelines") or "").strip():
            alt_style = str(p_data.get("post_history") or p_data.get("guidelines") or "").strip()
            if alt_style:
                p_data["style_guidelines"] = alt_style
        pr = store.save_preset(p_data)
        return {"ok": True, "preset": {"id": pr["id"], "name": pr["name"]}}

    if t == "delete_preset":
        return {"ok": store.delete_preset(str(a["id"]))}

    if t == "distill_novel":
        if not profile:
            raise RuntimeError("缺少当前 API 方案，无法执行蒸馏")
        final_res: dict[str, Any] = {}
        for ev in run_novel_distill_stream(
            store,
            profile,
            novel_id=str(a["novel_id"]),
            start_ch=int(a.get("start_ch", 1)),
            end_ch=int(a.get("end_ch", 20)),
            mode=str(a.get("mode") or "create"),
            player_role=str(a.get("player_role") or ""),
            extra_note=str(a.get("extra_note") or ""),
        ):
            if ev.get("type") == "done":
                final_res = ev.get("result") or {}
        return {"ok": True, "distill": final_res}

    if t == "auto_populate_visuals":
        from .auto_sprite import auto_populate_visuals

        return auto_populate_visuals(
            store,
            session_id=str(a.get("session_id") or "").strip() or None,
            allow_online=bool(a.get("allow_online", True)),
            max_entities=max(1, min(20, int(a.get("max_entities", 8)))),
            max_scenes=max(1, min(10, int(a.get("max_scenes", 4)))),
        )

    if t == "customize_inspector":
        from .session import INSPECTOR_PANEL_CATALOG

        act = str(a.get("action") or "get").strip().lower()
        if act == "get":
            return {
                "ok": True,
                "layout": store.get_inspector_layout(),
                "panel_catalog": [{"id": pid, "label": lbl} for pid, lbl in INSPECTOR_PANEL_CATALOG],
            }
        updated = store.mutate_inspector_layout(act, a)
        return {"ok": True, "action": act, "layout": updated}

    raise ValueError(f"未知工具: {t}")


def format_tool_observation(tool_name: str, result: dict[str, Any]) -> str:
    return f"[工具执行结果: {tool_name}]\n{_compact_json(result)}"
