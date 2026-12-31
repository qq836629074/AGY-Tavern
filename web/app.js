let DATA = null;
window.DATA = null;
let ACTIVE_TAB = "stage";
let CODEX_SUBTAB = "player";
let SELECTED_NOVEL_ID = null;
let NOVEL_CHAPTER_PAGE = 1;
let LAST_HASH = "";
let LAST_ETAG = "";
let IS_REFRESHING = false;
let SHOW_THOUGHT = true;
let EDITING_FLOOR = null;
let WORLDLINE_EDITING_DIFF_ID = null;
let WORLDLINE_DIFFS_COLLAPSED = false;
let WORLDLINE_DIFF_BUSY_ID = null;
let SELECTED_TREE_NODE = null;
const TAB_SCROLL = {};
let LAST_STAGE_KEY = "";
let LAST_STAGE_MSG_COUNT = 0;

/* Per-session input draft persistence (survives refresh, tab switch & network failure) */
window._agyDraft = (function () {
  const PREFIX = "agy_input_draft_v1:";
  function _key(sid) { return PREFIX + (sid || "global"); }
  function load(sid) {
    try { return localStorage.getItem(_key(sid)) || ""; } catch { return ""; }
  }
  function save(sid, val) {
    try {
      const s = String(val == null ? "" : val);
      if (s.trim()) {
        localStorage.setItem(_key(sid), s.slice(0, 20000));
      } else {
        localStorage.removeItem(_key(sid));
      }
    } catch {}
  }
  function clear(sid) {
    try { localStorage.removeItem(_key(sid)); } catch {}
  }
  return { load, save, clear };
})();
let STAGE_SHOW_ALL_FLOORS = false;
let STAGE_WINDOW_KEY = "";

function captureScrollState() {
  const body = document.getElementById("viewBody");
  const ins = document.getElementById("inspector");
  const sl = document.getElementById("sessionList");
  const treeWrap = body ? body.querySelector(".tree-canvas-wrap") : null;
  const treeDetail = body ? body.querySelector(".tree-detail") : null;
  const nearBottom = body ? (body.scrollHeight - body.scrollTop - body.clientHeight) < 80 : true;
  return {
    viewTop: body ? body.scrollTop : 0,
    viewLeft: body ? body.scrollLeft : 0,
    viewWasNearBottom: nearBottom,
    treeTop: treeWrap ? treeWrap.scrollTop : null,
    treeLeft: treeWrap ? treeWrap.scrollLeft : null,
    detailTop: treeDetail ? treeDetail.scrollTop : null,
    insTop: ins ? ins.scrollTop : 0,
    slTop: sl ? sl.scrollTop : 0,
  };
}

