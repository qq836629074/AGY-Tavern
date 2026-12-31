// AGY-Tavern: Customizable Right Inspector, Safe Quick-Action Buttons, State Editor & Cost Tracker

let INSPECTOR_EDIT_MODE = false;
let _EDITING_CUSTOM_BTN_ID = "";
let _DRAGGING_PANEL_ID = "";
let _DRAGGING_BTN_ID = "";

const CUSTOM_BTN_TEMPLATES = [
  {
    chip: "⏩ 推进时段",
    label: "推进到下一时段",
    icon: "⏩",
    style: "primary",
    action_type: "send_prompt",
    payload: "时间自然推进到下一个时段，跳过琐碎过渡，切入新的场景或互动事件。",
  },
  {
    chip: "🔍 观察周围",
    label: "观察周围细节",
    icon: "🔍",
    style: "default",
    action_type: "send_prompt",
    payload: "我停下脚步仔细环顾四周，留意环境细节以及在场人物的细微神态与动作。",
  },
  {
    chip: "💭 追问心声",
    label: "试探内心想法",
    icon: "💭",
    style: "pink",
    action_type: "fill_input",
    payload: "（我看着她的眼睛，放轻声音试探着问）",
  },
  {
    chip: "💖 好感+5",
    label: "好感 +5",
    icon: "💖",
    style: "pink",
    action_type: "state_patch",
    payload: { affection_delta: 5 },
  },
  {
    chip: "💰 改余额/属性",
    label: "领工资 3800",
    icon: "💰",
    style: "gold",
    action_type: "state_patch",
    payload: { custom: { 余额: "3800元" } },
  },
  {
    chip: "💾 快速存档",
    label: "一键存档",
    icon: "💾",
    style: "green",
    action_type: "ui_action",
    payload: "quick_save",
  },
];

const CUSTOM_STATE_FIELD_OPTIONS = [
  ["custom", "✦ 自定义属性（余额/体力等）"],
  ["affection_delta", "💖 好感度加减（如 5 / -5）"],
  ["affection", "💖 好感度设为固定值"],
  ["location", "📍 当前地点"],
  ["time", "🕒 当前时间"],
  ["mood", "💫 角色心情"],
  ["weather", "🌤 天气"],
  ["outfit", "👗 角色着装"],
];

const INSPECTOR_BUILTIN_UI_ACTIONS = [
  { id: "toggle_galgame", label: "🎭 切换 Galgame 舞台" },
  { id: "open_codex", label: "🧭 打开角色图鉴" },
  { id: "quick_save", label: "💾 快速 SL 存档" },
  { id: "auto_visuals", label: "🎨 一键自动配图" },
  { id: "toggle_thought", label: "💭 展开/隐藏心声" },
  { id: "tts_play_latest", label: "🔊 朗读最新楼层" },
  { id: "open_copilot_inspector", label: "🤖 让 AI 助手帮改右栏" },
];

const MODEL_PRICE_HINTS_CNY_PER_M = [
  { match: /deepseek.*v4|deepseek.*chat|deepseek.*v3/i, input: 2.0, cached: 0.5, output: 8.0 },
  { match: /deepseek.*reasoner|deepseek.*r1/i, input: 4.0, cached: 1.0, output: 16.0 },
  { match: /glm-4-9b|free/i, input: 0.0, cached: 0.0, output: 0.0 },
  { match: /ling-flash|flash-lite/i, input: 0.5, cached: 0.15, output: 2.0 },
  { match: /gemini.*flash/i, input: 1.1, cached: 0.28, output: 4.4 },
  { match: /gemini.*pro/i, input: 9.0, cached: 2.25, output: 36.0 },
  { match: /claude.*sonnet/i, input: 21.6, cached: 2.16, output: 108.0 },
  { match: /gpt-4o-mini/i, input: 1.1, cached: 0.55, output: 4.4 },
];

function getInspectorLayout() {
  const raw = (DATA && DATA.inspector_layout) || {};
  const fallbackOrder = [
    "hero", "quick_actions", "scenario", "cast", "state",
    "thought", "inventory", "lorebooks", "memory", "codex", "saves",
  ];
  const order = Array.isArray(raw.order) && raw.order.length ? raw.order : fallbackOrder;
  const hidden = Array.isArray(raw.hidden) ? raw.hidden : [];
  const custom_buttons = Array.isArray(raw.custom_buttons) ? raw.custom_buttons : [];
  return { order, hidden, custom_buttons };
}

function toggleInspectorEditMode(force) {
  INSPECTOR_EDIT_MODE = typeof force === "boolean" ? force : !INSPECTOR_EDIT_MODE;
  if (typeof renderInspector === "function") renderInspector();
}

