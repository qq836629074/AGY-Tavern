"""Sandboxed tool registry for AGY-Tavern AI Copilot (operates strictly via TavernStore/NovelWorkshop)."""

from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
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

【大型角色卡分析与媒体绑定（省流安全，严禁直接整卡倾倒）】
25. `grep_assets` {"query":"关键词或正则","scope":"all|characters|character_book|lorebooks|presets|scenarios|session","target_id":"可选对象ID","regex":false,"case_sensitive":false,"max_matches":25,"context_chars":80} — 在角色卡、内嵌世界书、独立世界书、预设、剧本与当前存档中高速检索关键词或正则，返回带字段名/行号/精简上下文片段的命中列表（避免整卡爆上下文）
26. `extract_asset_image_urls` {"kind":"character|lorebook|session|all","id":"对象ID(session/all可省略)","include_character_book":true,"max_urls":60} — 提取角色卡或世界书中的全部立绘/头像/背景图片 URL（支持纯 https 链接、Markdown `![](url)`、HTML `<img src>`、CSS `url(...)`、ST Card V3 assets/extensions），并附带每条 URL 前后约 40 字上下文以辨认角色与情绪
27. `apply_media_from_url` {"url":"https://...","target_type":"character|entity|persona|scene","target_id":"角色ID/实体ID或姓名/人设ID/场景名","media_type":"sprite|avatar|background","emotion":"normal|happy|angry|sad|shy|surprised|...(sprite时填)","session_id":"可选"} — 安全下载外部图片（强制 http/https + 防 SSRF 内网拦截 + 10MB 上限 + PNG/JPG/WEBP/GIF 魔数校验，失败绝不覆盖现有图），落盘到本地 data/avatars/ 或 data/scenes/ 并完成绑定
28. `inspect_card_internals` {"id":"角色卡ID","max_entries_preview":30} — 结构化剖析大型角色卡内部构造（绝不输出原始整卡）：汇总内嵌 character_book 词条分组与体量、识别 regex_scripts / MVU 变量块 / 状态栏模板 / 脚本块，并自动推断可转换为 AGY 原生自定义右栏（customize_inspector）、状态字段与导演规则（save_directive）的迁移建议
29. `append_act` {"title":"新幕标题","goal":"本幕核心目标","hints":"可选剧情提示","location":"可选地点","time":"可选时间","scenario_id":"可选(默认当前局)","activate":true} — 轻量追加 1 幕自由续写剧情到当前剧本（无需用 save_scenario 整份覆盖；所有既有幕均已完成且继续推进时优先使用本工具）
""".strip()


def _is_non_empty_patch_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, dict)):
        return len(val) > 0
    return True


def _backup_existing_json(store: TavernStore, kind: str, obj_id: str, path: Path, keep: int = 10) -> None:
    """Silently snapshot an existing JSON asset to data/.history/<kind>/ before overwrite, keeping latest N."""
    if not path.exists():
        return
    try:
        raw_bytes = path.read_bytes()
        hist_dir = store.data_dir / ".history" / slugify(kind)
        hist_dir.mkdir(parents=True, exist_ok=True)
        safe_key = slugify(obj_id)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        bak_path = hist_dir / f"{safe_key}_{ts}.json"
        bak_path.write_bytes(raw_bytes)
        snaps = sorted(hist_dir.glob(f"{safe_key}_*.json"), key=lambda p: p.name)
        if len(snaps) > keep:
            for stale in snaps[:-keep]:
                try:
                    stale.unlink()
                except OSError:
                    pass
    except OSError:
        pass


CHARACTER_ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        # AGY-Tavern native / extended fields
        "id",
        "genre",
        "avatar",
        "initial_state",
        "initial_choices",
        "codex_schema",
        "regex_scripts",
        "era_sanitized",
        # SillyTavern Character Card V1 / V2 / V3 standard fields
        "spec",
        "spec_version",
        "data",
        "name",
        "description",
        "personality",
        "scenario",
        "first_mes",
        "alternate_greetings",
        "group_only_greetings",
        "mes_example",
        "system_prompt",
        "post_history_instructions",
        "creator_notes",
        "creator_notes_multilingual",
        "creator",
        "character_version",
        "nickname",
        "source",
        "creation_date",
        "modification_date",
        "tags",
        "character_book",
        "extensions",
        "assets",
        "creatorcomment",
    }
)


def _filter_character_patch_fields(raw_args: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Filter save_character args against CHARACTER_ALLOWED_FIELDS and collect unknown keys."""
    cleaned: dict[str, Any] = {}
    ignored: list[str] = []
    for k, v in raw_args.items():
        if k not in CHARACTER_ALLOWED_FIELDS:
            ignored.append(str(k))
            continue
        if k == "data" and isinstance(v, dict):
            sub_clean: dict[str, Any] = {}
            for sk, sv in v.items():
                if sk == "data" or sk not in CHARACTER_ALLOWED_FIELDS:
                    ignored.append(f"data.{sk}")
                else:
                    sub_clean[sk] = sv
            cleaned["data"] = sub_clean
        else:
            cleaned[k] = v
    return cleaned, ignored


def _merge_existing_character(old_card: dict[str, Any], patch_args: dict[str, Any], card_id: str) -> dict[str, Any]:
    """Incrementally merge non-empty fields from patch_args into an existing character card."""
    merged = copy.deepcopy(old_card)
    merged["id"] = card_id
    src_data = patch_args.get("data") if isinstance(patch_args.get("data"), dict) else {}
    combined_src: dict[str, Any] = {}
    for k, v in patch_args.items():
        if k != "data" and k in CHARACTER_ALLOWED_FIELDS:
            combined_src[k] = v
    for k, v in src_data.items():
        if k != "data" and k in CHARACTER_ALLOWED_FIELDS:
            combined_src[k] = v

    for k, v in combined_src.items():
        if k == "id" or k not in CHARACTER_ALLOWED_FIELDS or not _is_non_empty_patch_value(v):
            continue
        if k == "character_book" and isinstance(v, dict):
            book_name = str(merged.get("name") or combined_src.get("name") or card_id).strip()
            merged["character_book"] = normalize_lorebook(v, default_name=f"{book_name}_book")
        elif k == "initial_state" and isinstance(v, dict):
            old_st = merged.get("initial_state") if isinstance(merged.get("initial_state"), dict) else {}
            merged["initial_state"] = {**old_st, **v}
        elif k == "extensions" and isinstance(v, dict):
            old_ext = merged.get("extensions") if isinstance(merged.get("extensions"), dict) else {}
            merged["extensions"] = {**old_ext, **v}
            if isinstance(v.get("regex_scripts"), list) and v["regex_scripts"]:
                merged["regex_scripts"] = v["regex_scripts"]
        elif k == "initial_choices" and isinstance(v, list):
            cleaned = [str(c).strip() for c in v if str(c).strip()][:5]
            if cleaned:
                merged["initial_choices"] = cleaned
        elif k in ("tags", "alternate_greetings") and isinstance(v, list):
            cleaned = [str(x) for x in v if str(x).strip()]
            if cleaned:
                merged[k] = cleaned
        elif isinstance(v, str):
            merged[k] = v.strip()
        else:
            merged[k] = copy.deepcopy(v)
    return merged