function restoreScrollState(snap, opts = {}) {
  const body = document.getElementById("viewBody");
  const ins = document.getElementById("inspector");
  const sl = document.getElementById("sessionList");
  if (sl && snap.slTop != null) sl.scrollTop = snap.slTop;
  if (ins && snap.insTop != null) ins.scrollTop = snap.insTop;
  if (body) {
    if (opts.scrollToBottom) {
      body.scrollTop = body.scrollHeight;
    } else if (snap.viewTop != null) {
      body.scrollTop = snap.viewTop;
      body.scrollLeft = snap.viewLeft || 0;
    }
    const treeWrap = body.querySelector(".tree-canvas-wrap");
    if (treeWrap && snap.treeTop != null) {
      treeWrap.scrollTop = snap.treeTop;
      treeWrap.scrollLeft = snap.treeLeft || 0;
    }
    const treeDetail = body.querySelector(".tree-detail");
    if (treeDetail && snap.detailTop != null) {
      treeDetail.scrollTop = snap.detailTop;
    }
  }
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escJs(s) {
  return esc(
    String(s ?? "")
      .replace(/\\/g, "\\\\")
      .replace(/'/g, "\\'")
      .replace(/"/g, '\\"')
      .replace(/\r/g, "\\r")
      .replace(/\n/g, "\\n")
  );
}

function isUserBusyEditing() {
  if (typeof isOnboardingActive === "function" && isOnboardingActive()) return true;
  if (typeof API_STREAMING !== "undefined" && API_STREAMING) return true;
  if (typeof NOVEL_DISTILLING !== "undefined" && NOVEL_DISTILLING) return true;
  if (EDITING_FLOOR !== null) return true;
  if (WORLDLINE_EDITING_DIFF_ID !== null) return true;
  if (
    document.querySelector(
      ".modal-backdrop.open, .av-modal.open, .sce-backdrop.open, .agy-ce-backdrop.open, .extc-backdrop.open, .wt-modal-backdrop.open, .agy-lm-modal-backdrop, .mp-modal.open"
    )
  ) {
    return true;
  }
  const ae = document.activeElement;
  if (ae && ["INPUT", "TEXTAREA", "SELECT"].includes(ae.tagName)) return true;
  return false;
}

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
}

async function api(url, body = null) {
  const opts = body !== null
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : { method: "GET" };
  const res = await fetch(url, opts);
  const json = await res.json();
  if (!res.ok) throw new Error(json.error || "请求失败");
  return json;
}

function openModal(id) {
  if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
  const el = document.getElementById(id);
  if (el) el.classList.add("open");
}
function closeModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove("open");
}

window.__agyHandleBack = function () {
  if (typeof TOPBAR_ACT_POPOVER_OPEN !== "undefined" && TOPBAR_ACT_POPOVER_OPEN && typeof closeTopbarActPopover === "function") {
    closeTopbarActPopover();
    return true;
  }
  const themePop = document.getElementById("themePopover");
  if (themePop && themePop.classList.contains("open")) {
    themePop.classList.remove("open");
    return true;
  }
  const openModals = Array.from(
    document.querySelectorAll(
      ".modal-backdrop.open, .av-modal.open, .sce-backdrop.open, .agy-ce-backdrop.open, .extc-backdrop.open, .wt-modal-backdrop.open, .mp-modal.open"
    )
  );
  if (openModals.length) {
    const topModal = openModals[openModals.length - 1];
    topModal.classList.remove("open");
    return true;
  }
  const lmBackdrop = document.querySelector(".agy-lm-modal-backdrop");
  if (lmBackdrop) {
    lmBackdrop.remove();
    return true;
  }
  const shell = document.getElementById("appShell");
  if (shell && (shell.classList.contains("mobile-left-open") || shell.classList.contains("mobile-right-open") || document.body.classList.contains("mobile-drawer-open"))) {
    if (window.MobileNav && typeof window.MobileNav.close === "function") {
      window.MobileNav.close();
      return true;
    }
  }
  return false;
};

async function refresh(force = false) {
  if (!force && (document.visibilityState === "hidden" || IS_REFRESHING || isUserBusyEditing())) return;
  if (IS_REFRESHING) return;
  IS_REFRESHING = true;
  try {
    const headers = {};
    if (!force && LAST_ETAG) headers["If-None-Match"] = LAST_ETAG;
    const res = await fetch("/api/live", { method: "GET", headers });
    const clock = document.getElementById("syncClock");
    if (clock) clock.textContent = new Date().toLocaleTimeString();
    if (res.status === 304) return;
    const snap = await res.json();
    if (!res.ok) throw new Error(snap.error || "同步失败");
    const newEtag = res.headers.get("ETag");
    if (newEtag) LAST_ETAG = newEtag;
    const h = JSON.stringify(snap);
    if (!force && (h === LAST_HASH || isUserBusyEditing())) return;
    LAST_HASH = h;
    DATA = snap;
    window.DATA = DATA;
    if (typeof window.syncUpdaterBadges === "function") window.syncUpdaterBadges();
    renderAll();
  } catch (e) {
    console.error(e);
  } finally {
    IS_REFRESHING = false;
  }
}

function renderAll(opts = {}) {
  if (!DATA) return;
  const snap = opts.scrollSnap || captureScrollState();
  const shell = document.getElementById("appShell");
  const activeSess = DATA.active_session;
  const stageKey = activeSess ? `${activeSess.id}:${activeSess.active_branch}` : "";
  const curMsgCount = activeSess ? (activeSess.messages || []).length : 0;
  const isFirstStageLoad = ACTIVE_TAB === "stage" && stageKey !== LAST_STAGE_KEY;
  const hasNewFloor = ACTIVE_TAB === "stage" && stageKey === LAST_STAGE_KEY && curMsgCount > LAST_STAGE_MSG_COUNT;
  if (ACTIVE_TAB === "stage") {
    LAST_STAGE_KEY = stageKey;
    LAST_STAGE_MSG_COUNT = curMsgCount;
  }
  const apiOn = typeof isApiMode === "function" && isApiMode();
  const agyInstalled = Boolean(DATA.agy_cli && DATA.agy_cli.installed);
  const btnAgy = document.getElementById("engBtnAgy");
  const btnApi = document.getElementById("engBtnApi");
  if (btnAgy && btnApi) {
    btnAgy.classList.toggle("active", !apiOn);
    btnApi.classList.toggle("active", apiOn);
    btnApi.classList.toggle("api-on", apiOn);
  }
  const engWrap = document.getElementById("engineSwitchWrap");
  const apiQuickCard = document.getElementById("apiQuickStatusCard");
  const hideAgyClutter = apiOn && !agyInstalled;
  if (engWrap) engWrap.style.display = hideAgyClutter ? "none" : "grid";
  if (apiQuickCard) {
    apiQuickCard.style.display = hideAgyClutter ? "flex" : "none";
    if (hideAgyClutter) {
      const apNow = typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null;
      const keyOk = Boolean(apNow && (apNow.has_key || apNow.provider === "ollama" || apNow.provider === "custom"));
      const dotEl = document.getElementById("apiQuickDot");
      const txtEl = document.getElementById("apiQuickModelText");
      if (dotEl) dotEl.classList.toggle("ready", keyOk);
      if (txtEl) {
        txtEl.textContent = keyOk
          ? `⚡ ${apNow.model || apNow.name || "API 已就绪"}`
          : "⚡ 尚未配置 AI Key · 点击 10 秒接入";
      }
    }
  }
  const modeCard = document.getElementById("modeCard");
  if (modeCard) modeCard.style.display = apiOn ? "none" : "flex";
  const footerText = document.getElementById("syncFooterText");
  const agyDirectOn = typeof isAgyDirectActive === "function" && isAgyDirectActive();
  if (footerText) {
    const ap = typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null;
    const ac = DATA.agy_cli || {};
    footerText.textContent = apiOn
      ? `⚡ API 直连满血模式 · 当前模型：${ap ? ap.model : "未配置"}（反重力端完全隔离不受影响）`
      : (agyDirectOn
          ? `🌌 反重力 CLI 直连模式 · 模型：${ac.model || "账号默认"}${ac.effort ? ` · 思考:${ac.effort}` : ""}（独立线程 · 不影响桌面端其他对话）`
          : "与 Antigravity 实时同步中 · 在反重力聊天框回复剧情，这里自动刷新楼层与状态");
  }
  if (window.AgyCliUI && typeof window.AgyCliUI.syncCompanionSidebarBadge === "function") {
    window.AgyCliUI.syncCompanionSidebarBadge(DATA.companion);
  }
  if (activeSess && activeSess.generating && !(typeof API_STREAMING !== "undefined" && API_STREAMING)) {
    if (typeof startBgGenerationSyncPoll === "function") startBgGenerationSyncPoll();
  }

  if (window.AssetGroups && DATA && DATA.asset_groups) {
    window.AssetGroups.syncFromData(DATA.asset_groups);
  }
  const modeOn = activeSess ? Boolean(activeSess.tavern_mode) : Boolean(DATA.config.tavern_mode);
  const sw = document.getElementById("modeSwitch");
  sw.classList.toggle("on", modeOn);
  if (activeSess && activeSess.bound_conv_id) {
    const shortId = activeSess.bound_conv_id.slice(0, 8);
    document.getElementById("modeSub").textContent = modeOn
      ? `仅对话 ${shortId} 跑团中（其他对话照常）`
      : `对话 ${shortId} 已暂停 · 猫猫模式`;
  } else {
    document.getElementById("modeSub").textContent = modeOn
      ? "当前剧场跑团中（不影响其他对话）"
      : "未开启 · 日常猫猫模式";
  }

  // Left session list (grouped cleanly when >= 4 saves)
  const sl = document.getElementById("sessionList");
  const activeId = DATA.config.active_session;
  const sessions = DATA.sessions || [];
  if (!sessions.length) {
    sl.innerHTML = `<div style="font-size:12px;color:var(--text-muted);padding:6px;">暂无存档，去「角色卡库」开一局吧～</div>`;
  } else {
    const _renderSessionRows = (arr) => arr.map(s => `
      <div class="session-item ${s.id === activeId ? "active" : ""}" onclick="resumeSession('${escJs(s.id)}')">
        <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
          <div style="font-weight:600;overflow:hidden;text-overflow:ellipsis;">${esc(s.display_title || s.character_id)}</div>
          <div style="font-size:11px;color:var(--text-muted);">${esc(s.active_branch)} · F${s.floor} · 图鉴${s.codex_count ?? 0}人</div>
        </div>
        <button class="btn sm danger" title="删除会话" onclick="event.stopPropagation();deleteSession('${escJs(s.id)}')">✕</button>
      </div>
    `).join("");
    const hasCustomSess = window.AssetGroups && window.AssetGroups.hasCustomConfig("sessions");
    if ((sessions.length >= 4 || hasCustomSess) && window.AssetGroups) {
      const scById = Object.fromEntries((DATA.scenarios || []).map(sc => [sc.id, sc]));
      sl.innerHTML = window.AssetGroups.renderGroupedView({
        viewId: "sessions",
        viewTitle: "剧场存档",
        items: sessions,
        compact: true,
        showToolbar: sessions.length >= 4 || hasCustomSess,
        searchPlaceholder: "搜存档…",
        getItemId: s => s.id,
        getItemLabel: s => s.display_title || s.character_id || s.id,
        getSearchText: s => `${s.display_title || ""} ${s.character_id || ""} ${s.scenario_id || ""} ${s.active_branch || ""}`,
        getGroup: s => {
          const sc = s.scenario_id ? scById[s.scenario_id] : null;
          if (sc && sc.direct_read_mode) {
            return { key: "direct_read", label: "小说直读存档", icon: "⚡", order: 15, priority: s.id === activeId };
          }
          if (sc) {
            const wg = window.AssetGroups.normalizeWorldGroup(sc.world || sc.name || "剧本存档");
            return { ...wg, priority: s.id === activeId };
          }
          return { key: "free_chat", label: "自由角色对话", icon: "🎭", order: 40, priority: s.id === activeId };
        },
        renderItems: _renderSessionRows,
        onRerender: () => renderAll(),
      });
    } else {
      const mgrQuick = window.AssetGroups
        ? `<div style="display:flex;justify-content:flex-end;margin-bottom:4px;"><button type="button" class="ag-manage-btn" style="height:24px;font-size:10.5px;padding:0 7px;" onclick="AssetGroups.openManager('sessions', { viewTitle: '剧场存档', items: (DATA.sessions||[]).map(s=>({ id: s.id, label: s.display_title||s.character_id||s.id, autoLabel: s.scenario_id?'剧本存档':'自由角色对话' })), onRerender: ()=>renderAll() })">🗂️ 分类</button></div>`
        : "";
      sl.innerHTML = mgrQuick + _renderSessionRows(sessions);
    }
  }

  // Toggle right inspector only on stage with active session
  document.body.dataset.activeTab = ACTIVE_TAB;
  const showRight = ACTIVE_TAB === "stage" && Boolean(DATA.active_session);
  shell.classList.toggle("no-right", !showRight);
  document.getElementById("inspector").style.display = showRight ? "flex" : "none";

  if (typeof syncCopilotVisibility === "function") syncCopilotVisibility();
  renderTopbar();
  const dock = document.getElementById("actionDock");
  if (ACTIVE_TAB === "stage") {
    renderStage();
    renderActionDock();
  } else {
    renderActionDock();
    const vb = document.getElementById("viewBody");
    if (vb) vb.classList.remove("vn-mode-host");
    if (ACTIVE_TAB === "codex") renderCodex();
    else if (ACTIVE_TAB === "scenarios") renderScenarios();
    else if (ACTIVE_TAB === "workshop" && typeof renderWorkshop === "function") renderWorkshop();
    else if (ACTIVE_TAB === "novels") renderNovels();
    else if (ACTIVE_TAB === "worldtree") renderWorldTree();
    else if (ACTIVE_TAB === "characters") renderCharacters();
    else if (ACTIVE_TAB === "lorebooks") renderLorebooks();
    else if (ACTIVE_TAB === "directives") renderDirectives();
    else if (ACTIVE_TAB === "api" && typeof renderApiSettings === "function") renderApiSettings();
    else if (ACTIVE_TAB === "settings") renderSettings();
  }

  const activeInInsp = Boolean(
    document.activeElement
    && document.getElementById("inspector")?.contains(document.activeElement)
    && (window._FACT_INLINE_EDIT || (window._FACT_BATCH && window._FACT_BATCH.open))
  );
  if (showRight && !activeInInsp) renderInspector({ skipScrollRestore: true });

  const shouldPinBottom = ACTIVE_TAB === "stage" && !opts.fromTabSwitch && (isFirstStageLoad || (hasNewFloor && snap.viewWasNearBottom));
  restoreScrollState(snap, { scrollToBottom: shouldPinBottom });
  if (typeof syncAmbianceWithSession === "function") syncAmbianceWithSession();
  if (typeof syncOpenAvatarStudioPreview === "function") syncOpenAvatarStudioPreview();
  if (typeof maybeAutoReadLatestFloor === "function") maybeAutoReadLatestFloor(DATA.active_session);
  if (typeof maybeAutoStartOnboarding === "function") maybeAutoStartOnboarding();
  if (typeof maybeAutoMicroDistill === "function") maybeAutoMicroDistill(DATA.active_session);
}

function renderTopbar() {
  const bar = document.getElementById("topbar");
  const anBar = document.getElementById("anBar");
  const sess = DATA.active_session;

  if (ACTIVE_TAB === "stage" && sess) {
    bar.classList.add("stage-topbar");
    const branchOpts = Object.entries(sess.branches)
      .map(([b, fl]) => `<option value="${esc(b)}" ${b === sess.active_branch ? "selected" : ""}>🌿 ${esc(b)} (F${fl})</option>`)
      .join("");
    const presetOpts = DATA.presets
      .map(p => `<option value="${esc(p.id)}" ${p.id === sess.preset_id ? "selected" : ""}>✍️ ${esc(p.name)}</option>`)
      .join("");
    const personaOpts = (DATA.personas || [])
      .map(p => `<option value="${esc(p.id)}" ${p.id === sess.persona_id ? "selected" : ""}>👤 ${esc(p.name)}${p.world ? ` · ${esc(p.world)}` : ""}</option>`)
      .join("");
    const actPillHtml = _renderTopbarActPillHtml(sess);
    const bgGenBadge = (sess.generating && !(typeof API_STREAMING !== "undefined" && API_STREAMING))
      ? `<span class="pill topbar-gen-pill" title="后台正在继续生成本轮剧情，完成后将自动同步">⏳ 后台生成中</span>`
      : "";
    bar.innerHTML = `
      <div class="topbar-row">
        <div class="topbar-title-group">
          <button type="button" class="btn sm layout-toggle-btn desktop-left-toggle" data-layout-toggle="left" title="收起 / 展开左侧菜单栏" onclick="window.LayoutUI && window.LayoutUI.toggleLeft()">◧</button>
          <strong class="topbar-title" title="${esc(sess.character_name)}">✦ ${esc(sess.character_name)}</strong>
          <span class="pill" style="flex-shrink:0;">F${sess.current_floor}</span>
          ${actPillHtml}
          ${bgGenBadge}
        </div>
        <div class="topbar-actions-group">
          <select class="topbar-sel branch-sel" title="切换时间线分支" onchange="checkoutBranch(this.value)">${branchOpts}</select>
          <button class="btn sm" onclick="forkBranchPrompt()">＋ 分支</button>
          <button class="btn sm primary" onclick="saveSlotPrompt()">💾 SL 存档</button>
          <button type="button" class="btn sm layout-toggle-btn top-detail-toggle" data-layout-toggle="topDetail" title="收起 / 展开顶部人设、预设与作者注释栏" onclick="window.LayoutUI && window.LayoutUI.toggleTopDetail()">▴</button>
          <button type="button" class="btn sm layout-toggle-btn desktop-right-toggle" data-layout-toggle="right" title="收起 / 展开右侧状态栏" onclick="window.LayoutUI && window.LayoutUI.toggleRight()">◨</button>
        </div>
      </div>
      <div class="topbar-row secondary">
        <div class="topbar-selects-group">
          <select class="topbar-sel persona-sel" title="切换当前剧场玩家人设（同步对应世界书）" onchange="selectPersona(this.value, true)">${personaOpts}</select>
          <select class="topbar-sel preset-sel" title="切换文风预设" onchange="changePreset(this.value)">${presetOpts}</select>
        </div>
        <div class="topbar-tools-group">
          <button class="btn sm ${typeof isVnStageMode === "function" && isVnStageMode() ? "primary" : ""}" title="在「📜 小说卷轴模式」与「🎮 Galgame 视觉舞台模式」间无损一键切换（共用同一份存档）" onclick="if(typeof toggleStageDisplayMode==='function') toggleStageDisplayMode()">${typeof isVnStageMode === "function" && isVnStageMode() ? "📜 卷轴" : "🎮 Galgame"}</button>
          <button class="btn sm ${sess.dice_enabled ? "primary" : ""}" title="控制后台引擎是否开启自动 d100 掷骰检定（默认关闭；开启后由 AI 在后台自动投骰并公示结果）" onclick="toggleDiceMode(${!sess.dice_enabled})">🎲 掷骰:${sess.dice_enabled ? "开" : "关"}</button>
          ${(() => {
            const _sc = sess.scenario;
            const _act = _sc && Array.isArray(_sc.acts) ? _sc.acts.find(a => a && a.status === "active") : null;
            if (!_act || (!(_sc && _sc.direct_read_mode) && !sess.chapter_grounding_novel)) return "";
            const done = Boolean(_act.micro_distilled);
            const pillHtml = typeof renderPrefetchPillHtml === "function" ? renderPrefetchPillHtml(sess) : "";
            return `<button class="btn sm ${done ? "" : "primary"}" title="${done ? "重新按当前蝴蝶效应微蒸馏本幕并更新世界书" : "一键微蒸馏当前幕：自适应蝴蝶效应、提炼节拍并增量沉淀世界书"}" onclick="if(typeof microDistillCurrentAct==='function') microDistillCurrentAct(${done})">${done ? "🔄 重蒸本幕" : "✨ 微蒸本幕"}</button>${pillHtml}`;
          })()}
          <button class="btn sm" title="管理全局与本世界长期导演准则" onclick="switchTab('directives')">📌 规则(${sess.active_directive_count ?? 0})</button>
          <button class="btn sm" title="切换剧场正文阅读字号（紧凑 / 标准 / 大号 / 超大）" onclick="if(typeof cycleReadingFontSize==='function') cycleReadingFontSize()">🅰️ 字号</button>
          <button class="btn sm" title="将当前分支送进极简书架（听书/阅读）或导出 EPUB / HTML / Markdown 电子书" onclick="openBookExportModal()">📖 导出书</button>
        </div>
      </div>
    `;
    anBar.style.display = "flex";
    const anInput = document.getElementById("anInput");
    if (document.activeElement !== anInput) anInput.value = sess.author_note || "";
    if (typeof isNovelDirectReadSession === "function" && isNovelDirectReadSession(sess)) {
      if (typeof syncPrefetchStatusForSession === "function") syncPrefetchStatusForSession(sess.id);
    } else if (typeof stopPrefetchStatusPoll === "function") {
      stopPrefetchStatusPoll();
    }
  } else {
    if (typeof stopPrefetchStatusPoll === "function") stopPrefetchStatusPoll();
    bar.classList.remove("stage-topbar");
    anBar.style.display = "none";
    const titles = {
      stage: "🎭 剧场大厅",
      codex: "🧭 角色图鉴（玩家栏 · 伙伴栏 · 子嗣栏 · 角色栏）",
      scenarios: "📜 剧本库（Omnimundia 导演主线 + 倒计时危机 + 自动收录新角色）",
      workshop: "🎨 创意工坊（官方精选 + 社区自定义工坊源订阅 · 一键安全安装与打包投稿）",
      novels: "📚 小说工坊（拖入 .epub/.docx/.txt/.md/.html 零成本切片选卷 · 一键蒸馏四件套）",
      worldtree: "🌳 世界树（可视化全部分支与世界线节点，点击任意节点跳跃或分叉）",
      characters: "🪪 角色卡库（支持 SillyTavern V2/V3 PNG & JSON）",
      lorebooks: "📖 世界书引擎（Constant / Sticky / Cooldown / 递归）",
      directives: "📌 全局与世界规则库（独立管理长期文风、系统与防 OOC 准则，解放 Author's Note）",
      api: "🔌 API 直连设置（OpenAI 兼容 / DeepSeek / Gemini / Claude / 本地 Ollama）",
      settings: "⚙️ 玩家人设卡库与文风预设",
    };
    const rightBtn = ACTIVE_TAB === "codex" && sess
      ? `<button class="btn" onclick="openPlayerEditModal()">✏️ 编辑玩家栏</button> <button class="btn primary" onclick="openEntityEditModal(null)">＋ 手动收录人物</button>`
      : ACTIVE_TAB === "scenarios"
      ? `<button class="btn primary" onclick="window.ScenarioEditorUI ? ScenarioEditorUI.openCreate() : openScenarioModal()">＋ 创建自定义剧本</button>`
      : ACTIVE_TAB === "novels"
      ? `<button class="btn primary" onclick="document.getElementById('fileInput').click()">📥 导入小说（EPUB/DOCX/TXT）</button>`
      : ACTIVE_TAB === "characters"
      ? `<button class="btn primary" onclick="openModal('charModal')">＋ 新建角色卡</button>`
      : ACTIVE_TAB === "lorebooks"
      ? `<button class="btn primary" onclick="openLoreModal()">＋ 新增词条</button>`
      : ACTIVE_TAB === "directives"
      ? `<button class="btn primary" onclick="openDirectiveModal(null)">＋ 新增规则</button>`
      : ACTIVE_TAB === "api"
      ? `<button class="btn primary" onclick="openApiProfileModal(null)">＋ 新增 API 方案</button>`
      : ACTIVE_TAB === "settings"
      ? `<button class="btn" onclick="window.ExtCenterUI && window.ExtCenterUI.open()">🧩 扩展引擎</button> <button class="btn primary" onclick="openPersonaModal(null)">＋ 新建人设卡</button>`
      : "";
    bar.innerHTML = `<div class="topbar-left"><button type="button" class="btn sm layout-toggle-btn desktop-left-toggle" data-layout-toggle="left" title="收起 / 展开左侧菜单栏" onclick="window.LayoutUI && window.LayoutUI.toggleLeft()">◧</button><strong>${titles[ACTIVE_TAB]}</strong></div><div class="topbar-right">${rightBtn}</div>`;
  }
  if (window.LayoutUI && typeof window.LayoutUI.syncToggleButtons === "function") {
    window.LayoutUI.syncToggleButtons();
  }
  if (typeof _syncTopbarActPopoverIfOpen === "function") {
    _syncTopbarActPopoverIfOpen();
  }
}

/* ---- Topbar Act Pill & Popover (Current Act Progress + Direct Next Act) ---- */
let TOPBAR_ACT_POPOVER_OPEN = false;

function _getScenarioActSummary(sess) {
  const sc = sess && sess.scenario;
  const acts = (sc && Array.isArray(sc.acts)) ? sc.acts.filter(Boolean) : [];
  if (!sc || !acts.length) return null;
  const activeIdx = acts.findIndex(a => a.status === "active");
  const doneCount = acts.filter(a => a.status === "done").length;
  const displayIdx = activeIdx >= 0 ? activeIdx : (doneCount >= acts.length ? acts.length - 1 : 0);
  const activeAct = activeIdx >= 0 ? acts[activeIdx] : (acts[displayIdx] || acts[0]);
  const nextPending = activeIdx >= 0
    ? acts.slice(activeIdx + 1).find(a => a.status !== "done") || null
    : acts.find(a => a.status === "pending") || null;
  const allDone = acts.every(a => a.status === "done");
  const pct = Math.max(0, Math.min(100, Math.round((doneCount / Math.max(1, acts.length)) * 100)));
  return { sc, acts, activeIdx, displayNum: displayIdx + 1, totalActs: acts.length, doneCount, activeAct, nextPending, allDone, pct };
}

function _renderTopbarActPillHtml(sess) {
  const info = _getScenarioActSummary(sess);
  if (!info) return "";
  const titleHint = info.activeAct && info.activeAct.title ? `${info.activeAct.title} · 点击查看本幕目标与换幕` : "点击查看本幕目标与进入下一幕";
  const label = info.allDone
    ? `✅ 共 ${info.totalActs} 幕 ▾`
    : `🎬 第 ${info.displayNum} 幕${info.totalActs > 1 ? `<span class="topbar-act-total">/${info.totalActs}</span>` : ""} ▾`;
  return `<button type="button" id="topbarActPill" class="pill topbar-act-pill${TOPBAR_ACT_POPOVER_OPEN ? " open" : ""}" title="${esc(titleHint)}" onclick="toggleTopbarActPopover(event)">${label}</button>`;
}

function _buildTopbarActPopoverInnerHtml(sess) {
  const info = _getScenarioActSummary(sess);
  if (!info) return "";
  const { sc, activeAct, nextPending, displayNum, totalActs, doneCount, allDone, pct } = info;
  const goal = String((activeAct && activeAct.goal) || "").trim();
  const beats = (activeAct && Array.isArray(activeAct.key_beats)) ? activeAct.key_beats.filter(Boolean) : [];
  const clk = sc.clock && sc.clock.label ? sc.clock : null;
  const cov = sess.scenario_coverage || null;
  const covReady = cov ? Number(cov.ready_chapters || 0) : 0;
  const covTotal = cov ? Number(cov.total_chapters || covReady || 0) : 0;
  const isMicro = Boolean(activeAct && activeAct.micro_distilled);
  const isAiCont = Boolean(activeAct && (activeAct.free_continue || activeAct.source === "ai_continue"));
  const nextBtnLabel = nextPending ? "进入下一幕 ▶" : "续建并进入下一幕 ▶";
  return `
    <div class="topbar-act-pop-head">
      <div class="topbar-act-pop-sc" title="${esc(sc.name || "")}">📜 ${esc(sc.name || "当前剧本")}</div>
      <span class="topbar-act-pop-count">${allDone ? `已全清 ${totalActs}/${totalActs} 幕` : `已完成 ${doneCount}/${totalActs} 幕`}</span>
    </div>
    <div class="topbar-act-pop-bar"><div class="topbar-act-pop-bar-fill" style="width:${pct}%;"></div></div>
    <div class="topbar-act-pop-cur">
      <div class="topbar-act-pop-cur-title">
        <span>${allDone ? "✅" : "▶"} 第 ${displayNum} 幕 · ${esc((activeAct && activeAct.title) || "当前幕")}</span>
        ${isAiCont ? `<span class="tag accent" style="font-size:10px;padding:1px 5px;">✦AI续写</span>` : ""}
        ${isMicro ? `<span class="tag green" style="font-size:10px;padding:1px 5px;">✨已微蒸</span>` : ""}
      </div>
      ${goal ? `<div class="topbar-act-pop-goal"><strong>🎯 本幕目标：</strong>${esc(goal)}</div>` : `<div class="topbar-act-pop-goal muted">🎯 本幕自由推进中（暂未设定具体目标）</div>`}
      ${beats.length ? `<div class="topbar-act-pop-beats">📌 节拍：${esc(beats.slice(0, 3).join(" → "))}</div>` : ""}
      ${clk ? `<div class="topbar-act-pop-meta">⏳ ${esc(clk.label)}：<strong>${esc(clk.current)} / ${esc(clk.max)} ${esc(clk.unit || "")}</strong></div>` : ""}
      ${cov && (covReady > 0 || covTotal > 0) ? `<div class="topbar-act-pop-meta">📚 原著就绪：<strong>${covReady}</strong> / ${covTotal} 章 · 覆盖至第 ${Number(cov.act_count || totalActs)} 幕</div>` : ""}
    </div>
    ${nextPending ? `<div class="topbar-act-pop-next"><span>下一幕预告：</span>${esc(nextPending.title || "")}</div>` : `<div class="topbar-act-pop-next"><span>下一幕：</span>将自动续切后续章节或由 AI 自由续写</div>`}
    <div style="margin:6px 0;padding:7px 9px;border-radius:8px;background:var(--bg-sub);border:1px solid var(--border);font-size:11.5px;display:flex;flex-direction:column;gap:5px;">
      <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="actAutoArchiveChk" ${sess.auto_archive_on_act_switch ? "checked" : ""} onchange="saveActSwitchSettings()" />
        <span>🗜️ 换幕时压缩上一幕旧楼层</span>
      </label>
      <div style="display:flex;align-items:center;gap:6px;color:var(--text-muted);padding-left:20px;">
        <span>保留末尾</span>
        <input type="number" id="actKeepRecentInput" min="1" max="10" value="${Number(sess.auto_archive_keep_recent || 3)}" style="width:52px;padding:2px 6px;" onchange="saveActSwitchSettings()" />
        <span>楼衔接文风（建议 2~4 楼）</span>
      </div>
      <label style="display:flex;align-items:center;gap:6px;cursor:pointer;margin-top:2px;">
        <input type="checkbox" id="actAutoOpeningChk" ${sess.auto_opening_on_act_switch ? "checked" : ""} onchange="saveActSwitchSettings()" />
        <span>✍️ 换幕后自动生成新幕开场白</span>
      </label>
      ${(() => {
        const _pf = (typeof _getEffectivePrefetchConfig === "function")
          ? _getEffectivePrefetchConfig()
          : ((DATA && DATA.config && DATA.config.distill_prefetch) || {});
        const _aeOn = _pf.auto_micro_distill_on_enter !== false;
        const _gotoAction = (sc.direct_read_mode && typeof openPrefetchConfigModal === "function")
          ? "closeTopbarActPopover();openPrefetchConfigModal();"
          : "closeTopbarActPopover();switchTab('settings');";
        return `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;color:var(--text-muted);padding-top:3px;border-top:1px dashed var(--border);font-size:11px;"><span>⚡ 进入新幕自动蒸本幕：<strong style="color:${_aeOn ? "var(--green)" : "var(--text-muted)"};">${_aeOn ? "已开启" : "已关闭"}</strong></span><a href="javascript:void(0)" style="color:var(--accent);text-decoration:none;" onclick="${_gotoAction}">去调整</a></div>`;
      })()}
    </div>
    <div class="topbar-act-pop-foot">
      <button type="button" id="topbarNextActBtn" class="btn sm primary" style="flex:1;justify-content:center;" onclick="advanceToNextActFromTopbar(this)">${nextBtnLabel}</button>
      <button type="button" class="btn sm" onclick="closeTopbarActPopover(); if(window.innerWidth<=768 && window.MobileNav){ window.MobileNav.toggle('right'); } else if(window.LayoutUI && document.getElementById('appShell')?.classList.contains('right-collapsed')){ window.LayoutUI.toggleRight(); }">📋 全部幕</button>
    </div>
  `;
}

function _ensureTopbarActPopoverEl() {
  let el = document.getElementById("topbarActPopover");
  if (!el) {
    el = document.createElement("div");
    el.id = "topbarActPopover";
    el.className = "topbar-act-popover";
    document.body.appendChild(el);
  }
  return el;
}

function _positionTopbarActPopover(el) {
  const pill = document.getElementById("topbarActPill");
  if (!pill || !el) return;
  const r = pill.getBoundingClientRect();
  const vw = window.innerWidth || 390;
  const popW = Math.min(340, vw - 24);
  el.style.width = `${popW}px`;
  let left = r.left;
  if (left + popW > vw - 12) left = vw - popW - 12;
  if (left < 12) left = 12;
  const top = Math.min(Math.max(r.bottom + 8, 48), (window.innerHeight || 800) - 220);
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

function _syncTopbarActPopoverIfOpen() {
  const el = document.getElementById("topbarActPopover");
  if (!TOPBAR_ACT_POPOVER_OPEN) {
    if (el) el.classList.remove("open");
    return;
  }
  const sess = DATA && DATA.active_session;
  if (ACTIVE_TAB !== "stage" || !sess || !_getScenarioActSummary(sess)) {
    closeTopbarActPopover();
    return;
  }
  const pop = _ensureTopbarActPopoverEl();
  pop.innerHTML = _buildTopbarActPopoverInnerHtml(sess);
  _positionTopbarActPopover(pop);
  pop.classList.add("open");
}

function toggleTopbarActPopover(ev) {
  if (ev) ev.stopPropagation();
  const sess = DATA && DATA.active_session;
  if (!sess || !_getScenarioActSummary(sess)) return;
  TOPBAR_ACT_POPOVER_OPEN = !TOPBAR_ACT_POPOVER_OPEN;
  const pill = document.getElementById("topbarActPill");
  if (pill) pill.classList.toggle("open", TOPBAR_ACT_POPOVER_OPEN);
  const pop = _ensureTopbarActPopoverEl();
  if (TOPBAR_ACT_POPOVER_OPEN) {
    pop.innerHTML = _buildTopbarActPopoverInnerHtml(sess);
    _positionTopbarActPopover(pop);
    pop.classList.add("open");
  } else {
    pop.classList.remove("open");
  }
}

function closeTopbarActPopover() {
  if (!TOPBAR_ACT_POPOVER_OPEN) return;
  TOPBAR_ACT_POPOVER_OPEN = false;
  const pill = document.getElementById("topbarActPill");
  if (pill) pill.classList.remove("open");
  const pop = document.getElementById("topbarActPopover");
  if (pop) pop.classList.remove("open");
}

async function saveActSwitchSettings() {
  const sess = DATA && DATA.active_session;
  const chk = document.getElementById("actAutoArchiveChk");
  const keepEl = document.getElementById("actKeepRecentInput");
  const openChk = document.getElementById("actAutoOpeningChk");
  const enabled = Boolean(chk && chk.checked);
  const autoOpening = Boolean(openChk && openChk.checked);
  const keepRecent = Math.max(1, Math.min(10, Number((keepEl && keepEl.value) || 3) || 3));
  try {
    const res = await api("/api/session/act_switch_settings", {
      session_id: sess ? sess.id : "",
      auto_archive_on_act_switch: enabled,
      auto_dossier_on_act_end: enabled,
      auto_archive_keep_recent: keepRecent,
      auto_opening_on_act_switch: autoOpening,
    });
    if (res && res.ok) {
      if (DATA && DATA.config) {
        DATA.config.auto_archive_on_act_switch = enabled;
        DATA.config.auto_dossier_on_act_end = enabled;
        DATA.config.auto_archive_keep_recent = keepRecent;
        DATA.config.auto_opening_on_act_switch = autoOpening;
      }
      if (sess) {
        sess.auto_archive_on_act_switch = enabled;
        sess.auto_dossier_on_act_end = enabled;
        sess.auto_archive_keep_recent = keepRecent;
        sess.auto_opening_on_act_switch = autoOpening;
      }
      if (ACTIVE_TAB === "settings") renderSettings();
      const parts = [];
      parts.push(enabled ? `压缩上一幕（留 ${keepRecent} 楼）` : "不自动压缩");
      parts.push(autoOpening ? "自动生成开场白" : "不自动生成开场白");
      toast(`已保存换幕选项：${parts.join(" · ")}`);
    }
  } catch (err) {
    toast(`保存换幕设置失败：${err.message || err}`);
  }
}

let _ACT_PIPE_STATE = { runId: "", sid: "", keepRecent: 3, planSteps: [1, 2, 3], steps: { 1: null, 2: null, 3: null }, running: false };

function _renderActPipelineModal() {
  let modal = document.getElementById("actPipelineModal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "actPipelineModal";
    modal.className = "modal-backdrop";
    modal.onclick = e => { if (e.target === modal && !_ACT_PIPE_STATE.running) modal.classList.remove("open"); };
    document.body.appendChild(modal);
  }
  const planSteps = Array.isArray(_ACT_PIPE_STATE.planSteps) && _ACT_PIPE_STATE.planSteps.length
    ? _ACT_PIPE_STATE.planSteps
    : [1, 2, 3];
  const totalN = planSteps.length;
  const _pfCfg = (typeof _getEffectivePrefetchConfig === "function")
    ? _getEffectivePrefetchConfig()
    : ((DATA && DATA.config && DATA.config.distill_prefetch) || {});
  const autoEnterOn = _pfCfg.auto_micro_distill_on_enter !== false;
  const stepTitles = {
    1: "压缩上一幕进回忆录",
    2: autoEnterOn ? "切入下一幕并微蒸新幕" : "切入下一幕（已关自动蒸本幕）",
    3: "主模型生成新幕开场正文",
  };
  let failedStep = 0;
  const rows = planSteps.map((s, idx) => {
    const st = _ACT_PIPE_STATE.steps[s];
    const status = st ? st.status : "pending";
    if (status === "failed" && !failedStep) failedStep = s;
    const icon = status === "done" ? "✅" : (status === "skipped" ? "⏭️" : (status === "failed" ? "❌" : (status === "running" ? "⏳" : "○")));
    const color = status === "done" ? "var(--green)" : (status === "failed" ? "var(--red)" : (status === "running" ? "var(--accent)" : "var(--text-muted)"));
    return `
      <div style="padding:9px 10px;border-radius:8px;border:1px solid var(--border);background:var(--bg-sub);display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
        <div style="min-width:0;flex:1;">
          <div style="font-weight:700;font-size:13px;color:${color};">${icon} ${idx + 1}/${totalN} ${stepTitles[s]}</div>
          <div class="meta-text" style="font-size:11.5px;margin-top:3px;">${esc((st && (st.detail || st.error)) || (status === "running" ? "正在执行中…" : "等待执行"))}</div>
        </div>
        ${status === "failed" && !_ACT_PIPE_STATE.running ? `<button type="button" class="btn sm primary" onclick="runActTransitionPipelineFromStep(${s})">🔄 重试第 ${idx + 1} 步</button>` : ""}
      </div>
    `;
  }).join("");
  const allDone = planSteps.every(s => _ACT_PIPE_STATE.steps[s] && (_ACT_PIPE_STATE.steps[s].status === "done" || _ACT_PIPE_STATE.steps[s].status === "skipped"));
  modal.innerHTML = `
    <div class="modal" style="width:min(540px,94vw);">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <h3 style="margin:0;">🎬 换幕流程（共 ${totalN} 步）</h3>
        <button type="button" class="btn sm" ${_ACT_PIPE_STATE.running ? "disabled" : ""} onclick="document.getElementById('actPipelineModal').classList.remove('open')">✕</button>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px;">${rows}</div>
      <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:6px;">
        ${allDone ? `<button type="button" class="btn primary" onclick="document.getElementById('actPipelineModal').classList.remove('open')">✓ 完成并返回剧场</button>` : ""}
        ${!allDone && !_ACT_PIPE_STATE.running ? `<button type="button" class="btn" onclick="document.getElementById('actPipelineModal').classList.remove('open')">先关闭</button>` : ""}
      </div>
    </div>
  `;
  modal.classList.add("open");
}

async function runActTransitionPipelineFromStep(startStep) {
  if (_ACT_PIPE_STATE.running) return;
  _ACT_PIPE_STATE.running = true;
  const planSteps = Array.isArray(_ACT_PIPE_STATE.planSteps) && _ACT_PIPE_STATE.planSteps.length
    ? _ACT_PIPE_STATE.planSteps
    : [1, 2, 3];
  for (const step of planSteps) {
    if (step < startStep) continue;
    const cur = _ACT_PIPE_STATE.steps[step];
    if (cur && (cur.status === "done" || cur.status === "skipped")) continue;
    _ACT_PIPE_STATE.steps[step] = { status: "running", detail: "正在执行…" };
    _renderActPipelineModal();
    try {
      const res = await api("/api/session/act_transition_step", {
        session_id: _ACT_PIPE_STATE.sid,
        step,
        run_id: _ACT_PIPE_STATE.runId,
        keep_recent: _ACT_PIPE_STATE.keepRecent,
        use_llm: true,
      });
      if (!res || !res.ok) {
        _ACT_PIPE_STATE.steps[step] = (res && res.step_result) || { status: "failed", error: (res && res.error) || "执行失败" };
        _ACT_PIPE_STATE.running = false;
        _renderActPipelineModal();
        return;
      }
      _ACT_PIPE_STATE.steps[step] = res.step_result || { status: "done", detail: "完成" };
      _renderActPipelineModal();
    } catch (err) {
      _ACT_PIPE_STATE.steps[step] = { status: "failed", error: err.message || String(err) };
      _ACT_PIPE_STATE.running = false;
      _renderActPipelineModal();
      return;
    }
  }
  _ACT_PIPE_STATE.running = false;
  _renderActPipelineModal();
  toast("🎬 换幕流程执行完成！");
  await refresh(true);
  const activeSidAfter = DATA && DATA.active_session ? DATA.active_session.id : "";
  if (typeof syncPrefetchStatusForSession === "function" && activeSidAfter && activeSidAfter === _ACT_PIPE_STATE.sid) {
    syncPrefetchStatusForSession(_ACT_PIPE_STATE.sid);
  }
  _syncTopbarActPopoverIfOpen();
}

async function advanceToNextActFromTopbar(btnEl = null) {
  const sess = DATA && DATA.active_session;
  const sid = sess ? sess.id : "";
  if (!sid) return toast("当前未进入剧本会话");
  const wantArchive = Boolean(sess && sess.auto_archive_on_act_switch);
  const wantOpening = Boolean(sess && sess.auto_opening_on_act_switch);
  if (wantArchive || wantOpening) {
    closeTopbarActPopover();
    const keepRecent = Math.max(1, Math.min(10, Number(sess.auto_archive_keep_recent || 3) || 3));
    const planSteps = [];
    if (wantArchive) planSteps.push(1);
    planSteps.push(2);
    if (wantOpening) planSteps.push(3);
    _ACT_PIPE_STATE = {
      runId: "act_" + Date.now().toString(36),
      sid,
      keepRecent,
      planSteps,
      steps: { 1: null, 2: null, 3: null },
      running: false,
    };
    _renderActPipelineModal();
    await runActTransitionPipelineFromStep(planSteps[0]);
    return;
  }
  const prevText = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "⏳ 正在进入下一幕…";
  }
  try {
    const res = await api("/api/session/next_act", {
      session_id: sid,
      use_llm: true,
    });
    if (res && res.ok) {
      toast(res.message || `▶ 已进入下一幕：${(res.active_act && res.active_act.title) || ""}`);
      if (res.warning) toast(`⚠️ ${res.warning}`);
      await refresh(true);
      if (typeof syncPrefetchStatusForSession === "function") {
        syncPrefetchStatusForSession(sid);
      }
      _syncTopbarActPopoverIfOpen();
    } else {
      toast(`⚠️ ${(res && (res.error || res.warning)) || "进入下一幕失败"}`);
    }
  } catch (err) {
    toast(`进入下一幕失败：${err.message || err}`);
  } finally {
    if (btnEl && btnEl.isConnected) {
      btnEl.disabled = false;
      btnEl.textContent = prevText;
    }
  }
}

if (!window._TOPBAR_ACT_POP_BOUND) {
  window._TOPBAR_ACT_POP_BOUND = true;
  document.addEventListener("click", e => {
    if (!TOPBAR_ACT_POPOVER_OPEN) return;
    if (e.target && e.target.closest && (e.target.closest("#topbarActPill") || e.target.closest("#topbarActPopover"))) return;
    closeTopbarActPopover();
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && TOPBAR_ACT_POPOVER_OPEN) closeTopbarActPopover();
  });
  window.addEventListener("resize", () => {
    if (TOPBAR_ACT_POPOVER_OPEN) {
      const pop = document.getElementById("topbarActPopover");
      if (pop) _positionTopbarActPopover(pop);
    }
  });
}

function ensureWorldlineStageStyles() {
  if (document.getElementById("agy-worldline-stage-css")) return;
  const st = document.createElement("style");
  st.id = "agy-worldline-stage-css";
  st.textContent = `
    .wl-diff-deck {
      margin-top: 12px;
      border-radius: 14px;
      border: 1px solid var(--border-strong);
      background: var(--bg-elev);
      overflow: hidden;
    }
    .wl-diff-deck-head {
      display: flex; align-items: center; justify-content: space-between;
      flex-wrap: wrap; gap: 8px; padding: 10px 14px;
      background: var(--accent-soft);
      border-bottom: 1px solid var(--border);
    }
    .wl-diff-deck-body {
      padding: 10px 14px;
      display: flex; flex-direction: column; gap: 10px;
    }
    .wl-diff-card {
      padding: 11px 12px;
      border-radius: 11px;
      border: 1px solid var(--border);
      background: var(--bg-card);
      display: flex; flex-direction: column; gap: 8px;
    }
    .wl-diff-meta {
      display: flex; align-items: center; justify-content: space-between;
      flex-wrap: wrap; gap: 6px;
    }
    .wl-diff-compare {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 8px;
    }
    .wl-diff-col {
      padding: 8px 10px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--bg-sub);
      font-size: 12px;
      line-height: 1.55;
    }
    .wl-diff-col-label {
      font-size: 11px; font-weight: 700; color: var(--text-muted);
      margin-bottom: 4px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
    }
    .wl-diff-text {
      color: var(--text-body);
      white-space: pre-wrap;
      word-break: break-word;
      max-height: 180px;
      overflow-y: auto;
    }
    .wl-diff-actions {
      display: flex; align-items: center; justify-content: flex-end;
      flex-wrap: wrap; gap: 6px;
    }
    .wl-diff-edit-box {
      padding: 10px;
      border-radius: 10px;
      border: 1px solid var(--border-strong);
      background: var(--bg-sub);
      display: flex; flex-direction: column; gap: 8px;
    }
    .wl-diff-edit-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 8px;
    }
    .wl-diff-edit-box label {
      display: block; font-size: 11px; color: var(--text-muted); margin-bottom: 3px;
    }
    .wl-diff-edit-box input,
    .wl-diff-edit-box select,
    .wl-diff-edit-box textarea {
      width: 100%; box-sizing: border-box;
      padding: 6px 8px; border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--bg-input, var(--bg-elev));
      color: var(--text); font-size: 12.5px;
    }
  `;
  document.head.appendChild(st);
}

function _worldlineModeMeta(mode) {
  const m = String(mode || "override").toLowerCase();
  if (m === "suppress") return { label: "屏蔽 suppress", tagCls: "red" };
  if (m === "append") return { label: "追加 append", tagCls: "accent" };
  if (m === "add") return { label: "新增 add", tagCls: "green" };
  return { label: "覆写 override", tagCls: "gold" };
}

function renderWorldlineDiffCardsHtml(sess) {
  const diffs = Array.isArray(sess && sess.pending_worldline_diffs) ? sess.pending_worldline_diffs : [];
  if (!diffs.length) {
    if (WORLDLINE_EDITING_DIFF_ID !== null) WORLDLINE_EDITING_DIFF_ID = null;
    return "";
  }
  ensureWorldlineStageStyles();
  if (
    WORLDLINE_EDITING_DIFF_ID !== null &&
    !diffs.some((d) => String((d && (d.diff_id || d.id)) || "") === String(WORLDLINE_EDITING_DIFF_ID))
  ) {
    WORLDLINE_EDITING_DIFF_ID = null;
  }

  const cardsHtml = WORLDLINE_DIFFS_COLLAPSED
    ? ""
    : `<div class="wl-diff-deck-body">
        ${diffs.map((d) => {
          const diffId = String((d && (d.diff_id || d.id)) || "");
          const mode = String((d && d.mode) || "override").toLowerCase();
          const mm = _worldlineModeMeta(mode);
          const title = String((d && (d.title || d.comment)) || "未命名变动");
          const content = String((d && d.content) || "");
          const baseTitle = String((d && (d.base_title || d.target_base_uid)) || "原著设定");
          const baseExcerpt = String((d && d.base_excerpt) || "");
          const sourceFloor = (d && d.source_floor != null) ? d.source_floor : ((d && d.floor != null) ? d.floor : null);
          const keysArr = Array.isArray(d && d.keys)
            ? d.keys
            : (typeof (d && d.keys) === "string" && d.keys ? d.keys.split(/[,，]/).map((s) => s.trim()).filter(Boolean) : []);
          const keysStr = keysArr.join(", ");
          const targetBaseUid = String((d && d.target_base_uid) || "");
          const category = String((d && d.category) || "");
          const reason = String((d && d.reason) || "");
          const isEditing = WORLDLINE_EDITING_DIFF_ID !== null && String(WORLDLINE_EDITING_DIFF_ID) === diffId;
          const isBusy = WORLDLINE_DIFF_BUSY_ID !== null && String(WORLDLINE_DIFF_BUSY_ID) === diffId;

          return `
            <div class="wl-diff-card" data-wl-diff-card="${esc(diffId)}">
              <div class="wl-diff-meta">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <span class="tag ${esc(mm.tagCls)}">${esc(mm.label)}</span>
                  <strong style="font-size:13px;">${esc(title)}</strong>
                  ${category ? `<span class="tag">${esc(category)}</span>` : ""}
                  ${keysArr.length ? `<span class="tag accent">🔑 ${esc(keysArr.join(" · "))}</span>` : ""}
                </div>
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  ${sourceFloor != null ? `<span class="tag">来源 F${esc(sourceFloor)}</span>` : ""}
                  ${targetBaseUid ? `<span class="tag" title="关联原著基础词条 UID">UID:${esc(targetBaseUid)}</span>` : ""}
                </div>
              </div>
              ${reason ? `<div style="font-size:11.5px;color:var(--text-muted);">变动依据：${esc(reason)}</div>` : ""}
              <div class="wl-diff-compare">
                <div class="wl-diff-col">
                  <div class="wl-diff-col-label">📖 原著设定 · <span>${esc(baseTitle)}</span></div>
                  <div class="wl-diff-text">${baseExcerpt ? esc(baseExcerpt) : `<span style="color:var(--text-muted);">（${mode === "add" ? "原著无此条目，将作为分支新设定注入" : "暂无原著对照摘录"}）</span>`}</div>
                </div>
                <div class="wl-diff-col" style="border-color:var(--border-strong);">
                  <div class="wl-diff-col-label">🌌 建议变更为 · <span class="tag ${esc(mm.tagCls)}" style="padding:0 6px;font-size:10.5px;">${esc(mm.label)}</span></div>
                  <div class="wl-diff-text">${content ? esc(content) : `<span style="color:var(--text-muted);">（${mode === "suppress" ? "屏蔽该原著词条，不在当前分支注入" : "无正文内容"}）</span>`}</div>
                </div>
              </div>
              ${isEditing ? `
                <div class="wl-diff-edit-box" data-wl-edit-panel="${esc(diffId)}">
                  <div class="wl-diff-edit-grid">
                    <div>
                      <label>覆写模式 (mode)</label>
                      <select data-wl-edit-field="mode">
                        <option value="override" ${mode === "override" ? "selected" : ""}>覆写 override</option>
                        <option value="suppress" ${mode === "suppress" ? "selected" : ""}>屏蔽 suppress</option>
                        <option value="append" ${mode === "append" ? "selected" : ""}>追加 append</option>
                        <option value="add" ${mode === "add" ? "selected" : ""}>新增 add</option>
                      </select>
                    </div>
                    <div>
                      <label>条目标题 (title)</label>
                      <input type="text" data-wl-edit-field="title" value="${esc(title)}" />
                    </div>
                    <div>
                      <label>触发关键词 (keys，逗号分隔)</label>
                      <input type="text" data-wl-edit-field="keys" value="${esc(keysStr)}" />
                    </div>
                    <div>
                      <label>原著词条 UID (target_base_uid)</label>
                      <input type="text" data-wl-edit-field="target_base_uid" value="${esc(targetBaseUid)}" />
                    </div>
                    <div>
                      <label>分类 (category)</label>
                      <input type="text" data-wl-edit-field="category" value="${esc(category)}" />
                    </div>
                  </div>
                  <div>
                    <label>设定正文 (content)</label>
                    <textarea rows="4" data-wl-edit-field="content">${esc(content)}</textarea>
                  </div>
                  <div class="wl-diff-actions">
                    <button type="button" class="btn sm" data-wl-stage-action="cancel-edit-diff" ${isBusy ? "disabled" : ""}>取消</button>
                    <button type="button" class="btn sm primary" data-wl-stage-action="confirm-edit-diff" data-diff-id="${esc(diffId)}" ${isBusy ? "disabled" : ""}>${isBusy ? "提交中..." : "✅ 确认微调并采纳"}</button>
                  </div>
                </div>
              ` : `
                <div class="wl-diff-actions">
                  <button type="button" class="btn sm primary" data-wl-stage-action="accept-diff" data-diff-id="${esc(diffId)}" ${isBusy ? "disabled" : ""}>${isBusy ? "处理中..." : "✅ 采纳"}</button>
                  <button type="button" class="btn sm" data-wl-stage-action="start-edit-diff" data-diff-id="${esc(diffId)}" ${isBusy ? "disabled" : ""}>✏️ 微调后采纳</button>
                  <button type="button" class="btn sm" data-wl-stage-action="ignore-diff" data-diff-id="${esc(diffId)}" ${isBusy ? "disabled" : ""}>🙈 忽略</button>
                </div>
              `}
            </div>
          `;
        }).join("")}
      </div>`;

  return `
    <section class="wl-diff-deck" aria-label="世界线变动审核">
      <div class="wl-diff-deck-head">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <strong style="font-size:13.5px;">🌌 世界线变动建议（${diffs.length} 条待审核）</strong>
          <span style="font-size:11.5px;color:var(--text-muted);">仅作用于当前分支「${esc(sess.active_branch || "main")}」，不修改原著模板</span>
        </div>
        <div style="display:flex;align-items:center;gap:6px;">
          <button type="button" class="btn sm" data-wl-stage-action="open-worldline-panel">🌌 管理覆写 ↗</button>
          <button type="button" class="btn sm" data-wl-stage-action="toggle-collapse">${WORLDLINE_DIFFS_COLLAPSED ? "展开 ▾" : "收起 ▴"}</button>
        </div>
      </div>
      ${cardsHtml}
    </section>
  `;
}

async function resolveWorldlineDiff(diffId, action, edits = null) {
  const sess = DATA && DATA.active_session;
  if (!sess || !diffId) return;
  WORLDLINE_DIFF_BUSY_ID = diffId;
  renderStage({ preserveScroll: true });
  try {
    const payload = {
      session_id: sess.id,
      branch_id: sess.active_branch || "main",
      diff_id: diffId,
      action,
    };
    if (edits && typeof edits === "object") payload.edits = edits;
    await api("/api/worldline/diff/resolve", payload);
    WORLDLINE_EDITING_DIFF_ID = null;
    WORLDLINE_DIFF_BUSY_ID = null;
    if (action === "accept") toast("✅ 已采纳世界线变动并写入当前分支覆写");
    else if (action === "edit_accept") toast("✅ 已微调并采纳该世界线变动");
    else toast("🙈 已忽略该世界线变动建议");
    await refresh(true);
  } catch (err) {
    WORLDLINE_DIFF_BUSY_ID = null;
    renderStage({ preserveScroll: true });
    toast("处理世界线变动失败：" + (err.message || err));
  }
}

function openWorldlineManagerPanel(tab = "entries") {
  if (window.LoreManagerUI && typeof window.LoreManagerUI.openWorldlineSection === "function") {
    window.LoreManagerUI.openWorldlineSection(tab);
  }
  switchTab("lorebooks");
}

async function triggerWorldlineProposeFromInspector() {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  try {
    const res = await api("/api/worldline/propose", {
      session_id: sess.id,
      branch_id: sess.active_branch || "main",
    });
    const added = Number((res && res.added) || 0);
    const total = Array.isArray(res && res.pending_diffs) ? res.pending_diffs.length : 0;
    if (added > 0) toast(`🌌 检测到 ${added} 条新的世界线变动建议（共 ${total} 条待审核）`);
    else toast(total > 0 ? `🌌 暂无新增冲突（当前有 ${total} 条待审核）` : "🌌 暂未检测到新的世界线冲突");
    await refresh(true);
  } catch (err) {
    toast("世界线检测失败：" + (err.message || err));
  }
}

function _bindWorldlineStageEvents(body) {
  if (!body || body._wlStageBound) return;
  body._wlStageBound = true;
  body.addEventListener("click", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest("[data-wl-stage-action]") : null;
    if (!btn || !body.contains(btn)) return;
    const act = btn.getAttribute("data-wl-stage-action") || "";
    const diffId = btn.getAttribute("data-diff-id") || "";
    if (act === "toggle-collapse") {
      WORLDLINE_DIFFS_COLLAPSED = !WORLDLINE_DIFFS_COLLAPSED;
      renderStage({ preserveScroll: true });
    } else if (act === "open-worldline-panel") {
      openWorldlineManagerPanel("entries");
    } else if (act === "accept-diff") {
      resolveWorldlineDiff(diffId, "accept");
    } else if (act === "ignore-diff") {
      resolveWorldlineDiff(diffId, "ignore");
    } else if (act === "start-edit-diff") {
      WORLDLINE_EDITING_DIFF_ID = diffId;
      renderStage({ preserveScroll: true });
    } else if (act === "cancel-edit-diff") {
      WORLDLINE_EDITING_DIFF_ID = null;
      renderStage({ preserveScroll: true });
    } else if (act === "confirm-edit-diff") {
      const card = btn.closest("[data-wl-diff-card]");
      const panel = card ? card.querySelector("[data-wl-edit-panel]") : null;
      if (!panel) return;
      const getVal = (field) => {
        const el = panel.querySelector(`[data-wl-edit-field="${field}"]`);
        return el ? el.value : "";
      };
      const keys = String(getVal("keys") || "")
        .replace(/[，；;]/g, ",")
        .split(/[,\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const edits = {
        mode: getVal("mode") || "override",
        title: getVal("title").trim() || "未命名变动",
        content: getVal("content"),
        keys,
        target_base_uid: getVal("target_base_uid").trim(),
        category: getVal("category").trim(),
      };
      resolveWorldlineDiff(diffId, "edit_accept", edits);
    }
  });
}

function _bindWorldlineInspectorEvents(ins) {
  if (!ins || ins._wlInspBound) return;
  ins._wlInspBound = true;
  ins.addEventListener("click", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest("[data-wl-insp-action]") : null;
    if (!btn || !ins.contains(btn)) return;
    const act = btn.getAttribute("data-wl-insp-action") || "";
    if (act === "open-panel") {
      openWorldlineManagerPanel("entries");
    } else if (act === "propose") {
      triggerWorldlineProposeFromInspector();
    }
  });
}

function renderStage(opts = {}) {
  if (ACTIVE_TAB !== "stage") return;
  const body = document.getElementById("viewBody");
  const prevTop = body ? body.scrollTop : 0;
  const sess = DATA.active_session;
  if (!sess) {
    if (typeof renderOnboardingStarterCard === "function") {
      body.innerHTML = renderOnboardingStarterCard();
      return;
    }
    body.innerHTML = `
      <div class="empty-state">
        <h2>还没有正在进行的剧场喔～</h2>
        <p style="margin-bottom:16px;">去「剧本库」选一部主线剧本，或去「角色卡库」挑一张角色卡（也可直接把 SillyTavern PNG/JSON 角色卡或 .epub/.docx/.txt 小说拖进左下角），一键开局！</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;justify-content:center;">
          <button class="btn primary" onclick="switchTab('scenarios')">📜 前往剧本库</button>
          <button class="btn" onclick="switchTab('characters')">🪪 前往角色卡库</button>
          <button class="btn" onclick="if(typeof startOnboardingTour==='function') startOnboardingTour({force:true})">❓ 查看新手引导</button>
        </div>
      </div>
    `;
    return;
  }

  if (typeof isVnStageMode === "function" && isVnStageMode() && typeof renderVnStage === "function") {
    body.classList.add("vn-mode-host");
    renderVnStage(body, sess);
    return;
  }
  body.classList.remove("vn-mode-host");

  const allMsgs = sess.messages || [];
  const winKey = `${sess.id}:${sess.active_branch}`;
  if (winKey !== STAGE_WINDOW_KEY) {
    STAGE_WINDOW_KEY = winKey;
    STAGE_SHOW_ALL_FLOORS = false;
  }
  const WINDOW_SIZE = 40;
  let lastArchivedIdx = -1;
  for (let i = 0; i < allMsgs.length; i++) {
    if (allMsgs[i] && allMsgs[i].archived_dossier_id) lastArchivedIdx = i;
  }
  const winHidden = allMsgs.length > WINDOW_SIZE + 5 ? (allMsgs.length - WINDOW_SIZE) : 0;
  const archHidden = lastArchivedIdx >= 0 ? (lastArchivedIdx + 1) : 0;
  const hiddenCount = !STAGE_SHOW_ALL_FLOORS ? Math.max(winHidden, archHidden) : 0;
  const msgs = hiddenCount > 0 ? allMsgs.slice(hiddenCount) : allMsgs;
  const floorCgByFloor = {};
  (Array.isArray(sess.floor_cgs) ? sess.floor_cgs : []).forEach((cg) => {
    if (!cg || !cg.url) return;
    const fk = String(cg.floor);
    if (!floorCgByFloor[fk]) floorCgByFloor[fk] = [];
    floorCgByFloor[fk].push(cg);
  });
  const dossiers = Array.isArray(sess.archived_dossiers) ? sess.archived_dossiers : [];
  const archivedCount = allMsgs.filter(m => Boolean(m.archived_dossier_id)).length;
  const dossierBtnHtml = allMsgs.length > 2
    ? `<button class="btn sm" title="将旧对话提炼进长期记忆以省 Token，不删除原记录" onclick="if(typeof archiveEarlyFloorsDossier==='function') archiveEarlyFloorsDossier()">🗜️ 压缩旧剧情${dossiers.length ? `（已压 ${dossiers.length} 卷）` : ""}</button>`
    : "";
  const canToggleExpand = allMsgs.length > WINDOW_SIZE + 5 || archivedCount > 0;
  const expandBar = hiddenCount > 0
    ? `<div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <button class="btn sm" onclick="STAGE_SHOW_ALL_FLOORS=true;renderStage({preserveScroll:true});">📜 展开更早的 ${hiddenCount} 楼剧情（共 ${allMsgs.length} 楼${archivedCount ? ` · 含 ${archivedCount} 楼已压缩` : ""}）</button>
        ${dossierBtnHtml}
      </div>`
    : ((STAGE_SHOW_ALL_FLOORS && canToggleExpand) || dossierBtnHtml
      ? `<div style="display:flex;justify-content:center;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
          ${STAGE_SHOW_ALL_FLOORS && canToggleExpand ? `<button class="btn sm" onclick="STAGE_SHOW_ALL_FLOORS=false;renderStage({preserveScroll:true});">🔼 折叠早期楼层${archivedCount ? `（隐藏已压缩的 ${archivedCount} 楼）` : `（仅显示最近 ${WINDOW_SIZE} 楼以提速）`}</button>` : ""}
          ${dossierBtnHtml}
        </div>`
      : "");
  body.innerHTML = `
    <div class="chat-feed">
      ${expandBar}
      ${msgs.map((m, idx) => {
        const isLast = idx === msgs.length - 1;
        const avatarHtml = m.role === "assistant"
          ? (sess.character_avatar
              ? `<img class="avatar" style="cursor:pointer;" title="点击更换或 AI 生成角色头像" onclick="openAvatarStudio('character','${escJs(sess.character_id)}','${escJs(sess.character_name)}','${escJs(sess.character_avatar)}')" src="${esc(sess.character_avatar)}" />`
              : `<div class="avatar" style="cursor:pointer;" title="点击上传或 AI 生成角色头像" onclick="openAvatarStudio('character','${escJs(sess.character_id)}','${escJs(sess.character_name)}','')">✦</div>`)
          : (sess.persona_avatar
              ? `<img class="avatar" style="cursor:pointer;" title="点击更换或 AI 生成主角头像" onclick="openAvatarStudio('persona','${escJs(sess.persona_id)}','${escJs(sess.persona_name)}','${escJs(sess.persona_avatar)}')" src="${esc(sess.persona_avatar)}" />`
              : `<div class="avatar" style="cursor:pointer;" title="点击上传或 AI 生成主角头像" onclick="openAvatarStudio('persona','${escJs(sess.persona_id)}','${escJs(sess.persona_name)}','')">👤</div>`);
        const apiOnNow = typeof isDirectPlayMode === "function" ? isDirectPlayMode() : (typeof isApiMode === "function" && isApiMode());
        const swipeCtrl = isLast && m.role === "assistant"
          ? `${m.swipe_count > 1
              ? `<button class="btn sm" onclick="selectSwipe(${(m.swipe_index - 1 + m.swipe_count) % m.swipe_count})">◀</button>
                 <span class="tag">${m.swipe_index + 1}/${m.swipe_count}</span>
                 <button class="btn sm" onclick="selectSwipe(${(m.swipe_index + 1) % m.swipe_count})">▶</button>`
              : ""}${apiOnNow && m.floor > 0 ? `<button class="btn sm" title="重新生成本楼（新增 Swipe 版本）" onclick="regenerateLastSwipeApi()">🔄 重生成</button>` : ""}`
          : "";
        const loreTags = (m.triggered_lore && m.triggered_lore.length)
          ? (() => {
              const allL = m.triggered_lore;
              const MAX_SHOW = 6;
              let innerHtml = "";
              if (allL.length <= MAX_SHOW) {
                innerHtml = `<div class="lore-tags">${allL.map(l => `<span class="tag accent">📖 ${esc(l)}</span>`).join("")}</div>`;
              } else {
                const vis = allL.slice(0, MAX_SHOW).map(l => `<span class="tag accent">📖 ${esc(l)}</span>`).join("");
                const hid = allL.slice(MAX_SHOW).map(l => `<span class="tag accent">📖 ${esc(l)}</span>`).join("");
                innerHtml = `<div class="lore-tags">${vis}<span class="lore-tags-extra" style="display:none;gap:4px;flex-wrap:wrap;">${hid}</span><button type="button" class="tag" style="cursor:pointer;" onclick="const ex=this.previousElementSibling;const open=ex.style.display!=='none';ex.style.display=open?'none':'inline-flex';this.textContent=open?'＋${allL.length - MAX_SHOW} 条已触发':'▲ 收起';">＋${allL.length - MAX_SHOW} 条已触发</button></div>`;
              }
              return `<div class="lore-tags-wrap"><button type="button" class="tag accent lore-summary-chip" onclick="this.parentElement.classList.toggle('mobile-expanded')">📖 已触发 ${allL.length} 条世界书 <span class="lore-caret">▾</span></button>${innerHtml}</div>`;
            })()
          : "";
        const u = m.usage && Number(m.usage.prompt_tokens || 0) > 0 ? m.usage : null;
        let usageFooterHtml = "";
        if (u && m.role === "assistant") {
          const pt = Number(u.prompt_tokens || 0);
          const ct = Number(u.cached_tokens || 0);
          const mt = Number(u.miss_tokens != null ? u.miss_tokens : Math.max(0, pt - ct));
          const ot = Number(u.completion_tokens || 0);
          const rt = Number(u.reasoning_tokens || 0);
          const pct = u.hit_rate != null ? Number(u.hit_rate) : Math.min(100, Math.round((ct / pt) * 100));
          const fmtNum = (n) => Number(n || 0).toLocaleString("en-US");
          const tip = `${u.model ? `模型：${u.model} · ` : ""}总输入 ${fmtNum(pt)}t ｜ 缓存命中 ${fmtNum(ct)}t（${pct}%） ｜ 未命中 ${fmtNum(mt)}t${ot > 0 ? ` ｜ 输出 ${fmtNum(ot)}t` : ""}${rt > 0 ? ` ｜ 思考 ${fmtNum(rt)}t` : ""}`;
          const cachePill = ct > 0
            ? `<span class="tag green" title="${esc(tip)}">⚡ 缓存命中 ${pct}% · 省 ${fmtNum(ct)}t</span>`
            : `<span class="tag" style="color:var(--text-muted);" title="${esc(tip)}">🧊 冷启动 · 写入缓存 ${fmtNum(pt)}t</span>`;
          const detailItems = [
            `<span title="${esc(tip)}">未命中 ${fmtNum(mt)}t</span>`,
            ot > 0 ? `<span>输出 ${fmtNum(ot)}t</span>` : "",
            rt > 0 ? `<span class="tag gold" style="font-size:10.5px;" title="本轮思考推理消耗的 Token">🧠 思考 ${fmtNum(rt)}t</span>` : "",
            u.model ? `<span class="tag" style="font-size:10.5px;opacity:0.85;">${esc(u.model)}</span>` : "",
          ].filter(Boolean).join(`<span style="opacity:0.4;">·</span>`);
          usageFooterHtml = `
            <div class="msg-usage-bar" title="${esc(tip)}">
              <div class="msg-usage-group">${cachePill}</div>
              <div class="msg-usage-group">${detailItems}</div>
            </div>
          `;
        }
        const chk = m.check_result;
        const checkBadge = chk
          ? `<span class="tag ${esc(chk.color || "gold")}" title="${esc(chk.guidance || "")}">🎲 ${esc(chk.emoji || "")}${esc(chk.label)} (${chk.total}/${chk.difficulty} · ${esc(chk.stat_name)})</span>`
          : "";
        const summaryBadge = m.summary_only
          ? (m.recovered_prose
              ? `<span class="tag green" title="已自动从本地 Antigravity 对话记录同步完整正文（0 额外 Token）">✨ 已同步正文</span>`
              : (isLast && !apiOnNow
                  ? `<span class="tag" title="反重力正文输出完成后约 2 秒内自动同步，无需手动刷新">⏳ 同步正文中…</span>`
                  : `<span class="tag" title="极速爽玩模式速记（完整长文在 Antigravity 对话框内）">⚡ 极速速记</span>`))
          : "";
        const npcBadges = (m.discovered_npcs && m.discovered_npcs.length)
          ? m.discovered_npcs.map(n => `<span class="tag green">✨ 新收录角色：${esc(n)}</span>`).join("")
          : "";
        const rmNpcBadges = (m.removed_npcs && m.removed_npcs.length)
          ? m.removed_npcs.map(n => `<span class="tag" style="color:var(--red);border-color:rgba(242,109,125,0.45);">🕯️ 已退场移出：${esc(n)}</span>`).join("")
          : "";
        const compBadges = (m.promoted_companions && m.promoted_companions.length)
          ? m.promoted_companions.map(n => `<span class="tag" style="background:rgba(242,109,157,0.18);color:var(--pink);border-color:rgba(242,109,157,0.45);">💞 结为伙伴：${esc(n)}</span>`).join("")
          : "";
        const marryBadges = (m.married_partners && m.married_partners.length)
          ? m.married_partners.map(n => `<span class="tag gold">💍 缔结誓约：${esc(n)}</span>`).join("")
          : "";
        const childBadges = (m.born_children && m.born_children.length)
          ? m.born_children.map(n => `<span class="tag green">👶 喜迎子嗣：${esc(n)}</span>`).join("")
          : "";
        const affBadges = (m.affection_changes && m.affection_changes.length)
          ? m.affection_changes.map(ac => `<span class="tag" style="${ac.delta >= 0 ? "color:var(--pink);border-color:rgba(242,109,157,0.4);" : "color:var(--red);border-color:rgba(242,109,125,0.4);"}">${ac.delta >= 0 ? "💖" : "💔"} ${esc(ac.name)} ${ac.delta >= 0 ? "+" : ""}${ac.delta} (${ac.affection})</span>`).join("")
          : "";
        const inlineChoices = (isLast && m.role === "assistant" && EDITING_FLOOR !== m.floor && !(typeof API_STREAMING !== "undefined" && API_STREAMING))
          ? (sess.latest_choices || [])
          : [];
        const inlineChoicesHtml = inlineChoices.length
          ? `<div class="msg-choices">
               <div class="msg-choices-head">⚡ 行动选项（${apiOnNow ? "点击直接推进" : "点击复制到反重力"}）</div>
               <div class="choice-row">
                 ${inlineChoices.map((ch, cidx) => `<button class="choice-chip" onclick="${apiOnNow ? `sendApiChoice(${cidx})` : `copyChoiceAction(${cidx})`}">⚡ ${esc(String(ch).replace(/\*\*|__/g, "").trim())}</button>`).join("")}
               </div>
             </div>`
          : "";
        const eventBadgesStr = [npcBadges, rmNpcBadges, compBadges, marryBadges, childBadges, affBadges, checkBadge].filter(Boolean).join("");
        const floorCgs = floorCgByFloor[String(m.floor)] || [];
        let floorCgHtml = "";
        if (floorCgs.length) {
          const selIdx = Math.max(0, Math.min(floorCgs.length - 1, Number((window._FLOOR_CG_SELECTED || {})[String(m.floor)] || 0)));
          const curCg = floorCgs[selIdx] || floorCgs[0];
          const cgIdEsc = escJs(String(curCg.id || ""));
          const cgFnEsc = escJs(String(curCg.filename || ""));
          const thumbsHtml = floorCgs.length > 1
            ? `<div class="floor-cg-thumbs">${floorCgs.map((item, ti) => `
                <button type="button" class="floor-cg-thumb-btn ${ti === selIdx ? "active" : ""}" title="切换本楼第 ${ti + 1} 张 CG" onclick="switchFloorCgThumb(${Number(m.floor)}, ${ti})">
                  <img src="${esc(item.url)}" alt="CG #${ti + 1}" loading="lazy" />
                  <span>#${ti + 1}</span>
                </button>
              `).join("")}</div>`
            : "";
          floorCgHtml = `
            <div class="floor-cg-block" data-floor-cg="${Number(m.floor)}">
              <div class="floor-cg-frame" onclick="openFloorCgLightbox('${cgIdEsc}')">
                <img class="floor-cg-img" src="${esc(curCg.url)}" alt="F${m.floor} 剧情 CG" loading="lazy" />
                <span class="floor-cg-badge">🖼️ F${m.floor} 剧情 CG${floorCgs.length > 1 ? ` · ${selIdx + 1}/${floorCgs.length}` : ""}</span>
                <div class="floor-cg-overlay-hint">点击放大查看</div>
              </div>
              <div class="floor-cg-bar">
                <span class="floor-cg-caption" title="${esc(curCg.prompt || "")}">${esc(curCg.prompt ? curCg.prompt.slice(0, 72) : "16:9 剧情插图")}${curCg.seed ? ` · Seed ${esc(curCg.seed)}` : ""}</span>
                <div class="floor-cg-actions">
                  <button type="button" class="btn sm" onclick="openFloorCgLightbox('${cgIdEsc}')">🔍 放大</button>
                  <button type="button" class="btn sm" onclick="triggerFloorCgFromStage(${Number(m.floor)}, { redrawFromId: '${cgIdEsc}' })">🎨 重绘</button>
                  <button type="button" class="btn sm danger" onclick="deleteFloorCg('${cgIdEsc}', '${cgFnEsc}')">🗑️ 删除</button>
                </div>
              </div>
              ${thumbsHtml}
            </div>
          `;
        }
        let extractStatusHtml = "";
        if (m.role === "assistant") {
          const extSt = String(m.extract_status || "");
          if (extSt === "pending") {
            extractStatusHtml = `<div class="msg-extract-status" style="margin-top:6px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><span class="tag accent" style="font-size:11.5px;opacity:0.9;">📋 场记后台提取中…</span></div>`;
          } else if (extSt === "failed") {
            const nodeId = String(m.id || m.node_id || "");
            const errTip = m.extract_error ? `失败原因：${m.extract_error}` : "后台状态提取失败，点击手动补提取";
            extractStatusHtml = `<div class="msg-extract-status" style="margin-top:6px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><button type="button" class="btn sm" data-node-id="${esc(nodeId)}" title="${esc(errTip)}" style="font-size:11.5px;padding:2px 8px;border-color:rgba(242,109,125,0.45);color:var(--red);" onclick="if(typeof retryTurnExtraction==='function')retryTurnExtraction(this.getAttribute('data-node-id'))">🔄 手动补提取状态</button>${m.extract_error ? `<span style="font-size:11px;color:var(--text-muted);">${esc(String(m.extract_error).slice(0, 80))}</span>` : ""}</div>`;
          }
        }
        return `
          <article class="msg-card ${m.role}">
            <div class="msg-head">
              <div class="msg-speaker">
                ${avatarHtml}
                <span class="msg-speaker-name" title="${esc(m.speaker)}">${esc(m.speaker)}</span>
                <span class="tag" style="flex-shrink:0;white-space:nowrap;">F${m.floor}</span>
                ${m.archived_dossier_id ? `<span class="tag" style="flex-shrink:0;white-space:nowrap;font-size:10.5px;opacity:0.75;" title="已压缩进长期记忆（${esc(String(m.archived_dossier_id))}），不再重复发给 AI">已压缩</span>` : ""}
                ${summaryBadge}
              </div>
              <div class="msg-actions">
                ${swipeCtrl}
                ${m.role === "assistant" && window.ExtCenterUI && typeof window.ExtCenterUI.isImageEnabled === "function" && window.ExtCenterUI.isImageEnabled() ? `<button class="btn sm" title="使用外部图像引擎为本楼绘制 16:9 剧情 CG" onclick="triggerFloorCgFromStage(${Number(m.floor)})">🖼️ CG</button>` : ""}
                ${m.role === "assistant" && typeof speakFloor === "function" ? `<button class="btn sm ${typeof TTS_SPEAKING_FLOOR !== "undefined" && TTS_SPEAKING_FLOOR === m.floor ? "primary" : ""}" data-tts-floor="${m.floor}" title="分句朗读本楼剧情（优先 Edge 高清语音，手机端可用）" onclick="speakFloor(${m.floor})">${typeof TTS_SPEAKING_FLOOR !== "undefined" && TTS_SPEAKING_FLOOR === m.floor ? "⏹ 停止" : "🔊 朗读"}</button>` : ""}
                <button class="btn sm" onclick="startEditFloor(${m.floor})">✏️ 编辑</button>
                <button class="btn sm" onclick="forkFromFloor(${m.floor})">🌿 分支</button>
                <button class="btn sm" onclick="rewindToFloor(${m.floor})">⏪ 回溯</button>
              </div>
            </div>
            ${eventBadgesStr ? `<div class="msg-meta-badges">${eventBadgesStr}</div>` : ""}
            ${EDITING_FLOOR === m.floor
              ? `<div style="display:flex;flex-direction:column;gap:8px;">
                   <textarea id="editBox_${m.floor}" rows="5" style="width:100%;line-height:1.65;">${esc(m.content)}</textarea>
                   <div style="display:flex;justify-content:flex-end;gap:6px;">
                     <button class="btn sm" onclick="cancelEditFloor()">取消</button>
                     <button class="btn sm primary" onclick="saveEditFloor(${m.floor})">保存修改</button>
                   </div>
                 </div>`
              : `<div class="msg-body">${
                  (!String(m.content || "").trim() && m.role === "assistant" && m.summary_only && !apiOnNow)
                    ? `<span class="meta-text">（反重力正在输出本幕正文，完成后自动无损同步…）</span>`
                    : (!String(m.content || "").trim() && m.role === "assistant"
                        ? `<span class="meta-text">（该楼层正文为空，可能是此前模型安全拦截或输出中断导致，可点击「✏️ 编辑」补录或「⏪ 回溯」重新生成）</span>`
                        : (m.role === "assistant" && typeof renderRichProse === "function" ? renderRichProse(m.content) : esc(m.content)))
                }</div>`}
            ${m.act_clear && typeof renderActClearBanner === "function" ? renderActClearBanner(m.act_clear) : ""}
            ${floorCgHtml}
            ${inlineChoicesHtml}
            ${loreTags}
            ${extractStatusHtml}
            ${usageFooterHtml}
          </article>
        `;
      }).join("")}
      ${typeof renderStreamingBubblesHtml === "function" ? renderStreamingBubblesHtml(sess) : ""}
      ${renderWorldlineDiffCardsHtml(sess)}
    </div>
  `;
  _bindWorldlineStageEvents(body);
  if (opts.preserveScroll && body) {
    body.scrollTop = prevTop;
  }
}

function renderActionDock() {
  const dock = document.getElementById("actionDock");
  if (!dock) return;
  const sess = DATA && DATA.active_session;
  if (ACTIVE_TAB !== "stage" || !sess || (typeof isVnStageMode === "function" && isVnStageMode())) {
    dock.style.display = "none";
    const dBar = document.getElementById("dockCollapseBar");
    if (dBar) dBar.style.display = "none";
    if (window.MascotPetUI && typeof window.MascotPetUI.relayout === "function") window.MascotPetUI.relayout();
    return;
  }
  dock.style.display = "flex";
  const dBar = document.getElementById("dockCollapseBar");
  if (dBar) dBar.style.display = "flex";
  if (typeof isApiMode === "function" && isApiMode() && typeof renderApiActionDock === "function") {
    renderApiActionDock(dock, sess);
  } else if (typeof isAgyDirectActive === "function" && isAgyDirectActive() && typeof renderAgyDirectDock === "function") {
    renderAgyDirectDock(dock, sess);
  } else {
    const diceOn = Boolean(sess.dice_enabled);
    const agyReady = Boolean(DATA && DATA.agy_cli && DATA.agy_cli.ready);
    const curInp = document.getElementById("freeActionInput");
    const sameSess = curInp && curInp.getAttribute("data-draft-sid") === String(sess.id || "");
    const prevDraft = sameSess
      ? (curInp.value || "")
      : (window._agyDraft ? window._agyDraft.load(sess.id) : "");

    dock.innerHTML = `
      <div class="dice-row">
        <input id="freeActionInput" data-draft-sid="${esc(sess.id || "")}" type="text" style="flex:1;min-width:180px;" placeholder="输入自由台词或行动（回车复制发往反重力；选项已内嵌在最新剧情末尾）..." value="${esc(prevDraft)}" oninput="if(window._agyDraft)window._agyDraft.save(this.getAttribute('data-draft-sid'),this.value)" onkeydown="if(event.key==='Enter'&&!event.isComposing&&event.keyCode!==229)copyCustomAction()" />
        <button class="btn sm primary" onclick="copyCustomAction()">📋 复制发往反重力</button>
        ${agyReady ? `<button class="btn sm" title="检测到本机已登录官方 agy CLI，点击切回网页端直连发消息模式" onclick="window.AgyCliUI && window.AgyCliUI.setDirectMode(true)">🌌 切直连</button>` : ""}
        ${diceOn ? `<span class="tag accent">🎲 后台掷骰:开</span>` : ""}
      </div>
    `;
  }
  if (window.LayoutUI && typeof window.LayoutUI.syncDockUi === "function") {
    window.LayoutUI.syncDockUi();
  }
  if (window.MascotPetUI && typeof window.MascotPetUI.relayout === "function") {
    window.MascotPetUI.relayout();
  }
}

async function toggleDiceMode(enabled) {
  await api("/api/session/dice", { enabled: Boolean(enabled) });
  toast(enabled ? "🎲 已开启后台掷骰模式（高风险/不确定行动将由后台自动投 d100 并公示）" : "🎲 已关闭后台掷骰模式（纯叙事推进）");
  await refresh(true);
}

async function _copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
}

async function copyChoiceAction(idx) {
  const ch = (DATA.active_session?.latest_choices || [])[idx];
  if (!ch) return;
  await _copyText(ch);
  toast("已复制选项！切回 Antigravity 聊天框按 Ctrl+V 回车即可推进下一楼～");
}

async function copyCustomAction() {
  const raw = document.getElementById("freeActionInput")?.value.trim();
  if (!raw) return toast("请先输入你的行动或台词，或者点击上方选项");
  await _copyText(raw);
  const inp = document.getElementById("freeActionInput");
  if (inp) {
    const sid = inp.getAttribute("data-draft-sid") || (DATA?.active_session?.id || "");
    inp.value = "";
    if (window._agyDraft) window._agyDraft.clear(sid);
  }
  toast("已复制行动指令！切回 Antigravity 聊天框按 Ctrl+V 回车即可推进下一楼～");
}

function renderWorldTree() {
  const body = document.getElementById("viewBody");
  const sess = DATA.active_session;
  if (!sess || !(sess.tree_nodes || []).length) {
    body.innerHTML = `
      <div class="empty-state">
        <h2>世界树尚未发芽 🌱</h2>
        <p style="margin-bottom:16px;">先挑一部内置剧本或角色卡开启故事，世界树就会记录你的每一次选择、回溯与分叉！</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;justify-content:center;">
          <button class="btn primary" onclick="switchTab('scenarios')">📜 前往剧本库开局</button>
          <button class="btn" onclick="switchTab('characters')">🪪 前往角色卡库</button>
        </div>
      </div>
    `;
    return;
  }

  const nodes = sess.tree_nodes;
  const byId = Object.fromEntries(nodes.map(n => [n.id, n]));
  const childrenMap = {};
  nodes.forEach(n => {
    if (n.parent && byId[n.parent]) {
      (childrenMap[n.parent] = childrenMap[n.parent] || []).push(n.id);
    }
  });
  const roots = nodes.filter(n => !n.parent || !byId[n.parent]).map(n => n.id);

  // Simple clean Reingold-style leaf-order tree layout (top-to-bottom)
  const NODE_W = 196;
  const NODE_H = 64;
  const GAP_X = 28;
  const GAP_Y = 44;
  let nextLeafX = 0;
  const pos = {};

  function clipVisual(str, maxUnits) {
    const s = String(str || "");
    let units = 0;
    let out = "";
    for (const ch of s) {
      const w = ch.charCodeAt(0) > 255 ? 2 : 1;
      if (units + w > maxUnits) return out + "…";
      out += ch;
      units += w;
    }
    return out;
  }

  function layout(nid, depth) {
    const kids = childrenMap[nid] || [];
    if (!kids.length) {
      pos[nid] = { x: nextLeafX * (NODE_W + GAP_X), y: depth * (NODE_H + GAP_Y) };
      nextLeafX += 1;
    } else {
      kids.forEach(k => layout(k, depth + 1));
      const xs = kids.map(k => pos[k].x);
      pos[nid] = { x: (Math.min(...xs) + Math.max(...xs)) / 2, y: depth * (NODE_H + GAP_Y) };
    }
  }
  roots.forEach(r => layout(r, 0));

  const allPos = Object.values(pos);
  const svgW = Math.max(540, Math.max(...allPos.map(p => p.x)) + NODE_W + 60);
  const svgH = Math.max(360, Math.max(...allPos.map(p => p.y)) + NODE_H + 70);
  const PAD_X = 30;
  const PAD_Y = 26;

  // Read computed theme colors so World Tree SVG adapts cleanly to dark & light themes
  const _cs = getComputedStyle(document.documentElement);
  const _tAccent = (_cs.getPropertyValue("--accent") || "#9b87f5").trim();
  const _tAccentSoft = (_cs.getPropertyValue("--accent-soft") || "rgba(155,135,245,0.22)").trim();
  const _tGold = (_cs.getPropertyValue("--gold") || "#eab96d").trim();
  const _tGreen = (_cs.getPropertyValue("--green") || "#5ad29d").trim();
  const _tText = (_cs.getPropertyValue("--text") || "#ececf6").trim();
  const _tMuted = (_cs.getPropertyValue("--text-muted") || "#989cb8").trim();
  const _tCard = (_cs.getPropertyValue("--bg-elev") || "#181c30").trim();
  const _tUser = (_cs.getPropertyValue("--bg-hover") || "#2a2e4e").trim();
  const _tBorder = (_cs.getPropertyValue("--border-strong") || "rgba(154,146,224,0.28)").trim();

  // Build SVG edges
  const edgesSvg = nodes.filter(n => n.parent && pos[n.parent] && pos[n.id]).map(n => {
    const p1 = pos[n.parent];
    const p2 = pos[n.id];
    const x1 = p1.x + PAD_X + NODE_W / 2;
    const y1 = p1.y + PAD_Y + NODE_H;
    const x2 = p2.x + PAD_X + NODE_W / 2;
    const y2 = p2.y + PAD_Y;
    const cy = (y1 + y2) / 2;
    const active = n.on_active_path && byId[n.parent]?.on_active_path;
    return `<path d="M ${x1} ${y1} C ${x1} ${cy}, ${x2} ${cy}, ${x2} ${y2}" fill="none" stroke="${active ? _tAccent : _tBorder}" stroke-width="${active ? 2.6 : 1.5}" />`;
  }).join("");

  if (!SELECTED_TREE_NODE || !byId[SELECTED_TREE_NODE]) {
    SELECTED_TREE_NODE = (nodes.find(n => n.is_head) || nodes[0]).id;
  }

  // Build SVG nodes with clipPath & visual-width truncation to prevent any text overflow
  const clipDefs = [];
  const nodesSvg = nodes.map((n, idx) => {
    const p = pos[n.id];
    if (!p) return "";
    const x = p.x + PAD_X;
    const y = p.y + PAD_Y;
    const isSel = n.id === SELECTED_TREE_NODE;
    const fill = n.is_head ? _tAccentSoft : (n.role === "user" ? _tUser : _tCard);
    const stroke = isSel ? _tGold : (n.on_active_path ? _tAccent : _tBorder);
    const chk = n.check_result ? ` ${n.check_result.emoji}` : "";
    const rawBranch = (n.branch_heads || []).length ? `🌿${n.branch_heads.join(",")}` : "";
    const bLabel = rawBranch ? clipVisual(rawBranch, 11) : "";
    const headerMaxUnits = bLabel ? 16 : 26;
    const headerFull = `F${n.floor} · ${n.speaker || ""}${chk}`;
    const headerShort = clipVisual(headerFull, headerMaxUnits);
    const titleFull = n.title || `F${n.floor}`;
    const titleShort = clipVisual(titleFull, 28);
    const clipId = `tnode-clip-${idx}`;
    clipDefs.push(`<clipPath id="${clipId}"><rect x="${x + 6}" y="${y + 4}" width="${NODE_W - 12}" height="${NODE_H - 8}" rx="6" /></clipPath>`);
    const tooltip = `${headerFull}\n${titleFull}${rawBranch ? `\n${rawBranch}` : ""}`;
    return `
      <g class="tree-node" onclick="selectTreeNode('${escJs(n.id)}')">
        <title>${esc(tooltip)}</title>
        <rect x="${x}" y="${y}" width="${NODE_W}" height="${NODE_H}" rx="11" fill="${fill}" stroke="${stroke}" stroke-width="${isSel ? 2.4 : 1.3}" />
        <g clip-path="url(#${clipId})">
          <text x="${x + 10}" y="${y + 23}" fill="${_tText}" font-size="11.5" font-weight="700">${esc(headerShort)}</text>
          <text x="${x + 10}" y="${y + 45}" fill="${_tMuted}" font-size="11">${esc(titleShort)}</text>
          ${bLabel ? `<text x="${x + NODE_W - 10}" y="${y + 22}" text-anchor="end" fill="${_tGreen}" font-size="10">${esc(bLabel)}</text>` : ""}
        </g>
      </g>
    `;
  }).join("");

  const sel = byId[SELECTED_TREE_NODE];
  const selCheck = sel.check_result
    ? `<div class="dice-banner">🎲 ${esc(sel.check_result.emoji)} ${esc(sel.check_result.label)} (${sel.check_result.total}/${sel.check_result.difficulty})</div>`
    : "";

  body.innerHTML = `
    <div class="tree-layout">
      <div class="tree-canvas-wrap">
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;">
          🌳 共 <strong>${nodes.length}</strong> 个世界线节点 · <strong>${Object.keys(sess.branches || {}).length}</strong> 条时间分支（紫色发光路径为当前激活世界线）
        </div>
        <svg width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}">
          <defs>${clipDefs.join("")}</defs>
          ${edgesSvg}
          ${nodesSvg}
        </svg>
      </div>
      <div class="tree-detail">
        <div>
          <div style="font-size:15px;font-weight:700;overflow-wrap:anywhere;word-break:break-word;">F${sel.floor} · ${esc(sel.speaker)}</div>
          <div style="font-size:11.5px;color:var(--text-muted);overflow-wrap:anywhere;">节点 ID: ${esc(sel.id)} · 好感 ${sel.affection}/100</div>
        </div>
        ${selCheck}
        ${sel.location ? `<div class="tag">📍 ${esc(sel.location)}</div>` : ""}
        <div class="tree-snippet">${esc(sel.snippet)}</div>
        <div style="display:flex;flex-direction:column;gap:7px;margin-top:auto;">
          <button class="btn primary" onclick="jumpTreeNode('${escJs(sel.id)}')">⚡ 跳跃到此节点继续游玩</button>
          <button class="btn" onclick="forkTreeNode('${escJs(sel.id)}', ${Number(sel.floor)})">🌿 从此节点分叉新世界线</button>
          ${sel.parent ? `<button class="btn danger" onclick="deleteTreeNodeItem('${escJs(sel.id)}', ${Number(sel.floor)})">🗑️ 删除此节点及后续分支</button>` : ""}
        </div>
      </div>
    </div>
  `;
  if (window.WorldTreeUI && typeof window.WorldTreeUI.enhanceMountedTree === "function") {
    window.WorldTreeUI.enhanceMountedTree();
  }
}

function selectTreeNode(nid) {
  const snap = captureScrollState();
  SELECTED_TREE_NODE = nid;
  renderWorldTree();
  restoreScrollState(snap);
}

async function jumpTreeNode(nid) {
  if (_guardStreamingSwitch()) return;
  const sess = DATA && DATA.active_session;
  const node = (sess && Array.isArray(sess.tree_nodes)) ? sess.tree_nodes.find(n => n.id === nid) : null;
  const flLabel = node ? `F${node.floor}` : nid;
  if (!window.confirm(`确定回溯 / 跳转到世界树节点 ${flLabel} 吗？\n时间线之后的未来事实会自动隔离，剧情摘要也会同步回退以防串线。`)) {
    return;
  }
  const res = await api("/api/session/jump", { node_id: nid });
  if (res && res.switched_branch && res.branch) {
    toast(`🌿 已跨分支切换至「${res.branch}」（${flLabel}）！`);
  } else {
    toast(`已跳转到世界树节点 ${flLabel}${res && res.branch ? `（分支：${res.branch}）` : ""}！`);
  }
  switchTab("stage");
  await refresh(true);
}

async function forkTreeNode(nid, floor) {
  if (_guardStreamingSwitch()) return;
  const name = prompt(`从世界树节点 F${floor} 分叉出一条新世界线，请命名：`, `worldline_f${floor}`);
  if (!name) return;
  await api("/api/session/fork_node", { name, node_id: nid });
  toast(`已创建并切入新世界线：${name}`);
  switchTab("stage");
  await refresh(true);
}

function clampAffection(v, fallback = 50) {
  const n = Number(v);
  if (v === "" || v === null || v === undefined || Number.isNaN(n)) return fallback;
  return Math.max(-100, Math.min(100, Math.round(n)));
}

function renderInspector(opts = {}) {
  const ins = document.getElementById("inspector");
  const prevInsTop = ins ? ins.scrollTop : 0;
  const sess = DATA.active_session;
  const st = sess.state || {};
  const aff = clampAffection(st.affection, 50);
  const inv = st.inventory || [];
  const lore = sess.triggered_lore || [];
  const custom = st.custom || {};
  const saves = sess.saves || [];

  const isWorldMode = Boolean(sess.is_world_card || sess.scenario);
  const portrait = sess.character_avatar
    ? `<img src="${esc(sess.character_avatar)}" />`
    : `<div class="avatar-lg">${isWorldMode ? "🌍" : "✦"}</div>`;

  const perCharAffList = (sess.entities || [])
    .filter(e => e.tier !== "offspring" && (e.kind === "NPC" || !e.kind))
    .sort((a, b) => clampAffection(b.affection, 0) - clampAffection(a.affection, 0))
    .slice(0, 6);

  const heroAffHtml = isWorldMode
    ? `
      <div style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;margin-bottom:6px;">
          <span style="color:var(--text-muted);">💖 角色好感度（-100~100）</span>
          <button class="btn sm" style="padding:1px 6px;font-size:10.5px;" onclick="switchTab('codex')">全部</button>
        </div>
        ${perCharAffList.length ? perCharAffList.map(e => {
          const ea = clampAffection(e.affection, 0);
          const isNeg = ea < 0;
          const icon = isNeg ? "💢" : ((e.relations && e.relations.married) ? "💍" : (e.tier === "companion" ? "💞" : "👤"));
          const valColor = isNeg ? "var(--red)" : (ea === 0 ? "var(--text-muted)" : "var(--pink)");
          return `
            <div style="margin-bottom:6px;">
              <div style="display:flex;justify-content:space-between;font-size:11.5px;">
                <span>${icon} ${esc(e.name)}</span>
                <strong style="color:${valColor};">${ea}/100</strong>
              </div>
              <div class="bar-track" style="height:5px;margin-top:2px;"><div class="bar-fill${isNeg ? " negative" : ""}" style="width:${Math.abs(ea)}%"></div></div>
            </div>
          `;
        }).join("") : `<div style="font-size:11.5px;color:var(--text-muted);">随着剧情邂逅角色，每位人物的独立好感度会显示在这里（不绑在世界卡上）</div>`}
      </div>
    `
    : `
      <div style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;">
          <span style="color:var(--text-muted);">${aff < 0 ? "💢 敌意 / 负好感" : "好感度 / 羁绊"}</span>
          <strong style="color:${aff < 0 ? "var(--red)" : (aff === 0 ? "var(--text-muted)" : "var(--pink)")};">${aff} / 100</strong>
        </div>
        <div class="bar-track"><div class="bar-fill${aff < 0 ? " negative" : ""}" style="width:${Math.abs(aff)}%"></div></div>
      </div>
    `;

  const bookCheckboxes = DATA.lorebooks.map(b => {
    const checked = (sess.lorebook_ids || []).includes(b.id) ? "checked" : "";
    return `<label style="display:flex;align-items:center;gap:6px;font-size:12px;margin-bottom:4px;">
      <input type="checkbox" ${checked} onchange="toggleSessionLore('${escJs(b.id)}', this.checked)" />
      <span>${esc(b.name)} (${(b.entries || []).length}条)</span>
    </label>`;
  }).join("");

  const layout = typeof getInspectorLayout === "function"
    ? getInspectorLayout()
    : { order: ["hero", "quick_actions", "scenario", "cast", "state", "thought", "inventory", "lorebooks", "memory", "codex", "saves"], hidden: [], custom_buttons: [] };
  const hiddenSet = new Set(layout.hidden || []);
  const catalogMap = Object.fromEntries(((DATA && DATA.inspector_catalog) || []).map(x => [x.id, x.label]));

  const panels = {};

  panels.hero = `
    <div class="portrait-hero">
      ${portrait}
      <div>
        <div style="font-weight:700;font-size:15px;">${esc(sess.character_name)}</div>
        <div style="font-size:12px;color:var(--text-muted);">${esc(sess.active_branch)} · 第 ${sess.current_floor} 楼</div>
      </div>
    </div>
    ${heroAffHtml}
  `;

  panels.quick_actions = typeof renderQuickActionsPanelHtml === "function"
    ? renderQuickActionsPanelHtml(layout)
    : "";

  panels.scenario = sess.scenario ? (() => {
    const sc = sess.scenario;
    const clk = sc.clock || null;
    const pct = clk && clk.max ? Math.max(0, Math.min(100, Math.round((Number(clk.current) / Number(clk.max)) * 100))) : 0;
    const acts = sc.acts || [];
    const grNovel = sess.chapter_grounding_novel || "";
    const grLevel = sess.chapter_grounding || "full";
    const syncAvail = Number(sess.scenario_sync_available || 0);
    const cov = sess.scenario_coverage || null;
    const allActsDone = acts.length > 0 && acts.every(a => a.status === "done");
    const hasSourceNovel = Boolean(sc.source_novel_id || sc.source_novel || sc.direct_read_mode || grNovel);
    const covReady = cov ? Number(cov.ready_chapters || 0) : 0;
    const covTotal = cov ? Number(cov.total_chapters || covReady || 0) : 0;
    const covActs = cov ? Number(cov.act_count || acts.length) : acts.length;
    const covWarn = String((cov && cov.extend_warning) || sc.last_extend_error || "").trim();
    const canExtendNovel = Boolean(cov ? (cov.has_more_chapters || cov.has_more_acts) : (hasSourceNovel && sc.has_more_acts !== false));
    const extendBtnLabel = canExtendNovel
      ? "＋ 续建下一幕（切出后续章节）"
      : "＋ 续建下一幕（AI 自由续写）";
    return `
      <h3 style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;"><span>📜 当前剧本：${esc(sc.name)}</span>${typeof renderPrefetchPillHtml === "function" ? renderPrefetchPillHtml(sess) : ""}</h3>
      ${cov && (covReady > 0 || covTotal > 0) ? `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:8px;padding:5px 8px;border-radius:8px;background:rgba(155,135,245,0.06);border:1px solid var(--border);font-size:11.5px;color:var(--text-muted);" title="当前剧本已物化载入的原著章节覆盖范围">
          <span>📚 已就绪 <strong style="color:var(--text);">${covReady}</strong> 章 / 全书 <strong style="color:var(--text);">${covTotal}</strong> 章 · 覆盖至第 <strong style="color:var(--text);">${covActs}</strong> 幕</span>
          ${cov.is_online_bridge ? `<span class="tag accent" style="font-size:10px;padding:1px 6px;white-space:nowrap;flex-shrink:0;">书源联动</span>` : ""}
        </div>
      ` : ""}
      ${covWarn ? `
        <div style="margin-bottom:8px;padding:6px 8px;border-radius:8px;background:rgba(242,180,92,0.12);border:1px solid rgba(242,180,92,0.45);font-size:11.5px;color:var(--gold);line-height:1.45;">
          ⚠️ 续幕提示：${esc(covWarn)}
        </div>
      ` : ""}
      ${grNovel ? `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:8px;padding:5px 8px;border-radius:8px;background:rgba(155,135,245,0.08);border:1px solid var(--border);font-size:11.5px;">
          <span title="每进入新幕的首轮一次性载入当前幕原著正文，同幕后续轮次自动走前缀缓存不重复计费" style="color:var(--text-muted);white-space:nowrap;flex-shrink:0;">📖 原著细节</span>
          <select style="padding:2px 6px;font-size:11px;min-width:0;max-width:165px;" onchange="setChapterGrounding(this.value)">
            <option value="full" ${grLevel === "full" ? "selected" : ""}>整幕原文 (推荐·幕首一次)</option>
            <option value="rich" ${grLevel === "rich" ? "selected" : ""}>丰富 (~6000字)</option>
            <option value="compact" ${grLevel === "compact" ? "selected" : ""}>精简 (~3000字)</option>
            <option value="off" ${grLevel === "off" ? "selected" : ""}>关闭 (0字)</option>
          </select>
        </div>
      ` : ""}
      ${syncAvail > 0 ? `
        <div style="margin-bottom:8px;">
          <button class="btn sm primary" style="width:100%;" onclick="syncSessionScenarioActs()">🔄 同步新增的 ${syncAvail} 幕剧本（保留当前进度）</button>
        </div>
      ` : ""}
      ${clk && clk.label ? `
        <div style="margin-bottom:8px;">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;">
            <span style="color:var(--gold);">⏳ ${esc(clk.label)}</span>
            <strong>${esc(clk.current)} / ${esc(clk.max)} ${esc(clk.unit || "")}</strong>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%;background:linear-gradient(90deg,#eab96d,#f26d7d);"></div></div>
        </div>
      ` : ""}
      <div style="display:flex;flex-direction:column;gap:5px;max-height:260px;overflow-y:auto;padding-right:2px;">
        ${acts.map(a => {
          const stIcon = a.status === "done" ? "✅" : (a.status === "active" ? "▶" : "○");
          const stStyle = a.status === "active"
            ? "background:rgba(155,135,245,0.16);border:1px solid var(--accent);color:var(--text);"
            : (a.status === "done" ? "opacity:0.65;text-decoration:line-through;color:var(--text-muted);" : "color:var(--text-muted);");
          const canMicro = a.status === "active" && Boolean(sc.direct_read_mode || grNovel);
          const isMicro = Boolean(a.micro_distilled);
          const isAiCont = Boolean(a.free_continue || a.source === "ai_continue");
          const beats = Array.isArray(a.key_beats) ? a.key_beats.filter(Boolean) : [];
          return `
            <div style="padding:5px 7px;border-radius:7px;font-size:11.5px;${stStyle}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:4px;">
                <strong>${stIcon} ${esc(a.title)}${isAiCont ? ` <span style="font-size:10px;color:var(--accent);font-weight:normal;">✦AI续写</span>` : ""}${isMicro ? ` <span style="font-size:10px;color:var(--green);font-weight:normal;">✨已微蒸</span>` : ""}</strong>
                ${canMicro ? `<button class="btn sm" style="padding:1px 6px;font-size:10.5px;flex-shrink:0;" title="${isMicro ? "重新按最新蝴蝶效应微蒸馏本幕" : "一键微蒸馏本幕并增量更新世界书"}" onclick="if(typeof microDistillCurrentAct==='function') microDistillCurrentAct(${isMicro}, {actId:'${escJs(a.id || "")}'})">${isMicro ? "🔄 重蒸" : "✨ 微蒸"}</button>` : ""}
              </div>
              ${a.status === "active" && a.goal ? `<div style="font-size:11px;color:var(--text-body);margin-top:2px;">目标：${esc(a.goal)}</div>` : ""}
              ${a.status === "active" && beats.length ? `<div style="font-size:10.5px;color:var(--text-muted);margin-top:2px;">节拍：${esc(beats.slice(0, 3).join(" → "))}</div>` : ""}
            </div>
          `;
        }).join("")}
      </div>
      <div style="display:flex;gap:6px;margin-top:8px;">
        <button type="button" class="btn sm ${allActsDone ? "primary" : ""}" style="flex:1;font-size:11.5px;" onclick="extendScenarioNextAct('auto', this)">${extendBtnLabel}</button>
        ${canExtendNovel ? `<button type="button" class="btn sm" style="font-size:11px;flex-shrink:0;" title="不依赖原著后续章节，由 AI 基于当前剧情自由续建 1 幕" onclick="extendScenarioNextAct('ai', this)">✦ AI续写</button>` : ""}
      </div>
    `;
  })() : "";

  panels.cast = `
    <h3><span>🎭 同台角色（群聊卡槽 · ${(sess.cast_members || []).length}）</span></h3>
    <div style="display:flex;flex-wrap:wrap;gap:5px;margin-bottom:8px;">
      ${(sess.cast_members || []).map(cm => `
        <span class="tag ${cm.primary ? "gold" : "accent"}" style="display:inline-flex;align-items:center;gap:4px;">
          ${cm.primary ? "★" : "✦"} ${esc(cm.name)}
          ${cm.primary ? "" : `<button style="background:none;border:none;color:var(--red);cursor:pointer;font-size:11px;" title="移出群聊" onclick="removeCast('${escJs(cm.id)}')">✕</button>`}
        </span>
      `).join("")}
    </div>
    ${(DATA.characters || []).filter(c => !(sess.cast_ids || []).includes(c.id)).length ? `
      <div style="display:flex;gap:5px;">
        <select id="addCastSel" style="flex:1;padding:4px 6px;font-size:12px;">
          ${(DATA.characters || []).filter(c => !(sess.cast_ids || []).includes(c.id)).map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("")}
        </select>
        <button class="btn sm primary" onclick="addCast()">＋ 入场</button>
      </div>
    ` : `<div style="font-size:11px;color:var(--text-muted);">导入或新建更多角色卡后即可一键拉入同台群聊</div>`}
  `;

  panels.state = `
    <h3>
      <span>🌍 实时场景与状态</span>
      <button type="button" class="btn sm" style="padding:2px 7px;font-size:11px;" title="手动修改状态或自定义字段（如余额/属性）" onclick="openStateEditModal()">✎ 编辑</button>
    </h3>
    <div class="stat-grid">
      <div class="stat-cell"><small>🕒 时间</small>${esc(st.time || "未知")}</div>
      <div class="stat-cell"><small>🌤 天气</small>${esc(st.weather || "微风")}</div>
      <div class="stat-cell" style="grid-column:span 2"><small>📍 地点</small>${esc(st.location || "未知")}</div>
      <div class="stat-cell"><small>💫 心情</small>${esc(st.mood || "平静")}</div>
      <div class="stat-cell"><small>👗 着装</small>${esc(st.outfit || "日常")}</div>
      ${Object.entries(custom).map(([k, v]) => `<div class="stat-cell" style="grid-column:span 2"><small>✦ ${esc(k)}</small>${esc(v)}</div>`).join("")}
    </div>
  `;

  panels.thought = `
    <h3>
      <span>💭 角色隐藏心声</span>
      <button class="btn sm" onclick="SHOW_THOUGHT=!SHOW_THOUGHT;renderInspector()">${SHOW_THOUGHT ? "隐藏" : "展开"}</button>
    </h3>
    ${SHOW_THOUGHT ? `<div class="thought-box">「${esc(st.inner_thought || "……")}」</div>` : `<div style="font-size:12px;color:var(--text-muted);">已折叠，点击展开偷看心声</div>`}
  `;

  panels.inventory = `
    <h3><span>🎒 物品栏 (${inv.length})</span></h3>
    <div style="display:flex;flex-wrap:wrap;gap:6px;">
      ${inv.length ? inv.map(i => `<span class="tag gold">${esc(i)}</span>`).join("") : `<span style="font-size:12px;color:var(--text-muted);">空空如也</span>`}
    </div>
  `;

  const wlOverlayN = Number(sess.worldline_overlay_count || 0);
  const wlMemoirsN = Number(sess.worldline_memoirs_count || 0);
  const wlPendingN = Array.isArray(sess.pending_worldline_diffs) ? sess.pending_worldline_diffs.length : 0;
  panels.lorebooks = `
    <h3><span>📖 挂载世界书</span></h3>
    ${sess.character_book ? `<div class="tag accent" style="margin-bottom:6px;display:inline-block;">✦ 角色卡内置书：${esc(sess.character_book.name)}</div>` : ""}
    ${bookCheckboxes || `<div style="font-size:12px;color:var(--text-muted);">暂无独立世界书</div>`}
    ${lore.length ? `<div style="margin-top:8px;font-size:11px;color:var(--text-muted);">本楼触发：${lore.map(x => `「${esc(x)}」`).join(" ")}</div>` : ""}
    <div style="margin-top:9px;padding-top:8px;border-top:1px dashed var(--border);display:flex;flex-direction:column;gap:5px;">
      <div style="display:flex;gap:5px;align-items:center;">
        <button type="button" class="btn sm ${wlPendingN > 0 ? "primary" : ""}" style="flex:1;justify-content:center;" data-wl-insp-action="open-panel" title="在世界书管理器中管理当前分支的动态世界线覆写、人物回忆录与快照回滚">
          🌌 世界线覆写 (${wlOverlayN}) · 回忆录 (${wlMemoirsN})
        </button>
        <button type="button" class="btn sm" data-wl-insp-action="propose" title="立即检测最新剧情是否触发世界线冲突或变动">🔍</button>
      </div>
      ${wlPendingN > 0 ? `<div style="font-size:11px;color:var(--gold);">⚡ 有 ${wlPendingN} 条世界线变动建议待审核（见剧场底部）</div>` : ""}
    </div>
  `;

  const billingHtml = typeof renderSessionBillingBox === "function" ? renderSessionBillingBox(sess) : "";
  const memBadges = [
    sess.summary_stale ? `<span class="tag gold" title="回溯后摘要已标记待刷新，下一轮会自动重新归档">⚠ 摘要待刷新</span>` : "",
    Number(sess.quarantined_facts_count || 0) > 0 ? `<span class="tag" title="已自动隔离 ${sess.quarantined_facts_count} 条其他时间线的未来事实，防止回溯串线">🛡 隔离 ${sess.quarantined_facts_count}</span>` : "",
  ].filter(Boolean).join(" ");

  const memEditOn = Boolean(window._MEM_SUMMARY_EDIT);
  const factBatchOn = Boolean(window._FACT_BATCH && window._FACT_BATCH.open && window._FACT_BATCH.sid === sess.id);
  const rawFactsArr = Array.isArray(sess.key_facts) ? sess.key_facts : [];
  const factsAreaHtml = (() => {
    if (factBatchOn) {
      const fb = window._FACT_BATCH;
      const items = Array.isArray(fb.items) ? fb.items : [];
      const selSet = fb.selected instanceof Set ? fb.selected : new Set();
      const allSelected = items.length > 0 && selSet.size === items.length;
      return `
        <div class="fact-batch-wrap">
          <div class="fact-batch-bar">
            <button type="button" class="btn sm" onclick="factBatchToggleSelectAll()">${allSelected ? "取消全选" : "全选"} (${selSet.size}/${items.length})</button>
            <button type="button" class="btn sm" onclick="factBatchApplyPin(true)">📌 置顶</button>
            <button type="button" class="btn sm" onclick="factBatchApplyPin(false)">取消置顶</button>
            <select style="font-size:11px;padding:2px 5px;" onchange="if(this.value){factBatchApplyImportance(Number(this.value));this.value='';}">
              <option value="">★ 设重要度…</option>
              <option value="5">★5 核心誓言</option>
              <option value="4">★4 重要事实</option>
              <option value="3">★3 一般线索</option>
              <option value="2">★2 次要细节</option>
              <option value="1">★1 琐碎备注</option>
            </select>
            <button type="button" class="btn sm danger" onclick="factBatchDeleteSelected()">🗑 删选中</button>
          </div>
          <div class="fact-batch-list">
            ${items.length ? items.map((it, idx) => `
              <div class="fact-batch-row">
                <input type="checkbox" ${selSet.has(idx) ? "checked" : ""} onchange="factBatchToggleOne(${idx}, this.checked)" />
                <button type="button" class="btn sm" style="padding:1px 5px;font-size:11px;" title="切换置顶" onclick="factBatchTogglePinOne(${idx})">${it.pinned ? "📌" : "○"}</button>
                <input type="text" value="${esc(it.text || "")}" oninput="factBatchUpdateText(${idx}, this.value)" />
                <select title="重要度" onchange="factBatchUpdateImportance(${idx}, Number(this.value))">
                  ${[5, 4, 3, 2, 1].map(lv => `<option value="${lv}" ${Number(it.importance ?? 4) === lv ? "selected" : ""}>★${lv}</option>`).join("")}
                </select>
                <button type="button" style="background:none;border:none;color:var(--red);cursor:pointer;font-size:11px;padding:0 2px;" title="删除本条" onclick="factBatchDeleteOne(${idx})">✕</button>
              </div>
            `).join("") : `<div style="font-size:11.5px;color:var(--text-muted);padding:4px 2px;">暂无关键事实（保存将清空）</div>`}
          </div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;padding-top:4px;border-top:1px dashed var(--border);">
            <span style="font-size:11px;color:var(--text-muted);">修改完毕后一次性提交保存</span>
            <div style="display:flex;gap:5px;">
              <button type="button" class="btn sm" onclick="toggleFactBatchMode(false)">取消</button>
              <button type="button" class="btn sm primary" id="factBatchSaveBtn" onclick="saveFactBatchChanges(this)">💾 保存全部修改</button>
            </div>
          </div>
        </div>
      `;
    }
    if (!rawFactsArr.length) return "";
    const inEdit = window._FACT_INLINE_EDIT;
    return `<div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:6px;">${rawFactsArr.map((f, idx) => {
      const txt = typeof f === "string" ? f : f.text;
      const fid = (typeof f === "object" && f.id) ? String(f.id) : "";
      const isPin = typeof f === "object" && Boolean(f.pinned);
      const badge = typeof f === "string" ? "✦" : (isPin ? "📌" : `★${f.importance ?? 4}`);
      const cls = (typeof f === "object" && (isPin || (f.importance ?? 4) >= 4)) ? "green" : "";
      const isEditingThis = Boolean(inEdit && inEdit.sid === sess.id && inEdit.idx === idx);
      if (isEditingThis) {
        return `<span class="tag ${cls}" style="display:inline-flex;align-items:center;gap:4px;width:100%;">
          <span>${badge}</span>
          <input id="factInlineEditInput" class="fact-inline-input" type="text" value="${esc(txt)}" onkeydown="if(event.key==='Enter'&&!event.isComposing){event.preventDefault();commitEditKeyFactInline(${idx},'${escJs(fid)}',this.value);}else if(event.key==='Escape'){event.preventDefault();cancelEditKeyFactInline();}" onblur="commitEditKeyFactInline(${idx},'${escJs(fid)}',this.value)" />
        </span>`;
      }
      return `<span class="tag ${cls}" style="display:inline-flex;align-items:center;gap:4px;">
        <span style="cursor:pointer;" title="点击切换置顶（📌 永久保留）" onclick="toggleKeyFactPin(${idx},'${escJs(fid)}')">${badge}</span>
        <span class="fact-chip-text" title="点击原地编辑此条关键事实" onclick="startEditKeyFactInline(${idx})">${esc(txt)}</span>
        <button type="button" style="background:none;border:none;color:var(--red);cursor:pointer;font-size:10.5px;padding:0 1px;line-height:1;" title="删除此条关键事实" onclick="deleteKeyFactItem(${idx},'${escJs(fid)}')">✕</button>
      </span>`;
    }).join("")}</div>`;
  })();

  panels.memory = `
    <h3>
      <span>🧠 长期记忆与账单</span>
      <span style="display:inline-flex;gap:4px;align-items:center;flex-wrap:wrap;">
        ${memBadges}
        <button type="button" class="btn sm${factBatchOn ? " primary" : ""}" style="padding:2px 7px;font-size:11px;" title="批量编辑、置顶、调整重要度与批量删除关键事实" onclick="toggleFactBatchMode()">${factBatchOn ? "退出批量" : "☑️ 批量管理"}</button>
        <button type="button" class="btn sm" style="padding:2px 7px;font-size:11px;" title="原地编辑长期剧情摘要" onclick="toggleMemorySummaryEdit()">${memEditOn ? "完成" : "✎ 编辑"}</button>
      </span>
    </h3>
    ${billingHtml}
    ${memEditOn ? `
      <div style="margin-bottom:8px;">
        <textarea id="memSummaryEditor" rows="5" style="width:100%;font-size:12px;line-height:1.5;padding:6px 8px;border-radius:8px;resize:vertical;" placeholder="输入长期剧情摘要...">${esc(sess.memory_summary || "")}</textarea>
        <div style="display:flex;gap:5px;justify-content:flex-end;margin-top:5px;">
          <button type="button" class="btn sm" onclick="toggleMemorySummaryEdit(false)">取消</button>
          <button type="button" class="btn sm primary" onclick="saveMemorySummaryInline()">💾 保存摘要</button>
        </div>
      </div>
    ` : (sess.memory_summary
      ? `<div style="font-size:12px;color:var(--text-body);margin-bottom:6px;white-space:pre-wrap;">${esc(sess.memory_summary)}</div>`
      : `<div style="font-size:12px;color:var(--text-muted);margin-bottom:6px;">超出上下文窗口时自动沉淀 600~1100 字长期摘要</div>`)}
    ${factsAreaHtml}
    <div style="display:flex;gap:5px;margin-bottom:6px;">
      <input id="memNewFactInput" type="text" style="flex:1;padding:4px 8px;font-size:12px;" placeholder="＋ 添加关键事实（Enter 快速新增）..." onkeydown="if(event.key==='Enter'&&!event.isComposing){event.preventDefault();addKeyFactInline();}" />
      <button type="button" class="btn sm" onclick="addKeyFactInline()">＋ 记事</button>
    </div>
    <div style="display:flex;gap:5px;">
      <input id="memRecallInput" type="text" style="flex:1;padding:4px 8px;font-size:12px;" placeholder="检索历史原文（支持别名）..." />
      <button class="btn sm" onclick="runMemoryRecall()">回捞</button>
    </div>
    <div id="memRecallResult" style="margin-top:6px;"></div>
    ${(() => {
      const mCnt = (sess.messages || []).length;
      const dList = Array.isArray(sess.archived_dossiers) ? sess.archived_dossiers : [];
      return `
        <div style="margin-top:9px;padding-top:8px;border-top:1px dashed var(--border);display:flex;flex-direction:column;gap:4px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;">
            <span style="font-size:11.5px;color:var(--text-muted);">🗜️ 旧剧情压缩 · 当前 ${mCnt} 楼${dList.length ? ` · 已压 ${dList.length} 卷` : ""}</span>
            <button class="btn sm ${mCnt > 26 ? "primary" : ""}" style="font-size:11.5px;" title="将旧对话提炼进长期记忆以省 Token，不删除原记录" onclick="if(typeof archiveEarlyFloorsDossier==='function') archiveEarlyFloorsDossier()">🗜️ 压缩旧剧情</button>
          </div>
          <div style="font-size:10.5px;color:var(--text-muted);line-height:1.4;">将旧对话提炼进长期记忆以省 Token，不删除原记录</div>
        </div>
      `;
    })()}
  `;

  panels.codex = `
    <h3 style="gap:8px;align-items:center;">
      <span style="white-space:nowrap;">🧭 角色图鉴</span>
      <button class="btn sm primary" style="white-space:nowrap;flex-shrink:0;" onclick="switchTab('codex')">完整图鉴 ↗</button>
    </h3>
    ${(() => {
      const allEnt = sess.entities || [];
      const comps = allEnt.filter(e => e.tier === "companion");
      const kids = allEnt.filter(e => e.tier === "offspring");
      const chars = allEnt.filter(e => e.tier !== "companion" && e.tier !== "offspring");
      const countBar = `
        <div style="display:flex;flex-wrap:wrap;gap:5px;margin-bottom:8px;">
          <span class="tag" style="color:var(--pink);cursor:pointer;" onclick="openCodexAt('companions')">💞 伙伴 ${comps.length}</span>
          <span class="tag gold" style="cursor:pointer;" onclick="openCodexAt('offspring')">👶 子嗣 ${kids.length}</span>
          <span class="tag accent" style="cursor:pointer;" onclick="openCodexAt('characters')">👥 角色 ${chars.length}</span>
        </div>
      `;
      if (!allEnt.length) {
        return `${countBar}<div style="font-size:11.5px;color:var(--text-muted);line-height:1.5;">初遇角色自动进入【角色栏】；仅与核心人物建立深度亲密/核心搭档关系（或手动点击）才会晋升【伙伴栏】，宁缺毋滥！</div>`;
      }
      const renderMini = (ent, mode) => {
        const isComp = mode === "companion";
        const isKid = mode === "offspring";
        const isMarried = Boolean(ent.relations && ent.relations.married);
        const affVal = ent.affection != null ? Number(ent.affection) : (isComp ? 65 : 40);
        const attText = isKid
          ? (ent.age_stage || "幼年期")
          : (isComp ? ((ent.relations && ent.relations.bond) || ent.attitude || "伙伴") : (ent.attitude || "初识"));
        const subLine = isKid
          ? (ent.parent_name ? `与${ent.parent_name}之子` : "家族子嗣")
          : [ent.role, ent.status].filter(Boolean).join(" · ");
        return `
          <div style="padding:7px 9px;margin-top:6px;border-radius:9px;background:var(--bg-sub);border:1px solid ${isMarried ? "rgba(234,185,109,0.38)" : (isComp ? "rgba(242,109,157,0.3)" : "var(--border)")};font-size:11.5px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <div style="display:flex;align-items:center;gap:5px;min-width:0;overflow:hidden;">
                <strong style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${isKid ? "👶" : (isMarried ? "💍" : (isComp ? "💞" : "👤"))} ${esc(ent.name)}</strong>
                ${!isKid ? `<span class="tag" style="padding:1px 6px;font-size:10px;color:var(--pink);flex-shrink:0;">💖${affVal}</span>` : `<span class="tag gold" style="padding:1px 6px;font-size:10px;flex-shrink:0;">${esc(attText)}</span>`}
              </div>
              ${isKid
                ? `<button class="btn sm" style="padding:2px 7px;font-size:10.5px;white-space:nowrap;flex-shrink:0;" onclick="openCodexAt('offspring')">查看</button>`
                : (isComp
                  ? `<button class="btn sm" style="padding:2px 7px;font-size:10.5px;white-space:nowrap;flex-shrink:0;" onclick="openCodexAt('companions')">详情</button>`
                  : `<button class="btn sm" style="padding:2px 7px;font-size:10.5px;white-space:nowrap;flex-shrink:0;" title="手动晋升至伙伴栏" onclick="changeEntityTier('${escJs(ent.id)}','companion')">💞 升伙伴</button>`)}
            </div>
            ${!isKid ? `<div title="${esc(attText)}" style="color:var(--accent);font-size:11px;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">态度：${esc(attText)}</div>` : ""}
            ${subLine ? `<div title="${esc(subLine)}" style="color:var(--text-muted);font-size:11px;margin-top:2px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;line-height:1.45;">${esc(subLine)}</div>` : ""}
          </div>
        `;
      };
      return `
        ${countBar}
        ${comps.length ? `<div style="font-size:11px;color:var(--pink);font-weight:700;margin-top:4px;">💞 伙伴栏 (${comps.length})</div>${comps.map(e => renderMini(e, "companion")).join("")}` : ""}
        ${kids.length ? `<div style="font-size:11px;color:var(--gold);font-weight:700;margin-top:8px;">👶 子嗣栏 (${kids.length})</div>${kids.map(e => renderMini(e, "offspring")).join("")}` : ""}
        ${chars.length ? `<div style="font-size:11px;color:var(--accent);font-weight:700;margin-top:8px;">👥 角色栏 (${chars.length})</div>${chars.map(e => renderMini(e, "character")).join("")}` : ""}
      `;
    })()}
  `;

  panels.saves = `
    <h3><span>💾 SL 存档槽位 (${saves.length})</span></h3>
    ${saves.length ? saves.map(sv => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:5px 0;border-bottom:1px dashed var(--border);font-size:12px;">
        <div>
          <strong>${esc(sv.slot)}</strong> <span class="tag">F${sv.floor}</span>
          <div style="font-size:11px;color:var(--text-muted);">${esc(sv.note || sv.saved_at)}</div>
        </div>
        <button class="btn sm" onclick="loadSlot('${escJs(sv.slot)}')">读档</button>
      </div>
    `).join("") : `<div style="font-size:12px;color:var(--text-muted);">暂无命名存档</div>`}
  `;

  const activeOrder = (layout.order || []).filter(pid => pid in panels && (panels[pid] || INSPECTOR_EDIT_MODE));
  const toolbarHtml = `
    <div class="insp-toolbar">
      <button type="button" class="btn sm${typeof INSPECTOR_EDIT_MODE !== "undefined" && INSPECTOR_EDIT_MODE ? " primary" : ""}" onclick="toggleInspectorEditMode()">
        ${typeof INSPECTOR_EDIT_MODE !== "undefined" && INSPECTOR_EDIT_MODE ? "✅ 完成排版" : "⚙ 自定义右栏"}
      </button>
      ${typeof INSPECTOR_EDIT_MODE !== "undefined" && INSPECTOR_EDIT_MODE ? `
        <button type="button" class="btn sm" onclick="askCopilotForInspector()">🤖 AI帮改</button>
        <button type="button" class="btn sm" onclick="resetInspectorLayout()">↺ 重置</button>
      ` : `
        <button type="button" class="btn sm" title="新增快捷操作按钮" onclick="openCustomBtnModal('')">＋ 按钮</button>
      `}
    </div>
  `;

  const editHintHtml = (typeof INSPECTOR_EDIT_MODE !== "undefined" && INSPECTOR_EDIT_MODE)
    ? `<div class="insp-drag-hint">✋ 按住任意卡片直接上下拖拽即可排序，松手自动保存</div>`
    : "";

  const renderedPanels = activeOrder.map((pid, idx) => {
    const html = panels[pid];
    if (!html && pid === "scenario") return "";
    const label = catalogMap[pid] || pid;
    const isHidden = hiddenSet.has(pid);
    if (typeof wrapInspectorPanel === "function") {
      return wrapInspectorPanel(pid, label, html, idx, activeOrder.length, isHidden);
    }
    return isHidden ? "" : `<div class="panel-box">${html}</div>`;
  }).join("");

  ins.innerHTML = toolbarHtml + editHintHtml + renderedPanels;
  _bindWorldlineInspectorEvents(ins);
  if (!opts.skipScrollRestore && ins) {
    ins.scrollTop = prevInsTop;
  }
}

function fmtField(val, emptyText = "待剧情揭晓") {
  const s = String(val ?? "").trim();
  if (!s || s === "未知" || s === "待观察" || s === "待探明" || s === "暂无" || s === "—") {
    return `<span style="opacity:0.52;font-style:italic;">${esc(emptyText)}</span>`;
  }
  return esc(s);
}

function openCodexAt(subtab) {
  CODEX_SUBTAB = subtab;
  switchTab("codex");
}

function renderCodex() {
  const body = document.getElementById("viewBody");
  const sess = DATA.active_session;
  if (!sess) {
    body.innerHTML = `
      <div class="empty-state">
        <h2>还没有激活的剧场喔～</h2>
        <p style="margin-bottom:14px;">先去「📜 剧本库」或「🪪 角色卡库」开启一局，这里就会实时展示你的【玩家栏】、【伙伴栏】与【角色栏】！</p>
        <button class="btn primary" onclick="switchTab('scenarios')">前往剧本库开局</button>
      </div>
    `;
    return;
  }

  const allEnt = sess.entities || [];
  const companions = allEnt.filter(e => e.tier === "companion");
  const offspring = allEnt.filter(e => e.tier === "offspring");
  const characters = allEnt.filter(e => e.tier !== "companion" && e.tier !== "offspring");
  const p = sess.player_profile || { basic: {}, abilities: [] };
  const pb = p.basic || {};
  const st = sess.state || {};
  const inv = st.inventory || [];
  const custom = st.custom || {};
  const sc = sess.scenario;
  const activeAct = sc ? (sc.acts || []).find(a => a.status === "active") : null;
  const bookMap = Object.fromEntries((DATA.lorebooks || []).map(b => [b.id, b.name]));
  const presetObj = (DATA.presets || []).find(x => x.id === sess.preset_id);
  const cs = sess.codex_schema || {};
  const PL = cs.player || { name: "姓名", title: "身份", trait_a: "背景", faction: "阵营", status: "状态", location: "地点", appearance: "外貌与简介", abilities_title: "⚡ 能力信息", items_title: "🎒 物品信息" };
  const EL = cs.entity || { role: "身份", trait_a: "背景", attitude: "态度", status: "动向", summary: "印象", sec2_title: "⚔️ 战斗/专长信息", sec2_class: "定位", sec2_power: "评级", sec2_skills: "核心专长", sec2_condition: "状态", events_title: "📖 经历事件", relations_title: "💞 角色关系", items_title: "🎒 物品信息" };
  const OL = cs.offspring || { sec2_title: "🌟 天赋与成长潜力", talent_label: "继承天赋", stage_label: "成长阶段" };
  const genreOpts = (DATA.genre_presets || []).map(g => `<option value="${esc(g.id)}" ${g.id === cs.id ? "selected" : ""}>🎨 ${esc(g.label)}</option>`).join("");
  const bindTitle = sc ? `📜 ${sc.name}` : `✦ ${sess.character_name}`;
  const sessionSwitchOpts = (DATA.sessions || []).map(s =>
    `<option value="${esc(s.id)}" ${s.id === sess.id ? "selected" : ""}>${esc(s.display_title || s.character_id)} (F${s.floor} · 图鉴${s.codex_count ?? 0}人)</option>`
  ).join("");

  const subtabsHtml = `
    <div class="panel-box" style="margin-bottom:12px;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;border-color:rgba(90,210,157,0.35);">
      <div style="font-size:12px;">
        <span class="tag green">🔒 单剧场独立绑定 · 绝不串台</span>
        <strong style="margin-left:6px;">当前图鉴所属：${esc(bindTitle)}</strong>
        <span style="color:var(--text-muted);margin-left:6px;">（SL 读档也会同步回溯本局图鉴）</span>
      </div>
      ${(DATA.sessions || []).length > 1 ? `
        <div style="display:flex;align-items:center;gap:6px;font-size:12px;">
          <span style="color:var(--text-muted);">切换查看其他剧本图鉴：</span>
          <select onchange="switchCodexSession(this.value)">${sessionSwitchOpts}</select>
        </div>
      ` : ""}
    </div>
    <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px;">
      <div class="codex-subtabs" style="margin-bottom:0;">
        <button class="codex-subtab ${CODEX_SUBTAB === "player" ? "active" : ""}" onclick="CODEX_SUBTAB='player';renderCodex()">👤 玩家栏</button>
        <button class="codex-subtab pink ${CODEX_SUBTAB === "companions" ? "active" : ""}" onclick="CODEX_SUBTAB='companions';renderCodex()">💞 伙伴栏 (${companions.length})</button>
        <button class="codex-subtab ${CODEX_SUBTAB === "offspring" ? "active" : ""}" style="${CODEX_SUBTAB === "offspring" ? "border-color:var(--gold);background:rgba(234,185,109,0.16);" : ""}" onclick="CODEX_SUBTAB='offspring';renderCodex()">👶 子嗣栏 (${offspring.length})</button>
        <button class="codex-subtab ${CODEX_SUBTAB === "characters" ? "active" : ""}" onclick="CODEX_SUBTAB='characters';renderCodex()">👥 角色栏 (${characters.length})</button>
        <button class="codex-subtab ${CODEX_SUBTAB === "graph" ? "active" : ""}" style="${CODEX_SUBTAB === "graph" ? "border-color:var(--accent);background:rgba(155,135,245,0.2);" : ""}" onclick="CODEX_SUBTAB='graph';renderCodex()">🕸️ 关系星图</button>
      </div>
      <div style="display:flex;align-items:center;gap:6px;font-size:12px;flex-wrap:wrap;">
        <span style="color:var(--text-muted);">世界观自适应模板：</span>
        <select title="开局已自动按当前世界观匹配，也可随时手动微调" onchange="switchCodexGenre(this.value)">${genreOpts}</select>
        <button type="button" class="btn sm" onclick="if(window.CodexTemplateUI) window.CodexTemplateUI.openCodexTemplateModal()">⚙️ 模板设置</button>
      </div>
    </div>
  `;

  if (CODEX_SUBTAB === "graph" && typeof renderCodexStarGraph === "function") {
    renderCodexStarGraph(sess, subtabsHtml);
    return;
  }

  if (CODEX_SUBTAB === "player") {
    body.innerHTML = `
      ${subtabsHtml}
      <div class="codex-grid">
        <div class="codex-card">
          <div class="codex-sec-title gold">
            <span>👤 基本信息</span>
            <div style="display:flex;gap:5px;">
              <button class="btn sm" onclick="openPlayerEditModal()">✏️ 编辑</button>
            </div>
          </div>
          <div style="display:flex;gap:12px;align-items:center;margin-bottom:4px;">
            ${sess.persona_avatar
              ? `<img class="avatar" style="width:52px;height:52px;border-radius:12px;cursor:pointer;" title="点击更换主角头像" onclick="openAvatarStudio('persona','${escJs(sess.persona_id)}','${escJs(pb.name || sess.persona_name)}','${escJs(sess.persona_avatar)}')" src="${esc(sess.persona_avatar)}" />`
              : `<div class="avatar" style="width:52px;height:52px;border-radius:12px;font-size:20px;cursor:pointer;" title="点击上传或 AI 生成主角头像" onclick="openAvatarStudio('persona','${escJs(sess.persona_id)}','${escJs(pb.name || sess.persona_name)}','')">👤</div>`}
            <div style="min-width:0;">
              <div style="font-size:15px;font-weight:700;">${esc(pb.name || sess.persona_name)}</div>
              <div style="font-size:11.5px;color:var(--text-muted);">${esc(pb.title || pb.faction || "玩家主角")}</div>
            </div>
          </div>
          <div class="codex-sec codex-kv">
            <div><span style="color:var(--text-muted)">${esc(PL.name)}：</span><strong>${esc(pb.name || sess.persona_name)}</strong></div>
            <div><span style="color:var(--text-muted)">${esc(PL.title)}：</span>${fmtField(pb.title)}</div>
            <div><span style="color:var(--text-muted)">${esc(PL.trait_a)}：</span>${fmtField(pb.race)}</div>
            <div><span style="color:var(--text-muted)">${esc(PL.faction)}：</span>${fmtField(pb.faction)}</div>
            <div style="grid-column:span 2;display:flex;flex-wrap:wrap;align-items:center;gap:6px;">
              <span style="color:var(--text-muted)">${esc(PL.status)}：</span>
              <span class="tag green">${esc(pb.status || "健康正常")}</span>
              ${st.mood ? `<span class="tag accent">💫 ${esc(st.mood)}</span>` : ""}
            </div>
            <div style="grid-column:span 2"><span style="color:var(--text-muted)">${esc(PL.location)}：</span>${fmtField(st.location)}</div>
          </div>
          <div class="codex-sec">
            <div style="color:var(--text-muted);font-size:11px;margin-bottom:3px;">${esc(PL.appearance)}</div>
            <div>${esc(pb.appearance || "暂无描述")}</div>
          </div>
        </div>

        <div class="codex-card">
          <div class="codex-sec-title gold"><span>${esc(PL.items_title)} (${inv.length})</span><button class="btn sm" onclick="openPlayerEditModal()">＋ 管理</button></div>
          <div class="codex-sec" style="min-height:92px;">
            ${inv.length
              ? `<div style="display:flex;flex-wrap:wrap;gap:6px;">${inv.map(i => `<span class="tag gold">🎒 ${esc(i)}</span>`).join("")}</div>`
              : `<span style="color:var(--text-muted);">随身物品栏为空</span>`}
          </div>
        </div>

        <div class="codex-card">
          <div class="codex-sec-title"><span>⚙️ 系统信息</span><span class="tag">${esc(sess.active_branch)} · F${sess.current_floor}</span></div>
          <div class="codex-sec codex-kv">
            <div><span style="color:var(--text-muted)">驱动卡：</span>${esc(sess.character_name)}</div>
            <div><span style="color:var(--text-muted)">文风预设：</span>${esc(presetObj ? presetObj.name : sess.preset_id)}</div>
            <div><span style="color:var(--text-muted)">图鉴模板：</span><span class="tag accent">${esc(cs.label || "自动")}</span></div>
            <div><span style="color:var(--text-muted)">当前时间：</span>${esc(st.time || "未知")}</div>
            <div style="grid-column:span 2"><span style="color:var(--text-muted)">当前剧本：</span>${sc ? `${esc(sc.name)} ${activeAct ? `（▶ ${esc(activeAct.title)}）` : ""}` : "自由沙盒模式"}</div>
            <div style="grid-column:span 2"><span style="color:var(--text-muted)">挂载世界书：</span>${(sess.lorebook_ids || []).map(id => esc(bookMap[id] || id)).join(" / ") || "无"}</div>
            ${Object.entries(custom).map(([k, v]) => `<div style="grid-column:span 2"><span style="color:var(--gold)">✦ ${esc(k)}：</span>${esc(v)}</div>`).join("")}
          </div>
        </div>

        <div class="codex-card">
          <div class="codex-sec-title"><span>${esc(PL.abilities_title)} (${(p.abilities || []).length})</span><button class="btn sm" onclick="openPlayerEditModal()">＋ 编辑</button></div>
          <div class="codex-sec" style="min-height:92px;display:flex;flex-direction:column;gap:6px;">
            ${(p.abilities || []).length ? (p.abilities || []).map(ab => `
              <div style="padding:5px 7px;border-radius:7px;background:rgba(155,135,245,0.08);border:1px solid var(--border);">
                <div><strong>${esc(ab.name)}</strong> <span class="tag accent">${esc(ab.level || "已掌握")}</span></div>
                ${ab.desc ? `<div style="color:var(--text-muted);font-size:11.5px;margin-top:2px;">${esc(ab.desc)}</div>` : ""}
              </div>
            `).join("") : `<span style="color:var(--text-muted);">暂未记录能力或专长，剧情中习得或手动编辑即可添加</span>`}
          </div>
        </div>
      </div>
    `;
    return;
  }

  const isCompTab = CODEX_SUBTAB === "companions";
  const isKidTab = CODEX_SUBTAB === "offspring";
  const list = isCompTab ? companions : (isKidTab ? offspring : characters);
  if (!list.length) {
    body.innerHTML = `
      ${subtabsHtml}
      <div class="empty-state">
        <h2>${isKidTab ? "👶 子嗣栏还没有小宝宝喔" : (isCompTab ? "💞 伙伴栏暂时空着喔" : "👥 角色栏还没有收录人物")}</h2>
        <p>${isKidTab
          ? "当你在剧情中与高好感伙伴缔结誓约（结婚）后，就可以迎来属于你们的孩子并自动收录进【子嗣栏】，记录血脉天赋、成长历程与纪念物品！"
          : (isCompTab
            ? "当剧情中与某位角色建立更亲密/信赖的关系时，AI 会自动将其晋升至伙伴栏（解锁「角色关系」与「物品信息」），好感够高还能结婚生子！"
            : "在剧情中第一次见到的新角色或敌人会自动收录进这里，记录他们的基本信息、战斗信息与经历事件！")}</p>
      </div>
    `;
    return;
  }

  body.innerHTML = `
    ${subtabsHtml}
    <div class="codex-grid">
      ${list.map(ent => {
        const cb = ent.combat || {};
        const evs = ent.events || [];
        const rel = ent.relations || {};
        const items = ent.items || [];
        const isMarried = Boolean(rel.married);
        const rawBadge = isKidTab
          ? (ent.age_stage || "幼年期")
          : (isCompTab ? (rel.bond || ent.attitude || "伙伴") : (ent.attitude || "初识"));
        const shortBadge = String(rawBadge || "").trim();
        const badgeIsLong = shortBadge.length > 14;
        const attDetail = isKidTab ? (ent.age_stage || "幼年期") : (ent.attitude || "中立");
        const attIsWide = String(attDetail || "").length > 12;
        return `
          <div class="codex-card ${isCompTab ? "companion" : ""}" style="${isKidTab ? "border-color:rgba(234,185,109,0.5);" : ""}">
            <div class="codex-card-head">
              <div class="codex-card-identity">
                ${(() => {
                  const av = resolveEntityAvatarFallback(ent);
                  return av
                    ? `<img class="avatar" style="width:46px;height:46px;border-radius:11px;cursor:pointer;flex-shrink:0;" title="点击更换或 AI 生成头像" onclick="openAvatarStudio('entity','${escJs(ent.id)}','${escJs(ent.name)}','${escJs(av)}')" src="${esc(av)}" />`
                    : `<div class="avatar" style="width:46px;height:46px;border-radius:11px;font-size:18px;cursor:pointer;flex-shrink:0;" title="点击上传或 AI 生成头像" onclick="openAvatarStudio('entity','${escJs(ent.id)}','${escJs(ent.name)}','')">${esc(String(ent.name || "?").trim().slice(0, 1))}</div>`;
                })()}
                <div class="codex-card-meta">
                  <div class="codex-card-name">${isKidTab ? "👶" : (isMarried ? "💍" : (isCompTab ? "💞" : "👤"))} ${esc(ent.name)}</div>
                  <div class="codex-card-sub">${esc(isKidTab ? `双亲：主角 × ${ent.parent_name || "伴侣"} · ${ent.age_stage || "幼年期"}` : (ent.role || "身份待探明"))} · ${isKidTab ? "诞生" : "初遇"} F${ent.first_floor ?? "?"}</div>
                </div>
              </div>
              <div class="codex-card-topbadges">
                ${isMarried ? `<span class="tag gold">💍 配偶</span>` : ""}
                ${ent.auto_discovered ? `<span class="tag green">✨自动收录</span>` : ""}
              </div>
            </div>
            ${(!isMarried && shortBadge) ? `
              <div class="codex-card-badges">
                <span class="tag ${isCompTab ? "accent" : (isKidTab ? "gold" : "")} ${badgeIsLong ? "codex-attitude-pill" : ""}">${esc(shortBadge)}</span>
              </div>
            ` : ""}

            ${!isKidTab ? (() => {
              const ea = clampAffection(ent.affection, isCompTab ? 65 : 40);
              const isNeg = ea < 0;
              const valColor = isNeg ? "var(--red)" : (ea === 0 ? "var(--text-muted)" : "var(--pink)");
              return `
                <div>
                  <div style="display:flex;justify-content:space-between;font-size:11.5px;">
                    <span style="color:var(--text-muted);">${isNeg ? "💢 敌意 / 负好感度" : "💖 角色独立好感度"}</span>
                    <strong style="color:${valColor};">${ea} / 100</strong>
                  </div>
                  <div class="bar-track" style="height:6px;margin-top:3px;"><div class="bar-fill${isNeg ? " negative" : ""}" style="width:${Math.abs(ea)}%"></div></div>
                </div>
              `;
            })() : ""}

            ${(() => {
              const activeTpl = (window.CodexTemplateUI && typeof window.CodexTemplateUI.getActiveCodexTemplate === "function")
                ? window.CodexTemplateUI.getActiveCodexTemplate()
                : { blocks: [{ id: "basic", enabled: true }, { id: "combat", enabled: true }, { id: "events", enabled: true }, { id: "relations", enabled: true }, { id: "items", enabled: true }], custom_sections: [] };
              const blockMap = {
                basic: `
            <div class="codex-sec">
              <div class="codex-sec-title gold">📋 基本信息</div>
              <div class="codex-kv">
                <div><span style="color:var(--text-muted)">${esc(EL.trait_a)}：</span>${fmtField(ent.race)}</div>
                <div${attIsWide ? ' style="grid-column:span 2"' : ""}><span style="color:var(--text-muted)">${isKidTab ? esc(OL.stage_label) : esc(EL.attitude)}：</span>${esc(attDetail)}</div>
                ${isKidTab && ent.parent_name ? `<div style="grid-column:span 2"><span style="color:var(--text-muted)">另一半父母：</span><strong>${esc(ent.parent_name)}</strong></div>` : ""}
                <div style="grid-column:span 2"><span style="color:var(--text-muted)">${esc(EL.status)}：</span>${fmtField(ent.status, "暂无最新动向")}</div>
                <div style="grid-column:span 2"><span style="color:var(--text-muted)">${esc(EL.summary)}：</span>${fmtField(ent.summary, "待剧情刻画")}</div>
              </div>
            </div>`,
                combat: `
            <div class="codex-sec">
              <div class="codex-sec-title">${isKidTab ? esc(OL.sec2_title) : esc(EL.sec2_title)}</div>
              <div class="codex-kv">
                ${isKidTab && ent.talent ? `<div style="grid-column:span 2"><span style="color:var(--gold)">✦ ${esc(OL.talent_label)}：</span>${esc(ent.talent)}</div>` : ""}
                <div><span style="color:var(--text-muted)">${esc(EL.sec2_class)}：</span>${fmtField(cb.class)}</div>
                <div><span style="color:var(--text-muted)">${esc(EL.sec2_power)}：</span>${fmtField(cb.power)}</div>
                <div><span style="color:var(--text-muted)">${esc(EL.sec2_condition)}：</span>${esc(cb.condition || "良好")}</div>
                <div style="grid-column:span 2"><span style="color:var(--text-muted)">${esc(EL.sec2_skills)}：</span>${fmtField(cb.skills, "尚未在剧情中展现")}</div>
              </div>
            </div>`,
                events: `
            <div class="codex-sec">
              <div class="codex-sec-title">${isKidTab ? "📖 成长经历" : esc(EL.events_title)} (${evs.length})</div>
              ${evs.length
                ? `<ul class="event-list">${evs.map(ev => `<li>${esc(ev)}</li>`).join("")}</ul>`
                : `<span style="color:var(--text-muted);">暂无已记录事件</span>`}
            </div>`,
                relations: (isCompTab || isKidTab) ? `
              <div class="codex-sec">
                <div class="codex-sec-title pink">${isKidTab ? "💞 亲情与家庭关系" : esc(EL.relations_title)}</div>
                <div><span style="color:var(--text-muted)">羁绊阶段：</span><strong>${esc(rel.bond || (isKidTab ? "血脉骨肉" : "信赖伙伴"))}</strong>${isCompTab && ent.affection != null ? ` <span class="tag">好感 ${ent.affection}/100</span>` : ""}</div>
                <div style="margin-top:3px;"><span style="color:var(--text-muted)">${isKidTab ? "对父母的印象" : "对主角看法"}：</span>${esc(rel.to_player || "彼此信赖，愿意并肩同行")}</div>
                ${(rel.others && rel.others.length) ? `<div style="margin-top:4px;color:var(--text-muted);">与其他人：${rel.others.map(x => `<span class="tag">${esc(x)}</span>`).join(" ")}</div>` : ""}
              </div>` : "",
                items: (isCompTab || isKidTab) ? `
              <div class="codex-sec">
                <div class="codex-sec-title gold">${isKidTab ? "🎒 纪念与随身物品" : esc(EL.items_title)} (${items.length})</div>
                ${items.length
                  ? `<div style="display:flex;flex-wrap:wrap;gap:5px;">${items.map(it => `<span class="tag gold">${esc(it)}</span>`).join("")}</div>`
                  : `<span style="color:var(--text-muted);">暂无特殊随身物品或赠礼</span>`}
              </div>` : "",
              };
              const orderedBlocks = (Array.isArray(activeTpl.blocks) ? activeTpl.blocks : [])
                .filter(b => b && b.enabled !== false && blockMap[b.id])
                .map(b => blockMap[b.id])
                .join("");
              const customSecHtml = (window.CodexTemplateUI && typeof window.CodexTemplateUI.renderCustomSectionsHtml === "function")
                ? window.CodexTemplateUI.renderCustomSectionsHtml(ent, activeTpl)
                : "";
              return orderedBlocks + customSecHtml;
            })()}

            <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:auto;padding-top:4px;">
              ${isCompTab ? `
                ${isMarried
                  ? `<button class="btn sm primary" onclick="addChildWith('${escJs(ent.name)}')">👶 迎来子嗣</button>`
                  : `<button class="btn sm primary" onclick="marryPartner('${escJs(ent.id)}','${escJs(ent.name)}')">💍 缔结誓约</button>`}
                <button class="btn sm" onclick="changeEntityTier('${escJs(ent.id)}','character')">↩ 移回角色栏</button>
              ` : (isKidTab ? "" : `<button class="btn sm primary" onclick="changeEntityTier('${escJs(ent.id)}','companion')">💞 升为伙伴</button>`)}
              <button class="btn sm" onclick="openEntityEditModal('${escJs(ent.id)}')">✏️ 编辑</button>
              ${ent.promoted_card_id
                ? `<span class="tag accent">✓ 已转正角色卡</span>`
                : `<button class="btn sm" onclick="promoteEntity('${escJs(ent.id)}')">⭐ 转正角色卡</button>`}
              <button class="btn sm danger" title="从当前剧场图鉴中删除" onclick="deleteEntityItem('${escJs(ent.id)}','${escJs(ent.name)}')">🗑️</button>
            </div>
          </div>
        `;
      }).join("")}
    </div>
  `;
}

async function marryPartner(entityId, name) {
  const vow = prompt(`与「${name}」缔结伴侣誓约！写一句纪念誓言（可保持默认）：`, `在命运交汇的此刻许下约定，与${name}正式结为伴侣`);
  if (vow === null) return;
  await api("/api/session/marry", { entity_id: entityId, vow });
  toast(`💍 恭喜！已与「${name}」正式结为伴侣，现在可以在伙伴栏或剧情中迎来你们的子嗣啦！`);
  await refresh(true);
}

function addChildWith(parentName) {
  openEntityEditModal(null);
  document.getElementById("eeTitle").textContent = `👶 迎来与「${parentName}」的子嗣`;
  document.getElementById("eeTier").value = "offspring";
  document.getElementById("eeParent").value = parentName;
  document.getElementById("eeAgeStage").value = "幼年期";
  document.getElementById("eeRole").value = `主角与${parentName}之子嗣`;
  document.getElementById("eeBond").value = "血脉骨肉";
}

async function changeEntityTier(entityId, tier) {
  let bond = null;
  if (tier === "companion") {
    bond = prompt("设定与主角的羁绊阶段（可留空默认『信赖伙伴』）：", "信赖伙伴");
    if (bond === null) return;
  }
  await api("/api/session/entity/tier", { entity_id: entityId, tier, bond: bond || undefined });
  toast(tier === "companion" ? "💞 已晋升进入【伙伴栏】，解锁角色关系与物品信息！" : "已移回【角色栏】");
  await refresh(true);
}

async function switchCodexGenre(genreId) {
  await api("/api/session/codex_genre", { genre_id: genreId });
  toast("🎨 已切换图鉴世界观模板，字段已自动适配！");
  await refresh(true);
}

async function switchCodexSession(sid) {
  await api("/api/session/resume", { session_id: sid });
  toast("🔒 已切换到该剧本专属的独立角色图鉴！");
  await refresh(true);
}

function openPlayerEditModal() {
  const sess = DATA.active_session;
  if (!sess) return;
  const PL = (sess.codex_schema && sess.codex_schema.player) || {};
  if (PL.name) document.getElementById("peLblName").textContent = PL.name;
  if (PL.title) document.getElementById("peLblTitle").textContent = PL.title;
  if (PL.trait_a) document.getElementById("peLblTrait").textContent = PL.trait_a;
  if (PL.faction) document.getElementById("peLblFaction").textContent = PL.faction;
  if (PL.status) document.getElementById("peLblStatus").textContent = PL.status;
  if (PL.appearance) document.getElementById("peLblAppear").textContent = PL.appearance;
  if (PL.abilities_title) document.getElementById("peLblAbil").textContent = `${PL.abilities_title}（每行一条：名称|等级|描述）`;
  if (PL.items_title) document.getElementById("peLblItems").textContent = `${PL.items_title}（每行一件）`;
  const p = sess.player_profile || { basic: {}, abilities: [] };
  const pb = p.basic || {};
  document.getElementById("peName").value = pb.name || sess.persona_name || "";
  document.getElementById("peTitle").value = pb.title || "";
  document.getElementById("peRace").value = pb.race || "";
  document.getElementById("peFaction").value = pb.faction || "";
  document.getElementById("peStatus").value = pb.status || "";
  document.getElementById("peAppear").value = pb.appearance || "";
  document.getElementById("peAbilities").value = (p.abilities || []).map(a => `${a.name}|${a.level || "已掌握"}|${a.desc || ""}`).join("\n");
  document.getElementById("peItems").value = ((sess.state && sess.state.inventory) || []).join("\n");
  openModal("playerEditModal");
}

async function submitPlayerEdit() {
  const abilities = document.getElementById("peAbilities").value.split("\n").map(s => s.trim()).filter(Boolean).map(line => {
    const parts = line.split(/[|｜]/).map(x => x.trim());
    return { name: parts[0], level: parts[1] || "已掌握", desc: parts[2] || "" };
  });
  const inventory = document.getElementById("peItems").value.split("\n").map(s => s.trim()).filter(Boolean);
  await api("/api/session/player", {
    basic: {
      name: document.getElementById("peName").value.trim(),
      title: document.getElementById("peTitle").value.trim(),
      race: document.getElementById("peRace").value.trim(),
      faction: document.getElementById("peFaction").value.trim(),
      status: document.getElementById("peStatus").value.trim(),
      appearance: document.getElementById("peAppear").value.trim(),
    },
    abilities,
    inventory,
  });
  closeModal("playerEditModal");
  toast("已保存玩家栏档案");
  await refresh(true);
}

function openEntityEditModal(entityId) {
  const sess = DATA.active_session;
  const EL = (sess && sess.codex_schema && sess.codex_schema.entity) || {};
  const OL = (sess && sess.codex_schema && sess.codex_schema.offspring) || {};
  if (EL.role) document.getElementById("eeLblRole").textContent = EL.role;
  if (EL.trait_a) document.getElementById("eeLblTrait").textContent = EL.trait_a;
  if (EL.attitude) document.getElementById("eeLblAtt").textContent = EL.attitude;
  if (EL.summary) document.getElementById("eeLblSum").textContent = EL.summary;
  if (EL.status) document.getElementById("eeLblStatus").textContent = EL.status;
  if (EL.sec2_class) document.getElementById("eeLblCClass").textContent = EL.sec2_class;
  if (EL.sec2_power) document.getElementById("eeLblCPower").textContent = EL.sec2_power;
  if (EL.sec2_skills) document.getElementById("eeLblCSkills").textContent = EL.sec2_skills;
  if (OL.talent_label) document.getElementById("eeLblTalent").textContent = `${OL.talent_label}（子嗣栏填写，可选）`;
  const ent = entityId ? (sess?.entities || []).find(e => e.id === entityId) : null;
  document.getElementById("eeTitle").textContent = ent ? `🧭 编辑档案：${ent.name}` : "🧭 手动收录新人物";
  document.getElementById("eeId").value = ent ? ent.id : "";
  document.getElementById("eeName").value = ent ? ent.name : "";
  document.getElementById("eeTier").value = ent ? (ent.tier || "character") : (CODEX_SUBTAB === "companions" ? "companion" : (CODEX_SUBTAB === "offspring" ? "offspring" : "character"));
  document.getElementById("eeRole").value = ent ? (ent.role || "") : "";
  document.getElementById("eeRace").value = ent ? (ent.race || "") : "";
  document.getElementById("eeParent").value = ent ? (ent.parent_name || "") : "";
  document.getElementById("eeAgeStage").value = ent ? (ent.age_stage || "") : "";
  document.getElementById("eeTalent").value = ent ? (ent.talent || "") : "";
  document.getElementById("eeAttitude").value = ent ? (ent.attitude || "") : "初见/中立";
  document.getElementById("eeAff").value = ent && ent.affection != null ? String(ent.affection) : (CODEX_SUBTAB === "companions" ? "65" : "40");
  document.getElementById("eeAliases").value = ent ? (ent.aliases || []).join(", ") : "";
  document.getElementById("eeSummary").value = ent ? (ent.summary || "") : "";
  document.getElementById("eeStatus").value = ent ? (ent.status || "") : "";
  const cb = (ent && ent.combat) || {};
  document.getElementById("eeCombatClass").value = cb.class || "";
  document.getElementById("eeCombatPower").value = cb.power || "";
  document.getElementById("eeCombatSkills").value = cb.skills || "";
  document.getElementById("eeEvents").value = ent ? (ent.events || []).join("\n") : "";
  const rel = (ent && ent.relations) || {};
  document.getElementById("eeBond").value = rel.bond || "";
  document.getElementById("eeToPlayer").value = rel.to_player || "";
  document.getElementById("eeOthers").value = (rel.others || []).join("\n");
  document.getElementById("eeItems").value = ent ? (ent.items || []).join(", ") : "";
  if (window.CodexTemplateUI && typeof window.CodexTemplateUI.renderEntityCustomSectionsEditor === "function") {
    window.CodexTemplateUI.renderEntityCustomSectionsEditor(ent);
  }
  openModal("entityEditModal");
}

async function submitEntityEdit() {
  const name = document.getElementById("eeName").value.trim();
  if (!name) return toast("请输入人物姓名");
  const events = document.getElementById("eeEvents").value.split("\n").map(s => s.trim()).filter(Boolean);
  const others = document.getElementById("eeOthers").value.split("\n").map(s => s.trim()).filter(Boolean);
  const items = document.getElementById("eeItems").value.split(/[,，、]/).map(s => s.trim()).filter(Boolean);
  await api("/api/session/entity", {
    id: document.getElementById("eeId").value.trim() || undefined,
    name,
    kind: "NPC",
    tier: document.getElementById("eeTier").value,
    role: document.getElementById("eeRole").value.trim(),
    race: document.getElementById("eeRace").value.trim() || "未知",
    parent_name: document.getElementById("eeParent").value.trim(),
    age_stage: document.getElementById("eeAgeStage").value.trim(),
    talent: document.getElementById("eeTalent").value.trim(),
    attitude: document.getElementById("eeAttitude").value.trim() || "中立",
    affection: clampAffection(document.getElementById("eeAff").value.trim(), 0),
    aliases: document.getElementById("eeAliases").value.trim(),
    summary: document.getElementById("eeSummary").value.trim(),
    status: document.getElementById("eeStatus").value.trim(),
    combat: {
      class: document.getElementById("eeCombatClass").value.trim() || "待探明",
      power: document.getElementById("eeCombatPower").value.trim() || "未知",
      skills: document.getElementById("eeCombatSkills").value.trim() || "待观察",
    },
    events,
    relations: {
      bond: document.getElementById("eeBond").value.trim(),
      to_player: document.getElementById("eeToPlayer").value.trim(),
      others,
    },
    items,
    custom_sections: (window.CodexTemplateUI && typeof window.CodexTemplateUI.collectEntityCustomSectionsFromEditor === "function")
      ? window.CodexTemplateUI.collectEntityCustomSectionsFromEditor()
      : undefined,
  });
  closeModal("entityEditModal");
  toast(`已保存人物档案：${name}`);
  await refresh(true);
}

function _isChapterDistilled(novel, chIdx) {
  return (novel.distilled_ranges || []).some(r => chIdx >= Number(r.start) && chIdx <= Number(r.end));
}

function renderNovels() {
  const body = document.getElementById("viewBody");
  const novels = DATA.novels || [];
  if (!novels.length) {
    body.innerHTML = `
      <div class="empty-state">
        <h2>🚀 小说极速直读 & 蒸馏工坊</h2>
        <p>
          拖入任意原创小说或网文的 <strong>.epub / .docx / .txt / .md / .html 文件</strong>，即可体验 v0.6.0 全新 <strong>⚡ 极速直读模式（边跑边蒸）</strong>：<br/>
          <strong>0-Token 毫秒整章切幕</strong>（或 10% 超轻预蒸防 OOC 总纲）→ 进幕直喂 14,000 字原著吃满语感 → 换幕自动卸载旧原文并沉淀活回忆世界书，全程附带 <strong>0-Token 后期重戏人物伏笔雷达</strong>！
        </p>
        <button class="btn primary" onclick="document.getElementById('fileInput').click()">📥 导入小说并秒开极速直读</button>
      </div>
    `;
    return;
  }

  if (!SELECTED_NOVEL_ID || !novels.some(n => n.id === SELECTED_NOVEL_ID)) {
    SELECTED_NOVEL_ID = novels[0].id;
  }
  const cur = novels.find(n => n.id === SELECTED_NOVEL_ID) || novels[0];
  const chs = cur.chapters || [];
  const totalCh = cur.chapter_count || chs.length || 1;
  const maxDistilledEnd = (cur.distilled_ranges || []).reduce((mx, r) => Math.max(mx, Number(r.end || 0)), 0);
  const defStart = maxDistilledEnd > 0 && maxDistilledEnd < totalCh ? maxDistilledEnd + 1 : 1;
  const defEnd = Math.min(totalCh, defStart + 19);
  const hasTargets = Boolean(cur.targets && (cur.targets.scenario_id || cur.targets.lorebook_id));

  body.innerHTML = `
    <div style="display:flex;flex-direction:column;gap:14px;">
      <div style="padding:14px 16px;border-radius:14px;background:linear-gradient(135deg,rgba(124,92,255,0.18),rgba(90,210,157,0.10));border:1px solid rgba(124,92,255,0.42);display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="tag accent" style="font-weight:700;">v0.6.0 主打</span>
            <strong style="font-size:15px;">🚀 极速直读模式（边跑边蒸 · 免繁重逐章预蒸）</strong>
          </div>
          <label style="font-size:12px;color:var(--text-muted);display:flex;align-items:center;gap:6px;">
            每幕目标字数
            <select id="nvDrChars" style="padding:3px 8px;font-size:12px;">
              <option value="9000">9,000 字</option>
              <option value="12000" selected>12,000 字（推荐）</option>
              <option value="15000">15,000 字</option>
            </select>
          </label>
        </div>
        <div style="font-size:12.5px;color:var(--text-body);line-height:1.55;">
          当前选中 <strong>《${esc(cur.title)}》</strong>（${totalCh} 章 · ${(cur.total_chars / 10000).toFixed(1)} 万字）：纯 Python 毫秒切幕，进幕直喂原著原文吃满语感，换幕自动卸载旧原文并沉淀「活回忆世界书」，全程开启 <strong>0-Token 后期重戏人物伏笔雷达</strong>！
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <button class="btn primary" style="flex:1 1 200px;justify-content:center;padding:10px 16px;font-size:13.5px;" onclick="startDirectReadWorld('${escJs(cur.id)}', false)">🚀 0-Token 秒速直读建局（1 秒开玩）</button>
          <button class="btn" style="flex:1 1 200px;justify-content:center;padding:10px 16px;font-size:13.5px;border-color:rgba(124,92,255,0.45);" onclick="startDirectReadWorld('${escJs(cur.id)}', true)">✨ 10% 超轻预蒸 + 90% 边跑边蒸</button>
          <button class="btn sm" onclick="document.getElementById('fileInput').click()">📥 再导入新小说</button>
        </div>
        <div id="nvDistillBox" style="display:none;padding:9px 11px;border-radius:9px;background:rgba(90,210,157,0.10);border:1px solid rgba(90,210,157,0.4);font-size:12px;"></div>
      </div>

      ${(() => {
        const renderNovelChips = (arr) => `<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;">${arr.map(n => `
          <div class="codex-subtab ${n.id === cur.id ? "active" : ""}" style="display:inline-flex;align-items:center;gap:8px;" onclick="SELECTED_NOVEL_ID='${escJs(n.id)}';NOVEL_CHAPTER_PAGE=1;renderNovels()">
            <span>${n.source_format === "tavern_story" ? "✍️" : "📖"} ${esc(n.title)}</span>
            <span class="tag">${n.chapter_count}章 · ${(n.total_chars / 10000).toFixed(1)}万字</span>
            <button class="btn sm danger" style="padding:1px 5px;" title="删除小说切片" onclick="event.stopPropagation();deleteNovel('${escJs(n.id)}')">✕</button>
          </div>
        `).join("")}</div>`;
        if (window.AssetGroups && novels.length >= 1) {
          return window.AssetGroups.renderGroupedView({
            viewId: "novels",
            viewTitle: "小说书库",
            items: novels,
            getItemId: n => n.id,
            getItemLabel: n => n.title || n.id,
            searchPlaceholder: "搜书名、格式…",
            getSearchText: n => `${n.title || ""} ${n.id || ""} ${n.source_format || ""}`,
            getGroup: n => {
              const isCur = n.id === cur.id;
              if (n.source_format === "tavern_story") {
                return { key: "tavern_story", label: "我的跑团作品", icon: "✍️", order: 5, priority: isCur };
              }
              const hasDistill = (n.distilled_ranges || []).length > 0 || Boolean(n.targets && (n.targets.scenario_id || n.targets.lorebook_id));
              if (hasDistill) {
                return { key: "distilled", label: "已蒸馏 / 直读原著", icon: "✅", order: 10, priority: isCur };
              }
              return { key: "raw_local", label: "待处理本地小说", icon: "📚", order: 20, priority: isCur };
            },
            renderItems: renderNovelChips,
            onRerender: () => renderNovels(),
          });
        }
        return renderNovelChips(novels);
      })()}

      <div class="codex-grid novel-workshop-grid">
        <div class="codex-card">
          <div class="novel-title-row">
            <div style="min-width:0;">
              <div style="font-size:16px;font-weight:700;word-break:break-word;">📖 《${esc(cur.title)}》</div>
              <div style="font-size:11.5px;color:var(--text-muted);">编码：${esc(cur.encoding || "utf-8")} · 共 ${totalCh} 章 · ${(cur.total_chars / 10000).toFixed(2)} 万字 · 全本约 ${(cur.est_tokens / 10000).toFixed(1)} 万 Token</div>
            </div>
            ${(cur.distilled_ranges || []).length
              ? `<span class="tag green novel-distill-tag">✅ 已蒸馏 ${cur.distilled_ranges.map(r => `${r.start}-${r.end}章`).join("、")}</span>`
              : `<span class="tag gold">待蒸馏</span>`}
          </div>

          ${(cur.top_terms && cur.top_terms.length) ? `
            <div class="codex-sec">
              <div class="codex-sec-title">🔍 本地 0-Token 预提取高频候选词（供世界书参考）</div>
              <div style="display:flex;flex-wrap:wrap;gap:5px;">
                ${cur.top_terms.slice(0, 18).map(t => `<span class="tag accent">${esc(t)}</span>`).join("")}
              </div>
            </div>
          ` : ""}

          <div class="codex-sec" style="display:flex;flex-direction:column;gap:8px;">
            <div class="codex-sec-title gold">⚡ 选卷切片与 Token 预算控制</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;">
              <button class="btn sm" onclick="setNovelRange(1, Math.min(${totalCh}, 10))">前 10 章</button>
              <button class="btn sm" onclick="setNovelRange(1, Math.min(${totalCh}, 20))">前 20 章（推荐）</button>
              <button class="btn sm" onclick="setNovelRange(1, Math.min(${totalCh}, 30))">前 30 章</button>
              ${maxDistilledEnd > 0 && maxDistilledEnd < totalCh ? `<button class="btn sm primary" onclick="setNovelRange(${maxDistilledEnd + 1}, Math.min(${totalCh}, ${maxDistilledEnd + 20}))">▶ 下一批未蒸馏 (${maxDistilledEnd + 1}~${Math.min(totalCh, maxDistilledEnd + 20)})</button>` : ""}
              <button class="btn sm" onclick="setNovelRange(1, ${totalCh})">全本 (${totalCh}章)</button>
            </div>
            <div class="novel-range-grid">
              <div class="form-row"><label>起始章</label><input id="nvStart" type="text" value="${defStart}" oninput="updateNovelBudget()" /></div>
              <div class="form-row"><label>结束章</label><input id="nvEnd" type="text" value="${defEnd}" oninput="updateNovelBudget()" /></div>
              <div class="form-row">
                <label>蒸馏模式</label>
                <select id="nvMode">
                  <option value="create" ${hasTargets ? "" : "selected"}>✨ 首次生成全套四件套</option>
                  <option value="append" ${hasTargets ? "selected" : ""}>➕ 增量追加到已有剧本与世界书</option>
                </select>
              </div>
            </div>
            <div id="nvBudgetBar" style="padding:7px 9px;border-radius:8px;background:rgba(155,135,245,0.1);border:1px solid var(--border);font-size:12px;"></div>
            <div class="form-row"><label>主角开局身份偏好（可选）</label><input id="nvRole" type="text" placeholder="例如：作为原著主角 / 作为身怀系统的无名外门弟子穿越者..." /></div>
            <div class="form-row"><label>补充偏好（可选）</label><input id="nvNote" type="text" placeholder="例如：偏暗黑悬疑文风 / 重点收录女配角档案..." /></div>
            ${typeof isApiMode === "function" && isApiMode()
              ? `
                <div style="display:flex;gap:8px;flex-wrap:wrap;">
                  <button class="btn primary novel-distill-submit" style="flex:1;" onclick="startApiNovelDistill('${escJs(cur.id)}')">⚡ 传统逐章精蒸四件套</button>
                  <button class="btn" style="padding:9px 12px;" onclick="prepareAndCopyDistill('${escJs(cur.id)}')" title="复制切片指令给 Antigravity">📋 复制指令</button>
                </div>
              `
              : `<button class="btn primary novel-distill-submit" onclick="prepareAndCopyDistill('${escJs(cur.id)}')">📋 生成精炼切片并复制蒸馏指令（发往反重力）</button>`}
          </div>
        </div>

        <div class="codex-card" style="max-height:560px;">
          ${(() => {
            const pageSize = 100;
            const totalPages = Math.max(1, Math.ceil(chs.length / pageSize));
            if (NOVEL_CHAPTER_PAGE < 1) NOVEL_CHAPTER_PAGE = 1;
            if (NOVEL_CHAPTER_PAGE > totalPages) NOVEL_CHAPTER_PAGE = totalPages;
            const pStart = (NOVEL_CHAPTER_PAGE - 1) * pageSize;
            const pageChs = chs.slice(pStart, pStart + pageSize);
            const pagerHtml = totalPages > 1 ? `
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:6px;font-size:11.5px;">
                <button class="btn sm" ${NOVEL_CHAPTER_PAGE <= 1 ? "disabled" : ""} onclick="NOVEL_CHAPTER_PAGE=Math.max(1,NOVEL_CHAPTER_PAGE-1);renderNovels()">◀ 上一页</button>
                <span style="color:var(--text-muted);">第 ${NOVEL_CHAPTER_PAGE} / ${totalPages} 页（#${pStart + 1}～#${Math.min(chs.length, pStart + pageSize)} 章）</span>
                <button class="btn sm" ${NOVEL_CHAPTER_PAGE >= totalPages ? "disabled" : ""} onclick="NOVEL_CHAPTER_PAGE=Math.min(${totalPages},NOVEL_CHAPTER_PAGE+1);renderNovels()">下一页 ▶</button>
              </div>
            ` : "";
            return `
              <div class="codex-sec-title"><span>📑 章节目录预览（共 ${chs.length} 章）</span><span style="color:var(--text-muted);font-weight:400;">点击章节快速设为起点</span></div>
              ${pagerHtml}
              <div style="overflow-y:auto;display:flex;flex-direction:column;gap:5px;padding-right:4px;">
                ${pageChs.map(c => {
                  const done = _isChapterDistilled(cur, c.index);
                  return `
                    <div style="padding:6px 8px;border-radius:8px;background:var(--bg-sub);border:1px solid ${done ? "rgba(90,210,157,0.35)" : "var(--border)"};cursor:pointer;font-size:11.5px;" onclick="setNovelRange(${c.index}, Math.min(${totalCh}, ${c.index + 19}))">
                      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
                        <strong>#${c.index} ${esc(c.title)}</strong>
                        <span class="tag ${done ? "green" : ""}">${done ? "✅ 已蒸馏" : `${c.chars}字`}</span>
                      </div>
                      <div style="color:var(--text-muted);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;">${esc(c.preview)}</div>
                    </div>
                  `;
                }).join("")}
              </div>
            `;
          })()}
        </div>
      </div>
    </div>
  `;
  updateNovelBudget();
}

function setNovelRange(s, e) {
  const sEl = document.getElementById("nvStart");
  const eEl = document.getElementById("nvEnd");
  if (sEl) sEl.value = String(s);
  if (eEl) eEl.value = String(e);
  updateNovelBudget();
}

function updateNovelBudget() {
  const bar = document.getElementById("nvBudgetBar");
  const cur = (DATA?.novels || []).find(n => n.id === SELECTED_NOVEL_ID);
  if (!bar || !cur) return;
  const s = Math.max(1, Number(document.getElementById("nvStart")?.value || 1));
  const e = Math.max(s, Number(document.getElementById("nvEnd")?.value || s));
  const sel = (cur.chapters || []).filter(c => c.index >= s && c.index <= e);
  const chars = sel.reduce((a, c) => a + Number(c.chars || 0), 0);
  const toks = sel.reduce((a, c) => a + Number(c.est_tokens || 0), 0);
  let badge = `<span class="tag green">🟢 极省流推荐</span>`;
  if (toks > 120000) badge = `<span class="tag" style="color:var(--red);border-color:var(--red);">🔴 篇幅较大，强烈建议缩减至 10~25 章分批蒸馏</span>`;
  else if (toks > 60000) badge = `<span class="tag gold">🟡 中等消耗，适合单次按卷蒸馏</span>`;
  bar.innerHTML = `已选 <strong>${sel.length} 章</strong>（第 ${s}～${e} 章）· 约 <strong>${(chars / 10000).toFixed(2)} 万字</strong> · 预估 <strong>~${(toks / 10000).toFixed(1)} 万 Token</strong> &nbsp;${badge}`;
}

async function prepareAndCopyDistill(novelId) {
  const start_ch = Number(document.getElementById("nvStart")?.value || 1);
  const end_ch = Number(document.getElementById("nvEnd")?.value || start_ch);
  const mode = document.getElementById("nvMode")?.value || "create";
  const player_role = document.getElementById("nvRole")?.value.trim() || "";
  const extra_note = document.getElementById("nvNote")?.value.trim() || "";
  const res = await api("/api/novel/prepare_distill", { novel_id: novelId, start_ch, end_ch, mode, player_role, extra_note });
  await _copyText(res.prompt);
  toast(`📋 已切出第 ${res.start_ch}～${res.end_ch} 章并复制蒸馏指令！去 Antigravity 聊天框按 Ctrl+V 回车即可自动生成全套世界观！`);
}

async function deleteNovel(novelId) {
  if (!confirm(`确定删除小说工坊里的切片缓存 ${novelId} 吗？（已生成的世界书/剧本不会受影响）`)) return;
  await api("/api/novel/delete", { novel_id: novelId });
  if (SELECTED_NOVEL_ID === novelId) SELECTED_NOVEL_ID = null;
  toast("已删除小说切片缓存");
  await refresh(true);
}

function renderScenarios() {
  const body = document.getElementById("viewBody");
  const scenarios = DATA.scenarios || [];
  const charMap = Object.fromEntries((DATA.characters || []).map(c => [c.id, c.name]));
  const qgScenHtml = window.QuickGenUI && typeof window.QuickGenUI.renderQuickGenBannerHtml === "function"
    ? window.QuickGenUI.renderQuickGenBannerHtml("scenario")
    : "";
  if (!scenarios.length) {
    body.innerHTML = `${qgScenHtml}<div class="empty-state"><h2>还没有剧本喔～</h2><p style="margin-bottom:14px;">在上方输入一句话让 AI 生成知名 IP 剧本，或点击右上角「＋ 创建自定义剧本」！</p><button class="btn sm" type="button" onclick="if(typeof restoreDefaultBuiltins==='function') restoreDefaultBuiltins()">♻️ 恢复默认内置预设</button></div>`;
    return;
  }
  body.innerHTML = `
    ${qgScenHtml}
    <div class="panel-box" style="margin-bottom:14px;font-size:12.5px;color:var(--text-muted);display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;">
      <div style="flex:1 1 320px;">
        📜 <strong style="color:var(--text);">章节剧本导演模式：</strong>按剧本章节一幕一幕推进（支持从任意章节切入或顺序连载通关），沿途首次登场的人物会自动收录进右侧「👥 邂逅人物图鉴」。
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;flex-shrink:0;">
        <button class="btn sm" type="button" onclick="if(typeof restoreDefaultBuiltins==='function') restoreDefaultBuiltins()" title="清空已删除内置资产记录并补齐缺失的默认剧本/角色/世界书/预设">♻️ 恢复默认内置预设</button>
        <button class="btn sm primary" style="flex-shrink:0;" onclick="switchTab('novels')">🚀 从小说秒开极速直读</button>
      </div>
    </div>
    ${(() => {
      const renderScenarioCards = (arr) => `<div class="card-grid">${arr.map(sc => {
        const acts = sc.acts || [];
        const cat = sc.category || "自定义";
        const actOpts = acts.map(a => `<option value="${esc(a.id)}">${esc(a.title)}</option>`).join("");
        return `
          <div class="char-tile">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
              <div style="min-width:0;">
                <div style="font-weight:700;font-size:15px;">📜 ${esc(sc.name)}</div>
                <div style="font-size:11.5px;color:var(--text-muted);">${esc(sc.world || "通用世界观")} · 领衔：${esc(charMap[sc.recommended_char] || sc.recommended_char || "默认")}</div>
              </div>
              <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end;flex-shrink:0;">
                ${sc.direct_read_mode ? `<span class="tag accent">⚡ 极速直读</span>` : ""}
                <span class="tag ${cat === "主线" ? "gold" : "accent"}">${esc(cat)} · ${acts.length}章</span>
              </div>
            </div>
            <div style="font-size:12.5px;color:var(--text-body);line-height:1.55;">${esc(sc.summary || sc.description || "")}</div>
            ${(() => {
              const bb = sc.book_binding && typeof sc.book_binding === "object" ? sc.book_binding : null;
              const nid = String(sc.source_novel_id || sc.source_novel || "").trim();
              if (!bb && !sc.direct_read_mode && !nid) return "";
              const novels = DATA.novels || [];
              const matched = nid ? novels.find(n => n.id === nid) : null;
              const recTitle = (bb && bb.recommended_book_title) || (matched && matched.title) || sc.name || "原著";
              if (matched) {
                return `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;padding:5px 8px;border-radius:8px;background:var(--badge-green-bg);border:1px solid var(--badge-green-bd);font-size:11.5px;color:var(--badge-green-fg);">
                  <span>📚 已挂载本地原著：<strong>${esc(matched.title || nid)}</strong></span>
                  <button class="btn sm" type="button" onclick="if(window.wsOpenBindNovelModal)wsOpenBindNovelModal('${escJs(sc.id)}')">更换</button>
                </div>`;
              }
              return `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;padding:5px 8px;border-radius:8px;background:var(--badge-accent-bg);border:1px solid var(--badge-accent-bd);font-size:11.5px;color:var(--badge-accent-fg);">
                <span>📚 支持挂载本地原著《${esc(recTitle)}》解锁原著直读（不挂也能直接玩）</span>
                <button class="btn sm primary" type="button" onclick="if(window.wsOpenBindNovelModal)wsOpenBindNovelModal('${escJs(sc.id)}')">🔗 挂载原著</button>
              </div>`;
            })()}
            <div style="display:flex;flex-direction:column;gap:3px;max-height:145px;overflow-y:auto;background:var(--bg-sub);border:1px solid var(--border);border-radius:8px;padding:7px 9px;">
              <div style="font-size:11px;color:var(--accent);font-weight:600;margin-bottom:2px;">章节目录（顺序连载，自动收录沿途登场人物）</div>
              ${acts.map(a => `<div style="font-size:11.5px;color:var(--text-muted);">${esc(a.title)}</div>`).join("")}
            </div>
            <div style="display:flex;flex-direction:column;gap:7px;margin-top:auto;padding-top:6px;">
              <select id="scStartAct_${esc(sc.id)}" style="width:100%;min-width:0;" title="选择起始章节">${actOpts}</select>
              <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
                <button class="btn primary" style="flex:1 1 112px;justify-content:center;" onclick="startScenario('${escJs(sc.id)}')">▶ 开始主线</button>
                <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">
                  ${window.ScenarioEditorUI && typeof window.ScenarioEditorUI.renderCardActionsHtml === "function" ? window.ScenarioEditorUI.renderCardActionsHtml(sc) : ""}
                  <button class="btn sm" style="flex-shrink:0;" title="一键打包导出为 .agypack.zip 世界线整合包（含关联角色/世界书/人设/规则）" onclick="exportWorldPack('${escJs(sc.id)}')">📦</button>
                  <button class="btn sm danger" style="flex-shrink:0;" title="删除剧本" onclick="deleteScenarioItem('${escJs(sc.id)}','${escJs(sc.name)}')">🗑️</button>
                </div>
              </div>
            </div>
          </div>
        `;
      }).join("")}</div>`;
      if (window.AssetGroups) {
        return window.AssetGroups.renderGroupedView({
          viewId: "scenarios",
          viewTitle: "剧本库",
          items: scenarios,
          getItemId: sc => sc.id,
          getItemLabel: sc => sc.name || sc.id,
          searchPlaceholder: "搜剧本名、世界观、简介…",
          getSearchText: sc => `${sc.name || ""} ${sc.world || ""} ${sc.category || ""} ${sc.summary || sc.description || ""} ${charMap[sc.recommended_char] || ""}`,
          getGroup: sc => {
            if (sc.direct_read_mode || sc.source_novel_id || sc.source_novel) {
              return { key: "direct_read", label: "极速直读 / 穿书剧本", icon: "⚡", order: 2 };
            }
            return window.AssetGroups.normalizeWorldGroup(sc.world || sc.category || "通用剧本");
          },
          renderItems: renderScenarioCards,
          onRerender: () => renderScenarios(),
        });
      }
      return renderScenarioCards(scenarios);
    })()}
  `;
}

async function startScenario(scenarioId) {
  if (_guardStreamingSwitch()) return;
  const actSel = document.getElementById(`scStartAct_${scenarioId}`);
  const start_act = actSel ? actSel.value : null;
  if (typeof openLaunchSetupModal === "function") {
    openLaunchSetupModal({ mode: "scenario", scenarioId, startAct: start_act });
    return;
  }
  await api("/api/session/start", { scenario_id: scenarioId, start_act });
  if (typeof setStageDisplayMode === "function") setStageDisplayMode("scroll", { silent: true });
  const apiOn = typeof isApiMode === "function" && isApiMode();
  toast(apiOn
    ? "📜 剧本已开局！右侧已加载章节进度条，直接在下方输入或点击选项即可开始游玩！"
    : "📜 剧本已开局！右侧已加载章节进度条，快去 Antigravity 聊天框发「进入酒馆，接当前局」吧！");
  ACTIVE_TAB = "stage";
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === "stage"));
  await refresh(true);
}

function openScenarioModal() {
  const sel = document.getElementById("scChar");
  sel.innerHTML = (DATA.characters || []).map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join("");
  openModal("scenarioModal");
}

async function submitNewScenario() {
  const name = document.getElementById("scName").value.trim();
  if (!name) return toast("请输入剧本名称");
  const rawActs = document.getElementById("scActs").value.split("\n").map(s => s.trim()).filter(Boolean);
  const acts = rawActs.length
    ? rawActs.map((line, i) => ({ id: `act${i + 1}`, title: line, goal: line }))
    : [{ id: "act1", title: "第一幕 · 序章", goal: "展开调查并推进主线" }];
  const cast_pool = document.getElementById("scPool").value.split("\n").map(s => s.trim()).filter(Boolean);
  const rawClock = document.getElementById("scClock").value.trim();
  let clock = null;
  if (rawClock) {
    const parts = rawClock.split(/[:：]/).map(s => s.trim());
    if (parts.length >= 2) {
      const val = Number(parts[1]) || 24;
      clock = { label: parts[0], current: val, max: val, unit: parts[2] || "", direction: "down" };
    }
  }
  const activePid = DATA.config.active_persona || "default_user";
  const pObj = (DATA.personas || []).find(p => p.id === activePid);
  await api("/api/scenario/save", {
    name,
    world: document.getElementById("scWorld").value.trim() || "自定义世界观",
    summary: document.getElementById("scSummary").value.trim(),
    recommended_char: document.getElementById("scChar").value,
    recommended_persona: activePid,
    recommended_lorebooks: (pObj && pObj.default_lorebooks) || [],
    recommended_preset: (pObj && pObj.default_preset) || DATA.config.default_preset || "galgame_sweet",
    opening: document.getElementById("scOpening").value.trim(),
    clock,
    acts,
    cast_pool,
    director_rules: [
      "顺着当前分幕大纲推进主线，同时允许玩家自由偏航与创意破局。",
      "剧情中凡是首次登场的未收录新角色，立刻用 --npc 自动建档收录进人物图鉴！"
    ],
  });
  closeModal("scenarioModal");
  toast(`已保存自定义剧本：${name}`);
  await refresh(true);
}

async function promoteEntity(entityId) {
  const res = await api("/api/session/entity/promote", { entity_id: entityId, add_to_cast: true });
  toast(`⭐ 已将「${res.card.name}」转正为永久角色卡并拉入同台群聊！`);
  await refresh(true);
}

function renderCharacters() {
  const body = document.getElementById("viewBody");
  const chars = [...(DATA.characters || [])].sort((a, b) => {
    const aw = (a.tags || []).includes("世界卡") ? 0 : 1;
    const bw = (b.tags || []).includes("世界卡") ? 0 : 1;
    return aw - bw;
  });
  const personas = DATA.personas || [];
  const activePid = DATA.config.active_persona || (personas[0] && personas[0].id) || "default_user";
  const pOpts = personas.map(p => `<option value="${esc(p.id)}" ${p.id === activePid ? "selected" : ""}>👤 ${esc(p.name)}${p.world ? ` · ${esc(p.world)}` : ""}</option>`).join("");
  const qgCharHtml = window.QuickGenUI && typeof window.QuickGenUI.renderQuickGenBannerHtml === "function"
    ? window.QuickGenUI.renderQuickGenBannerHtml("character")
    : "";
  body.innerHTML = `
    ${qgCharHtml}
    <div class="panel-box" style="margin-bottom:14px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px;">
      <div style="font-size:12.5px;">
        <strong>开局身份（玩家人设卡）：</strong>
        <span style="color:var(--text-muted);">开局将自动采用所选人设卡及其绑定的世界书与文风预设</span>
      </div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
        <select id="launchPersonaSel" onchange="selectPersona(this.value, false)">${pOpts}</select>
        <button class="btn sm" onclick="switchTab('settings')">管理人设卡</button>
        <button class="btn sm primary" onclick="if(typeof openCharEditorModal==='function') openCharEditorModal(null)">➕ 新建角色卡</button>
      </div>
    </div>
    ${(() => {
      const renderCharCards = (arr) => `<div class="card-grid">${arr.map(c => {
        const isWorldCard = (c.tags || []).includes("世界卡");
        const av = c.avatar
          ? `<img class="avatar" style="width:52px;height:52px;border-radius:12px;cursor:pointer;" title="点击上传或 AI 生成头像" onclick="openAvatarStudio('character','${escJs(c.id)}','${escJs(c.name)}','${escJs(c.avatar)}')" src="${esc(c.avatar)}" />`
          : `<div class="avatar" style="width:52px;height:52px;border-radius:12px;font-size:22px;cursor:pointer;" title="点击上传或 AI 生成头像" onclick="openAvatarStudio('character','${escJs(c.id)}','${escJs(c.name)}','')">${isWorldCard ? "🌍" : "✦"}</div>`;
        const gList = [c.first_mes, ...(c.alternate_greetings || [])];
        const gOpts = gList
          .map((txt, i) => {
            const clean = String(txt || "").replace(/\s+/g, " ").trim();
            return `<option value="${i}" title="${esc(clean)}">开场白 #${i + 1}</option>`;
          }).join("") + `<option value="custom">✨ 自定义开场…</option>`;
        const firstPreview = String(gList[0] || "").replace(/\s+/g, " ").trim();
        return `
          <div class="char-tile" style="${isWorldCard ? "border-color:rgba(234,185,109,0.65);box-shadow:0 0 0 1px rgba(234,185,109,0.25);" : ""}">
            <div style="display:flex;gap:12px;align-items:center;">
              ${av}
              <div style="min-width:0;">
                <div style="font-weight:700;font-size:15px;">${esc(c.name)}</div>
                <div style="font-size:11.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(c.personality || "自定义角色卡")}</div>
              </div>
            </div>
            <div style="font-size:12.5px;color:var(--text-body);line-height:1.55;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;">${esc(c.description || "暂无简介")}</div>
            <div style="display:flex;flex-wrap:wrap;gap:5px;">
              ${(c.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join("")}
              ${c.has_character_book ? `<span class="tag accent">📖 内嵌世界书</span>` : ""}
            </div>
            <div id="gprev_${esc(c.id)}" style="font-size:11.5px;color:var(--text-body);line-height:1.5;background:var(--bg-sub);border:1px solid var(--border);border-radius:8px;padding:7px 9px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;${gList.length > 1 ? "cursor:pointer;" : ""}" ${gList.length > 1 ? `title="点击可视化预览并挑选全部 ${gList.length} 条开场白" onclick="if(typeof openGreetingPickerModal==='function') openGreetingPickerModal('${escJs(c.id)}')"` : ""}>
              「${esc(firstPreview || "默认开场白")}」
            </div>
            <div style="display:flex;flex-direction:column;gap:7px;margin-top:auto;padding-top:4px;">
              <div style="display:flex;gap:6px;align-items:center;">
                <select id="greet_${esc(c.id)}" style="flex:1;min-width:0;" onchange="updateGreetPreview('${escJs(c.id)}', this.value)">${gOpts}</select>
                ${gList.length > 1 ? `<button class="btn sm" style="flex-shrink:0;white-space:nowrap;" title="可视化预览全部 ${gList.length} 条开场白并一键开局" onclick="if(typeof openGreetingPickerModal==='function') openGreetingPickerModal('${escJs(c.id)}')">🎭 ${gList.length}条</button>` : ""}
              </div>
              <div style="display:flex;gap:6px;align-items:center;">
                <button class="btn primary" style="flex:1;justify-content:center;min-width:0;" onclick="startWithChar('${escJs(c.id)}')">▶ 开局</button>
                <button class="btn sm" style="flex-shrink:0;" title="自由编辑角色卡（名称/人设/多开场白/提示词）" onclick="if(typeof openCharEditorModal==='function') openCharEditorModal('${escJs(c.id)}')">✏️</button>
                <button class="btn sm" style="flex-shrink:0;" title="导出 SillyTavern V2 PNG 角色卡图片" onclick="exportCharacterPng('${escJs(c.id)}')">🖼️</button>
                <button class="btn sm danger" style="flex-shrink:0;" title="删除角色卡" onclick="deleteCharacterItem('${escJs(c.id)}','${escJs(c.name)}')">🗑️</button>
              </div>
            </div>
          </div>
        `;
      }).join("")}</div>`;
      if (window.AssetGroups) {
        const linkMaps = window.AssetGroups.buildScenarioLinkMaps(DATA);
        return window.AssetGroups.renderGroupedView({
          viewId: "characters",
          viewTitle: "角色卡库",
          items: chars,
          getItemId: c => c.id,
          getItemLabel: c => c.name || c.id,
          searchPlaceholder: "搜角色名、人设、标签…",
          getSearchText: c => `${c.name || ""} ${c.personality || ""} ${c.description || ""} ${(c.tags || []).join(" ")}`,
          getGroup: c => {
            if ((c.tags || []).includes("世界卡")) {
              return { key: "world_cards", label: "世界卡（多角色群像）", icon: "🌍", order: 0, priority: true };
            }
            if (linkMaps.charToWorld[c.id]) return linkMaps.charToWorld[c.id];
            const firstTag = (c.tags || []).find(t => t && t !== "角色" && t !== "原创");
            if (c.world || firstTag) {
              return window.AssetGroups.normalizeWorldGroup(c.world || firstTag);
            }
            return { key: "standalone", label: "独立角色卡", icon: "🎭", order: 50 };
          },
          renderItems: renderCharCards,
          onRerender: () => renderCharacters(),
        });
      }
      return renderCharCards(chars);
    })()}
  `;
}

