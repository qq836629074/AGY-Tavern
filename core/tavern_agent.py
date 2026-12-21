"""Universal protocol-agnostic ReAct Agent loop for AGY-Tavern AI Copilot."""

from __future__ import annotations

import copy
import inspect
import json
import re
from typing import Any, Iterator

from .agent_tools import TOOL_CATALOG_PROMPT, execute_agent_tool, format_tool_observation
from .llm_api import stream_llm_events
from .session import TavernStore

ACTION_OPEN_TAG = "<agent_action>"
ACTION_CLOSE_TAG = "</agent_action>"
ACTION_RE = re.compile(r"<agent_action>\s*(\{[\s\S]*?\})\s*</agent_action>", re.IGNORECASE)
STRAY_ACTION_TAG_RE = re.compile(r"</?\s*agent_action\b[^>]*>", re.IGNORECASE)
# DeepSeek V3.2 / V4.1 sometimes leaks internal DSML tool-call markup like </｜DSML｜calls>
DSML_BLOCK_RE = re.compile(
    r"<\s*[|｜\s]*DSML[|｜\s]*[^>]*>[\s\S]*?</\s*[|｜\s]*DSML[|｜\s]*[^>]*>",
    re.IGNORECASE,
)
DSML_TAG_RE = re.compile(r"</?\s*[|｜\s]*DSML[|｜\s]*[^>]*>", re.IGNORECASE)

TOOL_CN_LABELS = {
    "get_overview": "读取酒馆全局概览",
    "read_item": "读取详情数据",
    "start_session": "开启新剧场存档",
    "switch_session": "切换当前存档",
    "delete_session": "删除存档",
    "update_session_state": "修改当前局状态/设置",
    "manage_tree": "操作世界树/SL存档",
    "edit_floor": "编辑楼层正文",
    "upsert_entity": "新增/更新图鉴角色",
    "delete_entity": "移出图鉴角色",
    "update_player_profile": "更新玩家档案",
    "save_character": "创建/编辑角色卡",
    "delete_character": "删除角色卡",
    "save_scenario": "创建/编辑剧本",
    "delete_scenario": "删除剧本",
    "save_lorebook": "创建/保存世界书",
    "upsert_lore_entry": "新增/更新世界书词条",
    "delete_lore_entry": "删除世界书词条",
    "delete_lorebook": "删除世界书",
    "save_directive": "新增/更新导演规则",
    "delete_directive": "删除导演规则",
    "save_persona": "创建/更新主角人设",
    "save_preset": "创建/更新文风预设",
    "delete_preset": "删除文风预设",
    "distill_novel": "API 蒸馏小说章节",
    "auto_populate_visuals": "自动搜寻立绘与场景配图",
    "customize_inspector": "自定义右栏布局与快捷按钮",
    "grep_assets": "高速检索资产关键词/正则",
    "extract_asset_image_urls": "提取资产图片链接与上下文",
    "apply_media_from_url": "安全下载并绑定立绘/头像/背景",
    "inspect_card_internals": "剖析大型角色卡内部结构",
}


def _build_agent_system_prompt(store: TavernStore | None = None) -> str:
    """Return a strictly static system prompt so Copilot ReAct steps hit Prefix Caching."""
    _ = store
    return f"""你是 **AGY-Tavern 酒馆全能 AI 管家**（类似 Antigravity 操控台），专门帮助玩家通过自然语言直接管理、创作、修改、操控本机酒馆的一切功能。

## 核心工作方式
1. 始终使用自然、清晰、友好的中文与玩家交流。
2. 当需要查看详情或执行任何操作（写角色卡、建剧本、补世界书、改规则、调好感、加/删图鉴人物、回溯分叉、蒸馏小说等）时，请输出一个或多个工具标签：
   `<agent_action>{{"tool": "工具名", "args": {{...}}}}</agent_action>`
3. 每次发出 `<agent_action>` 后，系统会自动在后台执行并将真实结果喂回给你；你可以在同一轮里**一次性发出多个 `<agent_action>` 并行执行**（或用 `update_session_state` 的 `char_aff` 一次批量调整多名角色好感），最多支持连续 10 步。
4. **必须汇报最终结果（极重要）**：
   - 当全部工具执行完成、无需再调用工具时，**绝对不要静音结束，也不要输出孤立的 `</agent_action>` 或任何 DSML 内部标签**。
   - 必须用清晰的中文向玩家汇报：你具体查看/修改了什么内容、改动在哪里生效、如果玩家想继续调整可以怎么做。
5. **严谨原则**：
   - 修改已有世界书/剧本/角色卡前，如果不确定内容或 ID，先用 `read_item` 查看再改。
   - **大型角色卡与复杂 ST 卡处理规范（极重要）**：
     * 遇到大型角色卡、多词条内嵌世界书、MVU/状态栏/正则脚本卡时，**优先使用 `inspect_card_internals` 获取结构化摘要，并用 `grep_assets` 精准定位字段**，切勿直接盲目整卡倾倒。
     * 若卡片内含立绘/头像/背景外链，先调用 `extract_asset_image_urls` 读取每条 URL 及其前后上下文以分辨角色与情绪，再调用 `apply_media_from_url` 将图片安全下载到本地 `data/avatars/` 或 `data/scenes/` 后绑定（绝不直接硬编码脆弱外链）。
     * 若 `inspect_card_internals` 检测到状态栏模板、MVU 变量或正则脚本，主动引导并用 `customize_inspector` + `update_session_state` + `save_directive` 转换为 AGY 原生右栏面板与导演规则。
   - 写角色卡/剧本/世界书时，内容要丰满、精致、有沉浸感，不要敷衍留空。
   - 绝对不要假装执行了操作——必须真正输出 `<agent_action>` 让系统落盘。

{TOOL_CATALOG_PROMPT}
"""


