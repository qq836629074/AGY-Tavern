"""Prompt context formatter and Antigravity Generative-UI HTML Status HUD builder."""

from __future__ import annotations

import html
from typing import Any


def format_turn_brief(prep: dict[str, Any], delta: bool = False) -> str:
    """Render a crisp, high-signal markdown context pack for the LLM to roleplay from.

    When `delta=True` (for consecutive turns inside the same Antigravity conversation),
    skips repeating the full Character Card, Persona, Preset, and recent chat history
    to cut per-turn tool output tokens by ~70-80%, emitting only live State, Triggered
    Lorebook, Recalled Long-Term Memories, Author's Note, and maintenance hints.
    """
    char = prep["character"]
    persona = prep["persona"]
    preset = prep["preset"]
    st = prep["current_state"]

    mode_tag = "DELTA" if delta else "FULL"
    lines: list[str] = [
        f"# [AGY-Tavern {mode_tag}] Session: `{prep['session_id']}` | Branch: `{prep['branch']}` | Next Floor: F{prep['next_floor']} | Char: {char['name']}",
    ]

    if not delta:
        lines.extend(
            [
                "",
                "## Active Character Card",
                f"- **Name (`{{char}}`)**: {char['name']}",
            ]
        )
        if char.get("description"):
            lines.append(f"- **Description**:\n{char['description']}")
        if char.get("personality"):
            lines.append(f"- **Personality**: {char['personality']}")
        if char.get("scenario"):
            lines.append(f"- **Scenario**: {char['scenario']}")
        if char.get("mes_example"):
            lines.append(f"- **Dialogue Examples**:\n{char['mes_example']}")
        if char.get("system_prompt"):
            lines.append(f"- **Card System Prompt**: {char['system_prompt']}")

        if prep.get("group_cast"):
            lines.append("")
            lines.append("## Group Chat Co-Starring Character Cards (同台角色卡)")
            for co in prep["group_cast"]:
                lines.append(f"### ✦ {co['name']} (`{co['id']}`)")
                if co.get("personality"):
                    lines.append(f"- **Personality**: {co['personality']}")
                if co.get("description"):
                    lines.append(f"- **Description**: {co['description']}")
                if co.get("mes_example"):
                    lines.append(f"- **Dialogue Examples**:\n{co['mes_example']}")
            lines.append(
                "- **Group RP Rule**: Multiple Character Cards are present in this scene. Stay strictly faithful to each character's distinct voice, personality, and reactions; characters may naturally interact with both {{user}} and one another."
            )

        lines.extend(
            [
                "",
                "## User Persona",
                f"- **Name (`{{user}}`)**: {persona.get('name', '旅人')}",
                f"- **Description**: {persona.get('description', '普通旅人')}",
                "",
                f"## Active Writing Preset: {preset.get('name', 'Default')}",
                preset.get("system_instructions", ""),
                preset.get("style_guidelines", ""),
            ]
        )

    lines.extend(
        [
            "",
            "## Current RPG / Galgame State",
            f"- Time: {st.get('time', '未知')} | Location: {st.get('location', '未知')} | Weather: {st.get('weather', '未知')}",
            f"- Mood: {st.get('mood', '平静')} | Affection: {st.get('affection', 50)}/100 | Outfit: {st.get('outfit', '默认')}",
            f"- Inventory: {', '.join(st.get('inventory', [])) or '空'}",
            f"- Last Inner Thought: {st.get('inner_thought', '……')}",
        ]
    )
    if st.get("custom"):
        lines.append(f"- Custom Stats: {st['custom']}")
    if prep.get("dice_enabled"):
        pre_val = prep.get("next_raw_d100")
        pre_hint = f" | **本轮预掷裸点数 `next_raw_d100 = {pre_val}`**" if pre_val is not None else ""
        lines.append(
            f"- **🎲 后台掷骰检定模式**: **开启**{pre_hint}"
            "（遇到关键说服、试探套话、专业/才艺发挥、敏锐观察或场面博弈时果断检定，纯日常闲聊跳过；"
            "**严禁因看到 `next_raw_d100` 点数偏低而找借口逃避检定**，低点翻车与代价成功往往最出彩！"
            "优先直接使用 `next_raw_d100` 并在 `turn-commit` 中加 `--use-preroll --roll-action \"...\" --roll-stat \"...\" --roll-dc 45` 一步核销，无需额外调 `roll`！"
            "严格按 4 档客观 DC：**简单 30 / 常规 45 / 困难 60 / 极难 75**，在回复正文开头以一行 `> 🎲 **后台检定**｜...` 公示结果后诚实演绎！）"
        )
    else:
        lines.append("- **🎲 后台掷骰检定模式**: 关闭（纯叙事推进，严禁主动调用 `roll` / `--roll-stat` 或在正文中自行掷骰，除非用户明确要求）")

    sc = prep.get("scenario")
    if isinstance(sc, dict):
        acts = sc.get("acts") or []
        cur_act = next((a for a in acts if a.get("status") == "active"), None)
        next_act = next((a for a in acts if a.get("status") == "pending"), None)
        clk = sc.get("clock") or {}
        clk_str = f" | ⏳ {clk.get('label')}: {clk.get('current')}/{clk.get('max')}{clk.get('unit', '')}" if clk.get("label") else ""
        lines.extend(["", f"## Active Scenario Spine: {sc.get('name', '自定义剧本')}{clk_str}"])
        if cur_act:
            lines.append(f"- **▶ 当前推进幕 ({cur_act['id']})**: {cur_act['title']} — 目标：{cur_act.get('goal', '')}")
            if cur_act.get("hints"):
                lines.append(f"  *导演提示*: {cur_act['hints']}")
        if next_act:
            lines.append(f"- **⏭ 下一幕预告**: {next_act['title']}（达成当前目标时在 turn-commit 加 `--act-next`）")
        if not delta:
            if sc.get("director_rules"):
                lines.append("- **导演规则与结局锚点**:")
                for r in sc["director_rules"]:
                    lines.append(f"  - {r}")
            if sc.get("cast_pool"):
                lines.append("- **暗处待登场人物池（剧情自然遇上时用 `--npc` 自动建档收录！）**:")
                for cp in sc["cast_pool"]:
                    lines.append(f"  - {cp}")

    known_comp = prep.get("known_companions") or []
    known_off = prep.get("known_offspring") or []
    known_npcs = prep.get("known_npcs") or []
    if known_comp:
        c_roster = "、".join(f"{n['name']}({'💍配偶' if n.get('married') else n['bond']} · 好感{n.get('affection', 65)})" for n in known_comp)
        lines.append(f"- **💞 伙伴栏（亲密/信赖伙伴）**: {c_roster}")
    if known_off:
        o_roster = "、".join(f"{c['name']}({c.get('parent_name') or '双亲'}之子 · {c.get('age_stage') or '幼年期'})" for c in known_off)
        lines.append(f"- **👶 子嗣栏（家族传承）**: {o_roster}")
    if known_npcs:
        roster = "、".join(f"{n['name']}({n['attitude']} · 好感{n.get('affection', 0)})" for n in known_npcs)
        lines.append(f"- **👥 角色栏（初遇/敌方/中立角色）**: {roster}")
    cs = prep.get("codex_schema") or {}
    if not delta and (known_comp or known_off or known_npcs or isinstance(sc, dict) or cs.get("prompt_hint")):
        if cs.get("prompt_hint"):
            lines.append(f"- **世界观图鉴适配 ({cs.get('label', '自动')})**: {cs['prompt_hint']}")
        lines.append("- **图鉴与按角色好感规则**: 好感度按**单个角色**独立计算（用 `--char-aff \"角色名:+3\"` 更新，不要绑在世界卡上）；初遇新角色/长辈/导师/路人/反派一律用 `--npc \"姓名|身份|背景=年龄与出身或种族|外貌=外貌性格|态度=态度|动向=当前动向|技能=核心专长或战斗技艺|评级=影响力或战力|事件=初遇事件\"` 完整填写（严禁漏填背景和技能导致出现无脑未知/待观察！）；**自动退场清理**：当图鉴中的角色因**死亡、彻底失踪或永久退场**而不再存在时，用 `--rm-npc \"角色名\"` 自动将其从角色图鉴移出；**宁缺毋滥**：仅当重要核心人物与主角真正建立持续的深度亲密关系/核心常驻搭档/恋人/生死之交时，才用 `--companion` 晋升【伙伴栏】；缔结誓约用 `--marry`；迎来子嗣用 `--child` 进【子嗣栏】！")

    if not delta:
        if prep.get("memory_summary"):
            lines.extend(["", "## Long-Term Story Summary", prep["memory_summary"]])
        if prep.get("pinned_facts"):
            lines.append("")
            lines.append("## Core Pinned Facts & Promises (High Importance)")
            for f in prep["pinned_facts"]:
                pin_mark = "📌" if f.get("pinned") else f"★{f.get('importance', 4)}"
                lines.append(f"- [{pin_mark}] {f['text']}")
        if prep.get("chapters"):
            lines.append("")
            lines.append("## Chapter Milestones")
            for ch in prep["chapters"][-6:]:
                lines.append(f"- [F{ch['floor']}] {ch['note']}")

    # Delta Lorebook Deduplication: in delta mode, only print freshly needed lore in full
    if delta:
        fresh = prep.get("fresh_lore") or []
        carried = prep.get("carried_over_lore") or []
        if carried:
            names = "、".join(e["comment"] for e in carried)
            lines.extend(["", f"## Carried-Over Active World Info (Deduped): {names}"])
        if fresh:
            lines.append("")
            lines.append("## Newly Triggered World Info / Lorebook Entries")
            for e in fresh:
                lines.append(
                    f"### [{e['comment']}] (trigger: `{e['trigger_reason']}`, order={e['order']})"
                )
                lines.append(e["content"])
    elif prep.get("triggered_lore"):
        lines.append("")
        lines.append("## Triggered World Info / Lorebook Entries")
        for e in prep["triggered_lore"]:
            lines.append(
                f"### [{e['comment']}] (trigger: `{e['trigger_reason']}`, order={e['order']})"
            )
            lines.append(e["content"])

    # Dynamic Entity Memory Cards (on-demand NPC/item/location profiles)
    if prep.get("triggered_entities"):
        lines.append("")
        lines.append("## Triggered Dynamic Entity Cards (On-Demand)")
        for ent in prep["triggered_entities"]:
            al = f" (别名: {', '.join(ent['aliases'])})" if ent.get("aliases") else ""
            lines.append(
                f"- **[{ent.get('kind', 'NPC')}] {ent['name']}**{al} | 态度: {ent.get('attitude', '中立')} | 近况: {ent.get('status', '无')}"
            )
            if ent.get("summary"):
                lines.append(f"  {ent['summary']}")

    # On-Demand Recalled Cold Facts (importance <= 3, surfaced via alias/topic match)
    if prep.get("recalled_facts"):
        lines.append("")
        lines.append("## Recalled Cold Facts (Alias/Topic Triggered)")
        for rf in prep["recalled_facts"]:
            lines.append(f"- [F{rf.get('floor', '?')} · {rf.get('match_reason', 'match')}] {rf['text']}")

    if prep.get("recalled_memories"):
        lines.append("")
        lines.append("## Recalled Long-Term Memories (Alias-Aware Verbatim Quotes)")
        for hit in prep["recalled_memories"]:
            terms = ", ".join(hit.get("matched_terms", []))
            lines.append(
                f"- **[F{hit['floor']} · {hit['speaker']}]** (matched: `{terms}`): {hit['snippet']}"
            )

    cg = prep.get("chapter_grounding")
    if isinstance(cg, dict) and cg.get("excerpts"):
        ch_lo, ch_hi = cg.get("chapter_range") or [0, 0]
        lines.append("")
        lines.append(
            f"## Active-Act Original Novel Reference (第{ch_lo}～{ch_hi}章精选，共{cg.get('chars', 0)}字 · "
            "仅借鉴人物口癖/冷幽默/场景微细节；严禁强行拉回原著或剧透后续未发生事件)"
        )
        for ex in cg["excerpts"]:
            ch_lbl = ex.get("chapter_title") or f"第{ex.get('chapter')}章"
            lines.append(f"### {ch_lbl}")
            lines.append(ex["text"])

    active_dirs = prep.get("active_directives") or []
    if active_dirs:
        if not delta:
            lines.append("")
            lines.append("## Active Directives (全局与本世界导演准则)")
            for d in active_dirs:
                scope_tag = "🌐全局" if d.get("scope") == "global" else "📖专属"
                cat = d.get("category") or "通用"
                lines.append(f"- **[{scope_tag}·{cat}] {d['title']}**: {d['content']}")
        else:
            fresh_d = prep.get("fresh_directives") or []
            carried_d = prep.get("carried_directives") or []
            if carried_d:
                titles = "、".join(d["title"] for d in carried_d)
                lines.extend(["", f"## Active Directives (已生效准则): {titles}"])
            if fresh_d:
                lines.append("")
                lines.append("## Newly Added / Updated Directives (刚新增或修改的准则，立即生效!)")
                for d in fresh_d:
                    scope_tag = "🌐全局" if d.get("scope") == "global" else "📖专属"
                    cat = d.get("category") or "通用"
                    lines.append(f"- **[{scope_tag}·{cat}] {d['title']}**: {d['content']}")

    if prep.get("author_note"):
        lines.extend(
            [
                "",
                f"## Author's Note (High-Priority Steering @Depth {prep['author_note_depth']})",
                prep["author_note"],
            ]
        )

    if not delta and char.get("post_history_instructions"):
        lines.extend(
            ["", "## Post-History Card Instructions", char["post_history_instructions"]]
        )

    if not delta:
        lines.extend(["", "## Recent Dialogue History"])
        for m in prep.get("recent_history", []):
            lines.append(f"[F{m['floor']}] **{m['speaker']}**: {m['content']}")

    if prep.get("dice_check"):
        dc = prep["dice_check"]
        sign = "+" if int(dc.get("stat_bonus", 0)) >= 0 else ""
        lines.extend(
            [
                "",
                "## Dice Check Result (Auto-Cached for `turn-commit`)",
                f"- **Action**: {dc.get('action', '自由行动')} | **Stat**: {dc.get('stat_name', '综合')}",
                f"- **Roll**: d100({dc.get('raw_roll')}) {sign}{dc.get('stat_bonus')} = **{dc.get('total')}** vs DC **{dc.get('difficulty')}** → **{dc.get('emoji', '')} {dc.get('label', '')}**",
                f"- **Narrative Guidance**: {dc.get('guidance', '')}",
            ]
        )

    hints: list[str] = []
    if prep.get("needs_summary_reminder"):
        hints.append("里程碑提醒：本轮提交时请顺带用 --summary / --fact 更新结构化长期记忆与关键约定。")
    if prep.get("compact_hint"):
        hints.append("省流提示：当前对话窗口已累计 16+ 轮，可在合适章节节点提示用户使用 /compact 或新开对话一键续档。")
    if hints:
        lines.extend(["", "## Maintenance Hints", *[f"- {h}" for h in hints]])

    if not delta:
        lines.extend(
            [
                "",
                f"## Incoming User Message ({persona.get('name', '旅人')})",
                prep["user_input"],
            ]
        )
    return "\n".join(lines)