function renderLorebooks() {
  const body = document.getElementById("viewBody");
  const books = DATA.lorebooks || [];
  const cfgPreload = Boolean(DATA.config && DATA.config.preload_all_lore);
  const sess = DATA.active_session;
  const sessPreload = sess ? sess.preload_all_lore : null;
  const isDirectRead = Boolean(sess && sess.scenario && sess.scenario.direct_read_mode);
  const rawEffectivePreload = (sessPreload === true || sessPreload === false) ? sessPreload : cfgPreload;
  const effectivePreload = isDirectRead ? false : rawEffectivePreload;
  const sessSelVal = sessPreload === true ? "true" : (sessPreload === false ? "false" : "inherit");

  body.innerHTML = `
    <div class="panel-box" style="margin-bottom:14px;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
        <h3 style="margin:0;"><span>🧠 世界书加载策略（全局默认）</span></h3>
        <span class="tag ${effectivePreload ? "gold" : "green"}">
          ${isDirectRead
            ? "🛡️ 当前生效：精准触发（直读模式不启用全量预载）"
            : `当前生效：${effectivePreload ? "⚡ 全量预载 · 极限省流" : "🛡️ 精准触发 · 防剧透"}${sess && (sessPreload === true || sessPreload === false) ? "（本局单独覆写）" : ""}`}
        </span>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;">
        <div onclick="setLorePreloadMode(false, 'global')" style="cursor:pointer;padding:10px 12px;border-radius:10px;border:1px solid ${!cfgPreload ? "var(--accent)" : "var(--border)"};background:${!cfgPreload ? "var(--accent-soft)" : "var(--bg-sub)"};transition:border-color 0.15s;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
            <strong style="font-size:13px;">🛡️ 精准触发 · 防剧透（默认推荐）</strong>
            ${!cfgPreload ? `<span class="tag green">已启用</span>` : `<span class="tag">点击切换</span>`}
          </div>
          <div style="font-size:11.5px;color:var(--text-muted);line-height:1.55;">仅常驻（Constant）词条进静态缓存；其余词条严格按关键词、次级限定、延迟楼层与冷却动态触发，防悬疑/后期设定剧透，并减少每轮干扰噪声。</div>
        </div>
        <div onclick="setLorePreloadMode(true, 'global')" style="cursor:pointer;padding:10px 12px;border-radius:10px;border:1px solid ${cfgPreload ? "var(--gold, #eab96d)" : "var(--border)"};background:${cfgPreload ? "rgba(234,185,109,0.12)" : "var(--bg-sub)"};transition:border-color 0.15s;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
            <strong style="font-size:13px;">⚡ 全量预载 · 极限省流</strong>
            ${cfgPreload ? `<span class="tag gold">已启用</span>` : `<span class="tag">点击切换</span>`}
          </div>
          <div style="font-size:11.5px;color:var(--text-muted);line-height:1.55;">将 64,000 字内已解锁的词条提前装入系统静态缓存，追求 95%+ 前缀缓存命中率且无漏触发风险；适合纯世界观百科、不涉及隐藏剧透的大长篇。</div>
        </div>
      </div>
      ${sess ? `
        <div style="margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;font-size:12px;">
          <span style="color:var(--text-muted);">当前存档「<strong style="color:var(--text);">${esc(sess.character_name || sess.id)}</strong>」${isDirectRead ? `<span class="tag" style="margin-left:6px;">📖 直读模式不启用全量预载</span>` : "单独覆写（不影响其他存档）："}</span>
          ${isDirectRead
            ? `<span style="font-size:11.5px;color:var(--text-muted);">小说直读存档已强制使用精准触发防后续剧透；全局开关仅对非直读跑团存档生效。</span>`
            : `<select onchange="setLorePreloadMode(this.value === 'inherit' ? null : (this.value === 'true'), 'session')" style="max-width:240px;">
            <option value="inherit" ${sessSelVal === "inherit" ? "selected" : ""}>跟随全局（当前为${cfgPreload ? "全量预载" : "精准防剧透"}）</option>
            <option value="false" ${sessSelVal === "false" ? "selected" : ""}>🛡️ 仅本局：精准触发 · 防剧透</option>
            <option value="true" ${sessSelVal === "true" ? "selected" : ""}>⚡ 仅本局：全量预载 · 极限省流</option>
          </select>`}
        </div>
      ` : ""}
    </div>
    <div class="panel-box" style="margin-bottom:16px;">
      <h3><span>🧪 世界书触发模拟器（测试关键词 / 次级限定 / 递归联动）</span></h3>
      <div style="display:flex;gap:8px;">
        <input id="loreTestInput" type="text" style="flex:1" placeholder="输入一句玩家台词，例如：我想打听午夜电车和记忆残页..." />
        <button class="btn primary" onclick="runLoreTest()">立即测试触发</button>
      </div>
      <div id="loreTestResult" style="margin-top:10px;"></div>
    </div>
    <div id="loreManagerMount"></div>
    ${window.LoreManagerUI ? "" : books.map(b => `
      <div style="margin-bottom:20px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;">
          <h3 style="margin:0;font-size:14px;">📚 ${esc(b.name)} <span class="tag">${esc(b.id)}</span></h3>
          <button class="btn sm danger" onclick="deleteLorebookItem('${escJs(b.id)}','${escJs(b.name)}')">🗑️ 删除整本</button>
        </div>
        ${(b.entries || []).map(e => `
          <div class="lore-entry ${e.enabled ? "" : "disabled"}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
              <div>
                <strong>${esc(e.comment)}</strong>
                ${e.constant ? `<span class="tag gold">常驻 Constant</span>` : ""}
                ${e.sticky ? `<span class="tag green">Sticky ${e.sticky}轮</span>` : ""}
                ${e.cooldown ? `<span class="tag">CD ${e.cooldown}轮</span>` : ""}
                ${e.selective && (e.secondary_keys || []).length ? `<span class="tag accent">${esc(e.selective_logic)}: ${esc(e.secondary_keys.join(", "))}</span>` : ""}
              </div>
              <div style="display:flex;align-items:center;gap:8px;">
                <label style="font-size:12px;display:flex;align-items:center;gap:5px;">
                  <input type="checkbox" ${e.enabled ? "checked" : ""} onchange="toggleLoreEntry('${escJs(b.id)}','${escJs(e.uid)}',this.checked)" /> 启用
                </label>
                <button class="btn sm danger" title="删除此词条" onclick="deleteLoreEntryItem('${escJs(b.id)}','${escJs(e.uid)}','${escJs(e.comment)}')">🗑️</button>
              </div>
            </div>
            <div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">关键词：${(e.keys || []).length ? esc(e.keys.join(" · ")) : "（无，常驻触发）"}</div>
            <div style="font-size:12.5px;color:var(--text-body);line-height:1.55;">${esc(e.content)}</div>
          </div>
        `).join("")}
      </div>
    `).join("")}
  `;
  if (window.LoreManagerUI && typeof window.LoreManagerUI.mount === "function") {
    window.LoreManagerUI.mount(document.getElementById("loreManagerMount"), {
      onMutated: () => refresh(true),
    });
  }
}