ACTION_BLOCK_RE = re.compile(r"(?<!`)<agent_action>([\s\S]*?)</agent_action>(?!`)", re.IGNORECASE)
UNCLOSED_ACTION_JSON_RE = re.compile(r"(?<!`)<agent_action>\s*(?:```(?:json)?\s*)?(\{[\s\S]+)$", re.IGNORECASE)
STRAY_UNQUOTED_ACTION_TAG_RE = re.compile(r"(?<!`)</?\s*agent_action\b[^>]*>(?!`)", re.IGNORECASE)


def _looks_like_action_body_start(buf: str) -> str:
    """Classify text right after <agent_action>: 'yes' (JSON tool call), 'no' (plain prose), or 'pending'."""
    if not buf:
        return "pending"
    s = buf.lstrip()
    if not s:
        return "pending" if len(buf) <= 32 else "no"
    if s.startswith("{"):
        after_brace = s[1:].lstrip()
        if not after_brace:
            return "pending" if len(s[1:]) <= 32 else "no"
        if after_brace[0] in ('"', "'", "}"):
            return "yes"
        return "no"
    if s.startswith("`"):
        # Could be ```json\n{...} fence inside <agent_action>, or inline backtick prose like `<agent_action>`
        if s.startswith("```"):
            rest = re.sub(r"^```(?:json)?", "", s, count=1, flags=re.IGNORECASE)
            if not rest:
                return "pending"
            rest_stripped = rest.lstrip()
            if not rest_stripped:
                return "pending" if len(rest) <= 24 else "no"
            if rest_stripped.startswith("{"):
                after_brace = rest_stripped[1:].lstrip()
                if not after_brace:
                    return "pending" if len(rest_stripped[1:]) <= 32 else "no"
                return "yes" if after_brace[0] in ('"', "'", "}") else "no"
            return "no"
        if len(s) < 3 and set(s) == {"`"}:
            return "pending"
        return "no"
    return "no"


def _is_action_json_block(inner: str) -> bool:
    """Return True if a closed <agent_action>...</agent_action> body is a JSON/tool block."""
    if _looks_like_action_body_start(inner) != "yes":
        return False
    acts, _ = _parse_action_json_blob(inner)
    if acts:
        return True
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (inner or "").strip(), flags=re.IGNORECASE).strip()
    if not cleaned.startswith("{"):
        return False
    try:
        obj = json.loads(re.sub(r",\s*([}\]])", r"\1", cleaned))
        return isinstance(obj, dict)
    except Exception:
        return '"tool"' in cleaned or "'tool'" in cleaned


def _parse_action_json_blob(blob: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse one or more JSON action objects inside an <agent_action> block (tolerant of fences/trailing commas)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (blob or "").strip(), flags=re.IGNORECASE).strip()
    if not cleaned:
        return [], []
    # Remove trailing commas before } or ]
    repaired = re.sub(r",\s*([}\]])", r"\1", cleaned)
    decoder = json.JSONDecoder()
    idx = 0
    n = len(repaired)
    found: list[dict[str, Any]] = []
    errors: list[str] = []
    while idx < n:
        brace = repaired.find("{", idx)
        if brace == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(repaired, brace)
            idx = end_idx
            if isinstance(obj, dict) and obj.get("tool"):
                found.append({"tool": str(obj["tool"]), "args": obj.get("args") or {}})
        except json.JSONDecodeError as exc:
            errors.append(f"JSON 解析失败（位置 {brace}）：{exc.msg}")
            break
    return found, errors


