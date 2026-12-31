/* AGY-Tavern — Unified Two-Step Launch Configuration Modal (Scenarios & Character Cards)
 * Allows players to freely choose Opening / Alternate Greetings / Custom Opening,
 * Persona, Writing Preset, Lorebooks, Cast, Time/Location, Display Mode, and Dice before starting.
 */
(function () {
  "use strict";

  const MODAL_ID = "launchSetupModal";

  const _state = {
    mode: "character", // "scenario" | "character"
    scenarioId: null,
    startAct: "",
    charId: "",
    openingChoice: "char:0", // "scenario" | "char:<idx>" | "custom"
    expandedCards: new Set(),
    personaId: "",
    presetId: "",
    lorebookIds: new Set(),
    recommendedLoreIds: [],
    castIds: new Set(),
    customOpening: "",
    saveAsGreeting: false,
    customTime: "",
    customLocation: "",
    stageMode: "scroll", // "scroll" | "vn"
    diceEnabled: false,
    submitting: false,
  };

  function _esc(s) {
    if (typeof esc === "function") return esc(s);
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function _getScenario(id) {
    return (window.DATA && Array.isArray(DATA.scenarios) ? DATA.scenarios : []).find(s => s.id === id) || null;
  }

  function _getChar(id) {
    return (window.DATA && Array.isArray(DATA.characters) ? DATA.characters : []).find(c => c.id === id) || null;
  }

  function _getPersona(id) {
    return (window.DATA && Array.isArray(DATA.personas) ? DATA.personas : []).find(p => p.id === id) || null;
  }

  function _getPreset(id) {
    return (window.DATA && Array.isArray(DATA.presets) ? DATA.presets : []).find(p => p.id === id) || null;
  }

  function _getScenarioOpeningInfo(sc, actId) {
    if (!sc) return { text: "", label: "" };
    const acts = Array.isArray(sc.acts) ? sc.acts : [];
    const act = (actId ? acts.find(a => a.id === actId) : null)
      || acts.find(a => a.status === "active")
      || acts[0]
      || null;
    if (act && String(act.opening || "").trim()) {
      return {
        text: String(act.opening).trim(),
        label: `当前分幕默认开场（${act.title || act.id}）`,
      };
    }
    if (String(sc.opening || "").trim()) {
      return {
        text: String(sc.opening).trim(),
        label: "剧本默认开场白",
      };
    }
    return { text: "", label: "" };
  }

  function _buildOpeningOptions() {
    const opts = [];
    if (_state.mode === "scenario") {
      const sc = _getScenario(_state.scenarioId);
      const scOpen = _getScenarioOpeningInfo(sc, _state.startAct);
      if (scOpen.text) {
        opts.push({
          key: "scenario",
          badge: "剧本默认",
          title: scOpen.label,
          text: scOpen.text,
          recommended: true,
        });
      }
    }
    const ch = _getChar(_state.charId);
    if (ch) {
      const gList = [ch.first_mes || "", ...(Array.isArray(ch.alternate_greetings) ? ch.alternate_greetings : [])];
      gList.forEach((raw, idx) => {
        const txt = String(raw || "").trim();
        if (!txt && idx > 0) return;
        const isFirst = idx === 0;
        const prefix = _state.mode === "scenario" ? `驱动卡「${ch.name}」· ` : "";
        opts.push({
          key: `char:${idx}`,
          badge: isFirst ? "主开场 #1" : `备选 #${idx + 1}`,
          title: `${prefix}${isFirst ? "默认开场白" : `备选开场白 #${idx + 1}`}`,
          text: txt || `（${ch.name} 默认开场）`,
          recommended: _state.mode === "character" && isFirst,
        });
      });
    }
    opts.push({
      key: "custom",
      badge: "自定义",
      title: "手写自定义开场白（自由设定第一幕场景）",
      text: "自己编写第 0 楼开场剧情，支持 {{char}} / {{user}} 占位符，并可一键存为该角色卡的备用开场白。",
      isCustom: true,
    });
    return opts;
  }

  function _ensureValidOpeningChoice(opts) {
    if (!opts.some(o => o.key === _state.openingChoice)) {
      _state.openingChoice = opts[0] ? opts[0].key : "custom";
    }
  }

  function _ensureModal() {
    let el = document.getElementById(MODAL_ID);
    if (el) return el;
    el = document.createElement("div");
    el.id = MODAL_ID;
    el.className = "modal-backdrop";
    el.innerHTML = `<div class="modal ls-modal" role="dialog" aria-modal="true" aria-labelledby="lsModalTitle"></div>`;
    el.addEventListener("click", (e) => {
      if (e.target === el && !_state.submitting) close();
    });
    el.addEventListener("click", _handleModalClick);
    el.addEventListener("change", _handleModalChange);
    el.addEventListener("input", _handleModalInput);
    document.body.appendChild(el);
    return el;
  }

  function _handleModalClick(e) {
    const actEl = e.target.closest("[data-ls-action]");
    if (!actEl) return;
    const action = actEl.dataset.lsAction;
    if (action === "close") {
      if (!_state.submitting) close();
      return;
    }
    if (action === "toggle-expand") {
      e.stopPropagation();
      const key = actEl.dataset.lsKey || "";
      if (!key) return;
      if (_state.expandedCards.has(key)) _state.expandedCards.delete(key);
      else _state.expandedCards.add(key);
      _renderOpeningList();
      return;
    }
    if (action === "pick-opening") {
      const key = actEl.dataset.lsKey || "";
      if (!key) return;
      _state.openingChoice = key;
      _renderOpeningList();
      if (key === "custom") {
        const ta = document.getElementById("lsCustomOpeningText");
        if (ta) setTimeout(() => ta.focus(), 30);
      }
      return;
    }
    if (action === "toggle-lore") {
      const lid = actEl.dataset.lsId || "";
      if (!lid) return;
      if (_state.lorebookIds.has(lid)) _state.lorebookIds.delete(lid);
      else _state.lorebookIds.add(lid);
      _renderLoreChips();
      return;
    }
    if (action === "lore-clear") {
      _state.lorebookIds.clear();
      _renderLoreChips();
      return;
    }
    if (action === "lore-reset") {
      _state.lorebookIds = new Set(_state.recommendedLoreIds);
      _renderLoreChips();
      return;
    }
    if (action === "toggle-cast") {
      const cid = actEl.dataset.lsId || "";
      if (!cid || cid === _state.charId) return;
      if (_state.castIds.has(cid)) _state.castIds.delete(cid);
      else _state.castIds.add(cid);
      _renderCastChips();
      return;
    }
    if (action === "pick-stage-mode") {
      const m = actEl.dataset.lsMode === "vn" ? "vn" : "scroll";
      _state.stageMode = m;
      const box = document.getElementById("lsStageModeGroup");
      if (box) {
        box.querySelectorAll("[data-ls-action='pick-stage-mode']").forEach(btn => {
          btn.classList.toggle("active", btn.dataset.lsMode === m);
        });
      }
      return;
    }
    if (action === "open-api-setup") {
      close();
      if (typeof startOnboardingTour === "function") startOnboardingTour({ force: true, step: 1 });
      else if (typeof switchTab === "function") switchTab("api");
      return;
    }
    if (action === "submit") {
      _submitLaunch();
    }
  }

  function _handleModalChange(e) {
    const t = e.target;
    if (!t || !t.id) return;
    if (t.id === "lsStartActSel") {
      _state.startAct = t.value;
      _renderOpeningList();
    } else if (t.id === "lsCharSel") {
      _state.charId = t.value;
      _state.castIds.delete(_state.charId);
      const opts = _buildOpeningOptions();
      _ensureValidOpeningChoice(opts);
      _renderOpeningList();
      _renderCastChips();
    } else if (t.id === "lsPersonaSel") {
      _state.personaId = t.value;
      _renderMetaHints();
    } else if (t.id === "lsPresetSel") {
      _state.presetId = t.value;
      _renderMetaHints();
    } else if (t.id === "lsSaveAsGreetingChk") {
      _state.saveAsGreeting = Boolean(t.checked);
    } else if (t.id === "lsDiceChk") {
      _state.diceEnabled = Boolean(t.checked);
    }
  }

  function _handleModalInput(e) {
    const t = e.target;
    if (!t || !t.id) return;
    if (t.id === "lsCustomOpeningText") {
      _state.customOpening = t.value;
    } else if (t.id === "lsCustomTime") {
      _state.customTime = t.value;
    } else if (t.id === "lsCustomLoc") {
      _state.customLocation = t.value;
    }
  }

  function _renderOpeningList() {
    const listEl = document.getElementById("lsOpeningList");
    const customBox = document.getElementById("lsCustomOpeningBox");
    const countBadge = document.getElementById("lsOpeningCount");
    if (!listEl) return;

    const opts = _buildOpeningOptions();
    _ensureValidOpeningChoice(opts);
    if (countBadge) {
      const presetCount = opts.filter(o => !o.isCustom).length;
      countBadge.textContent = `共 ${presetCount} 条预设开场 + 自定义`;
    }

    listEl.innerHTML = opts.map(o => {
      const selected = _state.openingChoice === o.key;
      const expanded = _state.expandedCards.has(o.key);
      const cleanText = String(o.text || "").trim();
      const canExpand = !o.isCustom && cleanText.length > 110;
      return `
        <div class="ls-open-card ${selected ? "selected" : ""}" data-ls-action="pick-opening" data-ls-key="${_esc(o.key)}">
          <div class="ls-open-head">
            <div class="ls-open-title-row">
              <span class="ls-radio-dot" aria-hidden="true"></span>
              <span class="tag ${o.recommended ? "gold" : (o.isCustom ? "accent" : "")}">${_esc(o.badge)}</span>
              <strong class="ls-open-title">${_esc(o.title)}</strong>
              ${!o.isCustom ? `<span class="ls-char-cnt">${cleanText.length} 字</span>` : ""}
            </div>
            ${canExpand ? `<button type="button" class="btn sm ls-expand-btn" data-ls-action="toggle-expand" data-ls-key="${_esc(o.key)}">${expanded ? "收起" : "展开全文"}</button>` : ""}
          </div>
          <div class="ls-open-preview ${expanded ? "expanded" : ""}">${_esc(cleanText)}</div>
        </div>
      `;
    }).join("");

    if (customBox) {
      const showCustom = _state.openingChoice === "custom";
      customBox.style.display = showCustom ? "flex" : "none";
      const ta = document.getElementById("lsCustomOpeningText");
      if (ta && ta.value !== _state.customOpening) ta.value = _state.customOpening;
      const chk = document.getElementById("lsSaveAsGreetingChk");
      if (chk) chk.checked = _state.saveAsGreeting;
    }
  }

  function _renderMetaHints() {
    const pHint = document.getElementById("lsPersonaHint");
    const prHint = document.getElementById("lsPresetHint");
    const p = _getPersona(_state.personaId);
    const pr = _getPreset(_state.presetId);
    if (pHint) {
      const desc = String((p && p.description) || "").replace(/\s+/g, " ").trim();
      pHint.textContent = desc ? desc.slice(0, 68) + (desc.length > 68 ? "…" : "") : "未填写人设简介";
    }
    if (prHint) {
      const desc = String((pr && (pr.description || pr.style_guidelines || pr.system_instructions)) || "").replace(/\s+/g, " ").trim();
      prHint.textContent = desc ? desc.slice(0, 68) + (desc.length > 68 ? "…" : "") : "默认叙事文风";
    }
  }

  function _renderLoreChips() {
    const box = document.getElementById("lsLoreChips");
    const cnt = document.getElementById("lsLoreCount");
    if (!box) return;
    const books = (window.DATA && Array.isArray(DATA.lorebooks)) ? DATA.lorebooks : [];
    if (cnt) cnt.textContent = `已选 ${_state.lorebookIds.size} / ${books.length}`;
    if (!books.length) {
      box.innerHTML = `<span class="ls-muted-tip">当前暂无独立世界书（角色卡内嵌世界书会自动生效）</span>`;
      return;
    }
    box.innerHTML = books.map(b => {
      const on = _state.lorebookIds.has(b.id);
      const eCnt = Array.isArray(b.entries) ? b.entries.length : 0;
      const isRec = _state.recommendedLoreIds.includes(b.id);
      return `
        <button type="button" class="ls-chip ${on ? "active" : ""}" data-ls-action="toggle-lore" data-ls-id="${_esc(b.id)}" title="${_esc(b.description || b.name)}">
          <span>${on ? "✓" : "+"}</span>
          <span>${_esc(b.name || b.id)}</span>
          <span class="ls-chip-meta">${eCnt}条${isRec ? " · 推荐" : ""}</span>
        </button>
      `;
    }).join("");
  }

  function _renderCastChips() {
    const box = document.getElementById("lsCastChips");
    if (!box) return;
    const chars = ((window.DATA && Array.isArray(DATA.characters)) ? DATA.characters : [])
      .filter(c => c.id !== _state.charId);
    if (!chars.length) {
      box.innerHTML = `<span class="ls-muted-tip">暂无其他可选配角卡</span>`;
      return;
    }
    box.innerHTML = chars.map(c => {
      const on = _state.castIds.has(c.id);
      return `
        <button type="button" class="ls-chip ${on ? "active" : ""}" data-ls-action="toggle-cast" data-ls-id="${_esc(c.id)}">
          <span>${on ? "✓" : "+"}</span>
          <span>${_esc(c.name || c.id)}</span>
        </button>
      `;
    }).join("");
  }

  function _renderModalBody() {
    const modal = _ensureModal();
    const card = modal.querySelector(".ls-modal");
    const sc = _state.mode === "scenario" ? _getScenario(_state.scenarioId) : null;
    const ch = _getChar(_state.charId);
    const personas = (window.DATA && Array.isArray(DATA.personas)) ? DATA.personas : [];
    const presets = (window.DATA && Array.isArray(DATA.presets)) ? DATA.presets : [];
    const chars = (window.DATA && Array.isArray(DATA.characters)) ? DATA.characters : [];

    const headTitle = sc ? `📜 剧本开局配置 · ${sc.name}` : `🎭 角色开局配置 · ${(ch && ch.name) || _state.charId}`;
    const headSub = sc
      ? `${sc.world || "通用世界观"} · 可自由切换起始分幕、驱动角色开场白、主角人设、文风预设与世界书`
      : `${(ch && ch.personality) || "角色卡自由开局"} · 可自由挑选开场白、主角人设、文风预设与挂载世界书`;
    const avatarHtml = (ch && ch.avatar)
      ? `<img class="ls-head-avatar" src="${_esc(ch.avatar)}" alt="${_esc(ch.name)}" />`
      : `<div class="ls-head-avatar ls-head-avatar-fallback">${sc ? "📜" : "✦"}</div>`;

    const scenarioControlsHtml = sc ? `
      <div class="ls-grid-2">
        <div class="form-row">
          <label>📍 起始章节（分幕）</label>
          <select id="lsStartActSel">
            ${(sc.acts || []).map(a => `<option value="${_esc(a.id)}" ${a.id === _state.startAct ? "selected" : ""}>${_esc(a.title || a.id)}</option>`).join("") || `<option value="">默认序章</option>`}
          </select>
        </div>
        <div class="form-row">
          <label>🎭 领衔驱动角色卡</label>
          <select id="lsCharSel">
            ${chars.map(c => `<option value="${_esc(c.id)}" ${c.id === _state.charId ? "selected" : ""}>${_esc(c.name)}${c.id === sc.recommended_char ? "（剧本推荐）" : ""}</option>`).join("")}
          </select>
        </div>
      </div>
    ` : "";

    const apiReadyNow = (typeof isApiMode !== "function" || !isApiMode()) || (() => {
      const ap = typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null;
      return Boolean(ap && (ap.has_key || ap.provider === "ollama" || ap.provider === "custom"));
    })();
    const reassureBannerHtml = `
      <div class="ls-reassure-bar">
        <span>✨ 默认已为你选好最佳搭配，直接点右下角「确认配置并开局」即可游玩；想自定义开场白、人设或文风再按需调整。</span>
        ${!apiReadyNow ? `<button type="button" class="btn sm primary" data-ls-action="open-api-setup">⚡ 尚未填 AI Key，先 10 秒快配</button>` : ""}
      </div>
    `;

    card.innerHTML = `
      <div class="ls-header">
        <div class="ls-header-main">
          ${avatarHtml}
          <div class="ls-header-text">
            <h2 id="lsModalTitle">${_esc(headTitle)}</h2>
            <p>${_esc(headSub)}</p>
          </div>
        </div>
        <button type="button" class="btn sm" data-ls-action="close" aria-label="关闭">✕</button>
      </div>

      <div class="ls-body">
        ${reassureBannerHtml}
        ${scenarioControlsHtml}

        <div class="ls-section">
          <div class="ls-sec-head">
            <span class="ls-sec-title">✨ 1. 选择开场白</span>
            <span id="lsOpeningCount" class="ls-sec-meta"></span>
          </div>
          <div id="lsOpeningList" class="ls-open-list"></div>
          <div id="lsCustomOpeningBox" class="ls-custom-open-box" style="display:none;">
            <textarea id="lsCustomOpeningText" rows="4" placeholder="写下你想要的第一幕开场白（支持 {{char}} 与 {{user}}），例如：暴雨敲打着玻璃窗，{{char}}抬起眼望向推门而入的{{user}}……"></textarea>
            <label class="ls-inline-chk">
              <input id="lsSaveAsGreetingChk" type="checkbox" />
              <span>同时保存为该角色卡的备用开场白（下次可直接勾选）</span>
            </label>
          </div>
        </div>

        <div class="ls-section">
          <div class="ls-sec-head">
            <span class="ls-sec-title">👤 2. 主角人设与文风预设</span>
          </div>
          <div class="ls-grid-2">
            <div class="form-row">
              <label>👤 玩家人设卡</label>
              <select id="lsPersonaSel">
                ${personas.map(p => `<option value="${_esc(p.id)}" ${p.id === _state.personaId ? "selected" : ""}>${_esc(p.name)}${p.world ? ` · ${_esc(p.world)}` : ""}</option>`).join("")}
              </select>
              <div id="lsPersonaHint" class="ls-field-hint"></div>
            </div>
            <div class="form-row">
              <label>✍️ 文风预设</label>
              <select id="lsPresetSel">
                ${presets.map(p => `<option value="${_esc(p.id)}" ${p.id === _state.presetId ? "selected" : ""}>${_esc(p.name || p.id)}</option>`).join("")}
              </select>
              <div id="lsPresetHint" class="ls-field-hint"></div>
            </div>
          </div>
        </div>

        <div class="ls-section">
          <div class="ls-sec-head">
            <span class="ls-sec-title">📖 3. 挂载世界书（可多选或全不选）</span>
            <div class="ls-sec-actions">
              <span id="lsLoreCount" class="ls-sec-meta"></span>
              <button type="button" class="btn sm" data-ls-action="lore-reset">恢复推荐</button>
              <button type="button" class="btn sm" data-ls-action="lore-clear">全不选</button>
            </div>
          </div>
          <div id="lsLoreChips" class="ls-chip-wrap"></div>
        </div>

        <details class="ls-adv-details">
          <summary>⚙️ 更多开局选项（初始时空 / 舞台模式 / 掷骰检定 / 同台群聊配角）</summary>
          <div class="ls-adv-body">
            <div class="ls-grid-2">
              <div class="form-row">
                <label>⏰ 自定义初始时间（留空沿用默认）</label>
                <input id="lsCustomTime" type="text" value="${_esc(_state.customTime)}" placeholder="例如：暴雨午夜 01:30" />
              </div>
              <div class="form-row">
                <label>📍 自定义初始地点（留空沿用默认）</label>
                <input id="lsCustomLoc" type="text" value="${_esc(_state.customLocation)}" placeholder="例如：钟楼天台 / 雨夜旧书馆" />
              </div>
            </div>

            <div class="ls-grid-2 ls-adv-toggles">
              <div class="form-row">
                <label>🎬 开局呈现模式</label>
                <div id="lsStageModeGroup" class="ls-seg-group">
                  <button type="button" class="ls-seg-btn ${_state.stageMode === "scroll" ? "active" : ""}" data-ls-action="pick-stage-mode" data-ls-mode="scroll">📜 小说卷轴</button>
                  <button type="button" class="ls-seg-btn ${_state.stageMode === "vn" ? "active" : ""}" data-ls-action="pick-stage-mode" data-ls-mode="vn">🎮 Galgame 舞台</button>
                </div>
              </div>
              <div class="form-row" style="justify-content:flex-end;">
                <label class="ls-inline-chk ls-dice-box">
                  <input id="lsDiceChk" type="checkbox" ${_state.diceEnabled ? "checked" : ""} />
                  <span>🎲 开局启用 d100 掷骰判定（危险行动自动检定）</span>
                </label>
              </div>
            </div>

            <div class="form-row">
              <label>👥 同台群聊配角（可选多角色同屏）</label>
              <div id="lsCastChips" class="ls-chip-wrap"></div>
            </div>
          </div>
        </details>
      </div>

      <div class="ls-footer">
        <button type="button" class="btn" data-ls-action="close">取消</button>
        <button id="lsConfirmBtn" type="button" class="btn primary" data-ls-action="submit">▶ 确认配置并开局</button>
      </div>
    `;

    _renderOpeningList();
    _renderMetaHints();
    _renderLoreChips();
    _renderCastChips();
  }

  function _resolveDefaults(opts) {
    const personas = (window.DATA && Array.isArray(DATA.personas)) ? DATA.personas : [];
    const presets = (window.DATA && Array.isArray(DATA.presets)) ? DATA.presets : [];
    const chars = (window.DATA && Array.isArray(DATA.characters)) ? DATA.characters : [];
    const cfg = (window.DATA && DATA.config) ? DATA.config : {};
    const validPersona = (id) => personas.some(p => p.id === id) ? id : (personas[0] ? personas[0].id : "default_user");
    const validPreset = (id) => presets.some(p => p.id === id) ? id : (presets[0] ? presets[0].id : "galgame_sweet");

    _state.expandedCards = new Set();
    _state.customOpening = "";
    _state.saveAsGreeting = false;
    _state.customTime = "";
    _state.customLocation = "";
    _state.submitting = false;
    _state.diceEnabled = Boolean(window.DATA && DATA.active_session && DATA.active_session.dice_enabled);

    if (opts.mode === "scenario") {
      const sc = _getScenario(opts.scenarioId);
      if (!sc) return false;
      _state.mode = "scenario";
      _state.scenarioId = sc.id;
      const acts = Array.isArray(sc.acts) ? sc.acts : [];
      _state.startAct = opts.startAct || (acts[0] ? acts[0].id : "");
      const recChar = sc.recommended_char && _getChar(sc.recommended_char)
        ? sc.recommended_char
        : (chars[0] ? chars[0].id : "");
      _state.charId = recChar;
      _state.personaId = validPersona(sc.recommended_persona || cfg.active_persona || "default_user");
      _state.presetId = validPreset(sc.recommended_preset || cfg.default_preset || "galgame_sweet");
      const recLores = Array.isArray(sc.recommended_lorebooks) ? sc.recommended_lorebooks.filter(Boolean) : [];
      _state.recommendedLoreIds = recLores.slice();
      _state.lorebookIds = new Set(recLores);
      const recCast = Array.isArray(sc.recommended_cast)
        ? sc.recommended_cast.filter(id => id && id !== _state.charId && Boolean(_getChar(id)))
        : [];
      _state.castIds = new Set(recCast);
      const scOpen = _getScenarioOpeningInfo(sc, _state.startAct);
      _state.openingChoice = scOpen.text ? "scenario" : "char:0";
      _state.stageMode = "scroll";
      return true;
    }

    const ch = _getChar(opts.charId);
    if (!ch) return false;
    _state.mode = "character";
    _state.scenarioId = null;
    _state.startAct = "";
    _state.charId = ch.id;

    let defPid = cfg.active_persona || "default_user";
    let defPreset = cfg.default_preset || "galgame_sweet";
    let defLores = [];
    if (typeof _resolveLaunchConfig === "function") {
      const resolved = _resolveLaunchConfig(ch.id);
      if (resolved) {
        defPid = resolved.pid || defPid;
        defPreset = resolved.presetId || defPreset;
        defLores = Array.isArray(resolved.defaultLore) ? resolved.defaultLore : [];
      }
    }
    _state.personaId = validPersona(defPid);
    _state.presetId = validPreset(defPreset);
    _state.recommendedLoreIds = defLores.slice();
    _state.lorebookIds = new Set(defLores);
    _state.castIds = new Set();

    if (opts.greetingVal === "custom") {
      _state.openingChoice = "custom";
    } else if (opts.greetingVal != null && String(opts.greetingVal).trim() !== "") {
      _state.openingChoice = `char:${Number(opts.greetingVal) || 0}`;
    } else {
      _state.openingChoice = "char:0";
    }
    const curStage = (typeof isVnStageMode === "function" ? isVnStageMode() : false) ? "vn" : "scroll";
    _state.stageMode = curStage;
    return true;
  }

  async function _submitLaunch() {
    if (_state.submitting) return;
    const isCustom = _state.openingChoice === "custom";
    const customOpening = isCustom ? String(_state.customOpening || "").trim() : "";
    if (isCustom && !customOpening) {
      if (typeof toast === "function") toast("请填写自定义开场白内容，或选择上方已有开场白");
      const ta = document.getElementById("lsCustomOpeningText");
      if (ta) ta.focus();
      return;
    }

    const btn = document.getElementById("lsConfirmBtn");
    _state.submitting = true;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ 正在建档开局…";
    }

    try {
      const payload = {
        char_id: _state.charId || null,
        persona_id: _state.personaId || null,
        preset_id: _state.presetId || null,
        lorebook_ids: Array.from(_state.lorebookIds),
        cast_ids: Array.from(_state.castIds),
        custom_time: String(_state.customTime || "").trim() || null,
        custom_location: String(_state.customLocation || "").trim() || null,
        dice_enabled: Boolean(_state.diceEnabled),
      };

      if (_state.mode === "scenario") {
        payload.scenario_id = _state.scenarioId;
        payload.start_act = _state.startAct || null;
      }

      if (isCustom) {
        payload.custom_opening = customOpening;
        payload.save_as_greeting = Boolean(_state.saveAsGreeting);
      } else if (_state.openingChoice.startsWith("char:")) {
        payload.greeting_index = Math.max(0, Number(_state.openingChoice.slice(5)) || 0);
        if (_state.mode === "scenario") {
          payload.prefer_char_greeting = true;
        }
      }

      await api("/api/session/start", payload);
      close();

      if (typeof setStageDisplayMode === "function") {
        setStageDisplayMode(_state.stageMode, { silent: true });
      }

      const pObj = _getPersona(_state.personaId);
      const prObj = _getPreset(_state.presetId);
      const pName = (pObj && pObj.name) || _state.personaId;
      const prName = (prObj && prObj.name) || _state.presetId;
      if (typeof toast === "function") {
        toast(`🚀 开局成功！人设「${pName}」· 文风「${prName}」· 已挂载 ${_state.lorebookIds.size} 本世界书`);
      }

      if (typeof ACTIVE_TAB !== "undefined") {
        ACTIVE_TAB = "stage";
      }
      document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === "stage"));
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      if (typeof toast === "function") toast("开局失败：" + ((err && err.message) || err));
    } finally {
      _state.submitting = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "▶ 确认配置并开局";
      }
    }
  }

  function open(opts) {
    if (typeof _guardStreamingSwitch === "function" && _guardStreamingSwitch()) return;
    if (!_resolveDefaults(opts || {})) {
      if (typeof toast === "function") toast("未找到目标剧本或角色卡");
      return;
    }
    _renderModalBody();
    const modal = _ensureModal();
    modal.classList.add("open");
  }

  function close() {
    const modal = document.getElementById(MODAL_ID);
    if (modal) modal.classList.remove("open");
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const modal = document.getElementById(MODAL_ID);
      if (modal && modal.classList.contains("open") && !_state.submitting) {
        close();
      }
    }
  });

  window.LaunchSetupUI = { open, close };
  window.openLaunchSetupModal = open;
})();