function _updateFactsInjectWarnUi() {
  const el = document.getElementById("cfgFactsInjectLimit");
  const warnEl = document.getElementById("cfgFactsInjectWarn");
  if (!el || !warnEl) return;
  const n = parseInt(el.value, 10);
  warnEl.style.display = Number.isFinite(n) && n > 50 ? "block" : "none";
}

function renderMemoryDistillSettingsCard() {
  const cfg = (DATA && DATA.config) || {};
  const sess = (DATA && DATA.active_session) || null;
  const pickBool = (keys, defVal) => {
    for (const k of keys) {
      if (sess && sess[k] !== undefined && sess[k] !== null) return Boolean(sess[k]);
    }
    for (const k of keys) {
      if (cfg[k] !== undefined && cfg[k] !== null) return Boolean(cfg[k]);
    }
    return defVal;
  };
  const pickInt = (key, defVal) => {
    for (const src of [sess, cfg]) {
      if (src && src[key] !== undefined && src[key] !== null && String(src[key]).trim() !== "") {
        const v = parseInt(src[key], 10);
        if (Number.isFinite(v) && v >= 0) return v;
      }
    }
    return defVal;
  };
  const autoDossier = pickBool(["auto_dossier_on_act_end", "auto_archive_on_act_switch"], false);
  const autoSummary = pickBool(["auto_summary_on_act_end"], true);
  const autoFacts = pickBool(["auto_facts_on_act_end"], true);
  const retentionLimit = pickInt("key_facts_retention_limit", 120);
  const injectLimit = pickInt("key_facts_inject_limit", 20);
  const keepRecent = Math.max(1, Math.min(10, Number((sess && sess.auto_archive_keep_recent) || cfg.auto_archive_keep_recent || 3) || 3));
  const autoOpening = pickBool(["auto_opening_on_act_switch"], false);
  const pf = (typeof _getEffectivePrefetchConfig === "function")
    ? _getEffectivePrefetchConfig()
    : Object.assign({ enabled: true, auto_micro_distill_on_enter: true, lookahead_steps: 1, workshop_initial_acts: 3, cooldown_sec_on_rate_limit: 30 }, cfg.distill_prefetch || {});
  const pfEnabled = Boolean(pf.enabled);
  const pfAutoEnter = pf.auto_micro_distill_on_enter !== false;
  const pfLookahead = Math.max(1, Math.min(3, Number(pf.lookahead_steps || 1) || 1));
  const pfInitial = Math.max(1, Math.min(5, Number(pf.workshop_initial_acts || 3) || 3));
  const pfCooldown = Math.max(10, Math.min(300, Number(pf.cooldown_sec_on_rate_limit || 30) || 30));

  return `
    <details id="cfgAdvancedSettingsDetails" class="panel-box adv-settings-details" ${window._ADV_SETTINGS_OPEN ? "open" : ""} ontoggle="window._ADV_SETTINGS_OPEN=this.open">
      <summary>
        <div>
          <strong style="font-size:14.5px;">⚙️ 高级设置（自动记忆 / 关键事实上限 / 预蒸馏策略）</strong>
          <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">新手保持默认即可；展开可精细控制每幕自动记账开关、关键事实上限与原著预蒸馏参数。</div>
        </div>
        <span class="adv-settings-caret">▾</span>
      </summary>
      <div id="memoryDistillSettingsCard" style="margin-top:12px;padding-top:12px;border-top:1px dashed var(--border);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
          <div style="font-size:12px;color:var(--text-muted);">以下设置全局生效并同步到当前剧场（手动点击生成按钮始终可用，不受自动开关限制）。</div>
          <button type="button" class="btn sm primary" id="cfgMemDistillSaveBtn" onclick="saveMemoryDistillSettingsCard(this)">💾 保存高级记忆与蒸馏设置</button>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;">
          <div style="padding:11px 12px;border-radius:10px;border:1px solid var(--border);background:var(--bg-sub);display:flex;flex-direction:column;gap:8px;">
            <div style="font-weight:700;font-size:13px;color:var(--text-strong);">📦 自动记忆与换幕归档（三开关独立控制）</div>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgAutoArchiveAct" ${autoDossier ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>换幕时自动压缩上一幕为活存档</div>
                <div style="font-size:11.5px;color:var(--text-muted);">提炼进人物回忆录并折叠原文，节省 Token</div>
              </div>
            </label>
            <div style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--text-muted);padding-left:22px;flex-wrap:wrap;">
              <span>压缩保留末尾</span>
              <input type="number" id="cfgAutoArchiveKeep" min="1" max="10" value="${keepRecent}" style="width:56px;padding:3px 6px;" />
              <span>楼衔接文风（1～10）</span>
            </div>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgAutoSummaryAct" ${autoSummary ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>自动生成 / 更新长期剧情摘要</div>
                <div style="font-size:11.5px;color:var(--text-muted);">超出上下文滑窗或每幕推进时自动沉淀摘要</div>
              </div>
            </label>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgAutoFactsAct" ${autoFacts ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>自动提取与沉淀关键事实</div>
                <div style="font-size:11.5px;color:var(--text-muted);">每轮后台提取或溢出摘要时自动记入关键事实</div>
              </div>
            </label>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgAutoOpeningAct" ${autoOpening ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>换幕后自动生成新幕开场白</div>
                <div style="font-size:11.5px;color:var(--text-muted);">默认关闭，换幕后把开场输入权留给玩家</div>
              </div>
            </label>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;padding-top:6px;border-top:1px dashed var(--border);">
              <label style="font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                <span>关键事实保留上限（0=不保留）</span>
                <input type="number" id="cfgFactsRetentionLimit" min="0" step="1" value="${retentionLimit}" style="width:100%;padding:3px 6px;" />
              </label>
              <label style="font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                <span>每轮固定注入上限（0=不注入）</span>
                <input type="number" id="cfgFactsInjectLimit" min="0" step="1" value="${injectLimit}" oninput="_updateFactsInjectWarnUi()" style="width:100%;padding:3px 6px;" />
              </label>
            </div>
            <div id="cfgFactsInjectWarn" class="api-key-format-hint" style="display:${injectLimit > 50 ? "block" : "none"};margin-top:0;">
              💡 提示：每轮注入超过 50 条关键事实会增加一定的输入 Token 消耗（不会限制保存，按需调整即可）。
            </div>
          </div>
          <div style="padding:11px 12px;border-radius:10px;border:1px solid var(--border);background:var(--bg-sub);display:flex;flex-direction:column;gap:8px;">
            <div style="font-weight:700;font-size:13px;color:var(--text-strong);">⚡ 向前蒸馏（原著新幕预处理）</div>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgPfEnabled" ${pfEnabled ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>启用后台自动预蒸馏</div>
                <div style="font-size:11.5px;color:var(--text-muted);">关闭后不再在后台提前消耗 Token 蒸馏后续幕</div>
              </div>
            </label>
            <label style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;font-size:12.5px;">
              <input type="checkbox" id="cfgPfAutoEnter" ${pfAutoEnter ? "checked" : ""} style="margin-top:2px;" />
              <div>
                <div>进入新的一幕时自动蒸一次本幕</div>
                <div style="font-size:11.5px;color:var(--text-muted);">关闭后换幕严格跳过微蒸馏，仅保留手动触发</div>
              </div>
            </label>
            <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-top:2px;">
              <label style="font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                <span>提前预蒸(1~3)</span>
                <input type="number" id="cfgPfLookahead" min="1" max="3" value="${pfLookahead}" style="width:100%;padding:3px 6px;" />
              </label>
              <label style="font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                <span>首蒸幕数(1~5)</span>
                <input type="number" id="cfgPfInitialActs" min="1" max="5" value="${pfInitial}" style="width:100%;padding:3px 6px;" />
              </label>
              <label style="font-size:11.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:3px;">
                <span>冷却秒(10~300)</span>
                <input type="number" id="cfgPfCooldown" min="10" max="300" step="5" value="${pfCooldown}" style="width:100%;padding:3px 6px;" />
              </label>
            </div>
          </div>
        </div>
      </div>
    </details>
  `;
}

