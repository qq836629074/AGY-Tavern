/* AGY-Tavern v0.5.0 — Scenario Library Full View/Edit Modal (window.ScenarioEditorUI) */
(function () {
  "use strict";

  var STYLE_ID = "agyScenarioEditorStyles";
  var MODAL_ID = "scenarioEditorModal";

  var STATE = {
    open: false,
    mode: "edit", // "view" | "edit"
    isNew: false,
    scenarioId: "",
    draft: null,
    expandedOpenings: {},
    syncSession: true,
    saving: false,
  };

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _escJs(s) {
    if (typeof escJs === "function") return escJs(String(s == null ? "" : s));
    return String(s == null ? "" : s).replace(/\\/g, "\\\\").replace(/'/g, "\\'");
  }

  function _notify(msg) {
    if (typeof toast === "function") toast(msg);
  }

  function _injectScopedStyles() {
    if (typeof document === "undefined" || document.getElementById(STYLE_ID)) return;
    var st = document.createElement("style");
    st.id = STYLE_ID;
    st.textContent = [
      ".sce-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;inset:0;z-index:var(--z-modal,1450);background:var(--bg-backdrop);backdrop-filter:blur(6px);display:none;align-items:center;justify-content:center;padding:16px;}",
      ".sce-backdrop.open{display:flex;}",
      ".sce-dialog{width:min(940px,96vw);max-height:90vh;display:flex;flex-direction:column;background:var(--bg-elev);color:var(--text);border:1px solid var(--border-strong);border-radius:var(--radius-modal,18px);box-shadow:var(--shadow-modal);overflow:hidden;}",
      ".sce-head{min-height:54px;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--border);background:var(--bg-card);}",
      ".sce-title{font-size:15.5px;font-weight:700;display:flex;align-items:center;gap:8px;color:var(--text-strong);}",
      ".sce-body{padding:16px 20px;overflow-y:auto;display:flex;flex-direction:column;gap:14px;}",
      ".sce-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:12px 20px;border-top:1px solid var(--border);background:var(--bg-card);}",
      ".sce-grid-2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;}",
      ".sce-grid-3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;}",
      "@media (max-width:768px){.sce-grid-2,.sce-grid-3{grid-template-columns:1fr;}}",
      ".sce-field{display:flex;flex-direction:column;gap:4px;}",
      ".sce-field label{font-size:11.5px;font-weight:600;color:var(--text-muted);}",
      ".sce-field input,.sce-field textarea,.sce-field select{width:100%;box-sizing:border-box;background:var(--bg-input,var(--bg-sub));color:var(--text);border:1px solid var(--border);border-radius:var(--radius-input,12px);padding:8px 12px;font-size:12.5px;font-family:inherit;}",
      ".sce-field input:focus,.sce-field textarea:focus,.sce-field select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft);}",
      ".sce-field textarea{resize:vertical;line-height:1.55;}",
      ".sce-section{background:var(--bg-card);border:1px solid var(--border);border-radius:14px;padding:12px 14px;display:flex;flex-direction:column;gap:10px;}",
      ".sce-sec-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;}",
      ".sce-sec-title{font-size:13px;font-weight:700;color:var(--accent);display:flex;align-items:center;gap:6px;}",
      ".sce-act-list{display:flex;flex-direction:column;gap:10px;}",
      ".sce-act-card{background:var(--bg-elev);border:1px solid var(--border);border-radius:12px;padding:11px 12px;display:flex;flex-direction:column;gap:8px;}",
      ".sce-act-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;}",
      ".sce-act-badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:700;color:var(--gold);}",
      ".sce-act-btns{display:flex;align-items:center;gap:4px;flex-wrap:wrap;}",
      ".sce-rule-row{display:flex;align-items:center;gap:6px;}",
      ".sce-rule-row input{flex:1;min-width:0;background:var(--bg-input,var(--bg-elev));color:var(--text);border:1px solid var(--border);border-radius:var(--radius-input,12px);padding:7px 11px;font-size:12.5px;}",
      ".sce-view-kv{font-size:12.5px;line-height:1.6;color:var(--text-body);white-space:pre-wrap;}",
      ".sce-sync-lbl{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--text-muted);cursor:pointer;user-select:none;}",
    ].join("\n");
    document.head.appendChild(st);
  }

  function _ensureModalDom() {
    _injectScopedStyles();
    var el = document.getElementById(MODAL_ID);
    if (el) return el;
    el = document.createElement("div");
    el.id = MODAL_ID;
    el.className = "sce-backdrop";
    el.addEventListener("mousedown", function (ev) {
      if (ev.target === el) closeScenarioEditor();
    });
    document.body.appendChild(el);
    return el;
  }

  function _formatSourceChapters(arr) {
    if (!Array.isArray(arr) || !arr.length) return "";
    var nums = arr.map(function (x) { return parseInt(x, 10); }).filter(function (n) { return !isNaN(n) && n > 0; });
    if (!nums.length) return "";
    nums.sort(function (a, b) { return a - b; });
    var uniq = [];
    for (var i = 0; i < nums.length; i++) {
      if (i === 0 || nums[i] !== nums[i - 1]) uniq.push(nums[i]);
    }
    var ranges = [];
    var s = uniq[0], p = uniq[0];
    for (var j = 1; j < uniq.length; j++) {
      if (uniq[j] === p + 1) {
        p = uniq[j];
      } else {
        ranges.push(s === p ? String(s) : (s + "-" + p));
        s = p = uniq[j];
      }
    }
    ranges.push(s === p ? String(s) : (s + "-" + p));
    return ranges.join(", ");
  }

  function _cloneScenarioDraft(raw) {
    var src = raw || {};
    var acts = Array.isArray(src.acts) && src.acts.length
      ? src.acts.map(function (a, i) {
          if (typeof a === "string") return { id: "act" + (i + 1), title: a, goal: a, hints: "", location: "", time: "", opening: "", chapter_range_text: "" };
          return {
            id: String(a.id || ("act" + (i + 1))),
            title: String(a.title || ("第" + (i + 1) + "幕")),
            goal: String(a.goal || ""),
            hints: String(a.hints || ""),
            location: String(a.location || ""),
            time: String(a.time || ""),
            opening: String(a.opening || ""),
            chapter_range_text: _formatSourceChapters(a.source_chapters),
            key_beats: Array.isArray(a.key_beats) ? a.key_beats.slice() : undefined,
            ending_condition: a.ending_condition != null ? String(a.ending_condition) : undefined,
            butterfly_notes: a.butterfly_notes != null ? String(a.butterfly_notes) : undefined,
            micro_distilled: Boolean(a.micro_distilled),
            initial_choices: Array.isArray(a.initial_choices) ? a.initial_choices.slice() : undefined,
            status: String(a.status || (i === 0 ? "active" : "pending")),
          };
        })
      : [{ id: "act1", title: "第一幕 · 序章", goal: "展开主线故事", hints: "", location: "", time: "", opening: "", chapter_range_text: "", status: "active" }];

    var rules = Array.isArray(src.director_rules)
      ? src.director_rules.map(function (r) { return String(r || "").trim(); }).filter(Boolean)
      : [];

    var effNovelId = String(src.source_novel_id || src.source_novel || "").trim();
    return {
      id: String(src.id || ""),
      name: String(src.name || ""),
      world: String(src.world || "通用世界观"),
      genre: String(src.genre || ""),
      category: String(src.category || "自定义"),
      recommended_char: String(src.recommended_char || ""),
      source_novel_id: effNovelId,
      summary: String(src.summary || ""),
      opening: String(src.opening || ""),
      initial_choices: Array.isArray(src.initial_choices) ? src.initial_choices.slice() : [],
      cast_pool: Array.isArray(src.cast_pool) ? src.cast_pool.slice() : [],
      director_rules: rules,
      acts: acts,
    };
  }

  async function _fetchScenarioDetail(scenarioId) {
    try {
      var r = await fetch("/api/scenario/detail?id=" + encodeURIComponent(scenarioId), { cache: "no-store" });
      if (r.ok) {
        var data = await r.json();
        if (data && data.scenario) return data.scenario;
      }
    } catch (_e) {}
    var list = (typeof DATA !== "undefined" && DATA && DATA.scenarios) ? DATA.scenarios : [];
    var hit = list.find(function (s) { return s.id === scenarioId; });
    if (hit) return JSON.parse(JSON.stringify(hit));
    throw new Error("未找到剧本：" + scenarioId);
  }

  async function openScenarioEditor(scenarioId, opts) {
    var options = opts || {};
    var mode = options.mode === "view" ? "view" : "edit";
    var raw = await _fetchScenarioDetail(scenarioId);
    STATE.open = true;
    STATE.isNew = false;
    STATE.mode = mode;
    STATE.scenarioId = String(raw.id || scenarioId);
    STATE.draft = _cloneScenarioDraft(raw);
    STATE.expandedOpenings = {};
    STATE.saving = false;
    var activeSess = (typeof DATA !== "undefined" && DATA && DATA.active_session) ? DATA.active_session : null;
    STATE.syncSession = Boolean(activeSess && activeSess.scenario_id === STATE.scenarioId);
    var modal = _ensureModalDom();
    modal.classList.add("open");
    _renderModal();
  }

  function openCreateScenarioEditor() {
    var chars = (typeof DATA !== "undefined" && DATA && DATA.characters) ? DATA.characters : [];
    STATE.open = true;
    STATE.isNew = true;
    STATE.mode = "edit";
    STATE.scenarioId = "";
    STATE.draft = _cloneScenarioDraft({
      name: "",
      world: "自定义世界观",
      genre: "",
      category: "自定义",
      recommended_char: chars[0] ? chars[0].id : "",
      summary: "",
      opening: "",
      director_rules: [
        "顺着当前分幕大纲推进主线，同时允许玩家自由偏航与创意破局。",
        "剧情中凡是首次登场的未收录新角色，立刻自动建档收录进人物图鉴。",
      ],
      acts: [{ id: "act1", title: "第一幕 · 序章", goal: "开启主线剧情", hints: "" }],
    });
    STATE.expandedOpenings = {};
    STATE.syncSession = false;
    STATE.saving = false;
    var modal = _ensureModalDom();
    modal.classList.add("open");
    _renderModal();
  }

  function closeScenarioEditor() {
    STATE.open = false;
    var modal = document.getElementById(MODAL_ID);
    if (modal) {
      modal.classList.remove("open");
      modal.innerHTML = "";
    }
  }

  function _syncDraftFromDom() {
    if (!STATE.draft || STATE.mode !== "edit") return;
    var root = document.getElementById(MODAL_ID);
    if (!root) return;

    function val(id) {
      var el = root.querySelector("#" + id);
      return el ? el.value : null;
    }

    var nm = val("sceName");
    if (nm !== null) STATE.draft.name = nm;
    var wd = val("sceWorld");
    if (wd !== null) STATE.draft.world = wd;
    var gn = val("sceGenre");
    if (gn !== null) STATE.draft.genre = gn;
    var ct = val("sceCategory");
    if (ct !== null) STATE.draft.category = ct;
    var rc = val("sceRecChar");
    if (rc !== null) STATE.draft.recommended_char = rc;
    var sn = val("sceSourceNovel");
    if (sn !== null) STATE.draft.source_novel_id = sn;
    var sm = val("sceSummary");
    if (sm !== null) STATE.draft.summary = sm;
    var op = val("sceOpening");
    if (op !== null) STATE.draft.opening = op;

    var syncBox = root.querySelector("#sceSyncSession");
    if (syncBox) STATE.syncSession = Boolean(syncBox.checked);

    var ruleInputs = root.querySelectorAll(".sce-rule-input");
    if (ruleInputs.length || root.querySelector("#sceRulesWrap")) {
      var nextRules = [];
      for (var ri = 0; ri < ruleInputs.length; ri++) {
        nextRules.push(ruleInputs[ri].value);
      }
      STATE.draft.director_rules = nextRules;
    }

    var actCards = root.querySelectorAll(".sce-act-card[data-act-idx]");
    for (var ai = 0; ai < actCards.length; ai++) {
      var card = actCards[ai];
      var idx = Number(card.getAttribute("data-act-idx"));
      var act = STATE.draft.acts[idx];
      if (!act) continue;
      var fId = card.querySelector(".sce-act-id");
      var fTitle = card.querySelector(".sce-act-title");
      var fGoal = card.querySelector(".sce-act-goal");
      var fHints = card.querySelector(".sce-act-hints");
      var fLoc = card.querySelector(".sce-act-loc");
      var fTime = card.querySelector(".sce-act-time");
      var fCh = card.querySelector(".sce-act-chapters");
      var fOpen = card.querySelector(".sce-act-opening");
      if (fId) act.id = fId.value.trim();
      if (fTitle) act.title = fTitle.value;
      if (fGoal) act.goal = fGoal.value;
      if (fHints) act.hints = fHints.value;
      if (fLoc) act.location = fLoc.value;
      if (fTime) act.time = fTime.value;
      if (fCh) act.chapter_range_text = fCh.value;
      if (fOpen) act.opening = fOpen.value;
    }
  }

  function _nextUniqueActId() {
    var used = {};
    (STATE.draft.acts || []).forEach(function (a) {
      if (a && a.id) used[a.id] = true;
    });
    var n = (STATE.draft.acts || []).length + 1;
    while (used["act" + n]) n += 1;
    return "act" + n;
  }

  function switchScenarioEditorMode(nextMode) {
    _syncDraftFromDom();
    STATE.mode = nextMode === "view" ? "view" : "edit";
    _renderModal();
  }

  function addScenarioAct(afterIndex) {
    _syncDraftFromDom();
    var acts = STATE.draft.acts;
    var pos = (typeof afterIndex === "number" && afterIndex >= 0 && afterIndex < acts.length)
      ? afterIndex + 1
      : acts.length;
    acts.splice(pos, 0, {
      id: _nextUniqueActId(),
      title: "第" + (pos + 1) + "幕 · 新章节",
      goal: "",
      hints: "",
      location: "",
      time: "",
      opening: "",
      chapter_range_text: "",
      status: pos === 0 ? "active" : "pending",
    });
    _renderModal();
  }

  function deleteScenarioAct(index) {
    _syncDraftFromDom();
    var acts = STATE.draft.acts;
    if (acts.length <= 1) {
      _notify("剧本至少需要保留一幕章节");
      return;
    }
    var target = acts[index];
    if (!target) return;
    if (!confirm("确定删除章节「" + (target.title || target.id) + "」吗？")) return;
    acts.splice(index, 1);
    _renderModal();
  }

  function moveScenarioAct(index, delta) {
    _syncDraftFromDom();
    var acts = STATE.draft.acts;
    var toIdx = index + delta;
    if (index < 0 || index >= acts.length || toIdx < 0 || toIdx >= acts.length) return;
    var item = acts.splice(index, 1)[0];
    acts.splice(toIdx, 0, item);
    _renderModal();
  }

  function toggleScenarioActOpening(index) {
    _syncDraftFromDom();
    STATE.expandedOpenings[index] = !STATE.expandedOpenings[index];
    _renderModal();
  }

  function addDirectorRule() {
    _syncDraftFromDom();
    STATE.draft.director_rules.push("");
    _renderModal();
  }

  function deleteDirectorRule(index) {
    _syncDraftFromDom();
    STATE.draft.director_rules.splice(index, 1);
    _renderModal();
  }

  function moveDirectorRule(index, delta) {
    _syncDraftFromDom();
    var rules = STATE.draft.director_rules;
    var toIdx = index + delta;
    if (index < 0 || index >= rules.length || toIdx < 0 || toIdx >= rules.length) return;
    var item = rules.splice(index, 1)[0];
    rules.splice(toIdx, 0, item);
    _renderModal();
  }

  async function saveScenarioEditor() {
    if (STATE.saving || !STATE.draft) return;
    _syncDraftFromDom();
    var d = STATE.draft;
    var cleanName = String(d.name || "").trim();
    if (!cleanName) {
      _notify("请输入剧本名称");
      return;
    }
    if (!d.acts || !d.acts.length) {
      _notify("剧本至少需要一幕章节");
      return;
    }
    var cleanActs = d.acts.map(function (a, idx) {
      var obj = {
        id: String(a.id || ("act" + (idx + 1))).trim() || ("act" + (idx + 1)),
        title: String(a.title || ("第" + (idx + 1) + "幕")).trim() || ("第" + (idx + 1) + "幕"),
        goal: String(a.goal || "").trim(),
        hints: String(a.hints || "").trim(),
        location: String(a.location || "").trim(),
        time: String(a.time || "").trim(),
        opening: String(a.opening || "").trim(),
        chapter_range_text: String(a.chapter_range_text || "").trim(),
      };
      if (Array.isArray(a.key_beats) && a.key_beats.length) obj.key_beats = a.key_beats;
      if (a.ending_condition) obj.ending_condition = a.ending_condition;
      if (a.butterfly_notes) obj.butterfly_notes = a.butterfly_notes;
      if (a.micro_distilled) obj.micro_distilled = true;
      if (Array.isArray(a.initial_choices) && a.initial_choices.length) obj.initial_choices = a.initial_choices;
      return obj;
    });
    var cleanRules = (d.director_rules || []).map(function (r) { return String(r || "").trim(); }).filter(Boolean);

    var payload = {
      id: STATE.isNew ? undefined : (STATE.scenarioId || d.id || undefined),
      name: cleanName,
      world: String(d.world || "通用世界观").trim() || "通用世界观",
      genre: String(d.genre || "").trim(),
      category: String(d.category || "自定义").trim() || "自定义",
      recommended_char: String(d.recommended_char || "").trim(),
      source_novel_id: String(d.source_novel_id || "").trim(),
      summary: String(d.summary || "").trim(),
      opening: String(d.opening || "").trim(),
      director_rules: cleanRules,
      acts: cleanActs,
    };

    STATE.saving = true;
    _renderModal();
    try {
      var res = null;
      if (typeof api === "function") {
        res = await api("/api/scenario/update", {
          id: payload.id,
          scenario: payload,
          sync_active_session: Boolean(STATE.syncSession),
        });
      } else {
        var r = await fetch("/api/scenario/update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: payload.id, scenario: payload, sync_active_session: Boolean(STATE.syncSession) }),
        });
        res = await r.json();
        if (!r.ok || (res && res.error)) throw new Error((res && res.error) || ("HTTP " + r.status));
      }
      closeScenarioEditor();
      var syncMsg = (res && res.synced_active_session) ? "（已无损同步至当前剧场存档）" : "";
      _notify("💾 已保存剧本「" + cleanName + "」" + syncMsg);
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      STATE.saving = false;
      _renderModal();
      _notify("❌ 保存剧本失败：" + (err && err.message ? err.message : err));
    }
  }

  function _renderViewBody(d) {
    var chars = (typeof DATA !== "undefined" && DATA && DATA.characters) ? DATA.characters : [];
    var novels = (typeof DATA !== "undefined" && DATA && DATA.novels) ? DATA.novels : [];
    var recCharObj = chars.find(function (c) { return c.id === d.recommended_char; });
    var recCharName = recCharObj ? recCharObj.name : (d.recommended_char || "默认角色卡");
    var boundNovelObj = d.source_novel_id ? novels.find(function (n) { return n.id === d.source_novel_id; }) : null;
    var boundNovelName = boundNovelObj ? (boundNovelObj.title || boundNovelObj.id) : (d.source_novel_id || "");

    var rulesHtml = (d.director_rules && d.director_rules.length)
      ? '<ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:12.5px;line-height:1.55;">' +
        d.director_rules.map(function (r) { return "<li>" + _esc(r) + "</li>"; }).join("") +
        "</ul>"
      : '<div style="font-size:12px;color:var(--text-muted);">暂无专属导演法则（使用全局导演规则）</div>';

    var actsHtml = (d.acts || []).map(function (a, i) {
      var metaTags = [];
      if (a.chapter_range_text) metaTags.push("📖 原著第 " + a.chapter_range_text + " 章");
      if (a.location) metaTags.push("📍 " + a.location);
      if (a.time) metaTags.push("🕒 " + a.time);
      return (
        '<div class="sce-act-card">' +
        '  <div class="sce-act-top">' +
        '    <div class="sce-act-badge">#' + (i + 1) + " · " + _esc(a.title) + ' <span class="tag" style="font-weight:500;">ID: ' + _esc(a.id) + "</span></div>" +
        (metaTags.length ? '<div style="font-size:11.5px;color:var(--text-muted);">' + _esc(metaTags.join(" · ")) + "</div>" : "") +
        "  </div>" +
        (a.goal ? '<div class="sce-view-kv"><strong>🎯 本幕目标：</strong>' + _esc(a.goal) + "</div>" : "") +
        (a.hints ? '<div class="sce-view-kv" style="color:var(--text-muted);"><strong>💡 导演节拍与登场提示：</strong>' + _esc(a.hints) + "</div>" : "") +
        (a.opening ? '<div class="sce-view-kv" style="border-top:1px dashed var(--border);padding-top:6px;"><strong>🎬 本幕开场描写：</strong>' + _esc(a.opening) + "</div>" : "") +
        "</div>"
      );
    }).join("");

    return (
      '<div class="sce-section">' +
      '  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">' +
      '    <span class="tag gold">' + _esc(d.category || "自定义") + "</span>" +
      '    <span class="tag accent">🌍 ' + _esc(d.world || "通用世界观") + "</span>" +
      (d.genre ? '<span class="tag">🏷️ 题材：' + _esc(d.genre) + "</span>" : "") +
      '    <span class="tag">🎭 领衔：' + _esc(recCharName) + "</span>" +
      '    <span class="tag">📖 共 ' + (d.acts || []).length + " 幕</span>" +
      (boundNovelName ? '<span class="tag" style="background:var(--badge-green-bg);color:var(--badge-green-fg);border-color:var(--badge-green-bd);">📚 挂载原著：' + _esc(boundNovelName) + "</span>" : "") +
      "  </div>" +
      (d.summary ? '<div class="sce-view-kv">' + _esc(d.summary) + "</div>" : "") +
      (d.opening ? '<div class="sce-view-kv" style="border-top:1px solid var(--border);padding-top:8px;"><strong>🎬 剧本序幕开场白：</strong>\n' + _esc(d.opening) + "</div>" : "") +
      "</div>" +
      '<div class="sce-section">' +
      '  <div class="sce-sec-title">⚖️ 导演法则（Director Rules · ' + (d.director_rules || []).length + " 条）</div>" +
      rulesHtml +
      "</div>" +
      '<div class="sce-section">' +
      '  <div class="sce-sec-title">📑 章节分幕大纲（共 ' + (d.acts || []).length + " 幕）</div>" +
      '  <div class="sce-act-list">' + actsHtml + "</div>" +
      "</div>"
    );
  }

  function _renderEditBody(d) {
    var chars = (typeof DATA !== "undefined" && DATA && DATA.characters) ? DATA.characters : [];
    var novels = (typeof DATA !== "undefined" && DATA && DATA.novels) ? DATA.novels : [];
    var charOpts = '<option value="">（默认 / 当前角色卡）</option>' + chars.map(function (c) {
      var sel = c.id === d.recommended_char ? " selected" : "";
      return '<option value="' + _esc(c.id) + '"' + sel + ">" + _esc(c.name) + "</option>";
    }).join("");
    var novelOpts = '<option value="">（不挂载原著 · 按纯剧本骨架运行）</option>' + novels.map(function (n) {
      var sel = n.id === d.source_novel_id ? " selected" : "";
      return '<option value="' + _esc(n.id) + '"' + sel + ">" + _esc(n.title || n.id) + (n.chapter_count ? "（" + n.chapter_count + " 章）" : "") + "</option>";
    }).join("");
    if (d.source_novel_id && !novels.some(function (n) { return n.id === d.source_novel_id; })) {
      novelOpts += '<option value="' + _esc(d.source_novel_id) + '" selected>' + _esc(d.source_novel_id) + "（本机未找到该书）</option>";
    }

    var rulesRows = (d.director_rules || []).map(function (rule, idx) {
      return (
        '<div class="sce-rule-row">' +
        '  <span style="font-size:11.5px;color:var(--text-muted);width:22px;">#' + (idx + 1) + "</span>" +
        '  <input class="sce-rule-input" type="text" value="' + _esc(rule) + '" placeholder="输入单条导演规则（如：顺着分幕推进主线，新登场人物自动建档）…" />' +
        '  <button class="btn sm" type="button" title="上移" onclick="ScenarioEditorUI.moveRule(' + idx + ',-1)" ' + (idx === 0 ? "disabled" : "") + ">↑</button>" +
        '  <button class="btn sm" type="button" title="下移" onclick="ScenarioEditorUI.moveRule(' + idx + ',1)" ' + (idx === d.director_rules.length - 1 ? "disabled" : "") + ">↓</button>" +
        '  <button class="btn sm danger" type="button" title="删除此条规则" onclick="ScenarioEditorUI.deleteRule(' + idx + ')">✕</button>' +
        "</div>"
      );
    }).join("");

    var actsRows = (d.acts || []).map(function (a, idx) {
      var showOpen = Boolean(STATE.expandedOpenings[idx] || a.opening);
      return (
        '<div class="sce-act-card" data-act-idx="' + idx + '">' +
        '  <div class="sce-act-top">' +
        '    <div class="sce-act-badge">第 ' + (idx + 1) + ' 幕</div>' +
        '    <div class="sce-act-btns">' +
        '      <button class="btn sm" type="button" title="上移此幕" onclick="ScenarioEditorUI.moveAct(' + idx + ',-1)" ' + (idx === 0 ? "disabled" : "") + ">↑ 上移</button>" +
        '      <button class="btn sm" type="button" title="下移此幕" onclick="ScenarioEditorUI.moveAct(' + idx + ',1)" ' + (idx === d.acts.length - 1 ? "disabled" : "") + ">↓ 下移</button>" +
        '      <button class="btn sm" type="button" title="在此幕下方插入新章节" onclick="ScenarioEditorUI.addAct(' + idx + ')">＋ 插入下一幕</button>' +
        '      <button class="btn sm" type="button" onclick="ScenarioEditorUI.toggleActOpening(' + idx + ')">' + (showOpen ? "收起开场描写" : "🎬 幕开场描写") + "</button>" +
        '      <button class="btn sm danger" type="button" title="删除此幕" onclick="ScenarioEditorUI.deleteAct(' + idx + ')" ' + (d.acts.length <= 1 ? "disabled" : "") + ">🗑️</button>" +
        "    </div>" +
        "  </div>" +
        '  <div class="sce-grid-3">' +
        '    <div class="sce-field" style="grid-column:span 2;"><label>章节标题 *</label><input class="sce-act-title" type="text" value="' + _esc(a.title) + '" placeholder="如：第1-3章 · 雾港启程" /></div>' +
        '    <div class="sce-field"><label>幕 ID（如 ch01_03 / act1）</label><input class="sce-act-id" type="text" value="' + _esc(a.id) + '" placeholder="act1" /></div>' +
        "  </div>" +
        '  <div class="sce-field"><label>🎯 本幕核心目标（Goal）</label><textarea class="sce-act-goal" rows="2" placeholder="本幕需要推进或达成的关键剧情目标…">' + _esc(a.goal) + "</textarea></div>" +
        '  <div class="sce-field"><label>💡 导演节拍与登场人物提示（Hints）</label><textarea class="sce-act-hints" rows="2" placeholder="关键名场面、反转线索、本幕首次登场人物提示…">' + _esc(a.hints) + "</textarea></div>" +
        '  <div class="sce-grid-3">' +
        '    <div class="sce-field"><label>📍 本幕主要地点（可选）</label><input class="sce-act-loc" type="text" value="' + _esc(a.location || "") + '" placeholder="如：切尔诺伯格 · 核心塔" /></div>' +
        '    <div class="sce-field"><label>🕒 本幕时间节点（可选）</label><input class="sce-act-time" type="text" value="' + _esc(a.time || "") + '" placeholder="如：第三日 · 破晓" /></div>' +
        '    <div class="sce-field"><label>📖 对应原著章节（挂载原著时精准定位）</label><input class="sce-act-chapters" type="text" value="' + _esc(a.chapter_range_text || "") + '" placeholder="如：1-4 或 5（留空按标题识别）" /></div>' +
        "  </div>" +
        (showOpen
          ? '<div class="sce-field"><label>🎬 本幕专属开场描写（切入此幕时注入，可选）</label><textarea class="sce-act-opening" rows="3" placeholder="进入本幕时的环境与情境开场白…">' + _esc(a.opening || "") + "</textarea></div>"
          : "") +
        "</div>"
      );
    }).join("");

    return (
      '<div class="sce-section">' +
      '  <div class="sce-sec-title">📜 剧本基础信息</div>' +
      '  <div class="sce-grid-2">' +
      '    <div class="sce-field"><label>剧本标题 *</label><input id="sceName" type="text" value="' + _esc(d.name) + '" placeholder="输入剧本名称…" /></div>' +
      '    <div class="sce-field"><label>所属世界观</label><input id="sceWorld" type="text" value="' + _esc(d.world) + '" placeholder="如：明日方舟 · 泰拉 / 原创修真" /></div>' +
      "  </div>" +
      '  <div class="sce-grid-3">' +
      '    <div class="sce-field"><label>分类标签（Category）</label><input id="sceCategory" type="text" value="' + _esc(d.category) + '" placeholder="主线 / 原创小说 / 番外 / 自定义" /></div>' +
      '    <div class="sce-field"><label>题材流派（Genre）</label><input id="sceGenre" type="text" value="' + _esc(d.genre) + '" placeholder="如：都市恋爱 / 奇幻冒险 / 悬疑科幻" /></div>' +
      '    <div class="sce-field"><label>领衔世界卡 / 角色卡</label><select id="sceRecChar">' + charOpts + "</select></div>" +
      "  </div>" +
      '  <div class="sce-field"><label>📚 挂载本地原著（可选 · 任意剧本均可主动绑定本机小说工坊原著）</label><select id="sceSourceNovel">' + novelOpts + '</select><div style="font-size:11px;color:var(--text-muted);margin-top:2px;">挂载后，只要下方各幕填写了「对应原著章节」（如 1-4）或标题含「第1-4章」，游玩时即自动精准锚定/直读原著正文。</div></div>' +
      '  <div class="sce-field"><label>主线梗概（Summary）</label><textarea id="sceSummary" rows="2" placeholder="简述本剧本的故事脉络与玩家切入视角…">' + _esc(d.summary) + "</textarea></div>" +
      '  <div class="sce-field"><label>序幕开场白（Opening，可选）</label><textarea id="sceOpening" rows="3" placeholder="从第一幕开局时的沉浸式开场描写…">' + _esc(d.opening) + "</textarea></div>" +
      "</div>" +
      '<div class="sce-section" id="sceRulesWrap">' +
      '  <div class="sce-sec-head">' +
      '    <div class="sce-sec-title">⚖️ 导演法则（Director Rules · ' + (d.director_rules || []).length + " 条）</div>" +
      '    <button class="btn sm" type="button" onclick="ScenarioEditorUI.addRule()">＋ 新增导演规则</button>' +
      "  </div>" +
      (rulesRows || '<div style="font-size:12px;color:var(--text-muted);">点击右上角「＋ 新增导演规则」添加本剧本专属导演指令。</div>') +
      "</div>" +
      '<div class="sce-section">' +
      '  <div class="sce-sec-head">' +
      '    <div class="sce-sec-title">📑 章节分幕大纲（共 ' + (d.acts || []).length + " 幕 · 支持增删改与上下调整顺序）</div>" +
      '    <button class="btn sm primary" type="button" onclick="ScenarioEditorUI.addAct()">＋ 新增章节幕</button>' +
      "  </div>" +
      '  <div class="sce-act-list">' + actsRows + "</div>" +
      "</div>"
    );
  }

  function _renderModal() {
    var modal = document.getElementById(MODAL_ID);
    if (!modal || !STATE.open || !STATE.draft) return;
    var d = STATE.draft;
    var activeSess = (typeof DATA !== "undefined" && DATA && DATA.active_session) ? DATA.active_session : null;
    var boundToActive = Boolean(!STATE.isNew && activeSess && activeSess.scenario_id === STATE.scenarioId);

    var titleText = STATE.isNew
      ? "✨ 新建自定义剧本"
      : (STATE.mode === "view" ? ("📜 剧本详情：" + d.name) : ("✏️ 编辑剧本：" + (d.name || STATE.scenarioId)));

    var headRight = '<div style="display:flex;gap:6px;align-items:center;">';
    if (!STATE.isNew) {
      if (STATE.mode === "view") {
        headRight += '<button class="btn sm primary" type="button" onclick="ScenarioEditorUI.switchMode(\'edit\')">✏️ 进入编辑</button>';
      } else {
        headRight += '<button class="btn sm" type="button" onclick="ScenarioEditorUI.switchMode(\'view\')">👁️ 预览详情</button>';
      }
    }
    headRight += '<button class="btn sm" type="button" onclick="ScenarioEditorUI.close()">✕</button></div>';

    var footLeft = boundToActive && STATE.mode === "edit"
      ? '<label class="sce-sync-lbl"><input id="sceSyncSession" type="checkbox" ' + (STATE.syncSession ? "checked" : "") + ' /> 🔄 保存时同步更新当前正在游玩的存档章节（保留已完成进度）</label>'
      : '<span></span>';

    var footRight = STATE.mode === "view"
      ? '<div style="display:flex;gap:8px;"><button class="btn" type="button" onclick="ScenarioEditorUI.close()">关闭</button><button class="btn primary" type="button" onclick="ScenarioEditorUI.switchMode(\'edit\')">✏️ 编辑此剧本</button></div>'
      : '<div style="display:flex;gap:8px;"><button class="btn" type="button" onclick="ScenarioEditorUI.close()" ' + (STATE.saving ? "disabled" : "") + '>取消</button><button class="btn primary" type="button" onclick="ScenarioEditorUI.save()" ' + (STATE.saving ? "disabled" : "") + '>' + (STATE.saving ? "⏳ 保存中…" : "💾 保存剧本") + "</button></div>";

    modal.innerHTML =
      '<div class="sce-dialog" onmousedown="event.stopPropagation()">' +
      '  <div class="sce-head"><div class="sce-title">' + _esc(titleText) + "</div>" + headRight + "</div>" +
      '  <div class="sce-body">' + (STATE.mode === "view" ? _renderViewBody(d) : _renderEditBody(d)) + "</div>" +
      '  <div class="sce-foot">' + footLeft + footRight + "</div>" +
      "</div>";
  }

  function renderCardActionsHtml(sc) {
    if (!sc || !sc.id) return "";
    var sid = _escJs(sc.id);
    return (
      '<button class="btn sm" style="flex-shrink:0;" title="查看剧本完整大纲与导演规则" onclick="ScenarioEditorUI.view(\'' + sid + '\')">👁️</button>' +
      '<button class="btn sm" style="flex-shrink:0;" title="编辑剧本标题、章节分幕与导演规则" onclick="ScenarioEditorUI.edit(\'' + sid + '\')">✏️</button>'
    );
  }

  var ScenarioEditorUI = {
    open: openScenarioEditor,
    openCreate: openCreateScenarioEditor,
    view: function (scenarioId) { return openScenarioEditor(scenarioId, { mode: "view" }); },
    edit: function (scenarioId) { return openScenarioEditor(scenarioId, { mode: "edit" }); },
    close: closeScenarioEditor,
    switchMode: switchScenarioEditorMode,
    save: saveScenarioEditor,
    addAct: addScenarioAct,
    deleteAct: deleteScenarioAct,
    moveAct: moveScenarioAct,
    toggleActOpening: toggleScenarioActOpening,
    addRule: addDirectorRule,
    deleteRule: deleteDirectorRule,
    moveRule: moveDirectorRule,
    renderCardActionsHtml: renderCardActionsHtml,
  };

  window.ScenarioEditorUI = ScenarioEditorUI;
  window.openScenarioEditorModal = function (scenarioId, mode) {
    if (!scenarioId) return openCreateScenarioEditor();
    return openScenarioEditor(scenarioId, { mode: mode || "edit" });
  };
  window.openScenarioViewModal = function (scenarioId) {
    return openScenarioEditor(scenarioId, { mode: "view" });
  };
})();