async function mutateInspectorLayoutApi(payload, silent = false) {
  try {
    const res = await api("/api/inspector/layout", payload);
    if (res && res.inspector_layout && DATA) {
      DATA.inspector_layout = res.inspector_layout;
    }
    if (typeof renderInspector === "function") renderInspector();
    return res;
  } catch (e) {
    if (!silent) toast("保存右栏布局失败：" + (e.message || e));
    return null;
  }
}

async function moveInspectorPanel(panelId, direction) {
  await mutateInspectorLayoutApi({ action: "move", panel_id: panelId, direction });
}

async function toggleInspectorPanelVisible(panelId, visible) {
  await mutateInspectorLayoutApi({ action: "toggle_panel", panel_id: panelId, visible: Boolean(visible) });
}

async function resetInspectorLayout() {
  if (!confirm("确定将右栏顺序、显隐与快捷按钮恢复为默认设置吗？")) return;
  await mutateInspectorLayoutApi({ action: "reset" });
  toast("已恢复默认右栏布局");
}

function askCopilotForInspector() {
  if (typeof isApiMode === "function" && !isApiMode()) {
    toast("请先切换至「🔌 API 接入」模式后再使用 AI 助手帮改右栏");
    return;
  }
  if (typeof toggleCopilotDrawer === "function") {
    toggleCopilotDrawer(true);
    setTimeout(() => {
      const inp = document.getElementById("copilotInput");
      if (inp && !inp.value.trim()) {
        inp.value = "帮我优化右栏布局：把【实时场景与状态】和【长期记忆】放到前面，并帮我新增 2 个实用快捷按钮（比如“推进到下一时段”和“快速存档”）";
        inp.focus();
      }
    }, 120);
  }
}

function estimateUsageCostCny(totals, profile) {
  if (!totals || !Number(totals.prompt_tokens || 0)) return null;
  const prof = profile || {};
  let inP = Number(prof.input_price_per_m || 0);
  let caP = Number(prof.cached_price_per_m || 0);
  let outP = Number(prof.output_price_per_m || 0);
  let isEstimatedHint = false;
  if (inP <= 0 && caP <= 0 && outP <= 0) {
    const modelName = String(prof.model || "");
    const hint = MODEL_PRICE_HINTS_CNY_PER_M.find(h => h.match.test(modelName));
    if (!hint) return null;
    inP = hint.input;
    caP = hint.cached;
    outP = hint.output;
    isEstimatedHint = true;
  }
  const miss = Number(totals.miss_tokens || Math.max(0, Number(totals.prompt_tokens || 0) - Number(totals.cached_tokens || 0)));
  const cached = Number(totals.cached_tokens || 0);
  const comp = Number(totals.completion_tokens || 0);
  const cost = (miss * inP + cached * caP + comp * outP) / 1e6;
  return { cost, isEstimatedHint };
}