async function saveMemoryDistillSettingsCard(btnEl = null) {
  const autoArchive = Boolean(document.getElementById("cfgAutoArchiveAct")?.checked);
  const autoSummary = Boolean(document.getElementById("cfgAutoSummaryAct")?.checked);
  const autoFacts = Boolean(document.getElementById("cfgAutoFactsAct")?.checked);
  const keepRecent = parseInt(document.getElementById("cfgAutoArchiveKeep")?.value || "3", 10);
  const autoOpening = Boolean(document.getElementById("cfgAutoOpeningAct")?.checked);
  const retentionRaw = document.getElementById("cfgFactsRetentionLimit")?.value ?? "120";
  const injectRaw = document.getElementById("cfgFactsInjectLimit")?.value ?? "20";
  const retentionStr = String(retentionRaw).trim();
  const injectStr = String(injectRaw).trim();
  const pfEnabled = Boolean(document.getElementById("cfgPfEnabled")?.checked);
  const pfAutoEnter = Boolean(document.getElementById("cfgPfAutoEnter")?.checked);
  const pfLookahead = parseInt(document.getElementById("cfgPfLookahead")?.value || "1", 10);
  const pfInitial = parseInt(document.getElementById("cfgPfInitialActs")?.value || "3", 10);
  const pfCooldown = parseInt(document.getElementById("cfgPfCooldown")?.value || "30", 10);

  if (!Number.isFinite(keepRecent) || keepRecent < 1 || keepRecent > 10) return toast("保留末尾楼数需在 1～10 之间");
  if (!/^\d+$/.test(retentionStr)) return toast("关键事实保留上限需为 ≥ 0 的整数（不可含小数或字母）");
  if (!/^\d+$/.test(injectStr)) return toast("每轮固定注入上限需为 ≥ 0 的整数（不可含小数或字母）");
  const retentionLimit = Number(retentionStr);
  const injectLimit = Number(injectStr);
  if (!Number.isSafeInteger(retentionLimit) || retentionLimit < 0) return toast("关键事实保留上限需为 ≥ 0 的整数");
  if (!Number.isSafeInteger(injectLimit) || injectLimit < 0) return toast("每轮固定注入上限需为 ≥ 0 的整数");
  if (!Number.isFinite(pfLookahead) || pfLookahead < 1 || pfLookahead > 3) return toast("提前预蒸幕数需在 1～3 之间");
  if (!Number.isFinite(pfInitial) || pfInitial < 1 || pfInitial > 5) return toast("首蒸幕数需在 1～5 之间");
  if (!Number.isFinite(pfCooldown) || pfCooldown < 10 || pfCooldown > 300) return toast("限流冷却秒数需在 10～300 之间");

  const sess = DATA && DATA.active_session;
  if (btnEl) btnEl.disabled = true;
  try {
    const [actSettled, pfSettled] = await Promise.allSettled([
      api("/api/session/act_switch_settings", {
        session_id: sess ? sess.id : "",
        auto_archive_on_act_switch: autoArchive,
        auto_dossier_on_act_end: autoArchive,
        auto_summary_on_act_end: autoSummary,
        auto_facts_on_act_end: autoFacts,
        key_facts_retention_limit: retentionLimit,
        key_facts_inject_limit: injectLimit,
        auto_archive_keep_recent: keepRecent,
        auto_opening_on_act_switch: autoOpening,
      }),
      api("/api/novel/prefetch_config", {
        enabled: pfEnabled,
        auto_micro_distill_on_enter: pfAutoEnter,
        lookahead_steps: pfLookahead,
        workshop_initial_acts: pfInitial,
        cooldown_sec_on_rate_limit: pfCooldown,
      }),
    ]);

    const actRes = actSettled.status === "fulfilled" ? actSettled.value : null;
    const actOk = Boolean(actRes && actRes.ok);
    const actErr = actSettled.status === "rejected"
      ? (actSettled.reason?.message || String(actSettled.reason))
      : (!actOk ? ((actRes && actRes.error) || "服务端未返回成功状态") : "");

    const pfRes = pfSettled.status === "fulfilled" ? pfSettled.value : null;
    const pfOk = Boolean(pfRes && pfRes.ok !== false);
    const pfErr = pfSettled.status === "rejected"
      ? (pfSettled.reason?.message || String(pfSettled.reason))
      : (!pfOk ? ((pfRes && pfRes.error) || "服务端未返回成功状态") : "");

    if (actOk) {
      const savedAutoArchive = Boolean(actRes.auto_dossier_on_act_end ?? actRes.auto_archive_on_act_switch);
      const savedAutoSummary = actRes.auto_summary_on_act_end !== undefined ? Boolean(actRes.auto_summary_on_act_end) : autoSummary;
      const savedAutoFacts = actRes.auto_facts_on_act_end !== undefined ? Boolean(actRes.auto_facts_on_act_end) : autoFacts;
      const savedRetention = Number.isFinite(Number(actRes.key_facts_retention_limit)) ? Number(actRes.key_facts_retention_limit) : retentionLimit;
      const savedInject = Number.isFinite(Number(actRes.key_facts_inject_limit)) ? Number(actRes.key_facts_inject_limit) : injectLimit;
      const savedKeepRecent = Number(actRes.auto_archive_keep_recent || keepRecent);
      const savedAutoOpening = Boolean(actRes.auto_opening_on_act_switch);
      for (const target of [DATA && DATA.config, sess]) {
        if (!target) continue;
        target.auto_archive_on_act_switch = savedAutoArchive;
        target.auto_dossier_on_act_end = savedAutoArchive;
        target.auto_summary_on_act_end = savedAutoSummary;
        target.auto_facts_on_act_end = savedAutoFacts;
        target.key_facts_retention_limit = savedRetention;
        target.key_facts_inject_limit = savedInject;
        target.auto_archive_keep_recent = savedKeepRecent;
        target.auto_opening_on_act_switch = savedAutoOpening;
      }
    }

    if (pfOk) {
      const savedPf = (pfRes && pfRes.distill_prefetch) ? pfRes.distill_prefetch : {
        enabled: pfEnabled,
        auto_micro_distill_on_enter: pfAutoEnter,
        lookahead_steps: pfLookahead,
        workshop_initial_acts: pfInitial,
        cooldown_sec_on_rate_limit: pfCooldown,
      };
      if (DATA && DATA.config) DATA.config.distill_prefetch = Object.assign({}, savedPf);
      if (typeof window.syncPrefetchConfigFromExternal === "function") {
        window.syncPrefetchConfigFromExternal(savedPf);
      }
    }

    if ((actOk || pfOk) && typeof _syncTopbarActPopoverIfOpen === "function") {
      _syncTopbarActPopoverIfOpen();
    }

    if (actOk && pfOk) {
      toast("✅ 记忆压缩与蒸馏设置已保存并全局同步");
    } else if (actOk && !pfOk) {
      toast(`⚠️ 归档/换幕设置已保存，但预蒸馏设置保存失败：${pfErr}`);
    } else if (!actOk && pfOk) {
      toast(`⚠️ 预蒸馏设置已保存，但归档/换幕设置保存失败：${actErr}`);
    } else {
      toast(`保存失败：归档设置（${actErr}）；预蒸馏设置（${pfErr}）`);
    }
  } catch (err) {
    toast(`保存失败：${err.message || err}`);
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

function renderSettings() {
  const body = document.getElementById("viewBody");
  const personas = DATA.personas || [];
  const activePid = DATA.config.active_persona;
  const bookNameMap = Object.fromEntries((DATA.lorebooks || []).map(b => [b.id, b.name]));
  const presetNameMap = Object.fromEntries((DATA.presets || []).map(p => [p.id, p.name]));

  body.innerHTML = `
    <div style="display:flex;flex-direction:column;gap:18px;">
      ${typeof renderThemeSettingsCard === "function" ? renderThemeSettingsCard() : ""}
      ${typeof renderReadingFontSettingsCard === "function" ? renderReadingFontSettingsCard() : ""}
      ${typeof renderTtsSettingsCard === "function" ? renderTtsSettingsCard() : ""}
      ${typeof renderTimeSenseSettingsCard === "function" ? renderTimeSenseSettingsCard() : ""}
      ${renderMemoryDistillSettingsCard()}
      ${typeof renderUpdaterSettingsCard === "function" ? renderUpdaterSettingsCard() : ""}
      ${typeof renderBackupSettingsCard === "function" ? renderBackupSettingsCard() : ""}
      <div class="panel-box" style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
        <div>
          <strong style="font-size:13.5px;">🌱 新手引导与界面导览</strong>
          <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">随时重看 30 秒极速开局向导，或走一遍原版 5 步界面高亮导览。</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn sm" type="button" onclick="if(typeof startOnboardingTour==='function') startOnboardingTour({force:true,mode:'wizard',step:0})">❓ 30 秒极速开局</button>
          <button class="btn sm" type="button" onclick="if(typeof startOnboardingTour==='function') startOnboardingTour({force:true,mode:'spotlight',step:0})">🧭 5 步界面导览</button>
        </div>
      </div>
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="font-size:14px;">👤 玩家人设卡库（可拥有多张人设卡，各自绑定不同世界书与预设）</h3>
          <button class="btn sm primary" onclick="openPersonaModal(null)">＋ 新建人设卡</button>
        </div>
        ${(() => {
          const renderPersonaCards = (arr) => `<div class="card-grid">${arr.map(p => {
            const isActive = p.id === activePid;
            const boundBooks = (p.default_lorebooks || []).map(bid => `<span class="tag accent">📖 ${esc(bookNameMap[bid] || bid)}</span>`).join("");
            const boundPreset = p.default_preset ? `<span class="tag gold">✍️ ${esc(presetNameMap[p.default_preset] || p.default_preset)}</span>` : "";
            return `
              <div class="char-tile" style="${isActive ? "border-color:var(--accent);box-shadow:0 0 0 1px var(--accent);" : ""}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
                  <div style="display:flex;gap:10px;align-items:center;min-width:0;">
                    ${p.avatar
                      ? `<img class="avatar" style="width:44px;height:44px;border-radius:11px;cursor:pointer;flex-shrink:0;" title="点击更换或 AI 生成人设头像" onclick="openAvatarStudio('persona','${escJs(p.id)}','${escJs(p.name)}','${escJs(p.avatar)}')" src="${esc(p.avatar)}" />`
                      : `<div class="avatar" style="width:44px;height:44px;border-radius:11px;font-size:18px;cursor:pointer;flex-shrink:0;" title="点击上传或 AI 生成人设头像" onclick="openAvatarStudio('persona','${escJs(p.id)}','${escJs(p.name)}','')">👤</div>`}
                    <div style="min-width:0;">
                      <div style="font-weight:700;font-size:15px;">${esc(p.name)} ${isActive ? `<span class="tag green">当前激活</span>` : ""}</div>
                      <div style="font-size:11.5px;color:var(--text-muted);">${esc(p.world || "通用世界观")} · ${esc(p.id)}</div>
                    </div>
                  </div>
                </div>
                <div style="font-size:12.5px;color:var(--text-body);line-height:1.55;min-height:42px;">${esc(p.description || "暂无简介")}</div>
                <div style="display:flex;flex-wrap:wrap;gap:5px;">
                  ${boundBooks || `<span class="tag">未绑定世界书</span>`}
                  ${boundPreset}
                </div>
                <div style="display:flex;gap:6px;margin-top:auto;padding-top:6px;">
                  ${isActive
                    ? `<button class="btn sm" style="flex:1" title="将此人设卡及其绑定的世界书与默认文风一键同步到当前剧场" onclick="selectPersona('${escJs(p.id)}', true)">🔄 同步人设到当前局</button>`
                    : `<button class="btn sm primary" style="flex:1" title="切换为此人设卡，并同步其绑定的世界书与默认文风到当前剧场" onclick="selectPersona('${escJs(p.id)}', true)">✓ 切换为此人设</button>`}
                  <button class="btn sm" onclick="openPersonaModal('${escJs(p.id)}')">✏️ 编辑</button>
                  ${p.id === "default_user" ? "" : `<button class="btn sm danger" onclick="deletePersona('${escJs(p.id)}')">✕</button>`}
                </div>
              </div>
            `;
          }).join("")}</div>`;
          if (window.AssetGroups) {
            return window.AssetGroups.renderGroupedView({
              viewId: "personas",
              viewTitle: "玩家人设卡",
              items: personas,
              getItemId: p => p.id,
              getItemLabel: p => p.name || p.id,
              searchPlaceholder: "搜人设名、世界观…",
              getSearchText: p => `${p.name || ""} ${p.world || ""} ${p.description || ""} ${p.id || ""}`,
              getGroup: p => ({
                ...window.AssetGroups.normalizeWorldGroup(p.world || "通用世界观"),
                priority: p.id === activePid,
              }),
              renderItems: renderPersonaCards,
              onRerender: () => renderSettings(),
            });
          }
          return renderPersonaCards(personas);
        })()}
      </div>

      <div class="panel-box">
        <h3><span>🚀 已启用的记忆与省流引擎（自动生效）</span></h3>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;">
          <span class="tag green">✓ 按对话 ID 独立隔离</span>
          <span class="tag green">✓ Delta 增量省流 + 世界书去重</span>
          <span class="tag green">✓ 别名感知 BM25 历史回捞</span>
          <span class="tag green">✓ 重要度 1~5 / 钉选分级</span>
          <span class="tag green">✓ 动态实体档案卡</span>
          <span class="tag green">✓ 多角色卡群聊 + 在线改楼</span>
          <span class="tag green">✓ 多玩家人设卡 + 世界书绑定</span>
          <span class="tag ${(DATA.config && DATA.config.preload_all_lore) ? "gold" : "green"}" style="cursor:pointer;" title="点击前往世界书页切换策略" onclick="switchTab('lorebooks')">${(DATA.config && DATA.config.preload_all_lore) ? "⚡ 世界书：全量预载省流" : "🛡️ 世界书：精准触发防剧透"}</span>
        </div>
        <div style="font-size:12px;color:var(--text-muted);">上述机制在每轮跑团时由本机引擎自动运转；世界书加载策略可在「📖 世界书」顶部一键切换，支持全局默认与单存档独立覆写。</div>
      </div>

      <div class="panel-box">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
          <h3 style="margin:0;"><span>✍️ 文风预设（Presets · 支持新建与导入 ST 预设 JSON）</span></h3>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn sm" title="导入 SillyTavern 对话预设 JSON（自动提取文风段落、采样参数与纯文本正则）" onclick="if(typeof triggerImportStPreset==='function') triggerImportStPreset()">📥 导入 ST 预设 JSON</button>
            <button class="btn sm primary" onclick="openPresetModal(null)">＋ 新建自定义文风</button>
          </div>
        </div>
        ${(() => {
          const presets = DATA.presets || [];
          const renderPresetRows = (arr) => arr.map(p => `
            <div style="padding:10px 0;border-bottom:1px dashed var(--border);display:flex;justify-content:space-between;align-items:flex-start;gap:12px;">
              <div style="min-width:0;flex:1;">
                <div><strong>${esc(p.name)}</strong> <span class="tag">${esc(p.id)}</span> ${p.custom ? `<span class="tag green">自定义</span>` : ""}</div>
                ${p.system_instructions ? `<div style="font-size:11.5px;color:var(--text-body);margin-top:4px;white-space:pre-wrap;">${esc(p.system_instructions)}</div>` : ""}
                ${p.style_guidelines ? `<div style="font-size:12px;color:var(--text-muted);margin-top:3px;white-space:pre-wrap;">${esc(p.style_guidelines)}</div>` : ""}
              </div>
              <div style="display:flex;gap:6px;flex-shrink:0;">
                <button class="btn sm" onclick="openPresetModal('${escJs(p.id)}')">✏️ 编辑</button>
                ${presets.length > 1 ? `<button class="btn sm danger" onclick="deletePresetItem('${escJs(p.id)}','${escJs(p.name)}')">✕</button>` : ""}
              </div>
            </div>
          `).join("");
          if (window.AssetGroups && presets.length >= 1) {
            return window.AssetGroups.renderGroupedView({
              viewId: "presets",
              viewTitle: "文风预设",
              items: presets,
              getItemId: p => p.id,
              getItemLabel: p => p.name || p.id,
              searchPlaceholder: "搜文风预设名…",
              getSearchText: p => `${p.name || ""} ${p.id || ""} ${p.style_guidelines || ""}`,
              getGroup: p => p.custom
                ? { key: "custom", label: "自定义与工坊预设", icon: "⭐", order: 0, priority: true }
                : { key: "builtin", label: "内置文风预设", icon: "📦", order: 10 },
              renderItems: renderPresetRows,
              onRerender: () => renderSettings(),
            });
          }
          return renderPresetRows(presets);
        })()}
      </div>
    </div>
  `;
}

/* ---- Actions ---- */
function switchTab(tab) {
  if (ACTIVE_TAB) {
    TAB_SCROLL[ACTIVE_TAB] = captureScrollState();
  }
  const switching = ACTIVE_TAB !== tab;
  ACTIVE_TAB = tab;
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  const savedSnap = TAB_SCROLL[tab] || { viewTop: 0, viewLeft: 0, treeTop: null, treeLeft: null, detailTop: 0, insTop: TAB_SCROLL.stage?.insTop ?? 0, slTop: document.getElementById("sessionList")?.scrollTop ?? 0 };
  renderAll({ scrollSnap: savedSnap, fromTabSwitch: switching && Boolean(TAB_SCROLL[tab]) });
}

function updateGreetPreview(charId, val) {
  const c = (DATA.characters || []).find(x => x.id === charId);
  if (!c) return;
  const el = document.getElementById(`gprev_${charId}`);
  if (!el) return;
  if (val === "custom") {
    el.textContent = "✨ 点击右侧「▶ 开局」将弹出自定义场景编辑框，自由设定时间、地点与第一幕剧情";
    return;
  }
  const gList = [c.first_mes, ...(c.alternate_greetings || [])];
  const clean = String(gList[Number(val)] || "").replace(/\s+/g, " ").trim();
  el.textContent = `「${clean || "默认开场白"}」`;
}

function _resolveLaunchConfig(charId) {
  const launchP = document.getElementById("launchPersonaSel");
  const isAk = charId.startsWith("ak_");
  let pid = launchP ? launchP.value : DATA.config.active_persona;
  let personaObj = (DATA.personas || []).find(p => p.id === pid);
  // Prevent cross-world leakage (e.g. launching a non-Arknights card while global active_persona is Arknights "doctor")
  const pDefaultLore = (personaObj && Array.isArray(personaObj.default_lorebooks)) ? personaObj.default_lorebooks : [];
  const personaIsAk = pid === "doctor" || pDefaultLore.some(b => String(b).startsWith("arknights_"));
  if (!launchP && !isAk && personaIsAk) {
    const fallbackP = (DATA.personas || []).find(p => p.id === "default_user") || (DATA.personas || []).find(p => p.id !== "doctor");
    if (fallbackP) {
      pid = fallbackP.id;
      personaObj = fallbackP;
    }
  }
  const effectiveLore = (personaObj && Array.isArray(personaObj.default_lorebooks) && personaObj.default_lorebooks.length)
    ? personaObj.default_lorebooks.filter(b => isAk ? true : !String(b).startsWith("arknights_"))
    : [];
  const defaultLore = effectiveLore.length
    ? effectiveLore
    : (isAk ? DATA.lorebooks.filter(b => b.id.startsWith("arknights_")).map(b => b.id) : []);
  const presetId = isAk
    ? ((personaObj && personaObj.default_preset) || "arknights_story")
    : ((personaObj && personaObj.default_preset && personaObj.default_preset !== "arknights_story") ? personaObj.default_preset : "galgame_sweet");
  return { pid, personaObj, defaultLore, presetId };
}

async function startWithChar(charId) {
  if (_guardStreamingSwitch()) return;
  const sel = document.getElementById(`greet_${charId}`);
  const greetingVal = sel ? sel.value : "0";
  if (typeof openLaunchSetupModal === "function") {
    openLaunchSetupModal({ mode: "character", charId, greetingVal });
    return;
  }
  if (sel && sel.value === "custom") {
    const c = (DATA.characters || []).find(x => x.id === charId);
    document.getElementById("coTitle").textContent = `✨ 自定义开场：${c ? c.name : charId}`;
    document.getElementById("coCharId").value = charId;
    document.getElementById("coTime").value = "";
    document.getElementById("coLoc").value = "";
    document.getElementById("coText").value = "";
    document.getElementById("coSave").checked = false;
    openModal("customOpenModal");
    return;
  }
  const gidx = sel ? Number(sel.value) : 0;
  const { pid, personaObj, defaultLore, presetId } = _resolveLaunchConfig(charId);
  await api("/api/session/start", {
    char_id: charId,
    greeting_index: gidx,
    persona_id: pid,
    lorebook_ids: defaultLore,
    preset_id: presetId,
  });
  toast(`已以「${personaObj ? personaObj.name : pid}」身份开局并挂载对应世界书！`);
  ACTIVE_TAB = "stage";
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === "stage"));
  await refresh(true);
}