def _merge_existing_lorebook(old_book: dict[str, Any], patch_args: dict[str, Any], book_id: str) -> dict[str, Any]:
    """Incrementally merge non-empty fields from patch_args into an existing lorebook."""
    merged = copy.deepcopy(old_book)
    merged["id"] = book_id
    raw_entries = patch_args.get("entries")
    has_non_empty_entries = (
        (isinstance(raw_entries, list) and len(raw_entries) > 0)
        or (isinstance(raw_entries, dict) and len(raw_entries) > 0)
    )
    if has_non_empty_entries:
        norm = normalize_lorebook(
            patch_args,
            default_name=str(patch_args.get("name") or old_book.get("name") or book_id),
        )
        merged["entries"] = norm["entries"]
    for k in ("name",):
        if _is_non_empty_patch_value(patch_args.get(k)):
            merged[k] = str(patch_args[k]).strip()
    for k in ("scan_depth", "max_recursion_steps", "token_budget"):
        if k in patch_args and patch_args[k] is not None:
            merged[k] = int(patch_args[k])
    if "recursive_scanning" in patch_args and patch_args["recursive_scanning"] is not None:
        merged["recursive_scanning"] = bool(patch_args["recursive_scanning"])
    for k, v in patch_args.items():
        if k in ("id", "name", "entries", "scan_depth", "recursive_scanning", "max_recursion_steps", "token_budget"):
            continue
        if _is_non_empty_patch_value(v):
            merged[k] = copy.deepcopy(v)
    return merged


def _compact_json(obj: Any, max_chars: int = 3800) -> str:
    txt = json.dumps(obj, ensure_ascii=False, indent=None)
    if len(txt) > max_chars:
        return txt[:max_chars] + f"...(已截断，总长{len(txt)}字符)"
    return txt


# =============================================================================
# v0.5.0 Large-Card Copilot Tools: grep_assets / extract_asset_image_urls /
# apply_media_from_url / inspect_card_internals
# =============================================================================

MAX_MEDIA_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MB strict cap

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".lan", ".home", ".arpa")
_METADATA_IPS = frozenset({"169.254.169.254", "100.100.100.200", "169.254.170.2", "fd00:ec2::254"})
_IMAGE_EXT_HINT_RE = re.compile(
    r"\.(?:png|jpe?g|webp|gif|avif|bmp|svg)(?:[?#].*)?$", re.IGNORECASE
)
_IMAGE_URL_HOST_OR_PARAM_HINT_RE = re.compile(
    r"(?:catbox\.moe|imgur\.com|postimg\.cc|i\.pximg\.net|ibb\.co|imgbb\.com|pixiv\.cat|"
    r"format=(?:png|jpe?g|webp|gif)|(?:sprite|avatar|portrait|立绘|头像|背景|cg|bg))",
    re.IGNORECASE,
)


def _compile_search_pattern(query: str, is_regex: bool, case_sensitive: bool) -> re.Pattern[str]:
    q = str(query or "").strip()
    if not q:
        raise ValueError("缺少检索关键词或正则 query")
    flags = 0 if case_sensitive else re.IGNORECASE
    # Support JS-style /pattern/flags automatically
    slash_m = re.match(r"^/(.+)/([ims]*)$", q)
    if slash_m:
        pat, fstr = slash_m.group(1), slash_m.group(2)
        flags = 0
        if "i" in fstr:
            flags |= re.IGNORECASE
        if "m" in fstr:
            flags |= re.MULTILINE
        if "s" in fstr:
            flags |= re.DOTALL
        try:
            return re.compile(pat, flags)
        except re.error as exc:
            raise ValueError(f"正则表达式无效: {exc}") from exc
    if is_regex:
        try:
            return re.compile(q, flags)
        except re.error as exc:
            raise ValueError(f"正则表达式无效: {exc}") from exc
    return re.compile(re.escape(q), flags)


