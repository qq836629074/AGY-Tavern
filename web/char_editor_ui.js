/* AGY-Tavern v0.6.0 — Full Character Card Visual Editor & Multi-Greeting Picker
 * Exposes window.CharEditorUI = { openEditor, openGreetingPicker }
 * Plus global shortcuts openCharEditorModal(charId) & openGreetingPickerModal(charId).
 */
(function () {
  "use strict";

  const MODAL_ID = "agyCharEditorModal";
  const PICKER_ID = "agyGreetingPickerModal";

  function _esc(s) {
    return typeof esc === "function"
      ? esc(s)
      : String(s || "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function _notify(msg, ms) {
    if (typeof toast === "function") toast(msg, ms);
    else alert(msg);
  }

  function _ensureStyles() {
    if (document.getElementById("agyCharEditorStyles")) return;
    const st = document.createElement("style");
    st.id = "agyCharEditorStyles";
    st.textContent = `
      .agy-ce-backdrop {
        position: fixed; top:0;right:0;bottom:0;left:0;inset:0; z-index: var(--z-modal-ext, 1460);
        background: var(--bg-backdrop); backdrop-filter: blur(6px);
        display: none; align-items: center; justify-content: center; padding: 16px;
      }
      .agy-ce-backdrop.open { display: flex; }
      .agy-ce-dialog {
        width: min(860px, 96vw); max-height: 90vh;
        background: var(--bg-elev); color: var(--text);
        border: 1px solid var(--border-strong);
        border-radius: var(--radius-modal, 18px); display: flex; flex-direction: column; overflow: hidden;
        box-shadow: var(--shadow-modal);
      }
      .agy-ce-head {
        min-height: 54px; padding: 14px 20px; border-bottom: 1px solid var(--border);
        background: var(--bg-card);
        display: flex; align-items: center; justify-content: space-between; gap: 10px;
      }
      .agy-ce-body {
        padding: 16px 20px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 12px;
      }
      .agy-ce-foot {
        padding: 12px 20px; border-top: 1px solid var(--border);
        background: var(--bg-card);
        display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
      }
      .agy-ce-grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
      @media (max-width: 768px) { .agy-ce-grid2 { grid-template-columns: 1fr; } }
      .agy-ce-field { display: flex; flex-direction: column; gap: 5px; }
      .agy-ce-field label {
        font-size: 12px; font-weight: 600; color: var(--text-muted);
        display: flex; align-items: center; justify-content: space-between; gap: 8px;
      }
      .agy-ce-field input, .agy-ce-field textarea {
        width: 100%; box-sizing: border-box;
        background: var(--bg-input, var(--bg-sub)); color: var(--text);
        border: 1px solid var(--border); border-radius: var(--radius-input, 12px);
        padding: 9px 12px; font-size: 13px; line-height: 1.55; font-family: inherit;
      }
      .agy-ce-field input:focus, .agy-ce-field textarea:focus {
        border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); outline: none;
      }
      .agy-ce-field textarea { resize: vertical; min-height: 76px; }
      .agy-ce-alt-card {
        border: 1px solid var(--border); border-radius: 12px;
        padding: 10px; background: var(--bg-surface-soft); display: flex; flex-direction: column; gap: 6px;
      }
      .agy-gp-list { display: flex; flex-direction: column; gap: 10px; }
      .agy-gp-card {
        border: 1px solid var(--border); border-radius: 13px;
        padding: 12px 14px; background: var(--bg-card);
        transition: border-color 0.16s, background 0.16s;
      }
      .agy-gp-card:hover { border-color: var(--accent); background: var(--accent-soft); }
      .agy-gp-prose {
        font-size: 13px; line-height: 1.65; color: var(--text-body);
        white-space: pre-wrap; max-height: 220px; overflow-y: auto; margin: 8px 0 10px;
      }
    `;
    document.head.appendChild(st);
  }

  let _state = {
    isNew: true,
    charId: "",
    altGreetings: [],
    hasBook: false,
  };

  function _estimateTokens(text) {
    const s = String(text || "");
    if (!s) return 0;
    let cjk = 0;
    for (let i = 0; i < s.length; i++) {
      if (s.charCodeAt(i) > 255) cjk++;
    }
    return Math.ceil(cjk * 0.65 + (s.length - cjk) * 0.28);
  }

  function _updateStats() {
    const el = document.getElementById("agyCeStats");
    if (!el) return;
    const ids = ["agyCeDesc", "agyCePers", "agyCeScen", "agyCeFirst", "agyCeMes", "agyCeSys"];
    let totalChars = 0;
    ids.forEach(id => {
      const node = document.getElementById(id);
      if (node) totalChars += node.value.length;
    });
    _state.altGreetings.forEach(g => { totalChars += String(g || "").length; });
    const toks = _estimateTokens(
      ids.map(id => (document.getElementById(id) || {}).value || "").join("\n")
    );
    el.textContent = `总计 ${totalChars} 字 · 约 ${toks} Tokens（不含备选开场白）`;
  }

  function _renderAltGreetings() {
    const box = document.getElementById("agyCeAltList");
    if (!box) return;
    if (!_state.altGreetings.length) {
      box.innerHTML = `<div style="font-size:12px;color:var(--text-muted);padding:6px 2px;">暂无备选开场白，可点击上方「➕ 新增备选开场白」自由添加多条剧情分支开局。</div>`;
      _updateStats();
      return;
    }
    box.innerHTML = _state.altGreetings.map((txt, idx) => `
      <div class="agy-ce-alt-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <strong style="font-size:12px;color:var(--accent);">备选开场白 #${idx + 2}</strong>
          <div style="display:flex;gap:5px;">
            <button type="button" class="btn sm" onclick="window.CharEditorUI._moveAlt(${idx}, -1)" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button type="button" class="btn sm" onclick="window.CharEditorUI._moveAlt(${idx}, 1)" ${idx === _state.altGreetings.length - 1 ? "disabled" : ""}>↓</button>
            <button type="button" class="btn sm danger" onclick="window.CharEditorUI._removeAlt(${idx})">删除</button>
          </div>
        </div>
        <textarea rows="3" oninput="window.CharEditorUI._onAltInput(${idx}, this.value)">${_esc(txt)}</textarea>
      </div>
    `).join("");
    _updateStats();
  }

  function _ensureEditorModal() {
    _ensureStyles();
    let wrap = document.getElementById(MODAL_ID);
    if (wrap) return wrap;
    wrap = document.createElement("div");
    wrap.id = MODAL_ID;
    wrap.className = "agy-ce-backdrop";
    wrap.innerHTML = `
      <div class="agy-ce-dialog" onclick="event.stopPropagation()">
        <div class="agy-ce-head">
          <div style="display:flex;align-items:center;gap:10px;min-width:0;">
            <strong id="agyCeTitle" style="font-size:15px;">✏️ 编辑角色卡</strong>
            <span id="agyCeBookBadge" class="tag accent" style="display:none;cursor:pointer;" onclick="window.CharEditorUI._jumpLore()">📖 管理内嵌世界书</span>
          </div>
          <button type="button" class="btn sm" onclick="window.CharEditorUI.closeEditor()">✕ 关闭</button>
        </div>
        <div class="agy-ce-body">
          <div class="agy-ce-grid2">
            <div class="agy-ce-field">
              <label>角色/世界卡名称 *</label>
              <input id="agyCeName" type="text" placeholder="例如：林晚香 / 泰拉世界线导演" />
            </div>
            <div class="agy-ce-field">
              <label>卡片 ID <span style="font-weight:400;opacity:0.75;">(新建可留空自动生成)</span></label>
              <input id="agyCeId" type="text" placeholder="例如：lin_wanxiang" />
            </div>
          </div>
          <div class="agy-ce-grid2">
            <div class="agy-ce-field">
              <label>标签 <span style="font-weight:400;opacity:0.75;">(逗号或顿号分隔；含「世界卡」将置顶)</span></label>
              <input id="agyCeTags" type="text" placeholder="校园, 恋爱, 原创" />
            </div>
            <div class="agy-ce-field">
              <label>性格一句话概览 (personality)</label>
              <input id="agyCePers" type="text" placeholder="外冷内热、毒舌护短、擅长吐槽…" oninput="window.CharEditorUI._updateStats()" />
            </div>
          </div>
          <div class="agy-ce-field">
            <label>角色设定与简介 (description)</label>
            <textarea id="agyCeDesc" rows="5" placeholder="外貌、身世、习惯、核心秘密、人际关系与说话风格…" oninput="window.CharEditorUI._updateStats()"></textarea>
          </div>
          <div class="agy-ce-field">
            <label>世界背景与当前场景 (scenario)</label>
            <textarea id="agyCeScen" rows="3" placeholder="故事舞台、初始处境或导演规则说明…" oninput="window.CharEditorUI._updateStats()"></textarea>
          </div>
          <div class="agy-ce-field">
            <label>主开场白 #1 (first_mes)</label>
            <textarea id="agyCeFirst" rows="5" placeholder="支持 {{user}} 与 {{char}} 宏变量…" oninput="window.CharEditorUI._updateStats()"></textarea>
          </div>
          <div class="agy-ce-field">
            <label>
              <span>备选开场白列表 (alternate_greetings)</span>
              <button type="button" class="btn sm" onclick="window.CharEditorUI._addAlt()">➕ 新增备选开场白</button>
            </label>
            <div id="agyCeAltList" style="display:flex;flex-direction:column;gap:8px;"></div>
          </div>
          <details>
            <summary style="cursor:pointer;font-size:12.5px;color:var(--accent);font-weight:600;padding:4px 0;">⚙️ 展开高级字段（对话示例 mes_example / 系统提示词 / 作者备注）</summary>
            <div style="display:flex;flex-direction:column;gap:10px;margin-top:10px;">
              <div class="agy-ce-field">
                <label>原著语感 / 对话示例 (mes_example)</label>
                <textarea id="agyCeMes" rows="4" placeholder="<START>\n{{char}}: 「……」" oninput="window.CharEditorUI._updateStats()"></textarea>
              </div>
              <div class="agy-ce-field">
                <label>专属系统提示词 (system_prompt)</label>
                <textarea id="agyCeSys" rows="3" placeholder="留空则使用默认文风预设…" oninput="window.CharEditorUI._updateStats()"></textarea>
              </div>
              <div class="agy-ce-field">
                <label>作者备注 (creator_notes)</label>
                <textarea id="agyCeNotes" rows="2" placeholder="仅供创作者/玩家查阅，不消耗对话 Token…"></textarea>
              </div>
            </div>
          </details>
        </div>
        <div class="agy-ce-foot">
          <span id="agyCeStats" style="font-size:12px;color:var(--text-muted);"></span>
          <div style="display:flex;gap:8px;">
            <button type="button" class="btn" onclick="window.CharEditorUI.closeEditor()">取消</button>
            <button type="button" class="btn primary" id="agyCeSaveBtn" onclick="window.CharEditorUI.saveEditor()">💾 保存角色卡</button>
          </div>
        </div>
      </div>
    `;
    wrap.addEventListener("click", () => window.CharEditorUI.closeEditor());
    document.body.appendChild(wrap);
    return wrap;
  }

  async function openEditor(charId) {
    const wrap = _ensureEditorModal();
    const isNew = !charId;
    _state.isNew = isNew;
    _state.charId = charId || "";
    _state.altGreetings = [];
    _state.hasBook = false;

    let card = {
      id: "",
      name: "",
      tags: [],
      personality: "",
      description: "",
      scenario: "",
      first_mes: "",
      alternate_greetings: [],
      mes_example: "",
      system_prompt: "",
      creator_notes: "",
    };

    if (!isNew) {
      try {
        const res = await fetch(`/api/character/get?id=${encodeURIComponent(charId)}`);
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || "加载角色卡失败");
        card = Object.assign(card, data.character || {});
      } catch (err) {
        const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
        const fallback = (_d && _d.characters || []).find(x => x.id === charId);
        if (!fallback) {
          _notify("加载角色卡失败：" + err.message);
          return;
        }
        card = Object.assign(card, fallback);
      }
    }

    _state.altGreetings = Array.isArray(card.alternate_greetings) ? card.alternate_greetings.map(g => String(g || "")) : [];
    _state.hasBook = Boolean(card.character_book && Array.isArray(card.character_book.entries) && card.character_book.entries.length);

    document.getElementById("agyCeTitle").textContent = isNew ? "➕ 新建自定义角色卡" : `✏️ 编辑角色卡：${card.name || charId}`;
    const bookBadge = document.getElementById("agyCeBookBadge");
    if (bookBadge) bookBadge.style.display = _state.hasBook ? "inline-flex" : "none";

    const idInput = document.getElementById("agyCeId");
    idInput.value = card.id || "";
    idInput.readOnly = !isNew;
    idInput.style.opacity = isNew ? "1" : "0.68";

    document.getElementById("agyCeName").value = card.name || "";
    document.getElementById("agyCeTags").value = (card.tags || []).join(", ");
    document.getElementById("agyCePers").value = card.personality || "";
    document.getElementById("agyCeDesc").value = card.description || "";
    document.getElementById("agyCeScen").value = card.scenario || "";
    document.getElementById("agyCeFirst").value = card.first_mes || "";
    document.getElementById("agyCeMes").value = card.mes_example || "";
    document.getElementById("agyCeSys").value = card.system_prompt || "";
    document.getElementById("agyCeNotes").value = card.creator_notes || "";

    _renderAltGreetings();
    wrap.classList.add("open");
  }

  function closeEditor() {
    const wrap = document.getElementById(MODAL_ID);
    if (wrap) wrap.classList.remove("open");
  }

  async function saveEditor() {
    const name = document.getElementById("agyCeName").value.trim();
    if (!name) {
      _notify("请先填写角色/世界卡名称");
      return;
    }
    const idVal = document.getElementById("agyCeId").value.trim();
    const tags = document.getElementById("agyCeTags").value
      .split(/[,，、\n]+/)
      .map(s => s.trim())
      .filter(Boolean);
    const alts = _state.altGreetings.map(s => String(s || "").trim()).filter(Boolean);

    const payload = {
      name,
      tags,
      personality: document.getElementById("agyCePers").value.trim(),
      description: document.getElementById("agyCeDesc").value.trim(),
      scenario: document.getElementById("agyCeScen").value.trim(),
      first_mes: document.getElementById("agyCeFirst").value.trim(),
      alternate_greetings: alts,
      mes_example: document.getElementById("agyCeMes").value.trim(),
      system_prompt: document.getElementById("agyCeSys").value.trim(),
      creator_notes: document.getElementById("agyCeNotes").value.trim(),
    };
    if (idVal) payload.id = idVal;

    const btn = document.getElementById("agyCeSaveBtn");
    if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
    try {
      await api("/api/character/save", payload);
      closeEditor();
      _notify(_state.isNew ? `✨ 已新建角色卡「${name}」` : `💾 已保存角色卡「${name}」（内嵌世界书与高级配置已无损保留）`);
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _notify("保存角色卡失败：" + e.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "💾 保存角色卡"; }
    }
  }

  function _ensurePickerModal() {
    _ensureStyles();
    let wrap = document.getElementById(PICKER_ID);
    if (wrap) return wrap;
    wrap = document.createElement("div");
    wrap.id = PICKER_ID;
    wrap.className = "agy-ce-backdrop";
    wrap.innerHTML = `
      <div class="agy-ce-dialog" style="width:min(760px,95vw);" onclick="event.stopPropagation()">
        <div class="agy-ce-head">
          <strong id="agyGpTitle" style="font-size:15px;">🎭 选择开场白开局</strong>
          <button type="button" class="btn sm" onclick="window.CharEditorUI.closePicker()">✕ 关闭</button>
        </div>
        <div class="agy-ce-body">
          <div id="agyGpList" class="agy-gp-list"></div>
        </div>
      </div>
    `;
    wrap.addEventListener("click", () => window.CharEditorUI.closePicker());
    document.body.appendChild(wrap);
    return wrap;
  }

  function openGreetingPicker(charId) {
    const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    const c = (_d && _d.characters || []).find(x => x.id === charId);
    if (!c) return;
    const gList = [c.first_mes || "", ...(c.alternate_greetings || [])];
    const wrap = _ensurePickerModal();
    document.getElementById("agyGpTitle").textContent = `🎭 选择开场白 · ${c.name}（共 ${gList.length} 条）`;
    const listEl = document.getElementById("agyGpList");
    listEl.innerHTML = gList.map((txt, idx) => `
      <div class="agy-gp-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <strong style="font-size:13px;color:var(--accent);">${idx === 0 ? "🌟 主开场白 #1" : `✨ 备选开场白 #${idx + 1}`}</strong>
          <span style="font-size:11.5px;color:var(--text-muted);">${String(txt || "").length} 字</span>
        </div>
        <div class="agy-gp-prose">${_esc(String(txt || "").trim() || "（空开场白）")}</div>
        <div style="display:flex;justify-content:flex-end;gap:8px;">
          <button type="button" class="btn sm" onclick="window.CharEditorUI._selectOnly('${typeof escJs === "function" ? escJs(charId) : _esc(charId)}', ${idx})">仅选中此条</button>
          <button type="button" class="btn sm primary" onclick="window.CharEditorUI._launchGreeting('${typeof escJs === "function" ? escJs(charId) : _esc(charId)}', ${idx})">▶ 以此开场白直接开局</button>
        </div>
      </div>
    `).join("");
    wrap.classList.add("open");
  }

  function closePicker() {
    const wrap = document.getElementById(PICKER_ID);
    if (wrap) wrap.classList.remove("open");
  }

  window.CharEditorUI = {
    openEditor,
    closeEditor,
    saveEditor,
    openGreetingPicker,
    closePicker,
    _updateStats,
    _addAlt() {
      _state.altGreetings.push("");
      _renderAltGreetings();
    },
    _removeAlt(idx) {
      _state.altGreetings.splice(idx, 1);
      _renderAltGreetings();
    },
    _moveAlt(idx, delta) {
      const target = idx + delta;
      if (target < 0 || target >= _state.altGreetings.length) return;
      const tmp = _state.altGreetings[idx];
      _state.altGreetings[idx] = _state.altGreetings[target];
      _state.altGreetings[target] = tmp;
      _renderAltGreetings();
    },
    _onAltInput(idx, val) {
      _state.altGreetings[idx] = val;
      _updateStats();
    },
    _jumpLore() {
      const targetCharId = _state.charId || "";
      closeEditor();
      if (typeof switchTab === "function") switchTab("lorebooks");
      setTimeout(() => {
        if (window.LoreManagerUI && typeof window.LoreManagerUI.openEmbeddedBook === "function") {
          window.LoreManagerUI.openEmbeddedBook(targetCharId);
        }
      }, 120);
    },
    _selectOnly(charId, idx) {
      const sel = document.getElementById(`greet_${charId}`);
      if (sel) {
        sel.value = String(idx);
        if (typeof updateGreetPreview === "function") updateGreetPreview(charId, String(idx));
      }
      closePicker();
      _notify(`已选中开场白 #${idx + 1}`);
    },
    async _launchGreeting(charId, idx) {
      const sel = document.getElementById(`greet_${charId}`);
      if (sel) sel.value = String(idx);
      closePicker();
      if (typeof startWithChar === "function") await startWithChar(charId);
    },
  };

  window.openCharEditorModal = openEditor;
  window.openGreetingPickerModal = openGreetingPicker;
})();
