"""Universal protocol-agnostic ReAct Agent loop for AGY-Tavern AI Copilot."""

from __future__ import annotations

import copy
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
}


def _build_agent_system_prompt(store: TavernStore) -> str:
    overview = execute_agent_tool(store, "get_overview", {})
    overview_str = json.dumps(overview, ensure_ascii=False)
    if len(overview_str) > 3000:
        overview_str = overview_str[:3000] + "...(可用 get_overview/read_item 查看完整列表)"
    return f"""你是 **AGY-Tavern 酒馆全能 AI 管家**（类似 Antigravity / DSH 操控台），专门帮助玩家通过自然语言直接管理、创作、修改、操控本机酒馆的一切功能。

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
   - 写角色卡/剧本/世界书时，内容要丰满、精致、有沉浸感，不要敷衍留空。
   - 绝对不要假装执行了操作——必须真正输出 `<agent_action>` 让系统落盘。

## 当前酒馆实时快照
{overview_str}

{TOOL_CATALOG_PROMPT}
"""


ACTION_BLOCK_RE = re.compile(r"<agent_action>([\s\S]*?)</agent_action>", re.IGNORECASE)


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
        acts, errs = _parse_action_json_blob(m.group(1))
        actions.extend(acts)
        errors.extend(errs)
    # Recover unclosed trailing <agent_action>{...} if model forgot </agent_action>
    tail = raw[last_end:]
    open_m = re.search(r"<agent_action>([\s\S]+)$", tail, re.IGNORECASE)
    if open_m:
        acts, errs = _parse_action_json_blob(open_m.group(1))
        actions.extend(acts)
        errors.extend(errs)
    return actions, errors


def _extract_actions(text: str) -> list[dict[str, Any]]:
    return _extract_actions_with_errors(text)[0]


def sanitize_copilot_text(text: str) -> str:
    """Remove action tags, stray closing tags, and leaked DeepSeek DSML markers."""
    s = str(text or "")
    s = ACTION_BLOCK_RE.sub("", s)
    s = ACTION_RE.sub("", s)
    s = STRAY_ACTION_TAG_RE.sub("", s)
    s = DSML_BLOCK_RE.sub("", s)
    s = DSML_TAG_RE.sub("", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _stream_filtered_step(
    agent_prof: dict[str, Any],
    sys_prompt: str,
    messages: list[dict[str, str]],
    step: int,
) -> Iterator[tuple[str, Any]]:
    """Stream one LLM step while filtering <agent_action>, stray closing tags, and DSML noise."""
    raw_parts: list[str] = []
    visible_parts: list[str] = []
    pending = ""
    in_action = False
    close_len = len(ACTION_CLOSE_TAG)

    def _emit_clean(chunk: str) -> Iterator[tuple[str, Any]]:
        cleaned = STRAY_ACTION_TAG_RE.sub("", chunk)
        cleaned = DSML_BLOCK_RE.sub("", cleaned)
        cleaned = DSML_TAG_RE.sub("", cleaned)
        if cleaned:
            visible_parts.append(cleaned)
            yield ("event", {"type": "delta", "text": cleaned, "step": step})

    for kind, delta in stream_llm_events(agent_prof, sys_prompt, messages):
        if kind == "thinking":
            yield ("event", {"type": "thinking", "text": delta, "step": step})
            continue
        if not delta:
            continue
        raw_parts.append(delta)
        pending += delta

        while pending:
            if in_action:
                idx = pending.lower().find(ACTION_CLOSE_TAG)
                if idx != -1:
                    pending = pending[idx + close_len :]
                    in_action = False
                else:
                    if len(pending) > close_len:
                        pending = pending[-close_len:]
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
                    pending = pending[len(ACTION_OPEN_TAG) :]
                    in_action = True
                    continue
                if low.startswith(ACTION_CLOSE_TAG):
                    pending = pending[close_len:]
                    continue

                # Check if pending could still be a prefix of <agent_action>, </agent_action>, or DSML tag
                gt = pending.find(">")
                if gt != -1:
                    tag_candidate = pending[: gt + 1]
                    if STRAY_ACTION_TAG_RE.fullmatch(tag_candidate) or DSML_TAG_RE.fullmatch(tag_candidate):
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

    if pending and not in_action:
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


def run_tavern_agent_stream(
    store: TavernStore,
    profile: dict[str, Any],
    history: list[dict[str, str]],
    user_message: str,
    max_steps: int = 10,
) -> Iterator[dict[str, Any]]:
    """Run multi-step ReAct Copilot loop and yield SSE events cleanly."""
    sys_prompt = _build_agent_system_prompt(store)
    messages: list[dict[str, str]] = []
    for m in (history or [])[-12:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        content = sanitize_copilot_text(str(m.get("content") or ""))
        if content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_message.strip()})

    agent_prof = copy.deepcopy(profile)
    agent_prof["max_tokens"] = max(6144, int(profile.get("max_tokens", 6144)))
    agent_prof["temperature"] = min(0.7, float(profile.get("temperature", 0.7)))

    yield {"type": "start", "model": agent_prof.get("model")}

    any_mutated = False
    final_visible_parts: list[str] = []
    executed_log: list[dict[str, Any]] = []
    last_step_had_visible_reply = False
    parse_retry_count = 0

    for step in range(1, max_steps + 1):
        raw_full = ""
        vis_text = ""
        for tag, payload in _stream_filtered_step(agent_prof, sys_prompt, messages, step):
            if tag == "event":
                yield payload
            elif tag == "result":
                raw_full, vis_text = payload

        if vis_text:
            final_visible_parts.append(vis_text)

        actions, parse_errors = _extract_actions_with_errors(raw_full)
        if not actions:
            # Self-repair if model emitted a malformed <agent_action> instead of silently dropping execution
            if parse_errors and parse_retry_count < 2 and step < max_steps:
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
            last_step_had_visible_reply = bool(vis_text)
            break

        messages.append({"role": "assistant", "content": _format_assistant_tool_history(vis_text, actions)})
        obs_blocks: list[str] = []
        for act in actions:
            tname = act["tool"]
            targs = act["args"]
            yield {"type": "tool_start", "tool": tname, "args": targs, "step": step}
            try:
                res = execute_agent_tool(store, tname, targs, profile=agent_prof)
                if tname not in ("get_overview", "read_item") and res.get("ok"):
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
        summary_msgs = [
            {"role": "user", "content": user_message.strip()},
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
        try:
            for tag, payload in _stream_filtered_step(agent_prof, summary_sys, summary_msgs, max_steps + 1):
                if tag == "event":
                    yield payload
                elif tag == "result":
                    _, summary_vis = payload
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

    yield {
        "type": "done",
        "mutated": any_mutated,
        "reply": final_reply,
    }