def build_hud_html(
    char_name: str,
    branch: str,
    floor: int,
    state: dict[str, Any],
    affection_delta: int = 0,
    triggered_lore: list[str] | None = None,
    swipe_index: int = 0,
    swipe_count: int = 1,
) -> str:
    """Build a compact, theme-aware Tailwind HTML status HUD for Antigravity <agent-embed>.

    Strictly follows Antigravity generative_ui constraints:
    - Flush inline layout (bg-transparent, no outer card wrapper, target height < 240px)
    - Semantic CSS variables only (--foreground, --muted-foreground, --card, --card-border, --primary, etc.)
    - Allowlisted gstatic Tailwind CDN
    """
    esc = html.escape
    raw_aff = state.get("affection", 50)
    if isinstance(raw_aff, dict):
        nums = []
        for v in raw_aff.values():
            try:
                nums.append(int(round(float(v))))
            except (TypeError, ValueError):
                pass
        affection = max(-100, min(100, (sum(nums) // len(nums)) if nums else 50))
    else:
        try:
            affection = max(-100, min(100, int(round(float(raw_aff)))))
        except (TypeError, ValueError):
            affection = 50
    aff_bar_w = abs(affection)
    aff_bar_bg = "bg-[var(--error)]" if affection < 0 else "bg-[var(--primary)]"
    delta_badge = ""
    if affection_delta > 0:
        delta_badge = f'<span class="ml-1.5 text-[var(--success)] font-medium">+{affection_delta}</span>'
    elif affection_delta < 0:
        delta_badge = f'<span class="ml-1.5 text-[var(--error)] font-medium">{affection_delta}</span>'

    inventory = state.get("inventory") or []
    inv_html = (
        "".join(
            f'<span class="px-2 py-0.5 rounded bg-[var(--card)] border border-[var(--card-border)] text-xs">{esc(str(i))}</span>'
            for i in inventory
        )
        if inventory
        else '<span class="text-xs text-[var(--muted-foreground)]">暂无物品</span>'
    )

    lore_list = triggered_lore or []
    lore_html = (
        "".join(
            f'<span class="px-2 py-0.5 rounded bg-[var(--card)] border border-[var(--card-border)] text-xs text-[var(--accent)]">✦ {esc(str(x))}</span>'
            for x in lore_list
        )
        if lore_list
        else '<span class="text-xs text-[var(--muted-foreground)]">本楼无新增触发词条</span>'
    )

    custom_stats = state.get("custom") or {}
    custom_html = ""
    if custom_stats:
        chips = "".join(
            f'<span class="px-2 py-0.5 rounded bg-[var(--card)] border border-[var(--card-border)] text-xs">'
            f'<span class="text-[var(--muted-foreground)]">{esc(str(k))}:</span> {esc(str(v))}</span>'
            for k, v in custom_stats.items()
        )
        custom_html = f'<div class="flex flex-wrap gap-1.5 pt-1">{chips}</div>'

    inner_thought = esc(str(state.get("inner_thought") or "……"))
    swipe_badge = (
        f'<span class="px-1.5 py-0.5 rounded border border-[var(--card-border)] text-xs font-mono">Swipe {swipe_index + 1}/{swipe_count}</span>'
        if swipe_count > 1
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
</head>
<body class="bg-transparent text-[var(--foreground)] antialiased p-0 m-0">
  <div class="py-2 space-y-2.5 text-sm">
    <!-- Top Header Row -->
    <div class="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[var(--card-border)]">
      <div class="flex items-center gap-2">
        <span class="font-semibold text-[var(--foreground)]">✦ {esc(char_name)}</span>
        <span class="px-1.5 py-0.5 rounded bg-[var(--card)] border border-[var(--card-border)] text-xs font-mono text-[var(--muted-foreground)]">{esc(branch)} · F{floor}</span>
        {swipe_badge}
      </div>
      <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--muted-foreground)]">
        <span>🕒 {esc(str(state.get("time", "未知")))}</span>
        <span>📍 {esc(str(state.get("location", "未知")))}</span>
        <span>🌤 {esc(str(state.get("weather", "微风")))}</span>
      </div>
    </div>

    <!-- Affection + Mood + Outfit -->
    <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
      <div class="space-y-1">
        <div class="flex items-center justify-between text-xs">
          <span class="text-[var(--muted-foreground)]">好感度 / 羁绊</span>
          <span class="font-mono tabular-nums">{affection}/100{delta_badge}</span>
        </div>
        <div class="w-full h-2 rounded-full bg-[var(--card)] border border-[var(--card-border)] overflow-hidden">
          <div class="h-full rounded-full {aff_bar_bg} transition-all duration-300" style="width: {aff_bar_w}%"></div>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span class="px-2 py-1 rounded bg-[var(--card)] border border-[var(--card-border)]"><span class="text-[var(--muted-foreground)]">心情:</span> {esc(str(state.get("mood", "平静")))}</span>
        <span class="px-2 py-1 rounded bg-[var(--card)] border border-[var(--card-border)]"><span class="text-[var(--muted-foreground)]">着装:</span> {esc(str(state.get("outfit", "日常")))}</span>
      </div>
    </div>
    {custom_html}

    <!-- Interactive Drawer Tabs -->
    <div class="pt-1 border-t border-[var(--card-border)]">
      <div class="flex items-center gap-3 text-xs">
        <button onclick="toggleTab('thought')" id="btn-thought" class="text-[var(--primary)] hover:underline cursor-pointer">💭 角色心声</button>
        <button onclick="toggleTab('inv')" id="btn-inv" class="text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer">🎒 物品 ({len(inventory)})</button>
        <button onclick="toggleTab('lore')" id="btn-lore" class="text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer">📖 命中世界书 ({len(lore_list)})</button>
      </div>
      <div id="tab-thought" class="mt-2 px-2.5 py-2 rounded bg-[var(--card)] border border-[var(--card-border)] text-xs italic text-[var(--muted-foreground)]">
        「{inner_thought}」
      </div>
      <div id="tab-inv" class="hidden mt-2 flex flex-wrap gap-1.5">
        {inv_html}
      </div>
      <div id="tab-lore" class="hidden mt-2 flex flex-wrap gap-1.5">
        {lore_html}
      </div>
    </div>
  </div>
  <script>
    function toggleTab(name) {{
      ['thought', 'inv', 'lore'].forEach(t => {{
        const el = document.getElementById('tab-' + t);
        const btn = document.getElementById('btn-' + t);
        if (t === name) {{
          el.classList.remove('hidden');
          btn.classList.add('text-[var(--primary)]');
          btn.classList.remove('text-[var(--muted-foreground)]');
        }} else {{
          el.classList.add('hidden');
          btn.classList.remove('text-[var(--primary)]');
          btn.classList.add('text-[var(--muted-foreground)]');
        }}
      }});
    }}
  </script>
</body>
</html>
"""