async function submitCustomOpen() {
  const charId = document.getElementById("coCharId").value;
  const custom_opening = document.getElementById("coText").value.trim();
  if (!custom_opening) return toast("请填写自定义开场白内容");
  const custom_time = document.getElementById("coTime").value.trim() || null;
  const custom_location = document.getElementById("coLoc").value.trim() || null;
  const save_as_greeting = document.getElementById("coSave").checked;
  const { pid, personaObj, defaultLore, presetId } = _resolveLaunchConfig(charId);
  await api("/api/session/start", {
    char_id: charId,
    custom_opening,
    custom_time,
    custom_location,
    save_as_greeting,
    persona_id: pid,
    lorebook_ids: defaultLore,
    preset_id: presetId,
  });
  closeModal("customOpenModal");
  toast(`已用自定义开场开启「${personaObj ? personaObj.name : pid}」的剧场！`);
  ACTIVE_TAB = "stage";
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === "stage"));
  await refresh(true);
}

function _guardStreamingSwitch() {
  if (typeof API_STREAMING !== "undefined" && API_STREAMING) {
    toast("当前正在流式生成剧情，请先等待完成或点击停止后再操作");
    return true;
  }
  return false;
}

async function resumeSession(sid) {
  if (_guardStreamingSwitch()) return;
  await api("/api/session/resume", { session_id: sid });
  toast("已切换剧场会话");
  ACTIVE_TAB = "stage";
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === "stage"));
  await refresh(true);
}

