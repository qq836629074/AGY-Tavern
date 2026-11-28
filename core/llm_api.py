"""Zero-dependency multi-provider LLM API client (OpenAI-compatible / Gemini / Anthropic) for AGY-Tavern."""

from __future__ import annotations

import copy
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator

from .models import slugify
from .session import TavernStore

DEFAULT_API_CONFIG: dict[str, Any] = {
    "engine_mode": "antigravity",  # "antigravity" | "api"
    "active_profile": "openai_default",
    "profiles": [
        {
            "id": "openai_default",
            "name": "OpenAI / 兼容中转（通用）",
            "provider": "openai_compat",
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
            "model": "gpt-4o-mini",
            "temperature": 0.85,
            "max_tokens": 6144,
            "top_p": 0.95,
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
            "model": "deepseek-flash",
            "temperature": 0.9,
            "max_tokens": 6144,
            "top_p": 0.95,
            "context_turns": 16,
            "timeout": 120,
            "enable_meta_sync": True,
        },
        {
            "id": "zhipu_glm",
            "name": "智谱 GLM 官方",
            "provider": "openai_compat",
            "base_url": "https://open.bigmodel.cn/api/paas/v4",
            "api_key": "",
            "model": "glm-5.3-flash",
            "temperature": 0.85,
            "max_tokens": 6144,
            "top_p": 0.95,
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
            "temperature": 0.9,
            "max_tokens": 6144,
            "top_p": 0.95,
            "context_turns": 18,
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
            "temperature": 0.9,
            "max_tokens": 6144,
            "top_p": 0.95,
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
            "temperature": 0.85,
            "max_tokens": 6144,
            "top_p": 0.95,
            "context_turns": 14,
            "timeout": 180,
            "enable_meta_sync": True,
        },
    ],
}

META_OPEN_TAG = "<tavern_meta>"
META_CLOSE_TAG = "</tavern_meta>"

