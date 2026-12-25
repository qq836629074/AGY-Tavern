/* AGY-Tavern Data-Driven Codex Custom Template UI (stored in data/codex_templates.json) */
(function () {
  "use strict";

  var DEFAULT_TEMPLATE = {
    id: "general_trpg",
    name: "🎲 通用跑团",
    blocks: [
      { id: "basic", label: "📋 基本信息", enabled: true },
      { id: "combat", label: "⚔️ 战斗 / 专长信息", enabled: true },
      { id: "events", label: "📖 经历事件", enabled: true },
      { id: "relations", label: "💞 角色关系", enabled: true },
      { id: "items", label: "🎒 随身物品", enabled: true },
    ],
    custom_sections: [
      { id: "notes", title: "📝 备注与线索", type: "textarea", enabled: true, slots: [], ai_sync: false },
    ],
  };

  var BUILTIN_PRESET_LIST = [
    { id: "general_trpg", name: "🎲 通用跑团" },
    { id: "western_rpg", name: "⚔️ 西幻 RPG 装备栏" },
    { id: "xianxia_cultivation", name: "☯️ 修仙功法与法宝" },
  ];

  var _DRAFT = null;
  var _SCOPE = "global";

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _clone(obj) {
    return JSON.parse(JSON.stringify(obj));
  }

  function getActiveCodexTemplate() {
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    if (d && d.codex_template && Array.isArray(d.codex_template.blocks)) {
      return d.codex_template;
    }
    return _clone(DEFAULT_TEMPLATE);
  }

  function renderCustomSectionsHtml(ent, template) {
    var tpl = template || getActiveCodexTemplate();
    var secs = Array.isArray(tpl.custom_sections) ? tpl.custom_sections : [];
    var vals = (ent && ent.custom_sections && typeof ent.custom_sections === "object") ? ent.custom_sections : {};
    var html = [];

    for (var i = 0; i < secs.length; i++) {
      var s = secs[i];
      if (!s || s.enabled === false) continue;
      var v = vals[s.id];
      var title = _esc(s.title || s.id);
      if (s.type === "kv_slots") {
        var mapObj = (v && typeof v === "object" && !Array.isArray(v)) ? v : {};
        var slotNames = Array.isArray(s.slots) ? s.slots.slice() : [];
        Object.keys(mapObj).forEach(function (k) {
          if (slotNames.indexOf(k) === -1) slotNames.push(k);
        });
        if (!slotNames.length) slotNames = ["槽位1", "槽位2"];
        var cells = slotNames.map(function (sk) {
          var sv = String(mapObj[sk] || "").trim();
          return '<div><span style="color:var(--text-muted)">' + _esc(sk) + '：</span>' + (sv ? _esc(sv) : '<span style="color:var(--text-muted);opacity:0.65;">空</span>') + '</div>';
        }).join("");
        html.push(
          '<div class="codex-sec">' +
          '<div class="codex-sec-title gold">' + title + (s.ai_sync ? ' <span class="tag accent" style="font-size:10px;padding:1px 5px;">AI联动</span>' : '') + '</div>' +
          '<div class="codex-kv">' + cells + '</div>' +
          '</div>'
        );
      } else if (s.type === "tags") {
        var arr = Array.isArray(v) ? v : (typeof v === "string" && v.trim() ? v.split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean) : []);
        var inner = arr.length
          ? '<div style="display:flex;flex-wrap:wrap;gap:5px;">' + arr.map(function (t) { return '<span class="tag accent">' + _esc(t) + '</span>'; }).join("") + '</div>'
          : '<span style="color:var(--text-muted);">暂无记录</span>';
        html.push(
          '<div class="codex-sec">' +
          '<div class="codex-sec-title">' + title + ' (' + arr.length + ')' + (s.ai_sync ? ' <span class="tag accent" style="font-size:10px;padding:1px 5px;">AI联动</span>' : '') + '</div>' +
          inner +
          '</div>'
        );
      } else {
        var txt = (typeof v === "string") ? v : (v == null ? "" : String(v));
        html.push(
          '<div class="codex-sec">' +
          '<div class="codex-sec-title">' + title + (s.ai_sync ? ' <span class="tag accent" style="font-size:10px;padding:1px 5px;">AI联动</span>' : '') + '</div>' +
          (txt.trim()
            ? '<div style="white-space:pre-wrap;line-height:1.5;">' + _esc(txt) + '</div>'
            : '<span style="color:var(--text-muted);">暂无备注</span>') +
          '</div>'
        );
      }
    }
    return html.join("");
  }

  function renderEntityCustomSectionsEditor(ent, template) {
    var box = document.getElementById("eeCustomSectionsBox");
    if (!box) return;
    var tpl = template || getActiveCodexTemplate();
    var secs = (Array.isArray(tpl.custom_sections) ? tpl.custom_sections : []).filter(function (s) { return s && s.enabled !== false; });
    if (!secs.length) {
      box.innerHTML = "";
      return;
    }
    var vals = (ent && ent.custom_sections && typeof ent.custom_sections === "object") ? ent.custom_sections : {};
    var rows = ['<div style="font-size:12px;color:var(--accent);font-weight:600;padding-top:6px;border-top:1px dashed var(--border);">🧩 自定义图鉴栏目（' + _esc(tpl.name || tpl.id) + '）</div>'];

    secs.forEach(function (s) {
      var sid = String(s.id);
      var v = vals[sid];
      if (s.type === "kv_slots") {
        var mapObj = (v && typeof v === "object" && !Array.isArray(v)) ? v : {};
        var slotNames = Array.isArray(s.slots) ? s.slots.slice() : [];
        Object.keys(mapObj).forEach(function (k) {
          if (slotNames.indexOf(k) === -1) slotNames.push(k);
        });
        if (!slotNames.length) slotNames = ["槽位1", "槽位2"];
        var lines = slotNames.map(function (sk) { return sk + "=" + String(mapObj[sk] || ""); }).join("\n");
        rows.push(
          '<div class="form-row">' +
          '<label>' + _esc(s.title || sid) + '（每行一个槽位：槽位名=内容）</label>' +
          '<textarea class="ee-cs-input" data-cs-id="' + _esc(sid) + '" data-cs-type="kv_slots" rows="' + Math.min(6, Math.max(2, slotNames.length)) + '">' + _esc(lines) + '</textarea>' +
          '</div>'
        );
      } else if (s.type === "tags") {
        var arr = Array.isArray(v) ? v : (typeof v === "string" ? v.split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean) : []);
        rows.push(
          '<div class="form-row">' +
          '<label>' + _esc(s.title || sid) + '（逗号分隔标签）</label>' +
          '<input class="ee-cs-input" data-cs-id="' + _esc(sid) + '" data-cs-type="tags" type="text" value="' + _esc(arr.join(", ")) + '" placeholder="例：火球术, 冒险家" />' +
          '</div>'
        );
      } else {
        var txt = (typeof v === "string") ? v : (v == null ? "" : String(v));
        rows.push(
          '<div class="form-row">' +
          '<label>' + _esc(s.title || sid) + '</label>' +
          '<textarea class="ee-cs-input" data-cs-id="' + _esc(sid) + '" data-cs-type="textarea" rows="2">' + _esc(txt) + '</textarea>' +
          '</div>'
        );
      }
    });
    box.innerHTML = rows.join("");
  }

  function collectEntityCustomSectionsFromEditor(template) {
    var box = document.getElementById("eeCustomSectionsBox");
    var result = {};
    if (!box) return result;
    box.querySelectorAll(".ee-cs-input").forEach(function (el) {
      var sid = el.getAttribute("data-cs-id") || "";
      var stype = el.getAttribute("data-cs-type") || "textarea";
      var raw = String(el.value || "");
      if (!sid) return;
      if (stype === "kv_slots") {
        var mapObj = {};
        raw.split("\n").forEach(function (line) {
          var s = line.trim();
          if (!s) return;
          var idx = s.indexOf("=");
          if (idx < 0) idx = s.indexOf("：");
          if (idx < 0) idx = s.indexOf(":");
          if (idx > 0) {
            var k = s.slice(0, idx).trim();
            var v = s.slice(idx + 1).trim();
            if (k) mapObj[k] = v;
          }
        });
        result[sid] = mapObj;
      } else if (stype === "tags") {
        result[sid] = raw.split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean);
      } else {
        result[sid] = raw.trim();
      }
    });
    return result;
  }

  function _ensureModal() {
    var modal = document.getElementById("codexTemplateModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "codexTemplateModal";
      modal.className = "modal-backdrop";
      modal.onclick = function (e) { if (e.target === modal) modal.classList.remove("open"); };
      document.body.appendChild(modal);
    }
    return modal;
  }

  function _syncDraftFromInputs() {
    if (!_DRAFT) return;
    var nameEl = document.getElementById("ctNameInput");
    if (nameEl) _DRAFT.name = nameEl.value.trim() || _DRAFT.id || "自定义模板";
    var blockRows = document.querySelectorAll(".ct-block-row");
    blockRows.forEach(function (row) {
      var idx = Number(row.getAttribute("data-idx"));
      var chk = row.querySelector(".ct-block-enabled");
      if (_DRAFT.blocks[idx] && chk) _DRAFT.blocks[idx].enabled = Boolean(chk.checked);
    });
    var secRows = document.querySelectorAll(".ct-sec-row");
    secRows.forEach(function (row) {
      var idx = Number(row.getAttribute("data-idx"));
      var s = _DRAFT.custom_sections[idx];
      if (!s) return;
      var tEl = row.querySelector(".ct-sec-title");
      var tyEl = row.querySelector(".ct-sec-type");
      var slEl = row.querySelector(".ct-sec-slots");
      var enEl = row.querySelector(".ct-sec-enabled");
      var aiEl = row.querySelector(".ct-sec-ai");
      if (tEl) s.title = tEl.value.trim() || s.id;
      if (tyEl) s.type = tyEl.value;
      if (slEl) s.slots = slEl.value.split(/[,，、]+/).map(function (x) { return x.trim(); }).filter(Boolean);
      if (enEl) s.enabled = Boolean(enEl.checked);
      if (aiEl) s.ai_sync = Boolean(aiEl.checked);
    });
  }

  function _renderModalContent() {
    var modal = _ensureModal();
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    var sid = d && d.active_session ? String(d.active_session.id || "") : "";
    var presetsHtml = BUILTIN_PRESET_LIST.map(function (p) {
      return '<button type="button" class="btn sm ' + (_DRAFT.id === p.id ? "primary" : "") + '" onclick="window.CodexTemplateUI.applyPreset(\'' + p.id + '\')">' + _esc(p.name) + '</button>';
    }).join("");

    var blocksHtml = (_DRAFT.blocks || []).map(function (b, idx) {
      return (
        '<div class="ct-block-row" data-idx="' + idx + '" style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 8px;border:1px solid var(--border);border-radius:8px;background:var(--bg-sub);">' +
        '<label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">' +
        '<input type="checkbox" class="ct-block-enabled" ' + (b.enabled !== false ? "checked" : "") + ' /> ' + _esc(b.label || b.id) +
        '</label>' +
        '<div style="display:flex;gap:4px;">' +
        '<button type="button" class="btn sm" ' + (idx === 0 ? "disabled" : "") + ' onclick="window.CodexTemplateUI.moveBlock(' + idx + ',-1)">↑</button>' +
        '<button type="button" class="btn sm" ' + (idx === _DRAFT.blocks.length - 1 ? "disabled" : "") + ' onclick="window.CodexTemplateUI.moveBlock(' + idx + ',1)">↓</button>' +
        '</div></div>'
      );
    }).join("");

    var secsHtml = (_DRAFT.custom_sections || []).map(function (s, idx) {
      var slotsStr = Array.isArray(s.slots) ? s.slots.join(", ") : "";
      return (
        '<div class="ct-sec-row" data-idx="' + idx + '" style="display:flex;flex-direction:column;gap:6px;padding:8px;border:1px solid var(--border);border-radius:8px;background:var(--bg-sub);">' +
        '<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">' +
        '<input class="ct-sec-title" type="text" value="' + _esc(s.title || s.id) + '" placeholder="栏目名称" style="flex:1 1 140px;" />' +
        '<select class="ct-sec-type" onchange="window.CodexTemplateUI.onSecTypeChange()">' +
        '<option value="kv_slots" ' + (s.type === "kv_slots" ? "selected" : "") + '>槽位键值表（装备栏）</option>' +
        '<option value="tags" ' + (s.type === "tags" ? "selected" : "") + '>标签列表（技能/称号）</option>' +
        '<option value="textarea" ' + (s.type === "textarea" ? "selected" : "") + '>多行文本（备注）</option>' +
        '</select>' +
        '<button type="button" class="btn sm" ' + (idx === 0 ? "disabled" : "") + ' onclick="window.CodexTemplateUI.moveSection(' + idx + ',-1)">↑</button>' +
        '<button type="button" class="btn sm" ' + (idx === _DRAFT.custom_sections.length - 1 ? "disabled" : "") + ' onclick="window.CodexTemplateUI.moveSection(' + idx + ',1)">↓</button>' +
        '<button type="button" class="btn sm danger" onclick="window.CodexTemplateUI.removeSection(' + idx + ')">✕</button>' +
        '</div>' +
        (s.type === "kv_slots"
          ? '<input class="ct-sec-slots" type="text" value="' + _esc(slotsStr) + '" placeholder="默认槽位名（逗号分隔，如：主手, 副手, 护甲, 饰品）" />'
          : '') +
        '<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;">' +
        '<label style="display:flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" class="ct-sec-enabled" ' + (s.enabled !== false ? "checked" : "") + ' /> 启用显示</label>' +
        '<label style="display:flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" class="ct-sec-ai" ' + (s.ai_sync ? "checked" : "") + ' /> 允许 AI 状态同步时更新</label>' +
        '<span class="meta-text">ID: ' + _esc(s.id) + '</span>' +
        '</div></div>'
      );
    }).join("");

    modal.innerHTML =
      '<div class="modal" style="width:min(680px,95vw);max-height:90vh;overflow-y:auto;">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
      '<h3 style="margin:0;">⚙️ 角色图鉴自定义模板设置</h3>' +
      '<button type="button" class="btn sm" onclick="document.getElementById(\'codexTemplateModal\').classList.remove(\'open\')">✕</button>' +
      '</div>' +
      '<div class="meta-text" style="font-size:12px;">配置保存在 <code>data/codex_templates.json</code>，已加入更新永久保护列表，热更新永不丢失。</div>' +
      '<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;">' +
      '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;"><span style="font-size:12px;color:var(--text-muted);">一键预设：</span>' + presetsHtml + '</div>' +
      '<div style="display:flex;gap:6px;align-items:center;font-size:12px;">' +
      '<select id="ctScopeSel" onchange="window.CodexTemplateUI.setScope(this.value)">' +
      '<option value="global" ' + (_SCOPE === "global" ? "selected" : "") + '>🌐 全局默认模板</option>' +
      (sid ? '<option value="session" ' + (_SCOPE === "session" ? "selected" : "") + '>🔒 仅当前存档覆盖</option>' : '') +
      '</select>' +
      (sid ? '<button type="button" class="btn sm" onclick="window.CodexTemplateUI.clearSessionOverride()">清除覆盖</button>' : '') +
      '</div></div>' +
      '<div class="form-row"><label>模板名称</label><input id="ctNameInput" type="text" value="' + _esc(_DRAFT.name || "") + '" /></div>' +
      '<div style="font-size:12.5px;font-weight:700;">内置区块（开关与排序）</div>' +
      '<div style="display:flex;flex-direction:column;gap:6px;">' + blocksHtml + '</div>' +
      '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:4px;">' +
      '<div style="font-size:12.5px;font-weight:700;">自定义栏目（' + (_DRAFT.custom_sections || []).length + '）</div>' +
      '<button type="button" class="btn sm primary" onclick="window.CodexTemplateUI.addSection()">＋ 新增自定义栏目</button>' +
      '</div>' +
      '<div style="display:flex;flex-direction:column;gap:8px;">' + (secsHtml || '<div class="meta-text" style="font-size:12px;">暂无自定义栏目</div>') + '</div>' +
      '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:8px;">' +
      '<button type="button" class="btn" onclick="document.getElementById(\'codexTemplateModal\').classList.remove(\'open\')">取消</button>' +
      '<button type="button" class="btn primary" onclick="window.CodexTemplateUI.saveTemplate()">💾 保存模板</button>' +
      '</div></div>';
    modal.classList.add("open");
  }

  async function openCodexTemplateModal() {
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    var sid = d && d.active_session ? String(d.active_session.id || "") : "";
    try {
      var res = await fetch("/api/codex/templates?session_id=" + encodeURIComponent(sid), { cache: "no-store" });
      var data = await res.json();
      if (data && data.ok && data.active_template) {
        _DRAFT = _clone(data.active_template);
        _SCOPE = data.has_session_override ? "session" : "global";
      } else {
        _DRAFT = _clone(getActiveCodexTemplate());
        _SCOPE = "global";
      }
    } catch (e) {
      _DRAFT = _clone(getActiveCodexTemplate());
      _SCOPE = "global";
    }
    _renderModalContent();
  }

  async function applyPreset(presetId) {
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    var sid = d && d.active_session ? String(d.active_session.id || "") : "";
    try {
      var res = await api("/api/codex/templates/save", {
        action: "select_preset",
        preset_id: presetId,
        scope: _SCOPE,
        session_id: sid,
      });
      if (res && res.ok && res.active_template) {
        _DRAFT = _clone(res.active_template);
        _renderModalContent();
        if (typeof toast === "function") toast("已切换模板预设：" + (_DRAFT.name || presetId));
        if (typeof refresh === "function") await refresh(true);
      }
    } catch (err) {
      if (typeof toast === "function") toast("切换预设失败：" + (err.message || err));
    }
  }

  async function clearSessionOverride() {
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    var sid = d && d.active_session ? String(d.active_session.id || "") : "";
    if (!sid) return;
    try {
      var res = await api("/api/codex/templates/save", { action: "clear_override", session_id: sid });
      if (res && res.ok && res.active_template) {
        _SCOPE = "global";
        _DRAFT = _clone(res.active_template);
        _renderModalContent();
        if (typeof toast === "function") toast("已清除当前存档的图鉴模板覆盖，恢复跟随全局");
        if (typeof refresh === "function") await refresh(true);
      }
    } catch (err) {
      if (typeof toast === "function") toast("清除覆盖失败：" + (err.message || err));
    }
  }

  function setScope(v) {
    _syncDraftFromInputs();
    _SCOPE = (v === "session") ? "session" : "global";
  }

  function moveBlock(idx, delta) {
    _syncDraftFromInputs();
    var ni = idx + delta;
    if (ni < 0 || ni >= _DRAFT.blocks.length) return;
    var tmp = _DRAFT.blocks[idx];
    _DRAFT.blocks[idx] = _DRAFT.blocks[ni];
    _DRAFT.blocks[ni] = tmp;
    _renderModalContent();
  }

  function addSection() {
    _syncDraftFromInputs();
    var nextNum = (_DRAFT.custom_sections || []).length + 1;
    _DRAFT.custom_sections.push({
      id: "custom_" + Date.now().toString(36).slice(-4) + "_" + nextNum,
      title: "自定义栏 " + nextNum,
      type: "kv_slots",
      enabled: true,
      slots: ["槽位1", "槽位2"],
      ai_sync: false,
    });
    _renderModalContent();
  }

  function removeSection(idx) {
    _syncDraftFromInputs();
    _DRAFT.custom_sections.splice(idx, 1);
    _renderModalContent();
  }

  function moveSection(idx, delta) {
    _syncDraftFromInputs();
    var ni = idx + delta;
    if (ni < 0 || ni >= _DRAFT.custom_sections.length) return;
    var tmp = _DRAFT.custom_sections[idx];
    _DRAFT.custom_sections[idx] = _DRAFT.custom_sections[ni];
    _DRAFT.custom_sections[ni] = tmp;
    _renderModalContent();
  }

  function onSecTypeChange() {
    _syncDraftFromInputs();
    _renderModalContent();
  }

  async function saveTemplate() {
    _syncDraftFromInputs();
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    var sid = d && d.active_session ? String(d.active_session.id || "") : "";
    try {
      var res = await api("/api/codex/templates/save", {
        action: "save",
        scope: _SCOPE,
        session_id: sid,
        template: _DRAFT,
      });
      if (!res || !res.ok) throw new Error((res && res.error) || "保存失败");
      var modal = document.getElementById("codexTemplateModal");
      if (modal) modal.classList.remove("open");
      if (typeof toast === "function") toast("💾 已保存图鉴自定义模板：" + (_DRAFT.name || _DRAFT.id));
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      if (typeof toast === "function") toast("❌ 保存模板失败：" + (err.message || err));
    }
  }

  window.CodexTemplateUI = {
    getActiveCodexTemplate: getActiveCodexTemplate,
    renderCustomSectionsHtml: renderCustomSectionsHtml,
    renderEntityCustomSectionsEditor: renderEntityCustomSectionsEditor,
    collectEntityCustomSectionsFromEditor: collectEntityCustomSectionsFromEditor,
    openCodexTemplateModal: openCodexTemplateModal,
    applyPreset: applyPreset,
    clearSessionOverride: clearSessionOverride,
    setScope: setScope,
    moveBlock: moveBlock,
    addSection: addSection,
    removeSection: removeSection,
    moveSection: moveSection,
    onSecTypeChange: onSecTypeChange,
    saveTemplate: saveTemplate,
  };
})();