function renderSessionBillingBox(sess) {
  const t = (sess && sess.usage_totals) || {};
  const roleTotals = (sess && sess.role_usage_totals && typeof sess.role_usage_totals === "object")
    ? sess.role_usage_totals
    : {};
  const roleOrder = [
    ["director", "导演"],
    ["writer", "写手"],
    ["extractor", "提取"],
    ["copilot", "管家"],
  ];
  const activeRoles = roleOrder.filter(([rk]) => {
    const ru = roleTotals[rk];
    return ru && (Number(ru.prompt_tokens || 0) > 0 || Number(ru.completion_tokens || 0) > 0 || Number(ru.calls || 0) > 0);
  });

  let pt = Number(t.prompt_tokens || 0);
  let ct = Number(t.cached_tokens || 0);
  let ot = Number(t.completion_tokens || 0);
  let rt = Number(t.reasoning_tokens || 0);
  if (!pt && activeRoles.length) {
    for (const [rk] of activeRoles) {
      const ru = roleTotals[rk];
      pt += Number(ru.prompt_tokens || 0);
      ct += Number(ru.cached_tokens || 0);
      ot += Number(ru.completion_tokens || 0);
      rt += Number(ru.reasoning_tokens || 0);
    }
  }
  if (!pt && !activeRoles.length) return "";

  const turns = Number(t.turns || 0);
  const pct = pt > 0 ? Math.min(100, Math.round((ct * 100) / pt)) : 0;
  const profiles = (DATA && DATA.api_config && Array.isArray(DATA.api_config.profiles))
    ? DATA.api_config.profiles
    : [];
  const activeProf = profiles.find(p => p.id === DATA.api_config.active_profile) || null;
  const fmtK = n => (n >= 10000 ? `${(n / 1000).toFixed(1)}k` : String(n));

  let est = null;
  let roleBreakdownHtml = "";
  if (activeRoles.length) {
    let totalCost = 0;
    let hasAnyCost = false;
    let anyHint = false;
    const roleRows = activeRoles.map(([rk, label]) => {
      const ru = roleTotals[rk];
      const matchedProf = (ru.profile_id && profiles.find(p => p.id === ru.profile_id))
        || activeProf
        || (ru.model ? { model: ru.model } : null);
      const rEst = estimateUsageCostCny(ru, matchedProf);
      if (rEst) {
        totalCost += rEst.cost;
        hasAnyCost = true;
        if (rEst.isEstimatedHint) anyHint = true;
      }
      return { rk, label, ru, rEst };
    });
    if (hasAnyCost) {
      est = { cost: totalCost, isEstimatedHint: anyHint };
    }
    if (roleRows.length > 1) {
      roleBreakdownHtml = `<div style="flex-basis:100%;display:flex;flex-wrap:wrap;gap:4px 8px;padding-top:4px;margin-top:2px;border-top:1px dashed var(--border);font-size:10.5px;color:var(--text-muted);">${roleRows.map(({ label, ru, rEst }) => {
        const rPt = Number(ru.prompt_tokens || 0);
        const rCt = Number(ru.cached_tokens || 0);
        const rOt = Number(ru.completion_tokens || 0);
        const rCalls = Number(ru.calls || 0);
        const rCost = rEst ? ` ￥${rEst.cost < 0.01 ? rEst.cost.toFixed(4) : rEst.cost.toFixed(2)}` : "";
        const rTip = `${label}${ru.model ? ` (${ru.model})` : ""}：${rCalls}次 · 入 ${rPt} / 缓存 ${rCt} / 出 ${rOt}`;
        return `<span title="${esc(rTip)}">${esc(label)} ${rCalls}次 · ${fmtK(rPt + rOt)}t${esc(rCost)}</span>`;
      }).join(`<span style="opacity:0.4;">·</span>`)}</div>`;
    }
  } else {
    est = estimateUsageCostCny(t, activeProf);
  }

  const costTxt = est
    ? ` · 约 ￥${est.cost < 0.01 ? est.cost.toFixed(4) : est.cost.toFixed(2)}${est.isEstimatedHint ? "(参考)" : ""}`
    : "";
  const rtPart = rt > 0 ? ` · 思 ${fmtK(rt)}` : "";
  // Surface latest turn hot Prefix Cache hit rate directly in the stage stats box
  let lastTurnCacheHtml = "";
  const msgs = (sess && Array.isArray(sess.messages)) ? sess.messages : [];
  for (let i = msgs.length - 1; i >= 0; i--) {
    const mu = msgs[i] && msgs[i].usage;
    if (mu && Number(mu.prompt_tokens || 0) > 0) {
      const lpt = Number(mu.prompt_tokens || 0);
      const lct = Number(mu.cached_tokens || 0);
      const lpct = mu.hit_rate != null ? Number(mu.hit_rate) : Math.min(100, Math.round((lct * 100) / lpt));
      const badgeCls = lpct >= 50 ? "green" : (lpct > 0 ? "accent" : "");
      lastTurnCacheHtml = `<span class="tag ${badgeCls}" style="font-size:10.5px;padding:1px 6px;cursor:pointer;" onclick="if(typeof openPromptInspectorModal==='function') openPromptInspectorModal()" title="点击透视本轮上下文前缀缓存：输入 ${lpt}t，命中 ${lct}t">${lpct > 0 ? `🔥 本轮热缓存 ${lpct}%` : "🧊 本轮冷启动"}</span>`;
      break;
    }
  }
  return `
    <div class="insp-billing-box" title="本局已记录 ${turns} 轮 API 消耗：总输入 ${pt} / 命中缓存 ${ct} (${pct}%) / 总输出 ${ot}${rt > 0 ? ` / 思考 ${rt}` : ""}">
      <span style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">📊 本局账单（${turns}轮）${lastTurnCacheHtml}</span>
      <span>入 ${fmtK(pt)} · 累计缓存 ${pct}% · 出 ${fmtK(ot)}${rtPart}<strong>${esc(costTxt)}</strong></span>
      ${roleBreakdownHtml}
    </div>
  `;
}