META_SYNC_INSTRUCTION = """
## AGY-Tavern 后台同步尾注（系统内部协议，前端会自动隐藏）
1. 请先专注写出**完整、沉浸、细腻的剧情正文**（绝不要在正文中提及本协议、输出裸 JSON，也**不要在正文末尾重复手写 A/B/C 选项列表**——选项只放在下方 JSON 的 `choices` 中，前端会自动内嵌在正文末尾渲染成可点击按钮）。
2. `choices` 为**每轮必填项**：务必提供 3 个简短、有张力、视角各异的下一步行动选项（格式如 `["A. ...", "B. ...", "C. ..."]`）。
3. `npcs` 仅收录**真实登场的有独立人格的角色**，切勿把终端/AI系统（如 PRTS）、物品或组织建档为 NPC；首次建档务必在 `npcs` 中写明 `好感=整数`（范围 `-100~100`，按真实关系定初始分：死敌/杀意 `-80~-50`，敌对/厌恶 `-45~-15`，冷淡/警惕 `-10~5`，陌生/中立 `0~15`，友善/普通同僚 `20~45`，信赖/熟识 `55~80`，生死相托/挚爱 `85~100`，严禁一律默认40；后续变动可用 `char_aff` 的 `["角色名:+2"]` / `["角色名:-5"]` 增减或 `["角色名=-50"]` 设绝对值）。当图鉴中已有角色因**死亡、彻底消亡或永久退场**而不再存在时，务必在 `remove_npcs` 中填入其姓名以自动移出图鉴！
4. **进阶叙事联动字段（仅在剧情确实发生时填写，平时直接省略）**：
   - `act_next: true`：仅当当前剧本幕的核心主目标已达成、需要进入下一幕时填 `true`；
   - `companions` / `marry` / `children`：角色正式成为核心常驻伙伴、缔结伴侣誓约或迎来子嗣时填写；
   - `player_info` / `player_abilities`：主角身份或能力有新成长时填写（如 `["身份=罗德岛指挥官"]`、`["源石技艺|精通|..."]`）；
   - `summary` / `facts`：每隔约 8～10 轮或重大转折时，用一句话更新长期剧情摘要 `summary` 或记录关键承诺/伏笔 `facts`。
5. 在整段剧情正文完全结束后，另起一行附上一段**尽量精简**的 `<tavern_meta>{JSON}</tavern_meta>` 用于同步可点击选项、侧边栏状态与图鉴（**务必把 `"choices"` 放在 JSON 第一位，以便前端紧贴正文秒出选项；其余字段若本轮未变化请直接省略**，大幅减少输出耗时，确保严格合法 JSON）：
<tavern_meta>
{
  "choices": ["A. 选项一", "B. 选项二", "C. 选项三"],
  "title": "本楼4~10字短标题",
  "mood": "当前核心情绪",
  "location": "当前地点",
  "time": "当前时间",
  "inner_thought": "角色简短内心独白",
  "affection_delta": 0,
  "char_aff": ["角色名:+2"],
  "custom": {"自定义状态键": "值"},
  "inventory_add": [],
  "inventory_remove": [],
  "npcs": ["新登场或有重要变动的真实人物|身份=...|背景=...|外貌=...|态度=...|好感=按当前关系填-100~100整数|动向=...|技能=...|评级=...|事件=..."],
  "remove_npcs": [],
  "companions": [],
  "act_next": false,
  "summary": "",
  "facts": []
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


class LLMApiManager:
    """Persist API profiles cleanly in data/api_config.json (isolated from Antigravity config/saves)."""

    def __init__(self, store: TavernStore):
        self.store = store
        self.config_path: Path = store.data_dir / "api_config.json"

    def get_config(self) -> dict[str, Any]:
        src_path = self.config_path if self.config_path.exists() else (self.store.data_dir / "api_config.default.json")
        if not src_path.exists():
            return copy.deepcopy(DEFAULT_API_CONFIG)
        try:
            raw = self.store._read_json(src_path)
        except Exception:
            return copy.deepcopy(DEFAULT_API_CONFIG)
        cfg = copy.deepcopy(DEFAULT_API_CONFIG)
        mode = str(raw.get("engine_mode") or "antigravity").lower()
        cfg["engine_mode"] = "api" if mode == "api" else "antigravity"
        profiles = raw.get("profiles")
        if isinstance(profiles, list) and profiles:
            cfg["profiles"] = profiles
        ap = str(raw.get("active_profile") or "")
        if any(p.get("id") == ap for p in cfg["profiles"]):
            cfg["active_profile"] = ap
        else:
            cfg["active_profile"] = cfg["profiles"][0]["id"]
        return cfg

    def get_public_config(self) -> dict[str, Any]:
        """Return API config with API keys masked for safe frontend rendering."""
        cfg = self.get_config()
        pub_profiles = []
        for p in cfg["profiles"]:
            item = copy.deepcopy(p)
            raw_key = str(item.get("api_key") or "")
            item["has_key"] = bool(raw_key.strip())
            item["api_key_masked"] = mask_api_key(raw_key)
            item.pop("api_key", None)
            pub_profiles.append(item)
        return {
            "engine_mode": cfg["engine_mode"],
            "active_profile": cfg["active_profile"],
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

    def save_profile(self, data: dict[str, Any], activate: bool = True) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("配置名称不能为空")
        provider = str(data.get("provider") or "openai_compat").strip().lower()
        if provider not in ("openai_compat", "gemini", "anthropic"):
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

            rec = {
                "id": pid,
                "name": name,
                "provider": provider,
                "base_url": base_url,
                "api_key": api_key,
                "model": model,
                "temperature": max(0.0, min(2.0, float(data.get("temperature", 0.85)))),
                "max_tokens": max(128, min(32768, int(data.get("max_tokens", 6144)))),
                "top_p": max(0.05, min(1.0, float(data.get("top_p", 0.95)))),
                "context_turns": max(4, min(60, int(data.get("context_turns", 16)))),
                "timeout": max(15, min(600, int(data.get("timeout", 120)))),
                "reasoning_effort": str(data.get("reasoning_effort") or "").strip().lower(),
                "enable_meta_sync": bool(data.get("enable_meta_sync", True)),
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
            self.store._write_json(self.config_path, cfg)
        return self.get_public_config()

    def get_active_profile(self, profile_id: str | None = None) -> dict[str, Any]:
        cfg = self.get_config()
        target_id = profile_id or cfg["active_profile"]
        prof = next((p for p in cfg["profiles"] if p.get("id") == target_id), None)
        if not prof:
            prof = cfg["profiles"][0]
        return prof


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


def build_chat_messages(
    prep: dict[str, Any],
    user_input: str,
    enable_meta_sync: bool = True,
    dice_check: dict[str, Any] | None = None,
    as_swipe: bool = False,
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
    sys_parts: list[str] = [
        f"你正在进行沉浸式角色扮演与互动叙事。你扮演「{char['name']}」及当前世界的全部 NPC 与旁白，用户扮演「{persona.get('name', '旅人')}」。",
        "绝对禁止替用户描写其动作、台词或心理决定；保持完整、细腻、有画面感的文学表达。",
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

    if enable_meta_sync:
        sys_parts.append(META_SYNC_INSTRUCTION)

    system_prompt = "\n\n".join(p for p in sys_parts if p and p.strip())

    # ---- Per-turn dynamic context (injected on latest user turn to preserve prefix cache!) ----
    dyn_parts: list[str] = []
    sc = prep.get("scenario")
    if isinstance(sc, dict):
        acts = sc.get("acts") or []
        cur_act = next((a for a in acts if a.get("status") == "active"), None)
        sc_lines = [f"【当前剧本主线：{sc.get('name', '')}】"]
        if cur_act:
            sc_lines.append(f"- 当前推进幕：{cur_act.get('title', '')} — 目标：{cur_act.get('goal', '')}")
            if cur_act.get("hints"):
                sc_lines.append(f"- 导演提示：{_neutralize_cli_hints(cur_act['hints'])}")
        if sc.get("director_rules"):
            sc_lines.append("- 导演规则：" + "；".join(_neutralize_cli_hints(r) for r in sc["director_rules"]))
        dyn_parts.append("\n".join(sc_lines))

    state_lines = [
        "【当前实时状态】",
        f"- 时间：{st.get('time', '未知')} | 地点：{st.get('location', '未知')} | 天气：{st.get('weather', '未知')}",
        f"- 心情：{st.get('mood', '平静')} | 好感：{st.get('affection', 50)}/100 | 着装：{st.get('outfit', '日常')}",
        f"- 物品：{', '.join(st.get('inventory') or []) or '空'}",
    ]
    if st.get("custom"):
        state_lines.append(f"- 自定义状态：{json.dumps(st['custom'], ensure_ascii=False)}")
    dyn_parts.append("\n".join(state_lines))

    if prep.get("memory_summary"):
        dyn_parts.append(f"【长期剧情摘要】\n{prep['memory_summary']}")
    if prep.get("pinned_facts"):
        dyn_parts.append("【核心关键事实】\n" + "\n".join(f"- {f['text']}" for f in prep["pinned_facts"]))
    if prep.get("triggered_lore"):
        lore_lines = ["【命中的世界书词条】"]
        for e in prep["triggered_lore"]:
            lore_lines.append(f"- [{e['comment']}] {_neutralize_cli_hints(e['content'])}")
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

    cg = prep.get("chapter_grounding")
    if isinstance(cg, dict) and cg.get("excerpts"):
        ch_lo, ch_hi = cg.get("chapter_range") or [0, 0]
        cg_lines = [
            f"【当前幕原著参考素材（第{ch_lo}～{ch_hi}章精选片段；仅用于还原人物口癖、冷幽默、微表情与环境细节。"
            "若玩家已通过自由选择改变剧情走向或人际关系，务必严格服从当前存档事实，严禁强行拉回原著或剧透尚未发生的后续事件）】"
        ]
        for ex in cg["excerpts"]:
            ch_lbl = ex.get("chapter_title") or f"第{ex.get('chapter')}章"
            cg_lines.append(f"--- {ch_lbl} ---\n{ex['text']}")
        dyn_parts.append("\n".join(cg_lines))

    if dice_check:
        sign = "+" if int(dice_check.get("stat_bonus", 0)) >= 0 else ""
        dyn_parts.append(
            "【本轮后台 d100 检定结果（请严格按此成败演绎剧情）】\n"
            f"- 行动：{dice_check.get('action')} | 属性：{dice_check.get('stat_name')} | "
            f"掷骰：d100({dice_check.get('raw_roll')}) {sign}{dice_check.get('stat_bonus')} = {dice_check.get('total')} vs DC {dice_check.get('difficulty')} → {dice_check.get('emoji', '')} {dice_check.get('label')}\n"
            f"- 演绎指导：{dice_check.get('guidance', '')}"
        )

    # Build multi-turn messages from recent_history
    history = list(prep.get("recent_history") or [])
    if as_swipe and history and history[-1].get("role") == "assistant":
        history = history[:-1]

    messages: list[dict[str, str]] = []
    for item in history:
        role = "assistant" if item.get("role") == "assistant" else "user"
        content = str(item.get("content") or "").strip()
        if not content:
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

    # Respect author_note_depth inside messages (fallback to dynamic context on latest user turn)
    an_text = str(prep.get("author_note") or "").strip()
    an_depth = max(0, int(prep.get("author_note_depth", 2) or 0))
    if an_text:
        an_block = f"[作者注释（最高优先级引导）：{an_text}]"
        if an_depth > 0 and len(messages) > an_depth:
            target_idx = len(messages) - 1 - an_depth
            messages[target_idx]["content"] = f"{messages[target_idx]['content']}\n\n{an_block}"
        else:
            dyn_parts.append(an_block)

    # Attach dynamic context prefix + Depth-0 protocol anchor onto the latest user message
    if messages and messages[-1]["role"] == "user":
        cur_user_text = messages[-1]["content"]
        prefix = ""
        if dyn_parts:
            prefix = "<turn_context>\n" + "\n\n".join(dyn_parts) + "\n</turn_context>\n\n"
        suffix = ""
        if enable_meta_sync:
            cur_floor = int(prep.get("floor", 0) or 0)
            mem_hint = (
                "4) 当前已推进较多楼层，顺手在 `summary` 中更新一句长期剧情摘要。"
                if (cur_floor >= 10 and (cur_floor % 10 == 0 or not prep.get("memory_summary")))
                else ""
            )
            suffix = (
                "\n\n[系统协议提醒：本轮剧情正文结束后，立即另起一行输出精简合法的 `<tavern_meta>{...}</tavern_meta>` JSON："
                "1) 必须把 `\"choices\"` 放在 JSON 第一个字段，包含 3 个以 `A. / B. / C.` 开头、紧贴当前局势的可点击选项，切勿省略；"
                "2) 未变化的字段全部省略以提速；3) 若有新人物登场写入 `npcs`，务必带上符合当前关系的 `好感=整数`（-100~100）。"
                f"{mem_hint}]"
            )
        messages[-1]["content"] = f"{prefix}{cur_user_text}{suffix}"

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
                obj = json.loads(raw_json)
                if isinstance(obj, dict):
                    meta = obj
            except json.JSONDecodeError:
                # Try extracting first {...} object
                m = re.search(r"\{[\s\S]*\}", raw_json)
                if m:
                    try:
                        obj = json.loads(m.group(0))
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


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        body = ""
    if body:
        try:
            obj = json.loads(body)
            if isinstance(obj, dict):
                err = obj.get("error")
                if isinstance(err, dict) and err.get("message"):
                    return f"HTTP {exc.code}: {err['message']}"
                if isinstance(err, str):
                    return f"HTTP {exc.code}: {err}"
                if obj.get("message"):
                    return f"HTTP {exc.code}: {obj['message']}"
        except Exception:
            pass
        return f"HTTP {exc.code}: {body[:240]}"
    return f"HTTP {exc.code}: {exc.reason}"


def _build_stream_request(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, str]],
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
        "User-Agent": "AGY-Tavern/2.0",
    }

    effort = str(profile.get("reasoning_effort") or "").strip().lower()

    if provider == "gemini":
        gem_model = model.removeprefix("models/")
        url = f"{base}/models/{gem_model}:streamGenerateContent?alt=sse"
        if api_key:
            headers["x-goog-api-key"] = api_key
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
        ]
        gen_cfg: dict[str, Any] = {
            "temperature": temperature,
            "topP": top_p,
            "maxOutputTokens": max_tokens,
        }
        if effort in ("none", "minimal", "low", "medium", "high", "max"):
            gem_budgets = {"none": 0, "minimal": 0, "low": 1024, "medium": 4096, "high": 8192, "max": 16384}
            budget = gem_budgets[effort]
            gen_cfg["thinkingConfig"] = {"thinkingBudget": budget, "includeThoughts": budget > 0}
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
    elif provider == "anthropic":
        url = base if base.endswith("/messages") else f"{base}/messages"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        payload = {
            "model": model,
            "system": system_prompt,
            "messages": messages,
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
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
            "stream": True,
        }
        base_low = base.lower()
        model_low = model.lower()
        is_glm = ("bigmodel.cn" in base_low) or ("z.ai" in base_low) or model_low.startswith("glm-")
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
        elif effort in ("none", "minimal", "low", "medium", "high", "max"):
            payload["reasoning_effort"] = effort

    return urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )


def stream_llm_events(
    profile: dict[str, Any],
    system_prompt: str,
    messages: list[dict[str, str]],
) -> Iterator[tuple[str, str]]:
    """Yield ('thinking'|'content', delta) events from OpenAI-compat, Gemini, or Anthropic SSE streams."""
    provider = str(profile.get("provider") or "openai_compat").lower()
    timeout = int(profile.get("timeout", 120))
    active_prof = profile
    resp = None
    stripped_reasoning = False
    for attempt in range(2):
        req = _build_stream_request(active_prof, system_prompt, messages)
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
            break
        except urllib.error.HTTPError as exc:
            detail = _http_error_detail(exc)
            code = exc.code
            exc.close()
            # Auto-fallback if an endpoint rejects reasoning_effort / thinking parameter with HTTP 400
            if (
                attempt == 0
                and code == 400
                and not stripped_reasoning
                and str(active_prof.get("reasoning_effort") or "").strip()
                and any(k in detail.lower() for k in ("reasoning", "thinking", "unsupported", "unknown", "invalid"))
            ):
                stripped_reasoning = True
                active_prof = copy.deepcopy(active_prof)
                active_prof["reasoning_effort"] = ""
                continue
            if attempt == 0 and code in (429, 502, 503, 504):
                time.sleep(1.2)
                continue
            raise RuntimeError(detail) from exc
        except urllib.error.URLError as exc:
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise RuntimeError(f"无法连接 API 地址：{exc.reason}") from exc
    if resp is None:
        raise RuntimeError("API 连接失败")

    with resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype and "text/event-stream" not in ctype:
            raw = resp.read().decode("utf-8", errors="replace")
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("error"):
                err = obj["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"API 返回错误：{msg or err}")
            t_txt, c_txt = _extract_non_stream_parts(provider, obj)
            if t_txt:
                yield ("thinking", t_txt)
            if c_txt:
                yield ("content", c_txt)
            return

        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
            else:
                continue
            if not data_str or data_str == "[DONE]":
                continue
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if isinstance(chunk, dict) and chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"API 流式返回错误：{msg or err}")
            t_delta, c_delta = _extract_stream_parts(provider, chunk)
            if t_delta:
                yield ("thinking", t_delta)
            if c_delta:
                yield ("content", c_delta)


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
        url = f"{base}/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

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


def generate_fallback_choices(
    profile: dict[str, Any],
    prose: str,
    character_name: str = "",
) -> list[str]:
    """Ultra-fast fallback call when a model omits choices in <tavern_meta>."""
    tail = str(prose or "").strip()[-600:]
    if not tail:
        return []
    fast_prof = copy.deepcopy(profile)
    fast_prof["max_tokens"] = 360
    fast_prof["temperature"] = 0.7
    fast_prof["timeout"] = min(25, int(profile.get("timeout", 25)))
    if str(fast_prof.get("provider") or "openai_compat").lower() == "openai_compat":
        m_low = str(fast_prof.get("model") or "").lower()
        fast_prof["reasoning_effort"] = "low" if m_low.startswith("glm-5.3") else "none"

    sys_p = (
        "你是互动剧情选项生成器。根据刚发生的剧情结尾，为主角生成 3 个紧贴当前局势、视角不同的下一步行动选项。"
        "只输出一个 JSON 字符串数组，例如 [\"A. [侦察] ...\", \"B. [战术] ...\", \"C. [交涉] ...\"]，严禁输出 Markdown 或任何多余文字。"
    )
    user_p = f"当前角色/世界：{character_name or '剧情舞台'}\n\n刚发生的剧情结尾：\n{tail}\n\n请直接输出 3 个选项的 JSON 数组："
    chunks: list[str] = []
    try:
        for kind, delta in stream_llm_events(fast_prof, sys_p, [{"role": "user", "content": user_p}]):
            if kind == "content" and delta:
                chunks.append(delta)
    except Exception:
        return []

    raw = "".join(chunks).strip()
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                cleaned = [re.sub(r"\*\*|__", "", str(x)).strip() for x in arr if str(x).strip()]
                if len(cleaned) >= 2:
                    return cleaned[:4]
        except json.JSONDecodeError:
            pass
    _, line_choices = _extract_trailing_prose_choices(raw)
    return line_choices[:4]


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