async function deleteSession(sid) {
  if (_guardStreamingSwitch()) return;
  if (!confirm(`确定删除剧场存档 ${sid} 吗？`)) return;
  await api("/api/session/delete", { session_id: sid });
  toast("已删除会话");
  await refresh(true);
}

async function checkoutBranch(name) {
  if (_guardStreamingSwitch()) return;
  await api("/api/session/checkout", { name });
  toast(`已切换分支：${name}`);
  await refresh(true);
}

async function forkBranchPrompt() {
  if (_guardStreamingSwitch()) return;
  const name = prompt("请输入新分支名称（例如 route_b）：");
  if (!name) return;
  await api("/api/session/branch", { name });
  toast(`已创建并切入新分支：${name}`);
  await refresh(true);
}

async function forkFromFloor(floor) {
  if (_guardStreamingSwitch()) return;
  const name = prompt(`从第 F${floor} 楼分叉新分支，请输入分支名：`, `fork_f${floor}`);
  if (!name) return;
  await api("/api/session/branch", { name, from_floor: floor });
  toast(`已从 F${floor} 创建分支 ${name}`);
  await refresh(true);
}

async function triggerFloorCgFromStage(floor, opts = {}) {
  if (!window.ExtCenterUI || typeof window.ExtCenterUI.isImageEnabled !== "function" || !window.ExtCenterUI.isImageEnabled()) {
    toast("请先在「扩展中心」开启外部图像引擎并测试连接", true);
    if (window.ExtCenterUI && typeof window.ExtCenterUI.open === "function") {
      window.ExtCenterUI.open("image");
    }
    return;
  }
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  let scenePrompt = String((opts && opts.scenePrompt) || "").trim();
  if (!scenePrompt && opts && opts.redrawFromId) {
    const prev = (Array.isArray(sess.floor_cgs) ? sess.floor_cgs : []).find(c => String(c.id || "") === String(opts.redrawFromId));
    if (prev && prev.prompt) scenePrompt = String(prev.prompt).trim();
  }
  if (!scenePrompt) {
    const msg = (sess.messages || []).find(m => Number(m.floor) === Number(floor));
    const loc = (sess.state && sess.state.location) ? String(sess.state.location) : "";
    const snippet = msg ? String(msg.content || "").replace(/\s+/g, " ").trim().slice(0, 260) : "";
    scenePrompt = [sess.character_name || "", loc, snippet].filter(Boolean).join(", ");
  }
  await window.ExtCenterUI.startFloorCg({
    session_id: sess.id || "",
    floor: Number(floor),
    scene_prompt: scenePrompt,
  });
}

function switchFloorCgThumb(floor, idx) {
  if (!window._FLOOR_CG_SELECTED) window._FLOOR_CG_SELECTED = {};
  window._FLOOR_CG_SELECTED[String(floor)] = Math.max(0, Number(idx) || 0);
  renderStage({ preserveScroll: true });
}

function closeFloorCgLightbox() {
  const el = document.getElementById("floorCgLightbox");
  if (el) el.remove();
  if (window._floorCgEscHandler) {
    document.removeEventListener("keydown", window._floorCgEscHandler);
    window._floorCgEscHandler = null;
  }
}

function openFloorCgLightbox(cgId) {
  const sess = DATA && DATA.active_session;
  const list = Array.isArray(sess && sess.floor_cgs) ? sess.floor_cgs : [];
  const cg = list.find(c => String(c.id || "") === String(cgId || "")) || list.find(c => String(c.filename || "") === String(cgId || ""));
  if (!cg || !cg.url) {
    toast("未找到对应的剧情 CG 记录");
    return;
  }
  closeFloorCgLightbox();
  const bd = document.createElement("div");
  bd.id = "floorCgLightbox";
  bd.className = "floor-cg-lightbox";
  const cgIdEsc = escJs(String(cg.id || ""));
  const cgFnEsc = escJs(String(cg.filename || ""));
  const flNum = Number(cg.floor || 0);
  const metaBits = [
    `F${flNum}`,
    (cg.width && cg.height) ? `${cg.width}×${cg.height}` : "",
    cg.seed ? `Seed ${cg.seed}` : "",
    cg.provider || "",
  ].filter(Boolean).join(" · ");
  bd.innerHTML = `
    <div class="floor-cg-lb-card" onclick="event.stopPropagation()">
      <div class="floor-cg-lb-head">
        <div>
          <strong>🖼️ 楼层剧情 CG · ${esc(metaBits)}</strong>
        </div>
        <button type="button" class="btn sm" onclick="closeFloorCgLightbox()">✕ 关闭</button>
      </div>
      <div class="floor-cg-lb-media">
        <img src="${esc(cg.url)}" alt="F${flNum} 剧情 CG" />
      </div>
      ${cg.prompt ? `<div class="floor-cg-lb-prompt"><strong>提示词：</strong>${esc(cg.prompt)}</div>` : ""}
      <div class="floor-cg-lb-foot">
        <a class="btn sm" href="${esc(cg.url)}" target="_blank" rel="noopener noreferrer">↗ 原图新窗口</a>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button type="button" class="btn sm primary" onclick="closeFloorCgLightbox();triggerFloorCgFromStage(${flNum}, { redrawFromId: '${cgIdEsc}' })">🎨 重绘本楼 CG</button>
          <button type="button" class="btn sm danger" onclick="deleteFloorCg('${cgIdEsc}', '${cgFnEsc}', { closeLightbox: true })">🗑️ 删除此 CG</button>
        </div>
      </div>
    </div>
  `;
  bd.addEventListener("click", (e) => { if (e.target === bd) closeFloorCgLightbox(); });
  document.body.appendChild(bd);
  window._floorCgEscHandler = (e) => { if (e.key === "Escape") closeFloorCgLightbox(); };
  document.addEventListener("keydown", window._floorCgEscHandler);
}

async function deleteFloorCg(cgId, filename, opts = {}) {
  if (!confirm("确定删除这张楼层剧情 CG 吗？（本地图片文件也将一并移除）")) return;
  try {
    const res = await api("/api/ext/image/floor_cg/delete", {
      id: String(cgId || ""),
      filename: String(filename || ""),
      session_id: (DATA && DATA.active_session && DATA.active_session.id) ? String(DATA.active_session.id) : "",
    });
    if (res && res.ok) {
      if (opts && opts.closeLightbox) closeFloorCgLightbox();
      toast("🗑️ 已删除该剧情 CG");
      await refresh(true);
    } else {
      toast("删除 CG 失败：" + ((res && res.error) || "未知错误"), true);
    }
  } catch (err) {
    toast("删除 CG 失败：" + (err.message || err), true);
  }
}

window.triggerFloorCgFromStage = triggerFloorCgFromStage;
window.switchFloorCgThumb = switchFloorCgThumb;
window.openFloorCgLightbox = openFloorCgLightbox;
window.closeFloorCgLightbox = closeFloorCgLightbox;
window.deleteFloorCg = deleteFloorCg;

async function rewindToFloor(floor) {
  if (_guardStreamingSwitch()) return;
  if (!confirm(`确定回溯当前分支到 F${floor} 吗？（旧分支节点仍保留在树中）`)) return;
  if (window.ExtCenterUI && typeof window.ExtCenterUI.stopVoice === "function") {
    window.ExtCenterUI.stopVoice();
  }
  await api("/api/session/rewind", { floor });
  toast(`已回溯到 F${floor}`);
  await refresh(true);
}

async function selectSwipe(idx) {
  await api("/api/session/swipe", { index: idx });
  await refresh(true);
}

function startEditFloor(floor) {
  EDITING_FLOOR = floor;
  renderStage({ preserveScroll: true });
}

function cancelEditFloor() {
  EDITING_FLOOR = null;
  renderStage({ preserveScroll: true });
}

async function saveEditFloor(floor) {
  const box = document.getElementById(`editBox_${floor}`);
  if (!box) return;
  await api("/api/session/edit", { floor, content: box.value });
  EDITING_FLOOR = null;
  toast(`已修改第 F${floor} 楼正文`);
  await refresh(true);
}

async function addCast() {
  const sel = document.getElementById("addCastSel");
  if (!sel || !sel.value) return;
  await api("/api/session/cast/add", { char_id: sel.value });
  toast("已邀请角色卡加入当前群聊剧场！");
  await refresh(true);
}

async function removeCast(charId) {
  await api("/api/session/cast/remove", { char_id: charId });
  toast("已将角色移出当前群聊剧场");
  await refresh(true);
}

async function addEntityPrompt() {
  const name = prompt("实体名称（NPC / 道具 / 地点），例如：老钟表匠");
  if (!name) return;
  const aliases = prompt("别名/外号（英文逗号分隔，可留空），例如：修表老头, 钟表匠", "") || "";
  const summary = prompt("一句话简介与近况：", "") || "";
  await api("/api/session/entity", { name, kind: "NPC", aliases, summary, attitude: "中立" });
  toast(`已添加动态实体档案：${name}`);
  await refresh(true);
}

async function saveSlotPrompt() {
  const slot = prompt("请输入存档名称（例如 ch1_rain）：");
  if (!slot) return;
  const note = prompt("可选备注：", "") || "";
  await api("/api/session/save", { slot, note });
  toast(`已保存到 SL 槽位：${slot}`);
  await refresh(true);
}

async function loadSlot(slot) {
  await api("/api/session/load", { slot });
  toast(`已读档：${slot}`);
  await refresh(true);
}

async function changePreset(pid) {
  await api("/api/session/preset", { preset_id: pid });
  toast("已切换文风预设");
  await refresh(true);
}

async function setChapterGrounding(level) {
  const res = await api("/api/session/grounding", { level });
  const labels = {
    off: "已关闭原著细节挂载",
    compact: "原著细节已设为「精简 ~3000字（跨章均衡）」",
    rich: "原著细节已设为「丰富 ~6000字（跨章均衡）」",
    full: "原著细节已设为「整幕原文（幕首一次喂入·同幕走缓存）」",
  };
  toast(labels[res.chapter_grounding] || "已更新原著细节档位");
  await refresh(true);
}

async function syncSessionScenarioActs() {
  const res = await api("/api/session/scenario/sync", {});
  toast(`🔄 已无损同步新增的 ${res.added_acts} 幕剧本（当前共 ${res.total_acts} 幕，原有进度完整保留）！`);
  await refresh(true);
}

async function extendScenarioNextAct(mode = "auto", btnEl = null) {
  const sid = DATA && DATA.active_session ? DATA.active_session.id : "";
  if (!sid) {
    toast("当前未进入剧本会话");
    return;
  }
  const prevText = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = mode === "ai" ? "⏳ AI 续建中…" : "⏳ 续建下一幕…";
  }
  try {
    const res = await api("/api/session/extend_act", {
      session_id: sid,
      mode: mode || "auto",
      use_llm: true,
    });
    if (res && res.ok) {
      const msg = res.message
        || (res.source === "ai_continue"
          ? `✦ 已由 AI 自由续建新幕：${(res.active_act && res.active_act.title) || "自由续幕"}`
          : `📚 已续切 ${Number(res.added_count || 1)} 幕新剧情`);
      toast(msg);
      if (res.warning) {
        toast(`⚠️ ${res.warning}`);
      }
      await refresh(true);
    } else {
      toast(`⚠️ ${(res && (res.error || res.warning)) || "暂无可续建的新幕"}`);
    }
  } catch (err) {
    toast(`续建失败：${err.message || err}`);
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = prevText;
    }
  }
}

async function toggleSessionLore(bid, checked) {
  const cur = new Set(DATA.active_session.lorebook_ids || []);
  if (checked) cur.add(bid); else cur.delete(bid);
  await api("/api/session/lorebooks", { lorebook_ids: Array.from(cur) });
  toast("已更新挂载世界书");
  await refresh(true);
}

async function toggleLoreEntry(bookId, uid, enabled) {
  await api("/api/lorebook/toggle", { book_id: bookId, uid, enabled });
  toast(enabled ? "已启用词条" : "已禁用词条");
  await refresh(true);
}

async function runMemoryRecall() {
  const q = document.getElementById("memRecallInput").value.trim();
  if (!q) return;
  const res = await api("/api/session/recall", { query: q });
  const box = document.getElementById("memRecallResult");
  if (!res.hits.length) {
    box.innerHTML = `<div style="font-size:11.5px;color:var(--text-muted);">未检索到相关历史原文</div>`;
  } else {
    box.innerHTML = res.hits.map(h => `
      <div style="padding:5px 7px;margin-top:4px;border-radius:7px;background:rgba(155,135,245,0.08);border:1px solid var(--border);font-size:11.5px;">
        <strong>F${h.floor} · ${esc(h.speaker)}</strong>
        <div style="color:var(--text-muted);margin-top:2px;">${esc(h.snippet)}</div>
      </div>
    `).join("");
  }
}

async function runLoreTest() {
  const txt = document.getElementById("loreTestInput").value;
  const res = await api("/api/lorebook/test", { text: txt });
  const box = document.getElementById("loreTestResult");
  if (!res.hits.length) {
    box.innerHTML = `<span style="font-size:12px;color:var(--text-muted);">未命中任何词条。</span>`;
  } else {
    box.innerHTML = res.hits.map(h => `
      <div style="padding:6px 10px;border-radius:8px;background:rgba(155,135,245,0.1);border:1px solid var(--border-strong);margin-bottom:6px;font-size:12px;">
        <strong>✦ ${esc(h.comment)}</strong> <span class="tag accent">${esc(h.reason)}</span>
        <div style="color:var(--text-muted);margin-top:3px;">${esc(h.content)}</div>
      </div>
    `).join("");
  }
}

async function submitNewChar() {
  const name = document.getElementById("cName").value.trim();
  if (!name) return toast("请输入角色名");
  await api("/api/character/save", {
    name,
    personality: document.getElementById("cPers").value.trim(),
    description: document.getElementById("cDesc").value.trim(),
    scenario: document.getElementById("cScen").value.trim(),
    first_mes: document.getElementById("cGreet").value.trim(),
    tags: ["自定义"],
  });
  closeModal("charModal");
  toast(`已创建角色卡：${name}`);
  await refresh(true);
}

function openLoreModal() {
  const sel = document.getElementById("lBook");
  sel.innerHTML = (DATA.lorebooks || []).map(b => `<option value="${esc(b.id)}">${esc(b.name)}</option>`).join("");
  openModal("loreModal");
}