function renderQuickActionsPanelHtml(layout) {
  const btns = (layout && layout.custom_buttons) || [];
  const styleClass = s => ({
    primary: "primary",
    gold: "gold",
    green: "green",
    pink: "pink",
    danger: "danger",
  }[s] || "");
  const btnHtml = btns.length
    ? `<div class="insp-quick-grid">${btns.map(b => `
        <div class="insp-quick-item${INSPECTOR_EDIT_MODE ? " is-draggable" : ""}" data-btn-id="${esc(b.id)}"
          ${INSPECTOR_EDIT_MODE ? `draggable="true" ondragstart="onQuickBtnDragStart(event,'${escJs(b.id)}')" ondragover="onQuickBtnDragOver(event,'${escJs(b.id)}')" ondragleave="onQuickBtnDragLeave(event)" ondrop="onQuickBtnDrop(event,'${escJs(b.id)}')" ondragend="onQuickBtnDragEnd(event)"` : ""}>
          ${INSPECTOR_EDIT_MODE ? `<span class="insp-drag-grip" title="按住拖动调整按钮顺序">⋮⋮</span>` : ""}
          <button type="button" class="btn sm ${styleClass(b.style)} insp-quick-btn"
            title="${esc(b.tooltip || _describeCustomBtnAction(b))}"
            onclick="runCustomInspectorButton('${escJs(b.id)}')">
            <span>${esc(b.icon || "⚡")}</span><span>${esc(b.label)}</span>
          </button>
          ${INSPECTOR_EDIT_MODE ? `
            <button type="button" class="insp-mini-ctl" title="编辑按钮" onclick="openCustomBtnModal('${escJs(b.id)}')">✎</button>
            <button type="button" class="insp-mini-ctl danger" title="删除按钮" onclick="deleteCustomBtn('${escJs(b.id)}')">✕</button>
          ` : ""}
        </div>
      `).join("")}</div>`
    : `<div style="font-size:11.5px;color:var(--text-muted);line-height:1.5;">点击右上角「＋ 新增」可一键套用常用按钮，也能让 AI 助手一句话帮你配置！</div>`;

  return `
    <h3>
      <span>⚡ 快捷操作按钮</span>
      <span style="display:inline-flex;gap:4px;">
        <button type="button" class="btn sm" style="padding:2px 7px;font-size:11px;" onclick="openCustomBtnModal('')">＋ 新增</button>
        <button type="button" class="btn sm" style="padding:2px 7px;font-size:11px;" title="让 AI 助手帮你改右栏与加按钮" onclick="askCopilotForInspector()">🤖 AI 帮改</button>
      </span>
    </h3>
    ${btnHtml}
  `;
}

function _describeCustomBtnAction(btn) {
  const t = btn.action_type || "send_prompt";
  if (t === "send_prompt") return `一键发送：${String(btn.payload || "").slice(0, 60)}`;
  if (t === "fill_input") return `填入输入框：${String(btn.payload || "").slice(0, 60)}`;
  if (t === "state_patch") return `状态修改：${JSON.stringify(btn.payload || {})}`;
  const found = INSPECTOR_BUILTIN_UI_ACTIONS.find(x => x.id === btn.payload);
  return found ? found.label : `快捷动作：${btn.payload || ""}`;
}

async function runCustomInspectorButton(btnId) {
  const layout = getInspectorLayout();
  const btn = (layout.custom_buttons || []).find(b => b.id === btnId);
  if (!btn) return;
  const act = btn.action_type || "send_prompt";
  if (act === "send_prompt") {
    const text = String(btn.payload || "").trim();
    if (!text) return toast("该按钮未配置指令内容");
    if (typeof isApiMode === "function" && isApiMode() && typeof sendApiTurn === "function") {
      await sendApiTurn(text);
    } else if (typeof copyPromptWithText === "function") {
      await copyPromptWithText(text);
    } else {
      const box = document.getElementById("chatInput") || document.getElementById("apiChatInput");
      if (box) { box.value = text; box.focus(); }
      toast("已填入指令，请点击发送");
    }
    return;
  }
  if (act === "fill_input") {
    const text = String(btn.payload || "");
    const box = document.getElementById("apiChatInput") || document.getElementById("chatInput") || document.getElementById("vnInput");
    if (box) {
      box.value = box.value ? `${box.value}\n${text}` : text;
      box.focus();
      toast(`已填入：${btn.label}`);
    } else {
      toast("当前页面未找到输入框");
    }
    return;
  }
  if (act === "state_patch") {
    const patch = (btn.payload && typeof btn.payload === "object") ? btn.payload : {};
    try {
      await api("/api/session/state", { state_patch: patch });
      toast(`已执行：${btn.label}`);
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      toast("修改状态失败：" + (e.message || e));
    }
    return;
  }
  if (act === "ui_action") {
    const code = String(btn.payload || "").trim();
    if (code === "toggle_galgame" && typeof toggleStageDisplayMode === "function") return toggleStageDisplayMode();
    if (code === "open_codex" && typeof switchTab === "function") return switchTab("codex");
    if (code === "quick_save" && typeof saveSlot === "function") return saveSlot();
    if (code === "auto_visuals" && typeof runAutoPopulateVisuals === "function") return runAutoPopulateVisuals();
    if (code === "toggle_thought") {
      if (typeof SHOW_THOUGHT !== "undefined") SHOW_THOUGHT = !SHOW_THOUGHT;
      if (typeof renderInspector === "function") renderInspector();
      return;
    }
    if (code === "tts_play_latest" && typeof speakLatestAssistantFloor === "function") return speakLatestAssistantFloor();
    if (code === "open_copilot_inspector") return askCopilotForInspector();
    toast("未找到对应的内置功能：" + code);
  }
}