def _iter_text_fields(obj: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Flatten nested JSON structures into bounded (field_path, text) pairs."""
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        if obj.strip():
            out.append((prefix or "text", obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{prefix}.{k}" if prefix else str(k)
            out.extend(_iter_text_fields(v, sub))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            sub = f"{prefix}[{i}]"
            out.extend(_iter_text_fields(v, sub))
    return out


def _load_all_json(store: TavernStore, folder: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not folder.is_dir():
        return items
    for p in sorted(folder.glob("*.json")):
        try:
            obj = store._read_json(p)
            if isinstance(obj, dict):
                obj.setdefault("id", p.stem)
                items.append(obj)
        except Exception:
            continue
    return items


def _grep_assets(store: TavernStore, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    scope = str(args.get("scope") or "all").strip().lower()
    target_id = str(args.get("target_id") or "").strip()
    is_regex = bool(args.get("regex", False))
    case_sensitive = bool(args.get("case_sensitive", False))
    max_matches = max(1, min(60, int(args.get("max_matches", 25))))
    ctx_chars = max(20, min(240, int(args.get("context_chars", 80))))

    valid_scopes = {"all", "characters", "character_book", "lorebooks", "presets", "scenarios", "session"}
    if scope not in valid_scopes:
        raise ValueError(f"不支持的检索范围 scope={scope!r}，可选：{', '.join(sorted(valid_scopes))}")

    pattern = _compile_search_pattern(query, is_regex, case_sensitive)
    matches: list[dict[str, Any]] = []
    total_matches = 0

    def scan_text(sc_name: str, item_id: str, item_name: str, field: str, text: str) -> None:
        nonlocal total_matches
        if not text:
            return
        for m in pattern.finditer(text):
            total_matches += 1
            if len(matches) >= max_matches:
                continue
            start, end = m.start(), m.end()
            line_no = text.count("\n", 0, start) + 1
            s0 = max(0, start - ctx_chars)
            s1 = min(len(text), end + ctx_chars)
            snippet = re.sub(r"\s+", " ", text[s0:s1]).strip()
            if s0 > 0:
                snippet = "…" + snippet
            if s1 < len(text):
                snippet = snippet + "…"
            matches.append(
                {
                    "scope": sc_name,
                    "item_id": item_id,
                    "item_name": item_name,
                    "field": field,
                    "line": line_no,
                    "match": m.group(0)[:120],
                    "snippet": snippet[: ctx_chars * 2 + 120],
                }
            )

    def scan_book_entries(sc_name: str, book_id: str, book_name: str, book: dict[str, Any]) -> None:
        for idx, entry in enumerate(book.get("entries") or []):
            if not isinstance(entry, dict):
                continue
            uid = str(entry.get("uid", idx))
            comment = str(entry.get("comment") or f"entry_{uid}")
            eprefix = f"entries[{uid}:{comment[:24]}]"
            scan_text(sc_name, book_id, book_name, f"{eprefix}.comment", comment)
            keys_s = ", ".join(str(k) for k in (entry.get("keys") or []))
            if keys_s:
                scan_text(sc_name, book_id, book_name, f"{eprefix}.keys", keys_s)
            sec_s = ", ".join(str(k) for k in (entry.get("secondary_keys") or []))
            if sec_s:
                scan_text(sc_name, book_id, book_name, f"{eprefix}.secondary_keys", sec_s)
            scan_text(sc_name, book_id, book_name, f"{eprefix}.content", str(entry.get("content") or ""))

    if scope in ("all", "characters", "character_book"):
        cards = [store.get_character(target_id)] if (target_id and scope in ("characters", "character_book")) else _load_all_json(store, store.chars_dir)
        for card in cards:
            cid = str(card.get("id") or "")
            if target_id and scope == "all" and cid != target_id:
                continue
            cname = str(card.get("name") or cid)
            if scope in ("all", "characters"):
                for f in (
                    "name",
                    "description",
                    "personality",
                    "scenario",
                    "first_mes",
                    "mes_example",
                    "system_prompt",
                    "post_history_instructions",
                    "creator_notes",
                ):
                    scan_text("characters", cid, cname, f, str(card.get(f) or ""))
                for gi, g in enumerate(card.get("alternate_greetings") or []):
                    scan_text("characters", cid, cname, f"alternate_greetings[{gi}]", str(g or ""))
                for ri, rscript in enumerate(card.get("regex_scripts") or []):
                    for sf, stxt in _iter_text_fields(rscript, f"regex_scripts[{ri}]"):
                        scan_text("characters", cid, cname, sf, stxt)
            cb = card.get("character_book")
            if isinstance(cb, dict):
                scan_book_entries("character_book", cid, f"{cname}::character_book", cb)

    if scope in ("all", "lorebooks"):
        books = [store.get_lorebook(target_id)] if (target_id and scope == "lorebooks") else _load_all_json(store, store.lore_dir)
        for book in books:
            bid = str(book.get("id") or "")
            if target_id and scope == "all" and bid != target_id:
                continue
            bname = str(book.get("name") or bid)
            scan_text("lorebooks", bid, bname, "name", bname)
            scan_book_entries("lorebooks", bid, bname, book)

    if scope in ("all", "presets"):
        presets = [store.get_preset(target_id)] if (target_id and scope == "presets") else _load_all_json(store, store.presets_dir)
        for pr in presets:
            pid = str(pr.get("id") or "")
            if target_id and scope == "all" and pid != target_id:
                continue
            pname = str(pr.get("name") or pid)
            for sf, stxt in _iter_text_fields(pr):
                scan_text("presets", pid, pname, sf, stxt)

    if scope in ("all", "scenarios"):
        scenarios = [store.get_scenario(target_id)] if (target_id and scope == "scenarios") else _load_all_json(store, store.scenarios_dir)
        for sc in scenarios:
            sid = str(sc.get("id") or "")
            if target_id and scope == "all" and sid != target_id:
                continue
            sname = str(sc.get("name") or sid)
            for sf, stxt in _iter_text_fields(sc):
                scan_text("scenarios", sid, sname, sf, stxt)

    if scope in ("all", "session"):
        sess = None
        try:
            if target_id and scope == "session":
                sess = store.get_session(target_id)
            elif store.get_config().get("active_session"):
                sess = store.get_session()
        except Exception:
            sess = None
        if sess:
            sid = str(sess.get("id") or "")
            sname = str(sess.get("character_name") or sid)
            scan_text("session", sid, sname, "author_note", str(sess.get("author_note") or ""))
            for sf, stxt in _iter_text_fields(sess.get("player_profile") or {}, "player_profile"):
                scan_text("session", sid, sname, sf, stxt)
            for ek, ev in (sess.get("entities") or {}).items():
                for sf, stxt in _iter_text_fields(ev, f"entities.{ek}"):
                    scan_text("session", sid, sname, sf, stxt)
            chain = store.get_branch_chain(sess)
            for node in chain[-20:]:
                fl = node.get("floor", 0)
                scan_text("session", sid, sname, f"floor[{fl}].{node.get('role', '')}", store.node_text(node))

    return {
        "ok": True,
        "query": query,
        "scope": scope,
        "total_matches": total_matches,
        "truncated": total_matches > len(matches),
        "matches": matches,
    }


def _infer_media_role_hint(url: str, alt: str, context: str, field: str) -> str:
    blob = f"{url} {alt} {context} {field}".lower()
    if any(k in blob for k in ("background", "backdrop", "scene", "bg_", "/bg/", "背景", "场景")):
        return "background"
    if any(k in blob for k in ("avatar", "icon", "headshot", "头像")):
        return "avatar"
    if any(k in blob for k in ("sprite", "emotion", "expression", "立绘", "表情", "差分", "happy", "angry", "sad", "shy")):
        return "sprite"
    return "unknown"


def _extract_urls_from_text(
    text: str,
    source_kind: str,
    source_id: str,
    field: str,
    records: dict[str, dict[str, Any]],
    max_urls: int,
) -> None:
    if not text or ("http://" not in text and "https://" not in text):
        return

    def add_hit(raw_url: str, start: int, end: int, syntax: str, alt: str = "") -> None:
        url = raw_url.strip().rstrip(".,;:'\")]}》」】>")
        if not url.startswith(("http://", "https://")):
            return
        before = re.sub(r"\s+", " ", text[max(0, start - 42) : start]).strip()
        after = re.sub(r"\s+", " ", text[end : min(len(text), end + 42)]).strip()
        ctx = f"{before} [URL] {after}".strip()
        if url in records:
            records[url]["occurrences"] += 1
            if alt and not records[url]["alt"]:
                records[url]["alt"] = alt[:80]
            return
        if len(records) >= max_urls:
            return
        records[url] = {
            "url": url,
            "source_kind": source_kind,
            "source_id": source_id,
            "field": field,
            "syntax": syntax,
            "alt": alt[:80],
            "context": ctx[:140],
            "hint_role": _infer_media_role_hint(url, alt, ctx, field),
            "occurrences": 1,
        }

    # 1. Markdown image: ![alt](https://...)
    for m in re.finditer(r"!\[([^\]]*)\]\(\s*(https?://[^\s)\"'>]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)", text, re.IGNORECASE):
        add_hit(m.group(2), m.start(), m.end(), "markdown", alt=m.group(1).strip())

    # 2. HTML <img ... src="https://...">
    for m in re.finditer(r"<img\b[^>]*?\bsrc\s*=\s*[\"']?(https?://[^\"'\s>]+)[\"']?[^>]*>", text, re.IGNORECASE):
        tag = m.group(0)
        alt_m = re.search(r"\b(?:alt|title)\s*=\s*[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
        add_hit(m.group(1), m.start(), m.end(), "html_img", alt=alt_m.group(1).strip() if alt_m else "")

    # 3. CSS url(...)
    for m in re.finditer(r"url\(\s*[\"']?(https?://[^\"')\s]+)[\"']?\s*\)", text, re.IGNORECASE):
        add_hit(m.group(1), m.start(), m.end(), "css_url")

    # 4. Plain image URLs
    for m in re.finditer(r"https?://[^\s\"'<>()\[\]{}]+", text, re.IGNORECASE):
        u = m.group(0).rstrip(".,;:'\")]}》」】>")
        if u in records:
            continue
        if _IMAGE_EXT_HINT_RE.search(u) or _IMAGE_URL_HOST_OR_PARAM_HINT_RE.search(u):
            add_hit(u, m.start(), m.end(), "plain_url")


def _extract_asset_image_urls(store: TavernStore, args: dict[str, Any]) -> dict[str, Any]:
    kind = str(args.get("kind") or "character").strip().lower()
    iid = str(args.get("id") or "").strip()
    include_cb = bool(args.get("include_character_book", True))
    max_urls = max(1, min(150, int(args.get("max_urls", 60))))

    if kind not in ("character", "lorebook", "session", "all"):
        raise ValueError(f"不支持的提取类型 kind={kind!r}，可选 character|lorebook|session|all")

    records: dict[str, dict[str, Any]] = {}

    def scan_st_v3_assets(card_obj: dict[str, Any], cid: str) -> None:
        raw_assets = card_obj.get("assets")
        if not isinstance(raw_assets, list):
            ext = card_obj.get("extensions") or {}
            if isinstance(ext, dict) and isinstance(ext.get("assets"), list):
                raw_assets = ext.get("assets")
        if isinstance(raw_assets, list):
            for idx, item in enumerate(raw_assets):
                if not isinstance(item, dict):
                    continue
                uri = str(item.get("uri") or item.get("url") or "").strip()
                if not uri.startswith(("http://", "https://")):
                    continue
                aname = str(item.get("name") or "").strip()
                atype = str(item.get("type") or "").strip()
                if uri not in records and len(records) < max_urls:
                    ctx = f"ST_V3_Asset type={atype or 'asset'} name={aname or idx}"
                    records[uri] = {
                        "url": uri,
                        "source_kind": "character",
                        "source_id": cid,
                        "field": f"assets[{idx}]",
                        "syntax": "st_v3_asset",
                        "alt": aname[:80],
                        "context": ctx[:140],
                        "hint_role": _infer_media_role_hint(uri, aname, ctx, atype),
                        "occurrences": 1,
                    }

    def scan_card(card: dict[str, Any]) -> None:
        cid = str(card.get("id") or "")
        scan_st_v3_assets(card, cid)
        for sf, stxt in _iter_text_fields({k: v for k, v in card.items() if k != "character_book"}):
            _extract_urls_from_text(stxt, "character", cid, sf, records, max_urls)
        if include_cb and isinstance(card.get("character_book"), dict):
            cb = card["character_book"]
            for idx, entry in enumerate(cb.get("entries") or []):
                if not isinstance(entry, dict):
                    continue
                uid = str(entry.get("uid", idx))
                comment = str(entry.get("comment") or f"entry_{uid}")
                _extract_urls_from_text(
                    str(entry.get("content") or ""),
                    "character_book",
                    cid,
                    f"character_book[{uid}:{comment[:24]}]",
                    records,
                    max_urls,
                )

    def scan_lorebook(book: dict[str, Any]) -> None:
        bid = str(book.get("id") or "")
        for idx, entry in enumerate(book.get("entries") or []):
            if not isinstance(entry, dict):
                continue
            uid = str(entry.get("uid", idx))
            comment = str(entry.get("comment") or f"entry_{uid}")
            _extract_urls_from_text(
                str(entry.get("content") or ""),
                "lorebook",
                bid,
                f"entries[{uid}:{comment[:24]}]",
                records,
                max_urls,
            )

    if kind == "character":
        if not iid:
            raise ValueError("kind='character' 时必须提供角色卡 id")
        scan_card(store.get_character(iid))
    elif kind == "lorebook":
        if not iid:
            raise ValueError("kind='lorebook' 时必须提供世界书 id")
        scan_lorebook(store.get_lorebook(iid))
    elif kind == "session":
        sess = store.get_session(iid or None)
        sid = str(sess.get("id") or "")
        chain = store.get_branch_chain(sess)
        for node in chain[-20:]:
            _extract_urls_from_text(
                store.node_text(node),
                "session",
                sid,
                f"floor[{node.get('floor', 0)}]",
                records,
                max_urls,
            )
        if sess.get("character_id"):
            try:
                scan_card(store.get_character(sess["character_id"]))
            except FileNotFoundError:
                pass
        for bid in sess.get("lorebook_ids") or []:
            try:
                scan_lorebook(store.get_lorebook(bid))
            except FileNotFoundError:
                pass
    else:  # all
        for card in _load_all_json(store, store.chars_dir):
            scan_card(card)
        for book in _load_all_json(store, store.lore_dir):
            scan_lorebook(book)

    items = list(records.values())
    return {
        "ok": True,
        "kind": kind,
        "id": iid,
        "count": len(items),
        "urls": items,
    }


_DNS_FAKEIP_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
)


def _is_forbidden_ip(ip_str: str, *, allow_dns_fakeip: bool = False) -> bool:
    """Return True if an IP address is private, loopback, link-local, metadata, multicast, or reserved.

    When `allow_dns_fakeip=True` (DNS answers for public hostnames only, never literal IPs),
    allow Clash/Mihomo/sing-box TUN FakeIP ranges (`198.18.0.0/15`, `fc00::/18`).
    """
    clean_ip = str(ip_str or "").split("%", 1)[0]
    if clean_ip in _METADATA_IPS:
        return True
    try:
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
        if str(addr) in _METADATA_IPS:
            return True
    if (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return True
    # Explicitly block CGNAT / Alibaba Cloud metadata range 100.64.0.0/10
    if isinstance(addr, ipaddress.IPv4Address) and addr in ipaddress.ip_network("100.64.0.0/10"):
        return True
    if allow_dns_fakeip and any(addr in net for net in _DNS_FAKEIP_NETS):
        return False
    if addr.is_private or not addr.is_global:
        return True
    return False


def _validate_media_url_ssrf(url: str) -> str:
    """Validate http/https scheme and block SSRF targets (loopback, private, link-local, metadata IPs)."""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("缺少图片 URL")
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"仅允许 http/https 图片链接，已拦截不安全协议: {scheme or '(空)'}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("图片 URL 缺少合法主机名")
    if host == "localhost" or any(host.endswith(sfx) for sfx in _BLOCKED_HOST_SUFFIXES):
        raise ValueError(f"安全拦截：禁止访问本机或内网域名 ({host})")

    # Check literal IP first
    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            raise ValueError(f"安全拦截：禁止访问私网/回环/元数据 IP ({host})")
        return raw
    except ValueError as exc:
        if "安全拦截" in str(exc):
            raise

    # Resolve DNS and verify every returned IP is public & global
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析图片域名 {host}: {exc}") from exc
    if not infos:
        raise ValueError(f"图片域名未解析到有效地址: {host}")
    for info in infos:
        ip_s = str(info[4][0])
        if _is_forbidden_ip(ip_s, allow_dns_fakeip=True):
            raise ValueError(f"安全拦截：域名 {host} 解析到受限内网/回环/元数据地址 ({ip_s})")
    return raw


def _detect_real_image_ext(raw: bytes) -> str | None:
    """Verify real image magic bytes (PNG/JPG/WEBP/GIF); reject HTML error pages and unknown payloads."""
    if not raw or len(raw) < 12:
        return None
    head_l = raw[:256].lstrip().lower()
    if (
        head_l.startswith(b"<!doctype")
        or head_l.startswith(b"<html")
        or head_l.startswith(b"<head")
        or head_l.startswith(b"<body")
        or head_l.startswith(b"<?xml")
        or head_l.startswith(b"<svg")
        or head_l.startswith(b"{")
    ):
        return None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a"):
        return ".gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


class _SafeSSRFRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_media_url_ssrf(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _download_verified_image(
    url: str,
    *,
    max_bytes: int = MAX_MEDIA_DOWNLOAD_BYTES,
    timeout: int = 25,
) -> tuple[bytes, str]:
    """Safely download an external image with SSRF protection, size cap, and magic-byte validation."""
    safe_url = _validate_media_url_ssrf(url)
    opener = urllib.request.build_opener(_SafeSSRFRedirectHandler())
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "AGY-Tavern/0.6.0 (Local Media Fetcher)",
            "Accept": "image/png,image/webp,image/jpeg,image/gif,*/*;q=0.5",
        },
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = getattr(resp, "geturl", lambda: safe_url)()
            if final_url and final_url != safe_url:
                _validate_media_url_ssrf(final_url)
            cl = resp.headers.get("Content-Length")
            if cl and str(cl).strip().isdigit() and int(str(cl).strip()) > max_bytes:
                raise ValueError(f"图片超过最大下载限制（{max_bytes // (1024 * 1024)} MB）")
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise ValueError(f"图片超过最大下载限制（{max_bytes // (1024 * 1024)} MB）")
                chunks.append(buf)
            raw = b"".join(chunks)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"图片下载失败（HTTP {exc.code}）: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"图片下载网络错误: {exc.reason}") from exc

    ext = _detect_real_image_ext(raw)
    if not ext:
        raise ValueError("下载内容不是有效的 PNG/JPG/WEBP/GIF 图片（可能是 HTML 错误页或防盗链拦截），已中止且未覆盖现有媒体")
    return raw, ext


def _atomic_write_media_file(dest: Path, raw: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".media_tmp_", suffix=dest.suffix, dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _apply_media_from_url(store: TavernStore, args: dict[str, Any]) -> dict[str, Any]:
    from .auto_sprite import match_emotion_slot
    from .avatar_gen import entity_avatar_key, persona_avatar_key

    url = str(args.get("url") or "").strip()
    media_type = str(args.get("media_type") or "sprite").strip().lower()
    target_type = str(args.get("target_type") or ("scene" if media_type == "background" else "character")).strip().lower()
    target_id = str(args.get("target_id") or "").strip()
    emotion_raw = str(args.get("emotion") or "normal").strip()
    session_id = str(args.get("session_id") or "").strip() or None

    if media_type not in ("sprite", "avatar", "background"):
        raise ValueError(f"不支持的 media_type={media_type!r}，可选 sprite|avatar|background")
    if target_type not in ("character", "entity", "persona", "scene"):
        raise ValueError(f"不支持的 target_type={target_type!r}，可选 character|entity|persona|scene")
    if not target_id:
        raise ValueError("缺少 target_id")

    # Resolve target BEFORE downloading so invalid target fails fast without network I/O
    av_key = ""
    resolved_entity_id = ""
    sess_ref: dict[str, Any] | None = None

    if target_type == "scene" or media_type == "background":
        scene_slug = slugify(target_id)
    elif target_type == "character":
        card = store.get_character(target_id)
        av_key = str(card["id"])
    elif target_type == "persona":
        persona = store.get_persona(target_id)
        av_key = persona_avatar_key(str(persona["id"]))
    else:  # entity
        sess_ref = store.get_session(session_id=session_id)
        ents = sess_ref.get("entities") or {}
        eid = target_id if target_id in ents else (find_existing_entity_key(ents, name=target_id) or "")
        if not eid or eid not in ents:
            raise ValueError(f"当前剧场图鉴中找不到角色实体: {target_id}")
        resolved_entity_id = eid
        av_key = str(ents[eid].get("avatar_key") or "").strip() or entity_avatar_key(sess_ref["id"], eid)

    # Download & verify bytes FIRST; any failure returns before touching existing local files
    raw, ext = _download_verified_image(url)

    with store._store_lock():
        if target_type == "scene" or media_type == "background":
            scenes_dir = store.data_dir / "scenes"
            dest = safe_id_path(scenes_dir, scene_slug, ext)
            _atomic_write_media_file(dest, raw)
            for old_ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                if old_ext != ext:
                    safe_id_path(scenes_dir, scene_slug, old_ext).unlink(missing_ok=True)
            ver = dest.stat().st_mtime_ns // 1_000_000
            return {
                "ok": True,
                "media_type": "background",
                "target_type": "scene",
                "target_id": scene_slug,
                "local_path": str(dest.resolve().relative_to(store.root.resolve())).replace("\\", "/"),
                "local_url": f"/api/scenes/{dest.name}?v={ver}",
                "bytes": len(raw),
                "format": ext.lstrip("."),
            }

        if media_type == "avatar":
            dest = safe_id_path(store.avatars_dir, av_key, ext)
            _atomic_write_media_file(dest, raw)
            for old_ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                if old_ext != ext:
                    safe_id_path(store.avatars_dir, av_key, old_ext).unlink(missing_ok=True)
            ver = dest.stat().st_mtime_ns // 1_000_000
            local_url = f"/api/avatars/{dest.name}?v={ver}"
            bound_slot = "avatar"
        else:  # sprite
            safe_id_path(store.avatars_dir, av_key, ".png")
            slot = match_emotion_slot(emotion_raw) or "normal"
            sdir = store.avatars_dir / av_key / "sprites"
            dest = safe_id_path(sdir, slot, ext)
            _atomic_write_media_file(dest, raw)
            for old_ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                if old_ext != ext:
                    safe_id_path(sdir, slot, old_ext).unlink(missing_ok=True)
            ver = dest.stat().st_mtime_ns // 1_000_000
            local_url = f"/api/avatars/{av_key}/sprites/{dest.name}?v={ver}"
            bound_slot = slot

        if target_type == "entity" and resolved_entity_id:
            sess_live = store.get_session(session_id=session_id)
            ents_live = sess_live.get("entities") or {}
            if resolved_entity_id in ents_live:
                ents_live[resolved_entity_id]["avatar_key"] = av_key
                try:
                    head = store.current_head(sess_live)
                    head.pop("codex_ref", None)
                    head["codex_snapshot"] = store._make_codex_snapshot(sess_live)
                except Exception:
                    pass
                store.save_session(sess_live)

    return {
        "ok": True,
        "media_type": media_type,
        "target_type": target_type,
        "target_id": resolved_entity_id or target_id,
        "avatar_key": av_key,
        "slot": bound_slot,
        "local_path": str(dest.resolve().relative_to(store.root.resolve())).replace("\\", "/"),
        "local_url": local_url,
        "bytes": len(raw),
        "format": ext.lstrip("."),
    }


def _inspect_card_internals(store: TavernStore, args: dict[str, Any]) -> dict[str, Any]:
    cid = str(args.get("id") or "").strip()
    if not cid:
        raise ValueError("缺少角色卡 id")
    max_preview = max(5, min(100, int(args.get("max_entries_preview", 30))))
    card = store.get_character(cid)

    # 1. Embedded character_book structured summary
    cb = card.get("character_book")
    cb_summary: dict[str, Any] = {"present": False, "total_entries": 0}
    cb_entries = cb.get("entries") if isinstance(cb, dict) else None
    if isinstance(cb, dict) and isinstance(cb_entries, list):
        total_e = len(cb_entries)
        enabled_e = sum(1 for e in cb_entries if isinstance(e, dict) and e.get("enabled", True))
        const_e = sum(1 for e in cb_entries if isinstance(e, dict) and e.get("enabled", True) and e.get("constant"))
        total_chars = sum(len(str(e.get("content") or "")) for e in cb_entries if isinstance(e, dict))
        groups: dict[str, list[dict[str, Any]]] = {}
        for idx, e in enumerate(cb_entries):
            if not isinstance(e, dict):
                continue
            comment = str(e.get("comment") or f"entry_{idx}").strip()
            g_m = re.match(r"^[【\[]([^】\]]{1,16})[】\]]", comment)
            if g_m:
                gname = g_m.group(1).strip()
            elif e.get("constant"):
                gname = "常驻设定(Constant)"
            elif not e.get("enabled", True):
                gname = "已禁用(Disabled)"
            else:
                gname = "通用词条"
            groups.setdefault(gname, []).append(
                {
                    "uid": str(e.get("uid", idx)),
                    "comment": comment[:60],
                    "keys": [str(k)[:30] for k in (e.get("keys") or [])[:5]],
                    "enabled": bool(e.get("enabled", True)),
                    "constant": bool(e.get("constant", False)),
                    "chars": len(str(e.get("content") or "")),
                }
            )
        grouped_preview: dict[str, Any] = {}
        shown = 0
        for gname, items in groups.items():
            take = max(0, min(len(items), max_preview - shown))
            grouped_preview[gname] = {
                "count": len(items),
                "entries": items[:take],
                "truncated": len(items) > take,
            }
            shown += take
        cb_summary = {
            "present": True,
            "book_id": cb.get("id"),
            "book_name": cb.get("name"),
            "total_entries": total_e,
            "enabled_entries": enabled_e,
            "disabled_entries": total_e - enabled_e,
            "constant_entries": const_e,
            "total_chars": total_chars,
            "estimated_tokens": int(total_chars / 1.4) if total_chars else 0,
            "groups": grouped_preview,
        }

    # 2. Scan text blocks for regex / MVU / variable / status / HTML scripts
    scan_sources: list[tuple[str, str]] = []
    for f in (
        "description",
        "personality",
        "scenario",
        "first_mes",
        "mes_example",
        "system_prompt",
        "post_history_instructions",
        "creator_notes",
    ):
        val = str(card.get(f) or "")
        if val:
            scan_sources.append((f, val))
    if isinstance(cb_entries, list):
        for idx, e in enumerate(cb_entries):
            if isinstance(e, dict) and e.get("content"):
                scan_sources.append((f"character_book[{e.get('uid', idx)}:{str(e.get('comment') or '')[:20]}]", str(e["content"])))

    regex_scripts_raw = card.get("regex_scripts") or []
    regex_summary = []
    for r in regex_scripts_raw[:20]:
        if isinstance(r, dict):
            regex_summary.append(
                {
                    "name": str(r.get("scriptName") or r.get("name") or "unnamed")[:60],
                    "find_regex": str(r.get("findRegex") or "")[:100],
                    "disabled": bool(r.get("disabled", False)),
                }
            )

    mvu_vars: set[str] = set()
    mvu_blocks: list[dict[str, str]] = []
    status_blocks: list[dict[str, str]] = []
    script_blocks: list[dict[str, str]] = []
    inferred_fields: list[str] = []
    inferred_rules: list[str] = []

    mvu_var_re = re.compile(
        r"(?:_\.(?:set|get|add)\(\s*['\"]([^'\"\n]{1,40})['\"]|"
        r"\{\{(?:setvar|getvar|addvar|setglobalvar)::([^}:]{1,40}))",
        re.IGNORECASE,
    )
    mvu_tag_re = re.compile(
        r"<(?:UpdateVariable|status_current_variables|variables|stat_data)\b[^>]*>[\s\S]{0,600}?</(?:UpdateVariable|status_current_variables|variables|stat_data)>",
        re.IGNORECASE,
    )
    status_tag_re = re.compile(
        r"<(?:status|status_bar|hud|details)\b[^>]*>[\s\S]{0,500}?</(?:status|status_bar|hud|details)>",
        re.IGNORECASE,
    )
    html_script_re = re.compile(r"<(script|style|iframe)\b[^>]*>", re.IGNORECASE)
    kv_field_re = re.compile(
        r"(?:^|[\n|｜•\-*])\s*([A-Za-z\u4e00-\u9fff]{1,12})\s*[:：]\s*(?:[^\n|｜]{1,30})"
    )
    common_stat_keywords = (
        "HP", "MP", "SAN", "SP", "EXP", "LV", "体力", "生命", "理智", "好感", "好感度",
        "信赖", "金币", "金钱", "信用点", "资金", "衣着", "服装", "心情", "情绪", "状态",
        "时间", "地点", "天气", "任务", "属性", "修为", "灵力", "魔力", "饥饿", "疲劳",
    )

    for src_name, txt in scan_sources:
        for vm in mvu_var_re.finditer(txt):
            vname = (vm.group(1) or vm.group(2) or "").strip()
            if vname:
                mvu_vars.add(vname)
        for tm in mvu_tag_re.finditer(txt):
            if len(mvu_blocks) < 10:
                mvu_blocks.append({"source": src_name, "preview": re.sub(r"\s+", " ", tm.group(0))[:160]})
        for sm in status_tag_re.finditer(txt):
            if len(status_blocks) < 10:
                status_blocks.append({"source": src_name, "preview": re.sub(r"\s+", " ", sm.group(0))[:160]})
        for hm in html_script_re.finditer(txt):
            if len(script_blocks) < 10:
                script_blocks.append({"source": src_name, "tag": hm.group(1).lower()})
        for km in kv_field_re.finditer(txt):
            cand = km.group(1).strip()
            if any(cand.upper() == kw.upper() or kw in cand for kw in common_stat_keywords):
                if cand not in inferred_fields and len(inferred_fields) < 16:
                    inferred_fields.append(cand)

    for v in sorted(mvu_vars):
        short_v = v.split(".")[-1].strip()
        if short_v and short_v not in inferred_fields and len(inferred_fields) < 20:
            inferred_fields.append(short_v)

    if status_blocks or mvu_blocks or mvu_vars:
        inferred_rules.append("将原卡的状态栏/MVU变量更新规则转为 AGY 导演规则（save_directive），由 update_session_state.custom 统一维护状态字段，避免正文输出冗长 HTML/XML 模板。")
    if regex_summary:
        inferred_rules.append(f"原卡包含 {len(regex_summary)} 条 regex_scripts，建议核查其中用于清洗思考/状态栏的正则，改为 AGY 原生导演规则与右栏面板。")
    if str(card.get("system_prompt") or "").strip() or str(card.get("post_history_instructions") or "").strip():
        inferred_rules.append("原卡包含 system_prompt / post_history_instructions，可提炼核心防 OOC 与叙事约束到 save_directive。")

    suggested_actions: list[str] = []
    if cb_summary.get("present") and cb_summary.get("enabled_entries", 0) > 0:
        suggested_actions.append("建议提取内嵌 character_book 为独立世界书并禁用内嵌副本，便于统一检索、冲突检测与防双倍注入。")
    if inferred_fields:
        suggested_actions.append(f"建议用 update_session_state.custom 追踪字段：{', '.join(inferred_fields[:10])}，并用 customize_inspector 调整右栏布局。")
    if mvu_blocks or status_blocks:
        suggested_actions.append("建议用 customize_inspector(upsert_button) 为高频状态交互添加右栏快捷操作按钮。")

    return {
        "ok": True,
        "card_id": card["id"],
        "name": card.get("name"),
        "spec": card.get("spec"),
        "field_sizes": {
            k: len(str(card.get(k) or ""))
            for k in ("description", "personality", "scenario", "first_mes", "mes_example", "system_prompt", "post_history_instructions", "creator_notes")
            if card.get(k)
        },
        "alternate_greetings_count": len(card.get("alternate_greetings") or []),
        "tags": list(card.get("tags") or [])[:20],
        "character_book": cb_summary,
        "detected_scripts": {
            "regex_scripts_count": len(regex_scripts_raw),
            "regex_scripts": regex_summary,
            "mvu_variables": sorted(mvu_vars)[:30],
            "mvu_blocks": mvu_blocks,
            "status_blocks": status_blocks,
            "html_script_blocks": script_blocks,
        },
        "suggested_conversions": {
            "recommended_extract_lorebook": bool(cb_summary.get("present") and cb_summary.get("total_entries", 0) > 0),
            "inferred_inspector_fields": inferred_fields,
            "inferred_director_rules": inferred_rules,
            "next_steps": suggested_actions,
        },
    }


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
        filtered_args, ignored_unknown_fields = _filter_character_patch_fields(a)
        raw_id = str(filtered_args.get("id") or "").strip()
        raw_name = str(
            (filtered_args.get("data") or {}).get("name")
            if isinstance(filtered_args.get("data"), dict) and (filtered_args.get("data") or {}).get("name")
            else filtered_args.get("name") or "Unnamed"
        ).strip()
        target_id = raw_id or slugify(raw_name)
        target_path = safe_id_path(store.chars_dir, target_id, ".json")
        with store._store_lock():
            if target_path.exists():
                try:
                    old_card = json.loads(target_path.read_text(encoding="utf-8"))
                except Exception:
                    old_card = None
                _backup_existing_json(store, "characters", target_id, target_path, keep=10)
                if isinstance(old_card, dict):
                    card = _merge_existing_character(old_card, filtered_args, target_id)
                else:
                    card = normalize_character_card(filtered_args, card_id=target_id)
                    if filtered_args.get("initial_choices"):
                        card["initial_choices"] = [str(c) for c in filtered_args["initial_choices"] if str(c).strip()][:5]
            else:
                card = normalize_character_card(filtered_args, card_id=target_id)
                if filtered_args.get("initial_choices"):
                    card["initial_choices"] = [str(c) for c in filtered_args["initial_choices"] if str(c).strip()][:5]
            store._write_json(target_path, card)
        res_out: dict[str, Any] = {"ok": True, "id": card["id"], "name": card["name"]}
        if ignored_unknown_fields:
            res_out["ignored_unknown_fields"] = ignored_unknown_fields
            res_out["warning"] = (
                f"已过滤并忽略未知角色卡字段（未写入卡文件）：{', '.join(ignored_unknown_fields)}"
            )
        return res_out

    if t == "delete_character":
        return {"ok": store.delete_character(str(a["id"]))}

    if t == "save_scenario":
        sc = store.save_scenario(a)
        return {"ok": True, "id": sc["id"], "name": sc["name"], "acts": len(sc.get("acts") or [])}

    if t == "append_act":
        from .direct_read import append_free_continue_act

        sc_id = str(a.get("scenario_id") or "").strip()
        try:
            sess = store.get_session() if store.get_config().get("active_session") else None
        except Exception:
            sess = None
        target_sc: Any = None
        target_sess: dict[str, Any] | None = None
        if sc_id:
            if isinstance(sess, dict) and str(sess.get("scenario_id") or "") == sc_id and isinstance(sess.get("scenario"), dict):
                target_sc = sess["scenario"]
                target_sess = sess
            else:
                target_sc = sc_id
        elif isinstance(sess, dict) and isinstance(sess.get("scenario"), dict):
            target_sc = sess["scenario"]
            target_sess = sess
        elif isinstance(sess, dict) and sess.get("scenario_id"):
            target_sc = str(sess["scenario_id"])
            target_sess = sess
        if not target_sc:
            return {"ok": False, "error": "当前会话没有绑定剧本，且未提供 scenario_id"}
        new_act = append_free_continue_act(
            store,
            target_sc,
            title=str(a.get("title") or "").strip(),
            goal=str(a.get("goal") or "").strip(),
            hints=str(a.get("hints") or "").strip(),
            location=str(a.get("location") or "").strip(),
            time=str(a.get("time") or "").strip(),
            activate=bool(a.get("activate", True)),
            session=target_sess,
        )
        total_acts = len((target_sc.get("acts") or [])) if isinstance(target_sc, dict) else len((store.get_scenario(str(target_sc)).get("acts") or []))
        return {
            "ok": True,
            "act": new_act,
            "acts": total_acts,
            "source": "ai_continue",
        }

    if t == "delete_scenario":
        return {"ok": store.delete_scenario(str(a["id"]))}

    if t == "save_lorebook":
        book_id = slugify(str(a.get("id") or a.get("name") or "lorebook"))
        target_path = safe_id_path(store.lore_dir, book_id, ".json")
        with store._store_lock():
            if target_path.exists():
                try:
                    old_book = json.loads(target_path.read_text(encoding="utf-8"))
                except Exception:
                    old_book = None
                _backup_existing_json(store, "lorebooks", book_id, target_path, keep=10)
                if isinstance(old_book, dict):
                    book = _merge_existing_lorebook(old_book, a, book_id)
                else:
                    book = normalize_lorebook(a, default_name=str(a.get("id") or a.get("name") or "lorebook"))
                    book["id"] = book_id
            else:
                book = normalize_lorebook(a, default_name=str(a.get("id") or a.get("name") or "lorebook"))
                book["id"] = book_id
            store._write_json(target_path, book)
        return {"ok": True, "id": book["id"], "name": book["name"], "entries": len(book.get("entries") or [])}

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

    if t == "grep_assets":
        return _grep_assets(store, a)

    if t == "extract_asset_image_urls":
        return _extract_asset_image_urls(store, a)

    if t == "apply_media_from_url":
        return _apply_media_from_url(store, a)

    if t == "inspect_card_internals":
        return _inspect_card_internals(store, a)

    raise ValueError(f"未知工具: {t}")


def format_tool_observation(tool_name: str, result: dict[str, Any]) -> str:
    return f"[工具执行结果: {tool_name}]\n{_compact_json(result)}"