def _extract_actions_with_errors(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    raw = text or ""
    actions: list[dict[str, Any]] = []
    errors: list[str] = []
    last_end = 0
    for m in ACTION_BLOCK_RE.finditer(raw):
        last_end = m.end()
        inner = m.group(1)
        if _looks_like_action_body_start(inner) != "yes":
            continue
        acts, errs = _parse_action_json_blob(inner)
        actions.extend(acts)
        errors.extend(errs)
    # Recover unclosed trailing <agent_action>{...} only when it actually starts a JSON tool call
    tail = raw[last_end:]
    open_m = UNCLOSED_ACTION_JSON_RE.search(tail)
    if open_m:
        body = open_m.group(1)
        acts, errs = _parse_action_json_blob(body)
        if acts:
            actions.extend(acts)
            errors.extend(errs)
        elif '"tool"' in body or "'tool'" in body:
            errors.extend(errs)
    return actions, errors


def _extract_actions(text: str) -> list[dict[str, Any]]:
    return _extract_actions_with_errors(text)[0]


def sanitize_copilot_text(text: str) -> str:
    """Remove real closed action blocks, stray unquoted action tags, and leaked DeepSeek DSML markers."""
    s = str(text or "")

    def _strip_action_block(m: re.Match[str]) -> str:
        return "" if _is_action_json_block(m.group(1)) else m.group(0)

    s = ACTION_BLOCK_RE.sub(_strip_action_block, s)
    s = STRAY_UNQUOTED_ACTION_TAG_RE.sub("", s)
    s = DSML_BLOCK_RE.sub("", s)
    s = DSML_TAG_RE.sub("", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _stream_filtered_step(
    agent_prof: dict[str, Any],
    sys_prompt: str,
    messages: list[dict[str, str]],
    step: int,
    stream_fn: Any = None,
    usage_out: dict[str, Any] | None = None,
) -> Iterator[tuple[str, Any]]:
    """Stream one LLM step while filtering real <agent_action> JSON blocks and DSML noise without truncating prose."""
    raw_parts: list[str] = []
    visible_parts: list[str] = []
    pending = ""
    in_action = False
    action_confirmed = False
    action_open_raw = ""
    action_buf = ""
    quoted_action_depth = 0
    close_len = len(ACTION_CLOSE_TAG)
    max_action_buf_chars = 256 * 1024

    def _last_visible_char() -> str:
        for p in reversed(visible_parts):
            if p:
                return p[-1]
        return ""

    def _emit_clean(chunk: str, allow_quoted_tag: bool = False) -> Iterator[tuple[str, Any]]:
        cleaned = chunk if allow_quoted_tag else STRAY_UNQUOTED_ACTION_TAG_RE.sub("", chunk)
        cleaned = DSML_BLOCK_RE.sub("", cleaned)
        cleaned = DSML_TAG_RE.sub("", cleaned)
        if cleaned:
            visible_parts.append(cleaned)
            yield ("event", {"type": "delta", "text": cleaned, "step": step})

    _streamer = stream_fn if callable(stream_fn) else stream_llm_events
    if usage_out is not None:
        supports_usage = _streamer is stream_llm_events
        if not supports_usage:
            try:
                sig = inspect.signature(_streamer)
                supports_usage = "usage_out" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (TypeError, ValueError):
                supports_usage = False
        event_iter = (
            _streamer(agent_prof, sys_prompt, messages, usage_out=usage_out)
            if supports_usage
            else _streamer(agent_prof, sys_prompt, messages)
        )
    else:
        event_iter = _streamer(agent_prof, sys_prompt, messages)
    for kind, delta in event_iter:
        if kind == "thinking":
            yield ("event", {"type": "thinking", "text": delta, "step": step})
            continue
        if not delta:
            continue
        raw_parts.append(delta)
        pending += delta

        while pending:
            if in_action:
                action_buf += pending
                pending = ""
                idx = action_buf.lower().find(ACTION_CLOSE_TAG)
                if idx != -1:
                    inner = action_buf[:idx]
                    close_raw = action_buf[idx : idx + close_len]
                    after = action_buf[idx + close_len :]
                    if not _is_action_json_block(inner):
                        yield from _emit_clean(action_open_raw + inner + close_raw, allow_quoted_tag=True)
                    pending = after
                    in_action = False
                    action_confirmed = False
                    action_open_raw = ""
                    action_buf = ""
                    continue

                if not action_confirmed:
                    verdict = _looks_like_action_body_start(action_buf)
                    if verdict == "yes":
                        action_confirmed = True
                    elif verdict == "no":
                        # False positive (e.g. prose mentioning <agent_action>); release without truncation
                        yield from _emit_clean(action_open_raw, allow_quoted_tag=True)
                        pending = action_buf
                        in_action = False
                        action_confirmed = False
                        action_open_raw = ""
                        action_buf = ""
                        continue

                if len(action_buf) > max_action_buf_chars:
                    acts, _ = _parse_action_json_blob(action_buf)
                    if not acts:
                        yield from _emit_clean(action_open_raw + action_buf, allow_quoted_tag=True)
                        in_action = False
                        action_confirmed = False
                        action_open_raw = ""
                        action_buf = ""
                break
            else:
                lt = pending.find("<")
                if lt == -1:
                    yield from _emit_clean(pending)
                    pending = ""
                    break
                if lt > 0:
                    yield from _emit_clean(pending[:lt])
                    pending = pending[lt:]

                # pending now starts with "<"
                low = pending.lower()
                if low.startswith(ACTION_OPEN_TAG):
                    open_raw = pending[: len(ACTION_OPEN_TAG)]
                    rest = pending[len(ACTION_OPEN_TAG) :]
                    # Inline-code reference like `<agent_action>` is prose, never a tool call
                    prev_bt = _last_visible_char() == "`"
                    next_bt = rest.startswith("`")
                    if prev_bt or next_bt:
                        if prev_bt and not next_bt:
                            quoted_action_depth += 1
                        yield from _emit_clean(open_raw, allow_quoted_tag=True)
                        pending = rest
                        continue
                    pending = rest
                    in_action = True
                    action_confirmed = False
                    action_open_raw = open_raw
                    action_buf = ""
                    continue
                if low.startswith(ACTION_CLOSE_TAG):
                    if _last_visible_char() == "`" or pending[close_len:].startswith("`") or quoted_action_depth > 0:
                        if quoted_action_depth > 0:
                            quoted_action_depth -= 1
                        yield from _emit_clean(pending[:close_len], allow_quoted_tag=True)
                    pending = pending[close_len:]
                    continue

                # Check if pending could still be a prefix of <agent_action>, </agent_action>, or DSML tag
                gt = pending.find(">")
                if gt != -1:
                    tag_candidate = pending[: gt + 1]
                    if STRAY_ACTION_TAG_RE.fullmatch(tag_candidate):
                        if _last_visible_char() == "`" or pending[gt + 1 :].startswith("`") or quoted_action_depth > 0:
                            yield from _emit_clean(tag_candidate, allow_quoted_tag=True)
                        pending = pending[gt + 1 :]
                        continue
                    if DSML_TAG_RE.fullmatch(tag_candidate):
                        pending = pending[gt + 1 :]
                        continue
                    # Not a control tag; flush up to and including ">"
                    yield from _emit_clean(tag_candidate)
                    pending = pending[gt + 1 :]
                    continue

                # No ">" yet: hold buffer if it might still become a hidden tag (bounded at 48 chars)
                maybe_action = ACTION_OPEN_TAG.startswith(low) or ACTION_CLOSE_TAG.startswith(low)
                maybe_dsml = bool(re.match(r"^</?\s*[|｜\s]*(?:d(?:s(?:m(?:l)?)?)?)?$", low)) or ("dsml" in low)
                if (maybe_action or maybe_dsml) and len(pending) < 48:
                    break
                yield from _emit_clean(pending[0])
                pending = pending[1:]

    if in_action:
        if action_confirmed:
            acts, _ = _parse_action_json_blob(action_buf)
            if not acts:
                # Unclosed non-tool text at EOF — flush safely instead of swallowing prose
                yield from _emit_clean(action_open_raw + action_buf, allow_quoted_tag=True)
        else:
            # Unclosed prose mention at EOF — flush instead of silently dropping
            yield from _emit_clean(action_open_raw + action_buf, allow_quoted_tag=True)
    elif pending:
        yield from _emit_clean(pending)

    raw_full = "".join(raw_parts)
    vis_clean = sanitize_copilot_text("".join(visible_parts))
    yield ("result", (raw_full, vis_clean))


def _summarize_tool_item(rec: dict[str, Any]) -> str:
    tname = rec["tool"]
    lbl = TOOL_CN_LABELS.get(tname, tname)
    res = rec.get("result") or {}
    args = rec.get("args") or {}
    if not rec.get("ok"):
        return f"- ❌ **{lbl}**：失败（{res.get('error') or '未知错误'}）"

    detail = ""
    if tname == "save_directive":
        title = (res.get("directive") or {}).get("title") or args.get("title") or ""
        scope = (res.get("directive") or {}).get("scope") or args.get("scope") or ""
        detail = f"「{title}」（范围：{scope}）"
    elif tname == "save_character":
        detail = f"「{res.get('name') or args.get('name') or res.get('id') or ''}」"
    elif tname == "save_scenario":
        detail = f"「{res.get('name') or args.get('name') or res.get('id') or ''}」"
    elif tname in ("save_lorebook", "upsert_lore_entry"):
        detail = f"「{args.get('comment') or args.get('name') or res.get('id') or ''}」"
    elif tname == "switch_session":
        detail = f"切换到存档 `{res.get('session_id') or args.get('session_id') or ''}`"
    elif tname == "update_session_state":
        ca_up = res.get("char_aff_updated") or {}
        parts = []
        if ca_up:
            parts.append("角色好感：" + "、".join(f"{k}={v}" for k, v in ca_up.items()))
        keys = [k for k in args.keys() if k != "char_aff" and args.get(k) not in (None, "", [], {})]
        if keys:
            parts.append(f"状态字段：{', '.join(keys)}")
        detail = "；".join(parts) if parts else "已同步当前局状态"
    elif tname == "read_item":
        detail = f"查看 `{args.get('kind') or ''}` / `{args.get('id') or '当前局'}`"
    elif tname == "upsert_entity":
        ent_res = res.get("entity") or {}
        aff_s = f"（好感 {ent_res.get('affection')}）" if ent_res.get("affection") is not None else ""
        detail = f"角色「{ent_res.get('name') or args.get('name') or ''}」{aff_s}"
    elif tname == "edit_floor":
        detail = f"已更新 F{args.get('floor')} 正文"
    elif tname == "grep_assets":
        detail = f"检索 `{args.get('query') or ''}` 命中 {res.get('total_matches', 0)} 处"
    elif tname == "extract_asset_image_urls":
        detail = f"提取到 {res.get('count', 0)} 条图片链接"
    elif tname == "apply_media_from_url":
        detail = f"已本地落盘并绑定 `{res.get('media_type') or 'sprite'}` -> `{res.get('local_url') or ''}`"
    elif tname == "inspect_card_internals":
        cb_n = ((res.get("character_book") or {}).get("total_entries")) or 0
        detail = f"剖析角色卡「{res.get('name') or args.get('id') or ''}」（内嵌世界书 {cb_n} 条）"
    return f"- ✅ **{lbl}**{('：' + detail) if detail else ''}"


def _build_fallback_report(executed_log: list[dict[str, Any]], any_mutated: bool) -> str:
    lines = ["已完成本次酒馆操作，具体执行记录如下："]
    for rec in executed_log:
        lines.append(_summarize_tool_item(rec))
    if any_mutated:
        lines.append("\n左侧界面已自动同步刷新；如需继续微调细节，直接告诉我即可。")
    return "\n".join(lines)


def _format_assistant_tool_history(vis_text: str, actions: list[dict[str, Any]]) -> str:
    """Keep assistant turn history natural without raw XML or pseudo-brackets that models mimic."""
    if vis_text:
        return vis_text
    names = "、".join(TOOL_CN_LABELS.get(a["tool"], a["tool"]) for a in actions)
    return f"已发起后台操作：{names}。"


def _prepare_agent_attachments(
    attachments: list[dict[str, Any]] | None,
) -> tuple[str, list[dict[str, str]], bool]:
    """Parse user-uploaded files & images for the AI Copilot (pure stdlib, auto-extracts PNG chara cards)."""
    if not attachments:
        return "", [], False
    import base64
    from .models import extract_png_character_json

    text_blocks: list[str] = []
    images: list[dict[str, str]] = []
    has_png_card = False
    total_chars = 0
    max_file_chars = 30000
    max_total_chars = 60000

    for item in attachments[:6]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "未命名文件").strip()[:120]
        kind = str(item.get("kind") or "").strip().lower()
        mime = str(item.get("mime") or "").strip().lower()

        if kind == "image" or mime.startswith("image/"):
            raw_data = str(item.get("data_url") or item.get("data") or "").strip()
            if not raw_data:
                continue
            if raw_data.startswith("data:") and "," in raw_data:
                header, b64 = raw_data.split(",", 1)
                if not mime and ";" in header:
                    mime = header[5:].split(";", 1)[0].strip().lower()
            else:
                b64 = raw_data
            mime = mime or "image/png"
            # Cap single image base64 payload (~6 MB raw)
            if len(b64) > 8 * 1024 * 1024:
                text_blocks.append(f"【图片附件过大已跳过：{name}】")
                continue
            # Auto-detect SillyTavern V2/V3 PNG character card metadata
            extracted_card = False
            if mime == "image/png" or name.lower().endswith(".png"):
                try:
                    raw_bytes = base64.b64decode(b64, validate=False)
                    card_obj = extract_png_character_json(raw_bytes)
                    if isinstance(card_obj, dict) and card_obj:
                        extracted_card = True
                        has_png_card = True
                        remain = max(0, max_total_chars - total_chars)
                        if remain <= 0:
                            text_blocks.append(f"【PNG 角色卡附件因超出总字数上限已省略：{name}】")
                        else:
                            card_json = json.dumps(card_obj, ensure_ascii=False, indent=2)
                            cap = min(max_file_chars, remain)
                            if len(card_json) > cap:
                                card_json = card_json[:cap] + "\n...(已截断)"
                            text_blocks.append(
                                f"【自动识别到 SillyTavern PNG 角色卡内嵌数据：{name}】\n```json\n{card_json}\n```"
                            )
                            total_chars += len(card_json)
                except Exception:
                    pass
            # Only send raw image bytes when it is NOT already extracted as a SillyTavern PNG card
            if not extracted_card:
                images.append({"mime": mime, "data": b64})
        else:
            content = str(item.get("content") or "")
            if not content:
                continue
            remain = max(0, max_total_chars - total_chars)
            if remain <= 0:
                text_blocks.append(f"【文件附件因超出总字数上限已省略：{name}】")
                continue
            clipped = content[: min(max_file_chars, remain)]
            trunc_note = "（内容过长已截断）" if len(content) > len(clipped) else ""
            text_blocks.append(f"【用户上传文件：{name}{trunc_note}】\n```\n{clipped}\n```")
            total_chars += len(clipped)

    return "\n\n".join(text_blocks), images, has_png_card


_UNEXECUTED_WRITE_CLAIM_RE = re.compile(
    r"(?:已(?:经)?(?:为|帮)?(?:您|你)?(?:成功)?(?:修改|更新|保存|创建|写入|删除|移除|添加|调整|补全|重置|替换|改好|写好|落盘|生效))"
    r"|(?:(?:修改|更新|保存|创建|写入|删除|添加|同步)(?:完成|成功|完毕|已生效|已落盘))"
    r"|(?:(?:角色卡|世界书|剧本|人设|预设|存档|会话|记忆|配置|设定)(?:已|已经)(?:更新|修改|保存|写入|创建|删除|生效|落盘))"
)


def _looks_like_unexecuted_write_claim(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return False
    if re.search(r"尚未(?:修改|保存|写入|执行)|未(?:实际)?(?:修改|保存|写入|执行)|是否需要我|确认后再", s):
        return False
    return bool(_UNEXECUTED_WRITE_CLAIM_RE.search(s))


def run_tavern_agent_stream(
    store: TavernStore,
    profile: dict[str, Any],
    history: list[dict[str, str]],
    user_message: str,
    max_steps: int = 10,
    attachments: list[dict[str, Any]] | None = None,
    stream_fn: Any = None,
    usage_out: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Run multi-step ReAct Copilot loop and yield SSE events cleanly."""
    sys_prompt = _build_agent_system_prompt()
    overview = execute_agent_tool(store, "get_overview", {})
    overview_str = json.dumps(overview, ensure_ascii=False)
    if len(overview_str) > 3000:
        overview_str = overview_str[:3000] + "...(可用 get_overview/read_item 查看完整列表)"

    messages: list[dict[str, Any]] = []
    for m in (history or [])[-12:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        content = sanitize_copilot_text(str(m.get("content") or ""))
        if content:
            messages.append({"role": role, "content": content})

    att_text, att_images, has_png_card = _prepare_agent_attachments(attachments)
    user_parts = [f"## 当前酒馆实时快照\n{overview_str}"]
    if att_text:
        user_parts.append(att_text)
    if att_images:
        user_parts.append(f"（用户同时上传了 {len(att_images)} 张图片，请结合图片内容直接回复或调用酒馆工具处理。）")
    user_parts.append((user_message or "").strip() or "请查看我上传的附件并协助处理。")
    user_msg_obj: dict[str, Any] = {"role": "user", "content": "\n\n".join(user_parts)}
    if att_images:
        user_msg_obj["images"] = att_images
    messages.append(user_msg_obj)

    agent_prof = copy.deepcopy(profile)
    agent_prof["max_tokens"] = max(6144, int(profile.get("max_tokens", 6144)))
    agent_prof["temperature"] = min(0.7, float(profile.get("temperature", 0.7)))
    agent_prof["frequency_penalty"] = 0.0
    agent_prof["presence_penalty"] = 0.0

    yield {"type": "start", "model": agent_prof.get("model")}

    any_mutated = False
    final_visible_parts: list[str] = []
    executed_log: list[dict[str, Any]] = []
    last_step_had_visible_reply = False
    parse_retry_count = 0
    write_claim_retry_count = 0
    unexecuted_write_warning = False

    def _accumulate_step_usage(step_u: dict[str, Any]) -> None:
        if usage_out is None:
            return
        for k in ("prompt_tokens", "cached_tokens", "completion_tokens", "reasoning_tokens", "calls"):
            usage_out.setdefault(k, 0)
        usage_out["calls"] = int(usage_out.get("calls") or 0) + 1
        for k in ("prompt_tokens", "cached_tokens", "completion_tokens", "reasoning_tokens"):
            usage_out[k] = int(usage_out.get(k) or 0) + max(0, int(step_u.get(k) or 0))
        if agent_prof.get("model") and not usage_out.get("model"):
            usage_out["model"] = str(agent_prof.get("model"))

    for step in range(1, max_steps + 1):
        raw_full = ""
        vis_text = ""
        step_usage: dict[str, Any] = {}
        try:
            for tag, payload in _stream_filtered_step(
                agent_prof, sys_prompt, messages, step, stream_fn=stream_fn, usage_out=step_usage
            ):
                if tag == "event":
                    yield payload
                elif tag == "result":
                    raw_full, vis_text = payload
            _accumulate_step_usage(step_usage)
        except RuntimeError as exc:
            err_low = str(exc).lower()
            has_imgs = any(isinstance(m, dict) and m.get("images") for m in messages)
            if has_imgs and ("400" in err_low or "image" in err_low or "vision" in err_low or "multimodal" in err_low or "content" in err_low):
                if has_png_card or att_text:
                    # Fallback cleanly to extracted text/PNG card JSON if current model is text-only
                    for m in messages:
                        if isinstance(m, dict):
                            m.pop("images", None)
                    retry_usage: dict[str, Any] = {}
                    for tag, payload in _stream_filtered_step(
                        agent_prof, sys_prompt, messages, step, stream_fn=stream_fn, usage_out=retry_usage
                    ):
                        if tag == "event":
                            yield payload
                        elif tag == "result":
                            raw_full, vis_text = payload
                    _accumulate_step_usage(retry_usage)
                else:
                    raise RuntimeError(
                        "当前模型不支持直接识图（Vision），请在「🔌 API 接入」切换到支持多模态的模型（如 Gemini / Claude / GPT-4o / GLM-4V）后重试。"
                    ) from exc
            else:
                raise

        if vis_text:
            final_visible_parts.append(vis_text)

        actions, parse_errors = _extract_actions_with_errors(raw_full)
        if not actions:
            # Self-repair if model emitted a malformed <agent_action> instead of silently dropping execution
            if parse_errors and parse_retry_count < 2 and step < max_steps:
                if step == 1 and user_msg_obj.pop("images", None):
                    user_msg_obj["content"] += "\n\n[图片已于第1步审阅]"
                parse_retry_count += 1
                messages.append({"role": "assistant", "content": vis_text or "刚才尝试调用工具，但 JSON 格式有误。"})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[系统提示：刚才的 `<agent_action>` 解析失败（{'; '.join(parse_errors)}），操作尚未执行。"
                            "请严格使用合法双引号 JSON 重新发出 `<agent_action>{\"tool\":...,\"args\":{...}}</agent_action>` 完成剩余操作。]"
                        ),
                    }
                )
                last_step_had_visible_reply = False
                continue
            if (
                not executed_log
                and not any_mutated
                and vis_text
                and _looks_like_unexecuted_write_claim(vis_text)
            ):
                if write_claim_retry_count < 1 and step < max_steps:
                    if step == 1 and user_msg_obj.pop("images", None):
                        user_msg_obj["content"] += "\n\n[图片已于第1步审阅]"
                    write_claim_retry_count += 1
                    messages.append({"role": "assistant", "content": vis_text})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[系统校验拦截：你刚才声称已经修改/保存/创建了内容，但本轮实际工具调用次数为 0，"
                                "磁盘与存档未发生任何改动！严禁口头假装完成操作。请立即输出合法的 "
                                "`<agent_action>{\"tool\":...,\"args\":{...}}</agent_action>` 实际执行修改，"
                                "或者诚实告知用户你尚未执行任何修改。]"
                            ),
                        }
                    )
                    last_step_had_visible_reply = False
                    continue
                unexecuted_write_warning = True
            last_step_had_visible_reply = bool(vis_text)
            break

        # Drop raw image base64 after step 1 so step 2..N tool loops do not re-upload MBs of images
        if step == 1 and user_msg_obj.pop("images", None):
            user_msg_obj["content"] += "\n\n[图片已于第1步审阅]"

        messages.append({"role": "assistant", "content": _format_assistant_tool_history(vis_text, actions)})
        obs_blocks: list[str] = []
        for act in actions:
            tname = act["tool"]
            targs = act["args"]
            yield {"type": "tool_start", "tool": tname, "args": targs, "step": step}
            try:
                res = execute_agent_tool(store, tname, targs, profile=agent_prof)
                if tname not in (
                    "get_overview",
                    "read_item",
                    "grep_assets",
                    "extract_asset_image_urls",
                    "inspect_card_internals",
                ) and res.get("ok"):
                    any_mutated = True
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}
            executed_log.append({"tool": tname, "args": targs, "ok": bool(res.get("ok", False)), "result": res})
            yield {"type": "tool_result", "tool": tname, "ok": bool(res.get("ok", False)), "result": res, "step": step}
            obs_blocks.append(format_tool_observation(tname, res))

        messages.append(
            {
                "role": "user",
                "content": (
                    "\n\n".join(obs_blocks)
                    + "\n\n如果还需要继续操作，请输出下一个 `<agent_action>`；"
                    + "如果所有操作已完成，请直接用自然清晰的中文向玩家汇报你做了什么、修改了什么，不要输出空内容或标签。"
                ),
            }
        )
        if vis_text:
            yield {"type": "delta", "text": "\n\n", "step": step}
        last_step_had_visible_reply = False

    # Self-healing final summary turn: if tools ran but the model ended silently (e.g. DeepSeek DSML/empty stop)
    if executed_log and not last_step_had_visible_reply:
        summary_sys = (
            "你是 AGY-Tavern 酒馆 AI 管家。刚才所有后台工具都已经执行完毕。"
            "现在请直接用简洁、友好、清晰的中文向玩家汇报本次查看或修改的具体结果与生效方式。"
            "严禁输出任何 <agent_action>、</agent_action> 或 DSML 标签。"
        )
        tool_recap = "\n".join(_summarize_tool_item(r) for r in executed_log)
        obs_recap_parts: list[str] = []
        for r in executed_log[-4:]:
            obs_recap_parts.append(format_tool_observation(r["tool"], r.get("result") or {})[:1200])
        obs_recap = "\n\n".join(obs_recap_parts)
        safe_user_msg = (user_message or "").strip() or "请查看我上传的附件并汇报处理结果。"
        summary_msgs = [
            {"role": "user", "content": safe_user_msg},
            {"role": "assistant", "content": f"已在后台完成以下酒馆工具操作：\n{tool_recap}"},
            {
                "role": "user",
                "content": (
                    f"以下是工具返回的真实数据参考：\n{obs_recap}\n\n"
                    "请严格基于上面的真实工具数据，用简洁清晰的中文向我汇报结果：你查到了什么、具体新增或修改了什么、接下来怎么用或验证。"
                ),
            },
        ]
        if final_visible_parts:
            yield {"type": "delta", "text": "\n\n", "step": max_steps + 1}
        summary_vis = ""
        summary_usage: dict[str, Any] = {}
        try:
            for tag, payload in _stream_filtered_step(
                agent_prof, summary_sys, summary_msgs, max_steps + 1, stream_fn=stream_fn, usage_out=summary_usage
            ):
                if tag == "event":
                    yield payload
                elif tag == "result":
                    _, summary_vis = payload
            _accumulate_step_usage(summary_usage)
        except Exception:
            summary_vis = ""

        if summary_vis:
            final_visible_parts.append(summary_vis)
        else:
            fallback = _build_fallback_report(executed_log, any_mutated)
            final_visible_parts.append(fallback)
            yield {"type": "delta", "text": fallback, "step": max_steps + 1}

    final_reply = sanitize_copilot_text("\n\n".join(p for p in final_visible_parts if p))
    if not final_reply and executed_log:
        final_reply = _build_fallback_report(executed_log, any_mutated)
    if (
        not executed_log
        and not any_mutated
        and (unexecuted_write_warning or _looks_like_unexecuted_write_claim(final_reply))
    ):
        unexecuted_write_warning = True
        warn_banner = (
            "\n\n> ⚠️ **系统防幻觉提示**：本轮管家实际工具调用次数为 `0`，上述「已修改 / 已保存」仅属口头回复，"
            "**设定与存档尚未发生任何实际改动**。如需落盘生效，请回复「请直接调用工具落盘修改」重试。"
        )
        if "系统防幻觉提示" not in final_reply:
            final_reply = (final_reply + warn_banner).strip()
            yield {"type": "delta", "text": warn_banner, "step": max_steps + 2}

    done_evt: dict[str, Any] = {
        "type": "done",
        "mutated": any_mutated,
        "reply": final_reply,
    }
    if unexecuted_write_warning:
        done_evt["unexecuted_write_warning"] = True
    yield done_evt