function pickCustomBtnIcon(emoji) {
  const el = document.getElementById("cbIcon");
  if (el) el.value = emoji || "⚡";
}

function renderCustomBtnTemplateChips() {
  const box = document.getElementById("cbTemplateChips");
  if (!box) return;
  box.innerHTML = CUSTOM_BTN_TEMPLATES.map((tpl, idx) => `
    <button type="button" class="cb-tpl-chip" onclick="applyCustomBtnTemplate(${idx})">${esc(tpl.chip)}</button>
  `).join("");
}

function applyCustomBtnTemplate(idx) {
  const tpl = CUSTOM_BTN_TEMPLATES[idx];
  if (!tpl) return;
  document.getElementById("cbLabel").value = tpl.label;
  document.getElementById("cbIcon").value = tpl.icon || "⚡";
  document.getElementById("cbStyle").value = tpl.style || "primary";
  selectCustomBtnType(tpl.action_type || "send_prompt");
  if (tpl.action_type === "ui_action") {
    document.getElementById("cbUiActionSel").value = String(tpl.payload || "quick_save");
  } else if (tpl.action_type === "state_patch") {
    populateCustomStateRulesFromPatch(tpl.payload || {});
  } else {
    document.getElementById("cbPayloadText").value = String(tpl.payload || "");
  }
  toast(`已套用「${tpl.label}」，直接点保存即可用`);
}

function selectCustomBtnType(type) {
  const t = type || "send_prompt";
  const hidden = document.getElementById("cbActionType");
  if (hidden) hidden.value = t;
  document.querySelectorAll("#cbTypeCards .cb-type-card").forEach(card => {
    card.classList.toggle("active", card.dataset.type === t);
  });
  onCustomBtnTypeChange();
}

function addCustomStateRuleRow(field = "custom", key = "", val = "") {
  const box = document.getElementById("cbStateRules");
  if (!box) return;
  const row = document.createElement("div");
  row.className = "cb-state-row";
  const opts = CUSTOM_STATE_FIELD_OPTIONS.map(([v, l]) =>
    `<option value="${v}" ${field === v ? "selected" : ""}>${l}</option>`
  ).join("");
  row.innerHTML = `
    <select class="cb-st-field" onchange="onCustomStateFieldChange(this)">${opts}</select>
    <input type="text" class="cb-st-key" placeholder="属性名（如 余额）" value="${esc(key)}" style="display:${field === "custom" ? "block" : "none"};" />
    <input type="text" class="cb-st-val" placeholder="${field === "affection_delta" ? "增减数值，如 5 或 -5" : "目标数值，如 3800元"}" value="${esc(val)}" />
    <button type="button" class="btn sm danger" title="删除此条" onclick="this.parentElement.remove()">✕</button>
  `;
  box.appendChild(row);
}

function onCustomStateFieldChange(sel) {
  const row = sel && sel.closest(".cb-state-row");
  if (!row) return;
  const f = sel.value;
  const keyInp = row.querySelector(".cb-st-key");
  const valInp = row.querySelector(".cb-st-val");
  if (keyInp) keyInp.style.display = f === "custom" ? "block" : "none";
  if (valInp) {
    valInp.placeholder = f === "affection_delta"
      ? "增减数值，如 5 或 -5"
      : (f === "affection" ? "固定值，如 80" : (f === "custom" ? "目标数值，如 3800元" : "改成什么内容"));
  }
}

function populateCustomStateRulesFromPatch(patch) {
  const box = document.getElementById("cbStateRules");
  if (!box) return;
  box.innerHTML = "";
  const p = (patch && typeof patch === "object") ? patch : {};
  let added = 0;
  for (const [k, v] of Object.entries(p)) {
    if (k === "custom" && v && typeof v === "object") {
      for (const [ck, cv] of Object.entries(v)) {
        addCustomStateRuleRow("custom", ck, String(cv ?? ""));
        added++;
      }
    } else if (CUSTOM_STATE_FIELD_OPTIONS.some(o => o[0] === k)) {
      addCustomStateRuleRow(k, "", String(v ?? ""));
      added++;
    }
  }
  if (!added) addCustomStateRuleRow("custom", "", "");
}

function collectCustomStatePatchFromForm() {
  const patch = {};
  const custom = {};
  document.querySelectorAll("#cbStateRules .cb-state-row").forEach(row => {
    const f = row.querySelector(".cb-st-field")?.value || "custom";
    const k = (row.querySelector(".cb-st-key")?.value || "").trim();
    const v = (row.querySelector(".cb-st-val")?.value || "").trim();
    if (f === "custom") {
      if (k) custom[k] = v;
    } else if (f === "affection_delta" || f === "affection") {
      if (v !== "" && !Number.isNaN(Number(v))) patch[f] = Number(v);
    } else if (v) {
      patch[f] = v;
    }
  });
  if (Object.keys(custom).length) patch.custom = custom;
  return patch;
}