async function submitNewLore() {
  const book_id = document.getElementById("lBook").value;
  const keys = document.getElementById("lKeys").value.split(",").map(s => s.trim()).filter(Boolean);
  const secondary_keys = document.getElementById("lSecKeys").value.split(",").map(s => s.trim()).filter(Boolean);
  await api("/api/lorebook/add_entry", {
    book_id,
    comment: document.getElementById("lComment").value.trim(),
    keys,
    secondary_keys,
    sticky: Number(document.getElementById("lSticky").value || 0),
    cooldown: Number(document.getElementById("lCooldown").value || 0),
    order: Number(document.getElementById("lOrder").value || 100),
    constant: document.getElementById("lConst").checked,
    content: document.getElementById("lContent").value.trim(),
  });
  closeModal("loreModal");
  toast("已添加世界书词条");
  await refresh(true);
}

async function setLorePreloadMode(preloadAll, scope = "global") {
  try {
    await api("/api/config/lore_preload", {
      scope,
      preload_all_lore: preloadAll,
    });
    if (scope === "session") {
      if (preloadAll === null) {
        toast("已恢复本存档跟随全局世界书策略");
      } else {
        toast(preloadAll ? "⚡ 本存档已切换为「全量预载 · 极限省流」" : "🛡️ 本存档已切换为「精准触发 · 防剧透」");
      }
    } else {
      toast(preloadAll ? "⚡ 全局已切换为「全量预载 · 极限省流」" : "🛡️ 全局已切换为「精准触发 · 防剧透」");
    }
    await refresh(true);
  } catch (e) {
    toast("切换世界书策略失败：" + e.message);
  }
}

function openPersonaModal(pid) {
  const existing = pid ? (DATA.personas || []).find(p => p.id === pid) : null;
  document.getElementById("pmTitle").textContent = existing ? `👤 编辑人设卡：${existing.name}` : "👤 新建玩家人设卡";
  document.getElementById("pmId").value = existing ? existing.id : "";
  document.getElementById("pmName").value = existing ? existing.name : "";
  document.getElementById("pmWorld").value = existing ? (existing.world || "") : "";
  const bdayEl = document.getElementById("pmBirthday");
  if (bdayEl) bdayEl.value = existing ? (existing.birthday || "") : "";
  document.getElementById("pmDesc").value = existing ? (existing.description || "") : "";

  const presetSel = document.getElementById("pmPreset");
  presetSel.innerHTML = (DATA.presets || []).map(pr =>
    `<option value="${esc(pr.id)}" ${existing && existing.default_preset === pr.id ? "selected" : ""}>${esc(pr.name)}</option>`
  ).join("");

  const bound = new Set((existing && existing.default_lorebooks) || []);
  document.getElementById("pmLoreChecks").innerHTML = (DATA.lorebooks || []).map(b => `
    <label style="display:flex;align-items:center;gap:6px;font-size:12px;">
      <input type="checkbox" class="pm-lore-cb" value="${esc(b.id)}" ${bound.has(b.id) ? "checked" : ""} />
      <span>${esc(b.name)} (${(b.entries || []).length}条)</span>
    </label>
  `).join("") || `<span style="font-size:12px;color:var(--text-muted);">暂无世界书</span>`;

  openModal("personaModal");
}

async function submitPersonaModal() {
  const id = document.getElementById("pmId").value.trim() || null;
  const name = document.getElementById("pmName").value.trim();
  if (!name) return toast("请输入人设称呼");
  const default_lorebooks = Array.from(document.querySelectorAll(".pm-lore-cb:checked")).map(cb => cb.value);
  await api("/api/persona/save", {
    id,
    name,
    world: document.getElementById("pmWorld").value.trim() || "通用世界观",
    birthday: (document.getElementById("pmBirthday")?.value || "").trim(),
    description: document.getElementById("pmDesc").value.trim(),
    default_preset: document.getElementById("pmPreset").value,
    default_lorebooks,
    activate: true,
  });
  closeModal("personaModal");
  toast(`已保存玩家人设卡：${name}`);
  await refresh(true);
}

async function selectPersona(id, syncWorld = true) {
  await api("/api/persona/select", { id, sync_world: syncWorld, apply_to_session: syncWorld });
  const p = (DATA.personas || []).find(x => x.id === id);
  toast(syncWorld
    ? `已将人设「${p ? p.name : id}」及其绑定世界书与文风同步到当前局！`
    : `已选择开局人设：${p ? p.name : id}`);
  await refresh(true);
}

async function deletePersona(id) {
  if (!confirm(`确定删除玩家人设卡 ${id} 吗？`)) return;
  await api("/api/persona/delete", { id });
  toast("已删除人设卡");
  await refresh(true);
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = String(reader.result || "");
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(reader.error || new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

async function handleFileUpload(file) {
  if (!file) return;
  const lower = file.name.toLowerCase();

  try {
    const novelExts = [".txt", ".epub", ".docx", ".md", ".html", ".htm"];
    if (novelExts.some(ext => lower.endsWith(ext))) {
      if (file.size > 200 * 1024 * 1024) {
        toast("导入失败：单个小说文件请不超过 200 MB");
        return;
      }
      if (file.size >= 5 * 1024 * 1024) {
        toast(`⏳ 正在导入并切分《${file.name}》（${(file.size / (1024 * 1024)).toFixed(1)} MB），请稍候…`);
      }
      const resp = await fetch(`/api/import/novel?filename=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      const res = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(res.error || `HTTP ${resp.status}`);
      const nv = res.novel;
      SELECTED_NOVEL_ID = nv.id;
      NOVEL_CHAPTER_PAGE = 1;
      const coverTip = nv.cover_file ? " · 已自动提取电子书封面" : "";
      toast(`📚 已解析小说《${nv.title}》(${(nv.source_format || "txt").toUpperCase()})：共 ${nv.chapter_count} 章 · ${(nv.total_chars / 10000).toFixed(1)} 万字${coverTip}！`);
      switchTab("novels");
      await refresh(true);
      return;
    }

    if (file.size > 25 * 1024 * 1024) {
      toast("导入失败：该类型单个文件请不超过 25 MB");
      return;
    }
    const b64 = await fileToBase64(file);

    if (lower.endsWith(".zip")) {
      if (typeof inspectAndOpenPackModal === "function") {
        await inspectAndOpenPackModal(file.name, b64);
      } else {
        toast("世界线包导入模块未加载");
      }
      return;
    } else if (lower.endsWith(".png")) {
      const res = await api("/api/import/card", { filename: file.name, data_base64: b64 });
      if (res.era_sanitized && res.era_sanitized.detected) {
        const es = res.era_sanitized;
        const dCnt = (es.disabled_var_entries || []).length;
        toast(`✨ 已导入 ERA/MVU 大卡「${res.card.name}」：自动净化 ${es.stripped_first_mes_chars || 0} 字变量脚本并暂停 ${dCnt} 条强制变量词条（可点 AI 助手转为原生状态栏）`, 5200);
      } else {
        toast(`成功导入 PNG 角色卡：${res.card.name}`);
      }
      switchTab("characters");
    } else {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (parsed.entries && !parsed.first_mes && !(parsed.data && parsed.data.first_mes)) {
        const res = await api("/api/import/lore", { filename: file.name, data_base64: b64 });
        toast(`成功导入世界书：${res.lorebook.name}`);
        switchTab("lorebooks");
      } else {
        const res = await api("/api/import/card", { filename: file.name, data_base64: b64 });
        if (res.era_sanitized && res.era_sanitized.detected) {
          const es = res.era_sanitized;
          const dCnt = (es.disabled_var_entries || []).length;
          toast(`✨ 已导入 ERA/MVU 大卡「${res.card.name}」：自动净化 ${es.stripped_first_mes_chars || 0} 字变量脚本并暂停 ${dCnt} 条强制变量词条（可点 AI 助手转为原生状态栏）`, 5200);
        } else {
          toast(`成功导入 JSON 角色卡：${res.card.name}`);
        }
        switchTab("characters");
      }
    }
    await refresh(true);
  } catch (e) {
    toast("导入失败：" + e.message);
  }
}

/* ---- Directives (Global & World Rules Library) ---- */
function renderDirectives() {
  const body = document.getElementById("viewBody");
  const list = DATA.directives || [];
  const sess = DATA.active_session;
  const activeTargets = new Set([sess?.scenario_id, sess?.character_id].filter(Boolean));
  const targetLabelMap = {};
  (DATA.scenarios || []).forEach(s => { targetLabelMap[s.id] = `📜 ${s.name}`; });
  (DATA.characters || []).forEach(c => { targetLabelMap[c.id] = `🎭 ${c.name}`; });

  const globalList = list.filter(d => d.scope !== "world");
  const worldList = list.filter(d => d.scope === "world");

  const cardHtml = (d) => {
    const isHit = d.enabled && (d.scope !== "world" || !d.target || activeTargets.has(d.target));
    const targetBadge = d.scope === "world"
      ? `<span class="pill" style="background:var(--accent-soft);color:var(--accent);">${esc(targetLabelMap[d.target] || d.target || "任意世界")}</span>`
      : `<span class="pill" style="background:var(--accent-soft);color:var(--accent);">🌐 全局生效</span>`;
    const activeBadge = isHit
      ? `<span class="pill" style="background:rgba(34,197,94,0.14);color:var(--green);">● 当前剧场生效中</span>`
      : (!d.enabled ? `<span class="pill" style="opacity:0.55;">已停用</span>` : `<span class="pill" style="opacity:0.65;">其他世界</span>`);
    return `
      <div class="card" style="opacity:${d.enabled ? "1" : "0.58"};display:flex;flex-direction:column;gap:8px;">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;">
          <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;">
            <strong style="font-size:14px;">${esc(d.title)}</strong>
            <span class="pill">${esc(d.category || "通用")}</span>
            ${targetBadge}
            ${activeBadge}
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
            <button class="switch ${d.enabled ? "on" : ""}" title="开关此规则" onclick="toggleDirectiveItem('${escJs(d.id)}', ${!d.enabled})"></button>
            <button class="btn sm" onclick="openDirectiveModal('${escJs(d.id)}')">编辑</button>
            <button class="btn sm danger" onclick="deleteDirectiveItem('${escJs(d.id)}')">删除</button>
          </div>
        </div>
        <div style="font-size:13px;line-height:1.65;color:var(--text-dim);white-space:pre-wrap;">${esc(d.content)}</div>
      </div>
    `;
  };

  body.innerHTML = `
    <div style="display:flex;flex-direction:column;gap:18px;max-width:960px;">
      <div class="card" style="background:rgba(99,102,241,0.08);border-color:rgba(99,102,241,0.28);">
        <div style="font-size:13px;line-height:1.65;color:var(--text-dim);">
          💡 <strong>规则库 vs 作者注释 (Author's Note)</strong>：长期有效的<strong>文风禁令、系统弹窗风格、防 OOC 提醒</strong>请放在这里按开关管理，每次 <code>turn-prep</code> 自动注入；剧场顶部的 <strong>Author's Note</strong> 则保持清爽，只用来写一两句当前幕的临时剧情节奏提示。
        </div>
      </div>

      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="font-size:14px;margin:0;">🌐 全局通用规则（跨所有世界与剧本自动生效 · ${globalList.length} 条）</h3>
          <button class="btn sm" onclick="openDirectiveModal(null, 'global')">＋ 新增全局规则</button>
        </div>
        ${globalList.length
          ? (window.AssetGroups && globalList.length >= 1
            ? window.AssetGroups.renderGroupedView({
                viewId: "directives_global",
                viewTitle: "全局规则",
                items: globalList,
                getItemId: d => d.id,
                getItemLabel: d => d.title || d.id,
                searchPlaceholder: "搜全局规则标题、分类、正文…",
                getSearchText: d => `${d.title || ""} ${d.category || ""} ${d.content || ""}`,
                getGroup: d => ({
                  key: "cat_" + String(d.category || "通用"),
                  label: String(d.category || "通用"),
                  icon: "🏷️",
                  order: 10,
                }),
                renderItems: arr => `<div style="display:flex;flex-direction:column;gap:10px;">${arr.map(cardHtml).join("")}</div>`,
                onRerender: () => renderDirectives(),
              })
            : `<div style="display:flex;flex-direction:column;gap:10px;">${globalList.map(cardHtml).join("")}</div>`)
          : `<div class="card" style="font-size:12px;color:var(--text-muted);">暂无全局规则，点击右上角新增一条通用文风或视角准则吧～</div>`}
      </div>

      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="font-size:14px;margin:0;">📖 本世界 / 剧本专属规则（按世界隔离防串台 · ${worldList.length} 条）</h3>
          <button class="btn sm primary" onclick="openDirectiveModal(null, 'world')">＋ 新增本世界规则</button>
        </div>
        ${worldList.length
          ? (window.AssetGroups && worldList.length >= 1
            ? window.AssetGroups.renderGroupedView({
                viewId: "directives_world",
                viewTitle: "本世界专属规则",
                items: worldList,
                getItemId: d => d.id,
                getItemLabel: d => d.title || d.id,
                searchPlaceholder: "搜专属规则、目标剧本…",
                getSearchText: d => `${d.title || ""} ${targetLabelMap[d.target] || d.target || ""} ${d.category || ""} ${d.content || ""}`,
                getGroup: d => {
                  const isActiveTarget = Boolean(d.target && activeTargets.has(d.target));
                  return {
                    key: "tgt_" + String(d.target || "general"),
                    label: targetLabelMap[d.target] || d.target || "通用专属",
                    icon: isActiveTarget ? "●" : "📖",
                    order: isActiveTarget ? 0 : 20,
                    priority: isActiveTarget,
                  };
                },
                renderItems: arr => `<div style="display:flex;flex-direction:column;gap:10px;">${arr.map(cardHtml).join("")}</div>`,
                onRerender: () => renderDirectives(),
              })
            : `<div style="display:flex;flex-direction:column;gap:10px;">${worldList.map(cardHtml).join("")}</div>`)
          : `<div class="card" style="font-size:12px;color:var(--text-muted);">暂无专属规则，可为当前剧本添加角色防 OOC 或专属系统弹窗规范。</div>`}
      </div>
    </div>
  `;
}

function toggleDirectiveScopeUI() {
  const scope = document.getElementById("dmScope").value;
  document.getElementById("dmTargetRow").style.visibility = scope === "world" ? "visible" : "hidden";
}

function openDirectiveModal(dirId, defaultScope) {
  const item = dirId ? (DATA.directives || []).find(d => d.id === dirId) : null;
  const sess = DATA.active_session;
  document.getElementById("dmTitle").textContent = item ? "✏️ 编辑导演规则" : "📌 新增导演规则";
  document.getElementById("dmId").value = item ? item.id : "";
  document.getElementById("dmName").value = item ? item.title : "";
  document.getElementById("dmCategory").value = item ? (item.category || "文风") : "文风";
  document.getElementById("dmScope").value = item ? (item.scope || "global") : (defaultScope || "global");
  document.getElementById("dmContent").value = item ? item.content : "";
  document.getElementById("dmEnabled").checked = item ? Boolean(item.enabled) : true;

  const opts = [];
  (DATA.scenarios || []).forEach(s => {
    opts.push(`<option value="${esc(s.id)}">📜 剧本：${esc(s.name)}</option>`);
  });
  (DATA.characters || []).forEach(c => {
    opts.push(`<option value="${esc(c.id)}">🎭 角色/世界卡：${esc(c.name)}</option>`);
  });
  const sel = document.getElementById("dmTarget");
  sel.innerHTML = opts.join("") || `<option value="">（暂无可用目标）</option>`;
  const preferredTarget = item ? item.target : (sess?.scenario_id || sess?.character_id || "");
  if (preferredTarget) sel.value = preferredTarget;

  toggleDirectiveScopeUI();
  openModal("directiveModal");
}

async function submitDirectiveModal() {
  const scope = document.getElementById("dmScope").value;
  const payload = {
    id: document.getElementById("dmId").value || null,
    title: document.getElementById("dmName").value.trim(),
    category: document.getElementById("dmCategory").value,
    scope,
    target: scope === "world" ? document.getElementById("dmTarget").value : "",
    content: document.getElementById("dmContent").value.trim(),
    enabled: document.getElementById("dmEnabled").checked,
  };
  if (!payload.title || !payload.content) {
    toast("请填写规则标题与正文");
    return;
  }
  await api("/api/directive/save", payload);
  closeModal("directiveModal");
  toast("已保存规则");
  await refresh(true);
}

async function toggleDirectiveItem(dirId, enabled) {
  await api("/api/directive/toggle", { id: dirId, enabled });
  toast(enabled ? "已启用规则" : "已停用规则");
  await refresh(true);
}

async function deleteDirectiveItem(dirId) {
  if (!confirm("确定要删除这条规则吗？")) return;
  await api("/api/directive/delete", { id: dirId });
  toast("已删除规则");
  await refresh(true);
}

/* ---- Event Wiring ---- */
document.querySelectorAll(".nav-btn").forEach(btn => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.getElementById("modeSwitch").addEventListener("click", async () => {
  const curOn = DATA?.active_session ? Boolean(DATA.active_session.tavern_mode) : Boolean(DATA?.config?.tavern_mode);
  const next = !curOn;
  await api("/api/mode", { tavern_mode: next });
  toast(next ? "已开启当前剧场跑团模式（其他日常对话不受影响）" : "已暂停当前剧场，恢复猫猫模式");
  await refresh(true);
});

document.getElementById("anSaveBtn").addEventListener("click", async () => {
  await api("/api/session/author_note", { author_note: document.getElementById("anInput").value });
  toast("已更新作者注释");
  await refresh(true);
});

const dz = document.getElementById("dropzone");
const fi = document.getElementById("fileInput");
dz.addEventListener("click", () => fi.click());
fi.addEventListener("change", e => {
  const f = e.target.files[0];
  e.target.value = "";
  handleFileUpload(f);
});
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("dragover"); });
dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
dz.addEventListener("drop", e => {
  e.preventDefault();
  dz.classList.remove("dragover");
  handleFileUpload(e.dataTransfer.files[0]);
});

let _BG_GEN_POLL_TIMER = null;
let _BG_GEN_NOTIFIED = false;

function stopBgGenerationSyncPoll() {
  if (_BG_GEN_POLL_TIMER) {
    clearTimeout(_BG_GEN_POLL_TIMER);
    _BG_GEN_POLL_TIMER = null;
  }
  _BG_GEN_NOTIFIED = false;
}

function startBgGenerationSyncPoll() {
  if (_BG_GEN_POLL_TIMER) return;
  const tick = async () => {
    _BG_GEN_POLL_TIMER = null;
    if (document.visibilityState === "hidden") return;
    if (typeof API_STREAMING !== "undefined" && API_STREAMING) {
      stopBgGenerationSyncPoll();
      return;
    }
    await syncAfterForegroundReturn({ fromPoll: true });
  };
  _BG_GEN_POLL_TIMER = setTimeout(tick, 2000);
}

async function syncAfterForegroundReturn(opts = {}) {
  if (typeof API_STREAMING !== "undefined" && API_STREAMING) return;
  const pending = window._agyBgGenPending || null;
  await refresh(true);
  const sess = DATA && DATA.active_session;
  const isGenerating = Boolean((sess && sess.generating) || (DATA && DATA.generating));

  if (isGenerating) {
    if (!_BG_GEN_NOTIFIED) {
      _BG_GEN_NOTIFIED = true;
      toast("⏳ 后台正在继续生成，稍后自动同步");
    }
    startBgGenerationSyncPoll();
    return;
  }

  stopBgGenerationSyncPoll();
  if (pending) {
    const sameSess = sess && String(sess.id || "") === String(pending.sessionId || "");
    const committed = Boolean(sameSess && Number(sess.current_floor || 0) > Number(pending.floorBefore || 0));
    window._agyBgGenPending = null;
    if (committed) {
      if (window._agyDraft && pending.sessionId) window._agyDraft.clear(pending.sessionId);
      if (typeof API_FAILED_DRAFT !== "undefined") API_FAILED_DRAFT = "";
      toast("✅ 后台生成已完成并自动同步");
    } else if (pending.draft && !pending.asSwipe && !opts.fromDisconnect) {
      // Server finished without advancing floor -> keep user's draft intact in the input box
      if (typeof API_FAILED_DRAFT !== "undefined") API_FAILED_DRAFT = pending.draft;
      const inp = document.getElementById("apiChatInput");
      if (inp && !inp.value.trim()) inp.value = pending.draft;
    }
  }
}

window.syncAfterForegroundReturn = syncAfterForegroundReturn;
window.startBgGenerationSyncPoll = startBgGenerationSyncPoll;
window.stopBgGenerationSyncPoll = stopBgGenerationSyncPoll;

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    syncAfterForegroundReturn({ fromVisibility: true });
  }
});

if (window.ExtCenterUI && typeof window.ExtCenterUI.setHooks === "function") {
  window.ExtCenterUI.setHooks({
    onSpritesUpdated: () => refresh(true),
    onFloorCgReady: () => refresh(true),
  });
  if (typeof window.ExtCenterUI.refreshConfig === "function") {
    window.ExtCenterUI.refreshConfig().then(() => {
      if (window.ExtCenterUI.isImageEnabled() && ACTIVE_TAB === "stage") {
        renderStage({ preserveScroll: true });
      }
    }).catch(() => {});
  }
}

/* ---- Collapsible Layout Controller (Desktop Sidebars + Topbar/Details + Action Dock) ---- */
(function () {
  const KEY = "agy_layout_ui_v1";
  const DEFAULT_STATE = {
    leftCollapsed: false,
    rightCollapsed: false,
    topDetailCollapsed: false,
    topAllCollapsed: false,
    dockAllCollapsed: false,
    dockCompactDesktop: false,
    dockCompactMobile: true,
  };
  let st = Object.assign({}, DEFAULT_STATE);
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || "null");
    if (saved && typeof saved === "object") Object.assign(st, saved);
  } catch (_) {}

  function isMob() {
    return window.innerWidth <= 768;
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (_) {}
  }
  function isDockCompact() {
    return isMob() ? Boolean(st.dockCompactMobile) : Boolean(st.dockCompactDesktop);
  }
  function syncToggleButtons() {
    document.querySelectorAll('[data-layout-toggle="left"]').forEach(btn => {
      btn.classList.toggle("is-collapsed", Boolean(st.leftCollapsed));
      btn.title = st.leftCollapsed ? "展开左侧菜单栏" : "收起左侧菜单栏";
    });
    document.querySelectorAll('[data-layout-toggle="right"]').forEach(btn => {
      btn.classList.toggle("is-collapsed", Boolean(st.rightCollapsed));
      btn.title = st.rightCollapsed ? "展开右侧状态栏" : "收起右侧状态栏";
    });
    document.querySelectorAll('[data-layout-toggle="topDetail"]').forEach(btn => {
      const col = Boolean(st.topDetailCollapsed);
      btn.classList.toggle("is-collapsed", col);
      btn.textContent = col ? "▾" : "▴";
      btn.title = col ? "展开顶部人设、预设与作者注释栏" : "收起顶部人设、预设与作者注释栏";
    });
    const topBtn = document.getElementById("topCollapseBtn");
    if (topBtn) {
      topBtn.textContent = st.topAllCollapsed ? "▾ 展开顶栏" : "▴ 收起顶栏";
      topBtn.setAttribute("aria-expanded", st.topAllCollapsed ? "false" : "true");
    }
    const dockAllBtn = document.getElementById("dockCollapseBtn");
    if (dockAllBtn) {
      dockAllBtn.textContent = st.dockAllCollapsed ? "✍️ 展开输入栏" : "▾ 收起输入栏";
      dockAllBtn.setAttribute("aria-expanded", st.dockAllCollapsed ? "false" : "true");
    }
  }
  function syncDockUi() {
    const dock = document.getElementById("actionDock");
    if (!dock) return;
    const hasComposer = Boolean(dock.querySelector(".api-composer"));
    const compact = hasComposer && isDockCompact();
    dock.classList.toggle("dock-compact", compact);
    const btn = dock.querySelector('[data-dock-toggle="1"]');
    if (btn) {
      btn.textContent = compact ? "▴" : "▾";
      btn.setAttribute("aria-expanded", compact ? "false" : "true");
      btn.title = compact ? "展开快捷胶囊、模型与工具栏" : "收起为极简单行输入条";
    }
  }
  function apply() {
    const shell = document.getElementById("appShell");
    if (shell) {
      shell.classList.toggle("left-collapsed", Boolean(st.leftCollapsed));
      shell.classList.toggle("right-collapsed", Boolean(st.rightCollapsed));
    }
    const stage = document.querySelector(".main-stage");
    if (stage) {
      stage.classList.toggle("top-detail-collapsed", Boolean(st.topDetailCollapsed));
      stage.classList.toggle("top-all-collapsed", Boolean(st.topAllCollapsed));
      stage.classList.toggle("dock-all-collapsed", Boolean(st.dockAllCollapsed));
    }
    syncToggleButtons();
    syncDockUi();
    if (window.MascotPetUI && typeof window.MascotPetUI.relayout === "function") {
      requestAnimationFrame(() => window.MascotPetUI.relayout());
    }
  }
  let _resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(_resizeTimer);
    _resizeTimer = setTimeout(() => {
      syncDockUi();
      if (window.MascotPetUI && typeof window.MascotPetUI.relayout === "function") {
        window.MascotPetUI.relayout();
      }
    }, 80);
  });

  window.LayoutUI = {
    apply,
    syncToggleButtons,
    syncDockUi,
    isDockCompact,
    toggleLeft() { st.leftCollapsed = !st.leftCollapsed; save(); apply(); },
    toggleRight() { st.rightCollapsed = !st.rightCollapsed; save(); apply(); },
    toggleTopDetail() { st.topDetailCollapsed = !st.topDetailCollapsed; save(); apply(); },
    toggleTopAll() { st.topAllCollapsed = !st.topAllCollapsed; save(); apply(); },
    toggleDockAll() { st.dockAllCollapsed = !st.dockAllCollapsed; save(); apply(); },
    toggleDock(forceCompact) {
      const next = typeof forceCompact === "boolean" ? forceCompact : !isDockCompact();
      if (isMob()) st.dockCompactMobile = next;
      else st.dockCompactDesktop = next;
      save();
      syncDockUi();
      if (window.MascotPetUI && typeof window.MascotPetUI.relayout === "function") {
        requestAnimationFrame(() => window.MascotPetUI.relayout());
      }
    },
  };
  apply();
})();

function _cleanEntityBaseName(raw) {
  return String(raw || "")
    .replace(/\s*[（(][^）)]*[）)]\s*/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim()
    .toLowerCase();
}

function resolveEntityAvatarFallback(ent) {
  if (!ent || ent.avatar_cleared) return "";
  if (ent.avatar) return ent.avatar;
  const chars = (DATA && Array.isArray(DATA.characters)) ? DATA.characters : [];
  if (ent.promoted_card_id) {
    const byId = chars.find(c => c && c.id === ent.promoted_card_id && c.avatar);
    if (byId) return byId.avatar;
  }
  const targets = new Set();
  const addName = (n) => {
    const s = String(n || "").trim().toLowerCase();
    if (s) targets.add(s);
    const b = _cleanEntityBaseName(n);
    if (b) targets.add(b);
  };
  addName(ent.name);
  if (Array.isArray(ent.aliases)) ent.aliases.forEach(addName);
  if (targets.size) {
    for (const c of chars) {
      if (!c || !c.avatar) continue;
      const cn = String(c.name || "").trim().toLowerCase();
      const cb = _cleanEntityBaseName(c.name);
      if ((cn && targets.has(cn)) || (cb && targets.has(cb))) {
        return c.avatar;
      }
    }
  }
  return "";
}

function toggleMemorySummaryEdit(forceState) {
  window._MEM_SUMMARY_EDIT = typeof forceState === "boolean" ? forceState : !window._MEM_SUMMARY_EDIT;
  renderInspector();
}

async function saveMemorySummaryInline() {
  const el = document.getElementById("memSummaryEditor");
  if (!el) return;
  try {
    await api("/api/session/memory", {
      action: "set_summary",
      memory_summary: el.value,
    });
    window._MEM_SUMMARY_EDIT = false;
    toast("💾 长期摘要已保存");
    await refresh(true);
  } catch (err) {
    toast("保存失败：" + (err.message || err));
  }
}

async function addKeyFactInline() {
  const el = document.getElementById("memNewFactInput");
  if (!el) return;
  const txt = (el.value || "").trim();
  if (!txt) {
    toast("请先输入关键事实内容");
    return;
  }
  try {
    await api("/api/session/memory", {
      action: "add_fact",
      fact_text: txt,
      pinned: true,
    });
    el.value = "";
    toast("📌 已新增关键事实");
    await refresh(true);
  } catch (err) {
    toast("新增失败：" + (err.message || err));
  }
}

async function deleteKeyFactItem(idx, factId) {
  try {
    await api("/api/session/memory", {
      action: "delete_fact",
      fact_index: idx,
      fact_id: factId || "",
    });
    toast("🗑 已删除该条关键事实");
    await refresh(true);
  } catch (err) {
    toast("删除失败：" + (err.message || err));
  }
}

async function toggleKeyFactPin(idx, factId) {
  try {
    await api("/api/session/memory", {
      action: "toggle_pin",
      fact_index: idx,
      fact_id: factId || "",
    });
    await refresh(true);
  } catch (err) {
    toast("操作失败：" + (err.message || err));
  }
}

function startEditKeyFactInline(idx) {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  window._FACT_INLINE_EDIT = { sid: sess.id, idx: Number(idx), saving: false };
  renderInspector();
  setTimeout(() => {
    const inp = document.getElementById("factInlineEditInput");
    if (inp) { inp.focus(); inp.select(); }
  }, 20);
}

function cancelEditKeyFactInline() {
  window._FACT_INLINE_EDIT = null;
  renderInspector();
}

async function commitEditKeyFactInline(idx, factId, nextText) {
  const st = window._FACT_INLINE_EDIT;
  if (!st || st.saving) return;
  const sess = DATA && DATA.active_session;
  const orig = sess && Array.isArray(sess.key_facts) ? sess.key_facts[idx] : null;
  const origText = typeof orig === "string" ? orig : String((orig && orig.text) || "");
  const cleaned = String(nextText || "").trim();
  if (!cleaned || cleaned === origText.trim()) {
    window._FACT_INLINE_EDIT = null;
    renderInspector();
    return;
  }
  st.saving = true;
  try {
    await api("/api/session/memory", {
      action: "edit_fact",
      fact_index: idx,
      fact_id: factId || "",
      fact_text: cleaned,
    });
    window._FACT_INLINE_EDIT = null;
    toast("💾 关键事实已更新");
    await refresh(true);
  } catch (err) {
    st.saving = false;
    toast("修改失败：" + (err.message || err));
  }
}

function toggleFactBatchMode(forceOpen) {
  const sess = DATA && DATA.active_session;
  if (!sess) return;
  const curOpen = Boolean(window._FACT_BATCH && window._FACT_BATCH.open && window._FACT_BATCH.sid === sess.id);
  const nextOpen = typeof forceOpen === "boolean" ? forceOpen : !curOpen;
  if (!nextOpen) {
    window._FACT_BATCH = null;
    renderInspector();
    return;
  }
  window._FACT_INLINE_EDIT = null;
  const items = (Array.isArray(sess.key_facts) ? sess.key_facts : []).map(f => {
    if (typeof f === "string") return { text: f, pinned: false, importance: 4, aliases: [], floor: 0, node_id: "" };
    return {
      ...(f.id !== undefined && f.id !== null && String(f.id).trim() ? { id: String(f.id).trim() } : {}),
      text: String(f.text || ""),
      pinned: Boolean(f.pinned),
      importance: Math.max(1, Math.min(5, Number(f.importance ?? 4) || 4)),
      aliases: Array.isArray(f.aliases) ? [...f.aliases] : [],
      floor: Number(f.floor || 0) || 0,
      node_id: String(f.node_id || ""),
    };
  });
  window._FACT_BATCH = { open: true, sid: sess.id, items, selected: new Set() };
  renderInspector();
}

function factBatchToggleOne(idx, checked) {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (checked) fb.selected.add(idx);
  else fb.selected.delete(idx);
  renderInspector();
}

function factBatchToggleSelectAll() {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (fb.selected.size === fb.items.length) fb.selected.clear();
  else fb.items.forEach((_, i) => fb.selected.add(i));
  renderInspector();
}

function factBatchUpdateText(idx, val) {
  const fb = window._FACT_BATCH;
  if (!fb || !fb.items[idx]) return;
  fb.items[idx].text = val;
}

function factBatchTogglePinOne(idx) {
  const fb = window._FACT_BATCH;
  if (!fb || !fb.items[idx]) return;
  fb.items[idx].pinned = !fb.items[idx].pinned;
  renderInspector();
}

function factBatchUpdateImportance(idx, lv) {
  const fb = window._FACT_BATCH;
  if (!fb || !fb.items[idx]) return;
  fb.items[idx].importance = Math.max(1, Math.min(5, Number(lv) || 4));
}

function factBatchApplyPin(pinVal) {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (!fb.selected.size) return toast("请先勾选要批量操作的关键事实");
  fb.selected.forEach(i => { if (fb.items[i]) fb.items[i].pinned = Boolean(pinVal); });
  renderInspector();
}

function factBatchApplyImportance(lv) {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (!fb.selected.size) return toast("请先勾选要修改重要度的关键事实");
  const clamped = Math.max(1, Math.min(5, Number(lv) || 4));
  fb.selected.forEach(i => { if (fb.items[i]) fb.items[i].importance = clamped; });
  renderInspector();
}

function factBatchDeleteOne(idx) {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  fb.items.splice(idx, 1);
  const nextSelected = new Set();
  fb.selected.forEach(i => {
    if (i < idx) nextSelected.add(i);
    else if (i > idx) nextSelected.add(i - 1);
  });
  fb.selected = nextSelected;
  renderInspector();
}

function factBatchDeleteSelected() {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (!fb.selected.size) return toast("请先勾选要删除的关键事实");
  fb.items = fb.items.filter((_, i) => !fb.selected.has(i));
  fb.selected.clear();
  renderInspector();
}

async function saveFactBatchChanges(btnEl) {
  const fb = window._FACT_BATCH;
  if (!fb) return;
  if (btnEl) btnEl.disabled = true;
  try {
    const cleaned = fb.items
      .map(it => ({
        ...(it.id !== undefined && it.id !== null && String(it.id).trim() ? { id: String(it.id).trim() } : {}),
        text: String(it.text || "").trim(),
        pinned: Boolean(it.pinned),
        importance: Math.max(1, Math.min(5, Number(it.importance ?? 4) || 4)),
        aliases: Array.isArray(it.aliases) ? it.aliases : [],
        floor: Number(it.floor || 0) || 0,
        node_id: String(it.node_id || ""),
      }))
      .filter(it => it.text);
    await api("/api/session/memory", {
      action: "batch_update_facts",
      facts_list: cleaned,
      session_id: fb.sid,
    });
    window._FACT_BATCH = null;
    toast(`💾 已一次性保存 ${cleaned.length} 条关键事实`);
    await refresh(true);
  } catch (err) {
    toast("批量保存失败：" + (err.message || err));
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

try {
  const _initTab = new URLSearchParams(window.location.search).get("tab");
  const _validTabs = new Set(["stage", "codex", "scenarios", "workshop", "novels", "worldtree", "characters", "lorebooks", "directives", "api", "settings"]);
  if (_initTab && _validTabs.has(_initTab)) {
    ACTIVE_TAB = _initTab;
    document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === _initTab));
    if (window.history && typeof window.history.replaceState === "function") {
      window.history.replaceState(null, "", window.location.pathname);
    }
  }
} catch (_) {}

refresh(true);
setInterval(() => refresh(false), 1800);
