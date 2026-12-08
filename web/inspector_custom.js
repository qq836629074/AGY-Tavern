// AGY-Tavern: Customizable Right Inspector, Safe Quick-Action Buttons, State Editor & Cost Tracker

let INSPECTOR_EDIT_MODE = false;
let _EDITING_CUSTOM_BTN_ID = "";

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
  const pt = Number(t.prompt_tokens || 0);
  if (!pt) return "";
  const ct = Number(t.cached_tokens || 0);
  const ot = Number(t.completion_tokens || 0);
  const turns = Number(t.turns || 0);
  const pct = pt > 0 ? Math.min(100, Math.round((ct * 100) / pt)) : 0;
  const activeProf = (DATA && DATA.api_config && Array.isArray(DATA.api_config.profiles))
    ? DATA.api_config.profiles.find(p => p.id === DATA.api_config.active_profile)
    : null;
  const est = estimateUsageCostCny(t, activeProf);
  const fmtK = n => (n >= 10000 ? `${(n / 1000).toFixed(1)}k` : String(n));
  const costTxt = est
    ? ` · 约 ￥${est.cost < 0.01 ? est.cost.toFixed(4) : est.cost.toFixed(2)}${est.isEstimatedHint ? "(参考)" : ""}`
    : "";
  return `
    <div class="insp-billing-box" title="本局已记录 ${turns} 轮 API 消耗：总输入 ${pt} / 命中缓存 ${ct} (${pct}%) / 总输出 ${ot}">
      <span>📊 本局账单（${turns}轮）</span>
      <span>入 ${fmtK(pt)} · 缓存 ${pct}% · 出 ${fmtK(ot)}<strong>${esc(costTxt)}</strong></span>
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
        <div class="insp-quick-item">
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
    : `<div style="font-size:11.5px;color:var(--text-muted);line-height:1.5;">可自建常用剧情指令、状态加减或快捷功能按钮，也能让 AI 助手一句话帮你配置！</div>`;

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
    if (code === "toggle_galgame" && typeof toggleVnStageMode === "function") return toggleVnStageMode();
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

function openCustomBtnModal(btnId) {
  _EDITING_CUSTOM_BTN_ID = btnId || "";
  const layout = getInspectorLayout();
  const existing = btnId ? (layout.custom_buttons || []).find(b => b.id === btnId) : null;
  document.getElementById("customBtnModalTitle").textContent = existing ? "✎ 编辑快捷按钮" : "＋ 新增快捷按钮";
  document.getElementById("cbLabel").value = existing ? existing.label : "";
  document.getElementById("cbIcon").value = existing ? (existing.icon || "⚡") : "⚡";
  document.getElementById("cbStyle").value = existing ? (existing.style || "default") : "primary";
  document.getElementById("cbActionType").value = existing ? (existing.action_type || "send_prompt") : "send_prompt";
  document.getElementById("cbTooltip").value = existing ? (existing.tooltip || "") : "";
  const rawPayload = existing ? existing.payload : "";
  document.getElementById("cbPayloadText").value = typeof rawPayload === "object"
    ? JSON.stringify(rawPayload, null, 2)
    : String(rawPayload || "");
  document.getElementById("cbUiActionSel").value = (existing && existing.action_type === "ui_action")
    ? String(existing.payload || "toggle_galgame")
    : "toggle_galgame";
  onCustomBtnTypeChange();
  openModal("customBtnModal");
}

function onCustomBtnTypeChange() {
  const t = document.getElementById("cbActionType")?.value || "send_prompt";
  const textWrap = document.getElementById("cbPayloadTextWrap");
  const uiWrap = document.getElementById("cbUiActionWrap");
  const hint = document.getElementById("cbPayloadHint");
  if (t === "ui_action") {
    if (textWrap) textWrap.style.display = "none";
    if (uiWrap) uiWrap.style.display = "block";
  } else {
    if (textWrap) textWrap.style.display = "block";
    if (uiWrap) uiWrap.style.display = "none";
    if (hint) {
      hint.textContent = t === "state_patch"
        ? '填写 JSON，例如：{"affection_delta": 5, "custom": {"余额": "1500元"}}'
        : (t === "fill_input" ? "点击后会追加填入聊天输入框，方便补充细节再发送" : "点击后直接作为本轮玩家指令发送给 AI");
    }
  }
}

async function saveCustomBtnFromModal() {
  const label = (document.getElementById("cbLabel")?.value || "").trim();
  if (!label) return toast("请填写按钮名称");
  const icon = (document.getElementById("cbIcon")?.value || "⚡").trim() || "⚡";
  const style = document.getElementById("cbStyle")?.value || "default";
  const action_type = document.getElementById("cbActionType")?.value || "send_prompt";
  const tooltip = (document.getElementById("cbTooltip")?.value || "").trim();
  let payload = "";
  if (action_type === "ui_action") {
    payload = document.getElementById("cbUiActionSel")?.value || "toggle_galgame";
  } else if (action_type === "state_patch") {
    const raw = (document.getElementById("cbPayloadText")?.value || "").trim();
    try {
      payload = raw ? JSON.parse(raw) : {};
      if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
        throw new Error("必须是 JSON 对象");
      }
    } catch (e) {
      return toast("状态修改 JSON 格式不正确：" + e.message);
    }
  } else {
    payload = (document.getElementById("cbPayloadText")?.value || "").trim();
    if (!payload) return toast("请填写指令或模板内容");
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

function wrapInspectorPanel(panelId, titleLabel, innerHtml, idx, total, isHidden) {
  const editBar = INSPECTOR_EDIT_MODE ? `
    <div class="insp-edit-bar">
      <span class="insp-edit-name">${esc(titleLabel)}</span>
      <span class="insp-edit-btns">
        <button type="button" class="insp-mini-ctl" ${idx <= 0 ? "disabled" : ""} title="上移" onclick="moveInspectorPanel('${escJs(panelId)}','up')">↑</button>
        <button type="button" class="insp-mini-ctl" ${idx >= total - 1 ? "disabled" : ""} title="下移" onclick="moveInspectorPanel('${escJs(panelId)}','down')">↓</button>
        <button type="button" class="insp-mini-ctl" title="${isHidden ? "恢复显示" : "隐藏此栏"}" onclick="toggleInspectorPanelVisible('${escJs(panelId)}',${isHidden ? "true" : "false"})">${isHidden ? "👁 显示" : "🙈 隐藏"}</button>
      </span>
    </div>
  ` : "";
  if (isHidden && !INSPECTOR_EDIT_MODE) return "";
  return `
    <div class="panel-box insp-panel-box${isHidden ? " insp-hidden-preview" : ""}" data-panel-id="${esc(panelId)}">
      ${editBar}
      ${isHidden ? `<div style="font-size:11.5px;color:var(--text-muted);">已隐藏，点击上方「👁 显示」可恢复</div>` : innerHtml}
    </div>
  `;
}