function openCustomBtnModal(btnId) {
  _EDITING_CUSTOM_BTN_ID = btnId || "";
  renderCustomBtnTemplateChips();
  const layout = getInspectorLayout();
  const existing = btnId ? (layout.custom_buttons || []).find(b => b.id === btnId) : null;
  document.getElementById("customBtnModalTitle").textContent = existing ? "✎ 编辑快捷按钮" : "＋ 新增快捷按钮";
  document.getElementById("cbLabel").value = existing ? existing.label : "";
  document.getElementById("cbIcon").value = existing ? (existing.icon || "⚡") : "⚡";
  document.getElementById("cbStyle").value = existing ? (existing.style || "default") : "primary";
  document.getElementById("cbTooltip").value = existing ? (existing.tooltip || "") : "";
  const actType = existing ? (existing.action_type || "send_prompt") : "send_prompt";
  const rawPayload = existing ? existing.payload : "";
  document.getElementById("cbPayloadText").value = typeof rawPayload === "string" ? rawPayload : "";
  document.getElementById("cbUiActionSel").value = (existing && actType === "ui_action")
    ? String(existing.payload || "quick_save")
    : "quick_save";
  populateCustomStateRulesFromPatch(actType === "state_patch" ? rawPayload : {});
  selectCustomBtnType(actType);
  openModal("customBtnModal");
}

function onCustomBtnTypeChange() {
  const t = document.getElementById("cbActionType")?.value || "send_prompt";
  const textWrap = document.getElementById("cbPayloadTextWrap");
  const stateWrap = document.getElementById("cbStateBuilderWrap");
  const uiWrap = document.getElementById("cbUiActionWrap");
  const lbl = document.getElementById("cbPayloadLabel");
  const hint = document.getElementById("cbPayloadHint");
  if (textWrap) textWrap.style.display = (t === "send_prompt" || t === "fill_input") ? "block" : "none";
  if (stateWrap) stateWrap.style.display = t === "state_patch" ? "block" : "none";
  if (uiWrap) uiWrap.style.display = t === "ui_action" ? "block" : "none";
  if (lbl) {
    lbl.textContent = t === "fill_input"
      ? "3. 点击后自动填入输入框的常用句式"
      : "3. 点击后直接替你发送给 AI 的话";
  }
  if (hint) {
    hint.textContent = t === "fill_input"
      ? "点按钮后会把这句话填进底部输入框，方便你接着补充后再发送"
      : "点按钮后会立刻作为你的一轮发言发给 AI（无需再点发送）";
  }
}

async function saveCustomBtnFromModal() {
  const label = (document.getElementById("cbLabel")?.value || "").trim();
  if (!label) return toast("先给按钮起个名字吧～");
  const icon = (document.getElementById("cbIcon")?.value || "⚡").trim() || "⚡";
  const style = document.getElementById("cbStyle")?.value || "default";
  const action_type = document.getElementById("cbActionType")?.value || "send_prompt";
  const tooltip = (document.getElementById("cbTooltip")?.value || "").trim();
  let payload = "";
  if (action_type === "ui_action") {
    payload = document.getElementById("cbUiActionSel")?.value || "quick_save";
  } else if (action_type === "state_patch") {
    payload = collectCustomStatePatchFromForm();
    if (!Object.keys(payload).length) {
      return toast("请至少填写一项要修改的状态或数值");
    }
  } else {
    payload = (document.getElementById("cbPayloadText")?.value || "").trim();
    if (!payload) return toast("请填写点击按钮后要发送或填入的内容");
  }
  const btnObj = { id: _EDITING_CUSTOM_BTN_ID || undefined, label, icon, style, action_type, payload, tooltip };
  const res = await mutateInspectorLayoutApi({ action: "upsert_button", button: btnObj });
  if (res) {
    closeModal("customBtnModal");
    toast(_EDITING_CUSTOM_BTN_ID ? "快捷按钮已更新" : "快捷按钮已添加");
  }
}

async function deleteCustomBtn(btnId) {
  if (!confirm("确定删除这个快捷按钮吗？")) return;
  await mutateInspectorLayoutApi({ action: "delete_button", button_id: btnId });
  toast("已删除快捷按钮");
}

function openStateEditModal() {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  const st = sess.state || {};
  document.getElementById("seTime").value = st.time || "";
  document.getElementById("seWeather").value = st.weather || "";
  document.getElementById("seLocation").value = st.location || "";
  document.getElementById("seMood").value = st.mood || "";
  document.getElementById("seOutfit").value = st.outfit || "";
  document.getElementById("seAffection").value = st.affection != null ? String(st.affection) : "50";
  const box = document.getElementById("seCustomRows");
  box.innerHTML = "";
  const custom = st.custom || {};
  const entries = Object.entries(custom);
  if (entries.length) {
    entries.forEach(([k, v]) => addStateCustomRow(k, v));
  } else {
    addStateCustomRow("", "");
  }
  openModal("stateEditModal");
}

function addStateCustomRow(key = "", val = "") {
  const box = document.getElementById("seCustomRows");
  if (!box) return;
  const row = document.createElement("div");
  row.className = "se-custom-row";
  row.innerHTML = `
    <input type="text" class="se-k" placeholder="字段名（如 银行卡余额）" value="${esc(key)}" />
    <input type="text" class="se-v" placeholder="数值（如 3200元）" value="${esc(val)}" />
    <button type="button" class="btn sm danger" title="删除该字段" onclick="this.parentElement.remove()">✕</button>
  `;
  box.appendChild(row);
}

async function saveStateEditModal() {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  const prevCustom = (sess.state && sess.state.custom) || {};
  const nextCustom = {};
  document.querySelectorAll("#seCustomRows .se-custom-row").forEach(row => {
    const k = (row.querySelector(".se-k")?.value || "").trim();
    const v = (row.querySelector(".se-v")?.value || "").trim();
    if (k) nextCustom[k] = v;
  });
  const customRemove = Object.keys(prevCustom).filter(k => !(k in nextCustom));
  const affRaw = (document.getElementById("seAffection")?.value || "").trim();
  const patch = {
    time: (document.getElementById("seTime")?.value || "").trim(),
    weather: (document.getElementById("seWeather")?.value || "").trim(),
    location: (document.getElementById("seLocation")?.value || "").trim(),
    mood: (document.getElementById("seMood")?.value || "").trim(),
    outfit: (document.getElementById("seOutfit")?.value || "").trim(),
    custom: nextCustom,
    custom_remove: customRemove,
  };
  if (affRaw !== "" && !Number.isNaN(Number(affRaw))) {
    patch.affection = Number(affRaw);
  }
  try {
    await api("/api/session/state", { state_patch: patch });
    closeModal("stateEditModal");
    toast("实时状态已保存");
    if (typeof refresh === "function") await refresh(true);
  } catch (e) {
    toast("保存状态失败：" + (e.message || e));
  }
}

function _clearInspectorDropHighlights() {
  document.querySelectorAll(".insp-panel-box.drag-over-top, .insp-panel-box.drag-over-bottom, .insp-panel-box.dragging")
    .forEach(el => el.classList.remove("drag-over-top", "drag-over-bottom", "dragging"));
  document.querySelectorAll(".insp-quick-item.drag-over, .insp-quick-item.dragging")
    .forEach(el => el.classList.remove("drag-over", "dragging"));
}

function onInspectorPanelDragStart(ev, panelId) {
  if (!INSPECTOR_EDIT_MODE) return;
  if (_DRAGGING_BTN_ID) return;
  _DRAGGING_PANEL_ID = panelId;
  if (ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = "move";
    ev.dataTransfer.setData("text/plain", "panel:" + panelId);
  }
  const el = ev.currentTarget;
  if (el) setTimeout(() => el.classList.add("dragging"), 0);
}

function onInspectorPanelDragOver(ev, targetId) {
  if (!INSPECTOR_EDIT_MODE || !_DRAGGING_PANEL_ID || _DRAGGING_PANEL_ID === targetId) return;
  ev.preventDefault();
  if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
  const el = ev.currentTarget;
  if (!el) return;
  const rect = el.getBoundingClientRect();
  const isTop = (ev.clientY - rect.top) < rect.height / 2;
  el.classList.toggle("drag-over-top", isTop);
  el.classList.toggle("drag-over-bottom", !isTop);
}

function onInspectorPanelDragLeave(ev) {
  const el = ev.currentTarget;
  if (el) el.classList.remove("drag-over-top", "drag-over-bottom");
}

async function onInspectorPanelDrop(ev, targetId) {
  if (!INSPECTOR_EDIT_MODE || !_DRAGGING_PANEL_ID || _DRAGGING_PANEL_ID === targetId) return;
  ev.preventDefault();
  const el = ev.currentTarget;
  const rect = el ? el.getBoundingClientRect() : null;
  const insertBefore = rect ? ((ev.clientY - rect.top) < rect.height / 2) : true;
  const srcId = _DRAGGING_PANEL_ID;
  _DRAGGING_PANEL_ID = "";
  _clearInspectorDropHighlights();

  const layout = getInspectorLayout();
  const order = [...(layout.order || [])];
  const fromIdx = order.indexOf(srcId);
  let toIdx = order.indexOf(targetId);
  if (fromIdx < 0 || toIdx < 0) return;
  order.splice(fromIdx, 1);
  toIdx = order.indexOf(targetId);
  order.splice(insertBefore ? toIdx : toIdx + 1, 0, srcId);
  if (DATA && DATA.inspector_layout) {
    DATA.inspector_layout.order = order;
    if (typeof renderInspector === "function") renderInspector();
  }
  await mutateInspectorLayoutApi({ action: "reorder", order });
}

function onInspectorPanelDragEnd() {
  _DRAGGING_PANEL_ID = "";
  _clearInspectorDropHighlights();
}

function onQuickBtnDragStart(ev, btnId) {
  if (!INSPECTOR_EDIT_MODE) return;
  ev.stopPropagation();
  _DRAGGING_BTN_ID = btnId;
  if (ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = "move";
    ev.dataTransfer.setData("text/plain", "btn:" + btnId);
  }
  const el = ev.currentTarget;
  if (el) setTimeout(() => el.classList.add("dragging"), 0);
}

function onQuickBtnDragOver(ev, targetId) {
  if (!INSPECTOR_EDIT_MODE || !_DRAGGING_BTN_ID || _DRAGGING_BTN_ID === targetId) return;
  ev.preventDefault();
  ev.stopPropagation();
  if (ev.currentTarget) ev.currentTarget.classList.add("drag-over");
}

function onQuickBtnDragLeave(ev) {
  if (ev.currentTarget) ev.currentTarget.classList.remove("drag-over");
}

async function onQuickBtnDrop(ev, targetId) {
  if (!INSPECTOR_EDIT_MODE || !_DRAGGING_BTN_ID || _DRAGGING_BTN_ID === targetId) return;
  ev.preventDefault();
  ev.stopPropagation();
  const srcId = _DRAGGING_BTN_ID;
  _DRAGGING_BTN_ID = "";
  _clearInspectorDropHighlights();

  const layout = getInspectorLayout();
  const btns = [...(layout.custom_buttons || [])];
  const fromIdx = btns.findIndex(b => b.id === srcId);
  const toIdx = btns.findIndex(b => b.id === targetId);
  if (fromIdx < 0 || toIdx < 0) return;
  const [moved] = btns.splice(fromIdx, 1);
  btns.splice(toIdx, 0, moved);
  const nextLayout = { ...layout, custom_buttons: btns };
  if (DATA) {
    DATA.inspector_layout = nextLayout;
    if (typeof renderInspector === "function") renderInspector();
  }
  await mutateInspectorLayoutApi({ action: "replace", layout: nextLayout });
}

function onQuickBtnDragEnd(ev) {
  if (ev) ev.stopPropagation();
  _DRAGGING_BTN_ID = "";
  _clearInspectorDropHighlights();
}

function wrapInspectorPanel(panelId, titleLabel, innerHtml, idx, total, isHidden) {
  const editBar = INSPECTOR_EDIT_MODE ? `
    <div class="insp-edit-bar" title="按住此卡片直接上下拖动排序">
      <span class="insp-edit-name"><span class="insp-drag-grip">⋮⋮</span> ${esc(titleLabel)}</span>
      <span class="insp-edit-btns">
        <button type="button" class="insp-mini-ctl" ${idx <= 0 ? "disabled" : ""} title="上移一格" onclick="moveInspectorPanel('${escJs(panelId)}','up')">↑</button>
        <button type="button" class="insp-mini-ctl" ${idx >= total - 1 ? "disabled" : ""} title="下移一格" onclick="moveInspectorPanel('${escJs(panelId)}','down')">↓</button>
        <button type="button" class="insp-mini-ctl" title="${isHidden ? "恢复显示" : "隐藏此栏"}" onclick="toggleInspectorPanelVisible('${escJs(panelId)}',${isHidden ? "true" : "false"})">${isHidden ? "👁 显示" : "🙈 隐藏"}</button>
      </span>
    </div>
  ` : "";
  if (isHidden && !INSPECTOR_EDIT_MODE) return "";
  const dragAttrs = INSPECTOR_EDIT_MODE
    ? `draggable="true" ondragstart="onInspectorPanelDragStart(event,'${escJs(panelId)}')" ondragover="onInspectorPanelDragOver(event,'${escJs(panelId)}')" ondragleave="onInspectorPanelDragLeave(event)" ondrop="onInspectorPanelDrop(event,'${escJs(panelId)}')" ondragend="onInspectorPanelDragEnd()"`
    : "";
  return `
    <div class="panel-box insp-panel-box${INSPECTOR_EDIT_MODE ? " is-edit-draggable" : ""}${isHidden ? " insp-hidden-preview" : ""}" data-panel-id="${esc(panelId)}" ${dragAttrs}>
      ${editBar}
      ${isHidden ? `<div style="font-size:11.5px;color:var(--text-muted);">已隐藏，点击上方「👁 显示」可恢复</div>` : innerHtml}
    </div>
  `;
}
