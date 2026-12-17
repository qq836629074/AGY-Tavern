/* AGY-Tavern v0.5.0 Lorebook & Embedded Character Book Manager UI
 * Self-contained vanilla ES6 module exposing `window.LoreManagerUI`.
 * Zero external dependencies; self-injects scoped CSS (`#agy-lore-manager-css`).
 */
(function (global) {
  "use strict";

  const STYLE_ID = "agy-lore-manager-css";
  const MODAL_ID = "agyLoreExtractModal";

  const state = {
    container: null,
    options: {},
    overview: null,
    expandedBooks: new Set(), // Default-collapsed: all books start collapsed!
    expandedEntries: new Set(),
    filterMode: "all", // all | constant | long | enabled
    sortByChars: false,
    searchQuery: "",
    showConflictsDetail: false,
    showEmbeddedSection: false, // Default-collapsed so embedded character_book list never hogs the screen
    loading: false,
  };

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escAttr(str) {
    return esc(str).replace(/`/g, "&#96;");
  }

  function notify(msg, isError) {
    if (typeof global.toast === "function") {
      global.toast(msg, isError ? "error" : "info");
    } else if (isError) {
      console.error("[LoreManagerUI]", msg);
    } else {
      console.info("[LoreManagerUI]", msg);
    }
  }

  async function apiCall(path, payload) {
    if (typeof global.api === "function") {
      return await global.api(path, payload);
    }
    const opts = payload !== undefined
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }
      : { method: "GET" };
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.error) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      .agy-lm-root { display: flex; flex-direction: column; gap: 14px; }
      .agy-lm-toolbar {
        display: flex; flex-wrap: wrap; align-items: center; gap: 10px;
        padding: 12px 14px; border-radius: 14px;
        background: var(--bg-elev);
        border: 1px solid var(--border);
      }
      .agy-lm-search {
        flex: 1; min-width: 220px; padding: 8px 13px; border-radius: var(--radius-input, 12px);
        border: 1px solid var(--border);
        background: var(--bg-input, var(--bg-sub));
        color: var(--text); font-size: 13px;
      }
      .agy-lm-search:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
      .agy-lm-badge {
        display: inline-flex; align-items: center; gap: 4px;
        padding: 2px 8px; border-radius: 999px; font-size: 11.5px; font-weight: 600;
        background: var(--badge-chip-bg);
        color: var(--badge-chip-fg);
      }
      .agy-lm-badge.ok { background: var(--badge-green-bg); color: var(--badge-green-fg); }
      .agy-lm-badge.high { background: var(--badge-red-bg); color: var(--badge-red-fg); }
      .agy-lm-badge.warn { background: var(--badge-gold-bg); color: var(--badge-gold-fg); }
      .agy-lm-badge.accent { background: var(--badge-accent-bg); color: var(--badge-accent-fg); }

      .agy-lm-conflict-box {
        border-radius: 14px; padding: 12px 14px;
        border: 1px solid var(--border);
        background: var(--bg-elev);
      }
      .agy-lm-conflict-box.has-high { border-color: var(--badge-red-bd); background: var(--badge-red-bg); }
      .agy-lm-conflict-box.has-warn { border-color: var(--badge-gold-bd); background: var(--badge-gold-bg); }
      .agy-lm-conflict-head {
        display: flex; align-items: center; justify-content: space-between;
        flex-wrap: wrap; gap: 8px; cursor: pointer;
      }
      .agy-lm-conflict-list { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
      .agy-lm-conflict-item {
        padding: 9px 12px; border-radius: 10px; font-size: 12.5px; line-height: 1.5;
        border-left: 3px solid transparent;
        background: var(--bg-card);
      }
      .agy-lm-conflict-item.high { border-left-color: var(--red); }
      .agy-lm-conflict-item.warn { border-left-color: var(--gold); }
      .agy-lm-conflict-entries {
        display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px;
      }
      .agy-lm-chip {
        font-size: 11px; padding: 2px 7px; border-radius: 7px;
        background: var(--badge-chip-bg); color: var(--badge-chip-fg);
      }

      .agy-lm-embedded-box {
        border-radius: 14px; padding: 12px 14px;
        border: 1px dashed var(--badge-accent-bd);
        background: var(--badge-accent-bg);
      }
      .agy-lm-embedded-row {
        display: flex; align-items: center; justify-content: space-between;
        flex-wrap: wrap; gap: 10px; padding: 8px 10px; border-radius: 10px;
        background: var(--bg-elev); margin-top: 8px;
      }

      .agy-lm-book {
        border-radius: 14px;
        border: 1px solid var(--border);
        background: var(--bg-elev);
        overflow: hidden;
      }
      .agy-lm-book-header {
        display: flex; align-items: center; justify-content: space-between;
        flex-wrap: wrap; gap: 10px; padding: 11px 14px; cursor: pointer;
        user-select: none; transition: background 0.15s ease;
      }
      .agy-lm-book-header:hover { background: var(--bg-hover); }
      .agy-lm-book-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 14px; font-weight: 600; color: var(--text-strong); }
      .agy-lm-caret { display: inline-block; width: 14px; font-size: 11px; opacity: 0.8; transition: transform 0.15s; }
      .agy-lm-book.expanded .agy-lm-caret { transform: rotate(90deg); }
      .agy-lm-book-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
      .agy-lm-book-body {
        border-top: 1px solid var(--border);
        padding: 10px 14px; display: flex; flex-direction: column; gap: 8px;
      }
      .agy-lm-entry {
        padding: 10px 12px; border-radius: 10px;
        border: 1px solid var(--border);
        background: var(--bg-card);
      }
      .agy-lm-entry.disabled { opacity: 0.52; }
      .agy-lm-entry-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 5px; }
      .agy-lm-entry-keys { font-size: 11.5px; color: var(--text-muted); margin-bottom: 5px; }
      .agy-lm-entry-content.clamped {
        display: -webkit-box;
        -webkit-line-clamp: 3;
        -webkit-box-orient: vertical;
        overflow: hidden;
      }
      .agy-lm-expand-btn {
        background: none;
        border: none;
        color: var(--accent);
        font-size: 11.5px;
        padding: 2px 0;
        cursor: pointer;
        margin-top: 2px;
      }
      .agy-lm-badge.danger { background: var(--badge-red-bg); color: var(--badge-red-fg); border: 1px solid var(--badge-red-bd); }
      .agy-lm-entry-content { font-size: 12.5px; color: var(--text-body); line-height: 1.55; white-space: pre-wrap; word-break: break-word; }

      .agy-lm-modal-backdrop {
        position: fixed; top:0;right:0;bottom:0;left:0;inset:0; z-index: var(--z-modal-ext, 1460);
        background: var(--bg-backdrop); backdrop-filter: blur(6px);
        display: flex; align-items: center; justify-content: center; padding: 16px;
      }
      .agy-lm-modal {
        width: 100%; max-width: 480px; border-radius: var(--radius-modal, 18px); padding: 18px 20px;
        background: var(--bg-elev); color: var(--text);
        border: 1px solid var(--border-strong);
        box-shadow: var(--shadow-modal);
      }
      .agy-lm-modal h3 { margin: 0 0 12px; font-size: 15.5px; color: var(--text-strong); }
      .agy-lm-modal-field { margin-bottom: 12px; display: flex; flex-direction: column; gap: 5px; font-size: 12.5px; }
      .agy-lm-modal-field input[type="text"] {
        padding: 8px 12px; border-radius: var(--radius-input, 12px);
        border: 1px solid var(--border);
        background: var(--bg-input, var(--bg-sub)); color: var(--text);
      }
      .agy-lm-modal-check {
        display: flex; align-items: flex-start; gap: 8px; font-size: 12.5px;
        padding: 9px 11px; border-radius: 10px; margin-bottom: 10px;
        background: var(--badge-gold-bg); border: 1px solid var(--badge-gold-bd); color: var(--badge-gold-fg);
      }
      .agy-lm-modal-footer { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
    `;
    document.head.appendChild(style);
  }

  function buildFallbackOverviewFromData() {
    const data = global.DATA || {};
    const sess = data.active_session || null;
    const mounted = new Set((sess && sess.lorebook_ids) || []);
    const books = (data.lorebooks || []).map((b) => {
      const entries = Array.isArray(b.entries) ? b.entries : [];
      const enabledCount = entries.filter((e) => e && e.enabled !== false).length;
      return {
        id: b.id,
        name: b.name || b.id,
        total_entries: entries.length,
        enabled_entries: enabledCount,
        disabled_entries: entries.length - enabledCount,
        count_label: `${enabledCount}/${entries.length} 已启用`,
        mounted_in_session: mounted.has(b.id),
        entries,
      };
    });
    const embedded = [];
    for (const c of data.characters || []) {
      const cb = c && c.character_book;
      if (cb && Array.isArray(cb.entries) && cb.entries.length) {
        const en = cb.entries.filter((e) => e && e.enabled !== false).length;
        embedded.push({
          char_id: c.id,
          char_name: c.name || c.id,
          book_name: cb.name || `${c.name || c.id}_book`,
          total_entries: cb.entries.length,
          enabled_entries: en,
          count_label: `${en}/${cb.entries.length} 已启用`,
          has_active_entries: en > 0,
          extracted_lorebook_id: c.extracted_lorebook_id || cb.extracted_to || "",
        });
      }
    }
    return {
      ok: true,
      lorebooks: books,
      embedded_cards: embedded,
      conflicts: { summary: { high_count: 0, warn_count: 0 }, high: [], warn: [] },
    };
  }

  function entryMatchesQuery(entry, terms) {
    if (!terms.length) return true;
    const title = String(entry.comment || "").toLowerCase();
    const keys = []
      .concat(entry.keys || [], entry.secondary_keys || [])
      .join(" ")
      .toLowerCase();
    const content = String(entry.content || "").toLowerCase();
    const hay = `${title}\n${keys}\n${content}`;
    return terms.every((t) => hay.includes(t));
  }

  function renderConflictsBanner(conflicts) {
    const sum = (conflicts && conflicts.summary) || { high_count: 0, warn_count: 0 };
    const highList = (conflicts && conflicts.high) || [];
    const warnList = (conflicts && conflicts.warn) || [];
    const highN = highList.length;
    const warnN = warnList.length;

    if (highN === 0 && warnN === 0) {
      return `
        <div class="agy-lm-conflict-box">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <span style="font-size:13px;">🛡️ <strong>多世界书冲突检测</strong>：当前未发现重复词条或关键词膨胀风险</span>
            <span class="agy-lm-badge ok">✅ 状态健康</span>
          </div>
        </div>
      `;
    }

    const boxCls = highN > 0 ? "has-high" : "has-warn";
    const expanded = state.showConflictsDetail;
    const itemsHtml = expanded
      ? `
        <div class="agy-lm-conflict-list">
          ${highList
            .map(
              (c) => `
              <div class="agy-lm-conflict-item high">
                <div><span class="agy-lm-badge high">🔴 高危冲突</span> <strong>${esc(c.title)}</strong></div>
                <div style="margin-top:3px;color:var(--text-muted,#b4bdcc);">${esc(c.message)}</div>
                <div class="agy-lm-conflict-entries">
                  ${(c.entries || [])
                    .slice(0, 8)
                    .map(
                      (e) =>
                        `<span class="agy-lm-chip">${esc(e.book_name)} · ${esc(e.comment)}</span>`
                    )
                    .join("")}
                </div>
              </div>
            `
            )
            .join("")}
          ${warnList
            .map(
              (c) => `
              <div class="agy-lm-conflict-item warn">
                <div><span class="agy-lm-badge warn">🟡 Token 膨胀警告</span> <strong>${esc(c.title)}</strong></div>
                <div style="margin-top:3px;color:var(--text-muted,#b4bdcc);">${esc(c.message)}</div>
                <div class="agy-lm-conflict-entries">
                  ${(c.entries || [])
                    .slice(0, 10)
                    .map(
                      (e) =>
                        `<span class="agy-lm-chip">${esc(e.book_name)} · ${esc(e.comment)}</span>`
                    )
                    .join("")}
                </div>
              </div>
            `
            )
            .join("")}
        </div>
      `
      : "";

    return `
      <div class="agy-lm-conflict-box ${boxCls}">
        <div class="agy-lm-conflict-head" onclick="window.LoreManagerUI.toggleConflictsDetail()">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13px;">
            <strong>⚠️ 多世界书冲突检测</strong>
            ${highN > 0 ? `<span class="agy-lm-badge high">🔴 ${highN} 项高危重复/覆盖</span>` : ""}
            ${warnN > 0 ? `<span class="agy-lm-badge warn">🟡 ${warnN} 项关键词膨胀(≥3条)</span>` : ""}
          </div>
          <span style="font-size:12px;color:var(--text-muted,#9aa4b5);">${expanded ? "收起详情 ▲" : "展开查看详情 ▼"}</span>
        </div>
        ${itemsHtml}
      </div>
    `;
  }

  function renderEmbeddedCardsSection(embeddedCards) {
    if (!Array.isArray(embeddedCards) || !embeddedCards.length) return "";
    const expanded = Boolean(state.showEmbeddedSection);
    const activeCards = embeddedCards.filter((ec) => ec.has_active_entries).length;
    const totalEntries = embeddedCards.reduce((acc, ec) => acc + Number(ec.total_entries || 0), 0);
    const rowsHtml = expanded
      ? `
        <div style="font-size:12px;color:var(--text-muted,#9aa4b5);margin-top:6px;">
          可一键提取为独立世界书并禁用内嵌副本，防止双倍 Token 注入
        </div>
        ${embeddedCards
          .map(
            (ec) => `
            <div class="agy-lm-embedded-row">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <strong>${esc(ec.char_name)}</strong>
                <span class="agy-lm-badge accent">${esc(ec.book_name)}</span>
                <span class="agy-lm-badge ${ec.has_active_entries ? "ok" : ""}">${esc(ec.count_label || `${ec.enabled_entries}/${ec.total_entries} 已启用`)}</span>
                ${
                  ec.extracted_lorebook_id
                    ? `<span class="agy-lm-badge ok">已提取 → ${esc(ec.extracted_lorebook_id)}</span>`
                    : ""
                }
              </div>
              <button class="btn sm primary" onclick="window.LoreManagerUI.openExtractModal('${escAttr(ec.char_id)}')">📦 提取为独立世界书</button>
            </div>
          `
          )
          .join("")}
      `
      : "";
    return `
      <div class="agy-lm-embedded-box">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;cursor:pointer;user-select:none;" onclick="window.LoreManagerUI.toggleEmbeddedSection()">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:13.5px;">🧩 检测到角色卡内嵌世界书（${embeddedCards.length} 张 · 共 ${totalEntries} 条）</strong>
            <span class="agy-lm-badge ${activeCards ? "ok" : ""}">${activeCards}/${embeddedCards.length} 张启用中</span>
          </div>
          <span style="font-size:12px;color:var(--accent,#7c5cff);font-weight:600;">${expanded ? "收起 ▲" : "展开查看 / 拆出 ▼"}</span>
        </div>
        ${rowsHtml}
      </div>
    `;
  }

  function renderBooksList(books) {
    const q = state.searchQuery.trim();
    const terms = q ? q.toLowerCase().split(/\s+/).filter(Boolean) : [];

    if (!books.length) {
      return `<div class="panel-box" style="text-align:center;color:var(--text-muted,#9aa4b5);padding:24px;">暂无独立世界书。可导入 SillyTavern 世界书或从上方角色卡内嵌世界书一键提取。</div>`;
    }

    const htmlParts = [];
    for (const b of books) {
      const allEntries = Array.isArray(b.entries) ? b.entries : [];
      let filtered = allEntries.filter((e) => {
        if (state.filterMode === "constant" && !e.constant) return false;
        if (state.filterMode === "long" && String(e.content || "").length < 1500) return false;
        if (state.filterMode === "enabled" && e.enabled === false) return false;
        if (!terms.length) return true;
        return entryMatchesQuery(e, terms);
      });
      if (state.sortByChars) {
        filtered = filtered.slice().sort((a, b) => String(b.content || "").length - String(a.content || "").length);
      }

      if (terms.length && !filtered.length && !String(b.name || "").toLowerCase().includes(q.toLowerCase())) {
        continue;
      }

      const isExpanded = terms.length > 0 ? true : state.expandedBooks.has(b.id);
      const enabledCount = allEntries.filter((e) => e && e.enabled !== false).length;
      const countLabel = `${enabledCount}/${allEntries.length} 已启用`;

      const entriesHtml = isExpanded
        ? `
          <div class="agy-lm-book-body">
            ${
              filtered.length
                ? filtered
                    .map((e) => {
                      const en = e.enabled !== false;
                      const keysStr = (e.keys || []).length ? esc(e.keys.join(" · ")) : "（无，常驻触发）";
                      const rawContent = String(e.content || "");
                      const charLen = rawContent.length;
                      const entryKey = `${b.id}::${e.uid}`;
                      const isLong = charLen > 160 || rawContent.split("\n").length > 3;
                      const isOpen = state.expandedEntries.has(entryKey);
                      const sizeClass = charLen >= 3000 ? "danger" : charLen >= 1500 ? "warn" : "";
                      const sizeLabel = (e.constant && charLen >= 1500) ? `🔴 常驻超长 ${charLen}字` : `${charLen}字`;
                      return `
                        <div class="agy-lm-entry ${en ? "" : "disabled"}">
                          <div class="agy-lm-entry-top">
                            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                              <strong>${esc(e.comment || e.uid)}</strong>
                              <span class="agy-lm-badge ${sizeClass}" title="词条字符数（估算约 ${Math.ceil(charLen / 1.4)} Tokens）">${sizeLabel}</span>
                              ${e.constant ? `<span class="tag gold">常驻 Constant</span>` : ""}
                              ${e.state_condition ? `<span class="tag accent" title="仅当状态栏满足此条件时才注入">⚡ ${esc(e.state_condition)}</span>` : ""}
                              ${e.sticky ? `<span class="tag green">Sticky ${e.sticky}轮</span>` : ""}
                              ${e.cooldown ? `<span class="tag">CD ${e.cooldown}轮</span>` : ""}
                              ${
                                e.selective && (e.secondary_keys || []).length
                                  ? `<span class="tag accent">${esc(e.selective_logic || "AND_ANY")}: ${esc(e.secondary_keys.join(", "))}</span>`
                                  : ""
                              }
                            </div>
                            <div style="display:flex;align-items:center;gap:8px;">
                              <label style="font-size:12px;display:flex;align-items:center;gap:5px;cursor:pointer;">
                                <input type="checkbox" ${en ? "checked" : ""} onchange="window.LoreManagerUI.toggleSingleEntry('${escAttr(b.id)}','${escAttr(e.uid)}',this.checked)" /> 启用
                              </label>
                              <button class="btn sm" title="编辑此词条（标题/关键词/状态条件/正文/常驻/Sticky/CD）" onclick="window.LoreManagerUI.openEntryModal('${escAttr(b.id)}','${escAttr(e.uid)}')">✏️ 编辑</button>
                              <button class="btn sm danger" title="删除此词条" onclick="window.LoreManagerUI.deleteEntry('${escAttr(b.id)}','${escAttr(e.uid)}','${escAttr(e.comment || e.uid)}')">🗑️</button>
                            </div>
                          </div>
                          <div class="agy-lm-entry-keys">关键词：${keysStr}</div>
                          <div class="agy-lm-entry-content ${isLong && !isOpen ? "clamped" : ""}">${esc(rawContent)}</div>
                          ${isLong ? `<button class="agy-lm-expand-btn" onclick="window.LoreManagerUI.toggleEntryExpand('${escAttr(entryKey)}')">${isOpen ? "▲ 收起正文" : `▼ 展开全文（${charLen}字）`}</button>` : ""}
                        </div>
                      `;
                    })
                    .join("")
                : `<div style="font-size:12.5px;color:var(--text-muted,#9aa4b5);padding:8px 0;">（当前无词条）</div>`
            }
          </div>
        `
        : "";

      htmlParts.push(`
        <div class="agy-lm-book ${isExpanded ? "expanded" : ""}" data-book-id="${escAttr(b.id)}">
          <div class="agy-lm-book-header" onclick="window.LoreManagerUI.toggleExpand('${escAttr(b.id)}')">
            <div class="agy-lm-book-title">
              <span class="agy-lm-caret">▶</span>
              <span>📚 ${esc(b.name || b.id)}</span>
              <span class="agy-lm-badge ${enabledCount > 0 ? "ok" : ""}">${esc(countLabel)}</span>
              ${b.mounted_in_session ? `<span class="agy-lm-badge accent">本局已挂载</span>` : ""}
              ${terms.length ? `<span class="agy-lm-badge warn">命中 ${filtered.length} 条</span>` : ""}
            </div>
            <div class="agy-lm-book-actions" onclick="event.stopPropagation()">
              <button class="btn sm primary" title="向此世界书新增一条词条" onclick="window.LoreManagerUI.openEntryModal('${escAttr(b.id)}', null)">＋ 词条</button>
              <button class="btn sm" title="重命名此世界书" onclick="window.LoreManagerUI.renameBook('${escAttr(b.id)}', '${escAttr(b.name || b.id)}')">✏️ 改名</button>
              <button class="btn sm" title="一键全部启用" onclick="window.LoreManagerUI.batchToggle('${escAttr(b.id)}', true)">✅ 全启用</button>
              <button class="btn sm" title="一键全部禁用" onclick="window.LoreManagerUI.batchToggle('${escAttr(b.id)}', false)">⛔ 全禁用</button>
              <button class="btn sm danger" title="删除整本世界书" onclick="window.LoreManagerUI.deleteBook('${escAttr(b.id)}', '${escAttr(b.name || b.id)}')">🗑️</button>
            </div>
          </div>
          ${entriesHtml}
        </div>
      `);
    }

    if (!htmlParts.length) {
      return `<div class="panel-box" style="text-align:center;color:var(--text-muted,#9aa4b5);padding:20px;">未找到与「${esc(q)}」匹配的词条。</div>`;
    }
    return htmlParts.join("");
  }

  function render() {
    if (!state.container) return;
    injectStyles();
    const ov = state.overview || buildFallbackOverviewFromData();
    const books = ov.lorebooks || [];
    const totalEntries = books.reduce((acc, b) => acc + (b.total_entries || (b.entries || []).length), 0);
    const totalEnabled = books.reduce((acc, b) => acc + (b.enabled_entries || 0), 0);

    state.container.innerHTML = `
      <div class="agy-lm-root">
        <div class="agy-lm-toolbar">
          <input
            id="agyLoreSearchInput"
            class="agy-lm-search"
            type="search"
            value="${escAttr(state.searchQuery)}"
            placeholder="🔍 即时检索词条标题 / 关键词 / 正文内容（空格分隔多关键词）..."
          />
          <span class="agy-lm-badge accent">共 ${books.length} 本 · ${totalEnabled}/${totalEntries} 已启用</span>
          <select class="btn sm" style="padding:4px 8px;" onchange="window.LoreManagerUI.setFilterMode(this.value)" title="筛选词条类型">
            <option value="all" ${state.filterMode === "all" ? "selected" : ""}>全部词条</option>
            <option value="constant" ${state.filterMode === "constant" ? "selected" : ""}>仅看常驻 Constant</option>
            <option value="long" ${state.filterMode === "long" ? "selected" : ""}>仅看超长 (&ge;1500字)</option>
            <option value="enabled" ${state.filterMode === "enabled" ? "selected" : ""}>仅看已启用</option>
          </select>
          <button class="btn sm ${state.sortByChars ? "primary" : ""}" onclick="window.LoreManagerUI.toggleSortByChars()" title="按字符数降序排序，快速揪出 Token 刺客">📏 字数排序</button>
          <button class="btn sm primary" onclick="window.LoreManagerUI.openCreateBookModal()">＋ 新建世界书</button>
          <button class="btn sm" onclick="window.LoreManagerUI.collapseAll()">全部折叠</button>
          <button class="btn sm" onclick="window.LoreManagerUI.refresh()">🔄 刷新检测</button>
        </div>
        ${renderConflictsBanner(ov.conflicts)}
        ${renderEmbeddedCardsSection(ov.embedded_cards)}
        <div class="agy-lm-books" style="display:flex;flex-direction:column;gap:10px;">
          ${renderBooksList(books)}
        </div>
      </div>
    `;

    const input = state.container.querySelector("#agyLoreSearchInput");
    if (input) {
      input.addEventListener("input", (ev) => {
        state.searchQuery = ev.target.value || "";
        const listEl = state.container.querySelector(".agy-lm-books");
        if (listEl) {
          listEl.innerHTML = renderBooksList((state.overview || buildFallbackOverviewFromData()).lorebooks || []);
        }
      });
    }
  }

  async function refresh() {
    state.loading = true;
    try {
      const ov = await apiCall("/api/lorebook/manager/overview");
      state.overview = ov;
    } catch (_err) {
      state.overview = buildFallbackOverviewFromData();
    } finally {
      state.loading = false;
    }
    render();
    return state.overview;
  }

  async function mount(containerEl, options) {
    state.container = typeof containerEl === "string" ? document.querySelector(containerEl) : containerEl;
    state.options = options || {};
    if (!state.container) return;
    injectStyles();
    await refresh();
  }

  function toggleExpand(bookId) {
    if (state.expandedBooks.has(bookId)) {
      state.expandedBooks.delete(bookId);
    } else {
      state.expandedBooks.add(bookId);
    }
    render();
  }

  function collapseAll() {
    state.expandedBooks.clear();
    state.showEmbeddedSection = false;
    state.showConflictsDetail = false;
    state.searchQuery = "";
    render();
  }

  function toggleEmbeddedSection() {
    state.showEmbeddedSection = !state.showEmbeddedSection;
    render();
  }

  function setSearchQuery(q) {
    state.searchQuery = String(q || "");
    render();
  }

  function toggleConflictsDetail() {
    state.showConflictsDetail = !state.showConflictsDetail;
    render();
  }

  async function batchToggle(bookId, enabled) {
    try {
      const res = await apiCall("/api/lorebook/batch_toggle", { book_id: bookId, enabled: Boolean(enabled) });
      notify(`${enabled ? "已一键启用" : "已一键禁用"}：${res.count_label || ""}`);
      if (typeof state.options.onMutated === "function") await state.options.onMutated();
      else if (typeof global.loadState === "function") await global.loadState();
      await refresh();
    } catch (err) {
      notify(`批量切换失败：${err.message}`, true);
    }
  }

  async function toggleSingleEntry(bookId, uid, enabled) {
    try {
      await apiCall("/api/lorebook/toggle", { book_id: bookId, uid, enabled: Boolean(enabled) });
      if (typeof state.options.onMutated === "function") await state.options.onMutated();
      await refresh();
    } catch (err) {
      notify(`切换词条失败：${err.message}`, true);
    }
  }

  async function deleteEntry(bookId, uid, comment) {
    if (typeof global.deleteLoreEntryItem === "function") {
      await global.deleteLoreEntryItem(bookId, uid, comment);
      await refresh();
      return;
    }
    if (!global.confirm(`确定删除词条「${comment}」？`)) return;
    try {
      await apiCall("/api/lorebook/delete_entry", { book_id: bookId, uid });
      await refresh();
    } catch (err) {
      notify(`删除词条失败：${err.message}`, true);
    }
  }

  async function deleteBook(bookId, bookName) {
    if (typeof global.deleteLorebookItem === "function") {
      await global.deleteLorebookItem(bookId, bookName);
      await refresh();
      return;
    }
    if (!global.confirm(`确定删除整本世界书「${bookName}」？`)) return;
    try {
      await apiCall("/api/lorebook/delete", { book_id: bookId });
      await refresh();
    } catch (err) {
      notify(`删除世界书失败：${err.message}`, true);
    }
  }

  function closeExtractModal() {
    const old = document.getElementById(MODAL_ID);
    if (old) old.remove();
  }

  function openExtractModal(charId) {
    injectStyles();
    closeExtractModal();
    const ov = state.overview || buildFallbackOverviewFromData();
    const cardInfo = (ov.embedded_cards || []).find((x) => x.char_id === charId) || {
      char_id: charId,
      char_name: charId,
      book_name: `${charId} 世界书`,
      total_entries: 0,
    };

    const backdrop = document.createElement("div");
    backdrop.id = MODAL_ID;
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" onclick="event.stopPropagation()">
        <h3>📦 提取角色卡内嵌世界书</h3>
        <div style="font-size:12.5px;color:var(--text-muted,#aeb7c6);margin-bottom:12px;">
          将角色卡「<strong>${esc(cardInfo.char_name)}</strong>」内嵌的 ${cardInfo.total_entries || ""} 条词条提取为独立世界书 JSON，并自动挂载到角色与当前剧场存档。
        </div>
        <div class="agy-lm-modal-field">
          <label for="agyExtractBookName">独立世界书名称</label>
          <input id="agyExtractBookName" type="text" value="${escAttr(cardInfo.book_name || `${cardInfo.char_name} 世界书`)}" />
        </div>
        <label class="agy-lm-modal-check">
          <input id="agyExtractDisableEmbedded" type="checkbox" checked />
          <span>
            <strong>提取后自动禁用角色卡内嵌副本（默认推荐）</strong><br/>
            <span style="color:var(--text-muted,#aeb7c6);font-size:11.5px;">防止独立世界书与角色卡内嵌副本同时触发导致双倍 Token 重复注入。</span>
          </span>
        </label>
        <label style="display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:8px;">
          <input id="agyExtractClearEmbedded" type="checkbox" />
          <span>彻底清空角色卡内嵌副本（不可逆；不勾选则仅禁用保留备份）</span>
        </label>
        <label style="display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text-muted,#aeb7c6);">
          <input id="agyExtractMountSession" type="checkbox" checked />
          <span>提取后自动挂载到当前激活存档</span>
        </label>
        <div class="agy-lm-modal-footer">
          <button class="btn sm" id="agyExtractCancelBtn">取消</button>
          <button class="btn sm primary" id="agyExtractConfirmBtn">立即提取并挂载</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeExtractModal);
    document.body.appendChild(backdrop);

    document.getElementById("agyExtractCancelBtn").addEventListener("click", closeExtractModal);
    document.getElementById("agyExtractConfirmBtn").addEventListener("click", async () => {
      const btn = document.getElementById("agyExtractConfirmBtn");
      btn.disabled = true;
      btn.textContent = "提取中...";
      try {
        const res = await apiCall("/api/lorebook/extract_embedded", {
          char_id: charId,
          new_book_name: document.getElementById("agyExtractBookName").value.trim(),
          disable_embedded: document.getElementById("agyExtractDisableEmbedded").checked,
          clear_embedded: document.getElementById("agyExtractClearEmbedded").checked,
          mount_to_session: document.getElementById("agyExtractMountSession").checked,
        });
        closeExtractModal();
        notify(`已提取独立世界书「${res.book_name}」（${res.entries_count} 条），内嵌副本已${res.embedded_action === "cleared" ? "清空" : res.embedded_action === "disabled" ? "禁用" : "保留"}`);
        if (typeof state.options.onMutated === "function") await state.options.onMutated();
        else if (typeof global.loadState === "function") await global.loadState();
        await refresh();
      } catch (err) {
        notify(`提取失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = "立即提取并挂载";
      }
    });
  }


  const ENTRY_MODAL_ID = "agyLoreEntryModal";
  const BOOK_MODAL_ID = "agyLoreCreateBookModal";

  function closeEntryModal() {
    const el = document.getElementById(ENTRY_MODAL_ID);
    if (el) el.remove();
  }

  function closeCreateBookModal() {
    const el = document.getElementById(BOOK_MODAL_ID);
    if (el) el.remove();
  }

  function _findBookAndEntry(bookId, uid) {
    const ov = state.overview || buildFallbackOverviewFromData();
    const book = (ov.lorebooks || []).find((b) => String(b.id) === String(bookId));
    if (!book) return { book: null, entry: null };
    if (!uid) return { book, entry: null };
    const entry = (book.entries || []).find((e) => String(e.uid) === String(uid)) || null;
    return { book, entry };
  }

  function _splitKeysInput(raw) {
    return String(raw || "")
      .replace(/[，；;]/g, ",")
      .split(/[,\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function openCreateBookModal() {
    closeCreateBookModal();
    injectStyles();
    const backdrop = document.createElement("div");
    backdrop.id = BOOK_MODAL_ID;
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" onclick="event.stopPropagation()">
        <h3>📚 新建独立世界书</h3>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">世界书名称</label>
          <input id="agyNewBookName" type="text" placeholder="例如：泰拉阵营设定集 / 校园日常规则" style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">简介（可选）</label>
          <input id="agyNewBookDesc" type="text" placeholder="简单备注这本世界书的用途..." style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;margin-bottom:10px;cursor:pointer;">
          <input id="agyNewBookMount" type="checkbox" checked />
          <span>创建后自动挂载到当前激活存档</span>
        </label>
        <div class="agy-lm-modal-footer">
          <button class="btn sm" id="agyNewBookCancelBtn">取消</button>
          <button class="btn sm primary" id="agyNewBookSaveBtn">立即创建</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeCreateBookModal);
    document.body.appendChild(backdrop);

    document.getElementById("agyNewBookCancelBtn").addEventListener("click", closeCreateBookModal);
    document.getElementById("agyNewBookSaveBtn").addEventListener("click", async () => {
      const name = document.getElementById("agyNewBookName").value.trim();
      const description = document.getElementById("agyNewBookDesc").value.trim();
      const mountToSession = document.getElementById("agyNewBookMount").checked;
      if (!name) {
        notify("请先填写世界书名称", true);
        return;
      }
      const btn = document.getElementById("agyNewBookSaveBtn");
      btn.disabled = true;
      btn.textContent = "创建中...";
      try {
        const res = await apiCall("/api/lorebook/create", {
          name,
          description,
          mount_to_session: mountToSession,
        });
        closeCreateBookModal();
        if (res && res.book_id) state.expandedBooks.add(res.book_id);
        notify(`已创建世界书「${name}」`);
        if (typeof state.options.onMutated === "function") await state.options.onMutated();
        else if (typeof global.loadState === "function") await global.loadState();
        await refresh();
      } catch (err) {
        notify(`创建失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = "立即创建";
      }
    });
  }

  async function renameBook(bookId, currentName) {
    const next = global.prompt("请输入新的世界书名称：", currentName || bookId);
    if (next == null) return;
    const trimmed = next.trim();
    if (!trimmed || trimmed === currentName) return;
    try {
      await apiCall("/api/lorebook/rename", { book_id: bookId, name: trimmed });
      notify(`世界书已重命名为「${trimmed}」`);
      if (typeof state.options.onMutated === "function") await state.options.onMutated();
      else if (typeof global.loadState === "function") await global.loadState();
      await refresh();
    } catch (err) {
      notify(`重命名失败：${err.message}`, true);
    }
  }

  function openEntryModal(bookId, uid) {
    closeEntryModal();
    injectStyles();
    const { book, entry } = _findBookAndEntry(bookId, uid);
    if (!book) {
      notify("未找到对应世界书，请刷新后重试", true);
      return;
    }
    const isEdit = Boolean(entry);
    const curComment = isEdit ? (entry.comment || "") : "";
    const curKeys = isEdit ? (entry.keys || []).join(", ") : "";
    const curSecKeys = isEdit ? (entry.secondary_keys || []).join(", ") : "";
    const curLogic = isEdit ? (entry.selective_logic || "AND_ANY") : "AND_ANY";
    const curConstant = isEdit ? Boolean(entry.constant) : false;
    const curEnabled = isEdit ? entry.enabled !== false : true;
    const curOrder = isEdit ? (entry.order ?? 100) : 100;
    const curSticky = isEdit ? (entry.sticky ?? 0) : 0;
    const curCooldown = isEdit ? (entry.cooldown ?? 0) : 0;
    const curStateCond = isEdit ? (entry.state_condition || "") : "";
    const curContent = isEdit ? (entry.content || "") : "";

    const backdrop = document.createElement("div");
    backdrop.id = ENTRY_MODAL_ID;
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" style="max-width:640px;max-height:88vh;overflow-y:auto;" onclick="event.stopPropagation()">
        <h3>${isEdit ? "✏️ 编辑世界书词条" : "＋ 新增世界书词条"} <span style="font-size:12px;font-weight:normal;color:var(--text-muted,#aeb7c6);">（${esc(book.name || book.id)}）</span></h3>
        <div style="display:grid;grid-template-columns:1fr 120px;gap:10px;margin-bottom:10px;">
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">词条标题 / 备注</label>
            <input id="agyLeComment" type="text" value="${escAttr(curComment)}" placeholder="例如：罗德岛医疗部设定" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">优先级 Order</label>
            <input id="agyLeOrder" type="number" min="0" max="10000" value="${escAttr(curOrder)}" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">触发主关键词（逗号或换行分隔；常驻词条可留空）</label>
          <input id="agyLeKeys" type="text" value="${escAttr(curKeys)}" placeholder="例如：罗德岛, 医疗部, 凯尔希" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="display:grid;grid-template-columns:1fr 150px;gap:10px;margin-bottom:10px;">
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">次关键词（可选，用于精确门控）</label>
            <input id="agyLeSecKeys" type="text" value="${escAttr(curSecKeys)}" placeholder="留空表示不启用次关键词" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">次关键词逻辑</label>
            <select id="agyLeLogic" style="width:100%;padding:7px 8px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;">
              <option value="AND_ANY" ${curLogic === "AND_ANY" ? "selected" : ""}>AND_ANY（任一命中）</option>
              <option value="AND_ALL" ${curLogic === "AND_ALL" ? "selected" : ""}>AND_ALL（全部命中）</option>
              <option value="NOT_ANY" ${curLogic === "NOT_ANY" ? "selected" : ""}>NOT_ANY（任一排除）</option>
              <option value="NOT_ALL" ${curLogic === "NOT_ALL" ? "selected" : ""}>NOT_ALL（全中排除）</option>
            </select>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:8px;align-items:center;margin-bottom:10px;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyLeEnabled" type="checkbox" ${curEnabled ? "checked" : ""} /> 启用
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyLeConstant" type="checkbox" ${curConstant ? "checked" : ""} /> 常驻 Constant
          </label>
          <div>
            <label style="display:block;font-size:11px;color:var(--text-muted,#aeb7c6);">Sticky 持续轮数</label>
            <input id="agyLeSticky" type="number" min="0" max="99" value="${escAttr(curSticky)}" style="width:100%;padding:5px 8px;border-radius:6px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
          <div>
            <label style="display:block;font-size:11px;color:var(--text-muted,#aeb7c6);">CD 冷却轮数</label>
            <input id="agyLeCooldown" type="number" min="0" max="99" value="${escAttr(curCooldown)}" style="width:100%;padding:5px 8px;border-radius:6px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">⚡ 状态条件门控（可选 · 零 JS 安全条件，如 <code>location contains 妖怪之山 &amp;&amp; affection.阿求 &gt;= 10</code>）</label>
          <input id="agyLeStateCond" type="text" value="${escAttr(curStateCond)}" placeholder="留空表示不限制；支持 ==, !=, >=, <=, >, <, contains / 包含, && 组合" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">词条设定正文</label>
          <textarea id="agyLeContent" rows="7" placeholder="输入触发时注入给模型的世界观、人物关系或规则设定..." style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;resize:vertical;line-height:1.55;">${esc(curContent)}</textarea>
        </div>
        <div class="agy-lm-modal-footer">
          <button class="btn sm" id="agyLeCancelBtn">取消</button>
          <button class="btn sm primary" id="agyLeSaveBtn">${isEdit ? "保存修改" : "添加词条"}</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeEntryModal);
    document.body.appendChild(backdrop);

    document.getElementById("agyLeCancelBtn").addEventListener("click", closeEntryModal);
    document.getElementById("agyLeSaveBtn").addEventListener("click", async () => {
      const comment = document.getElementById("agyLeComment").value.trim() || "未命名词条";
      const keys = _splitKeysInput(document.getElementById("agyLeKeys").value);
      const secondary_keys = _splitKeysInput(document.getElementById("agyLeSecKeys").value);
      const selective_logic = document.getElementById("agyLeLogic").value || "AND_ANY";
      const enabled = document.getElementById("agyLeEnabled").checked;
      const constant = document.getElementById("agyLeConstant").checked;
      const order = parseInt(document.getElementById("agyLeOrder").value, 10) || 100;
      const sticky = Math.max(0, parseInt(document.getElementById("agyLeSticky").value, 10) || 0);
      const cooldown = Math.max(0, parseInt(document.getElementById("agyLeCooldown").value, 10) || 0);
      const state_condition = (document.getElementById("agyLeStateCond")?.value || "").trim();
      const content = document.getElementById("agyLeContent").value;

      const btn = document.getElementById("agyLeSaveBtn");
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        if (isEdit) {
          await apiCall("/api/lorebook/update_entry", {
            book_id: bookId,
            uid: entry.uid,
            comment,
            keys,
            secondary_keys,
            selective: secondary_keys.length > 0,
            selective_logic,
            enabled,
            constant,
            order,
            sticky,
            cooldown,
            state_condition,
            content,
          });
          notify(`已保存词条「${comment}」`);
        } else {
          await apiCall("/api/lorebook/add_entry", {
            book_id: bookId,
            comment,
            keys,
            secondary_keys,
            selective_logic,
            constant,
            order,
            sticky,
            cooldown,
            state_condition,
            content,
          });
          state.expandedBooks.add(bookId);
          notify(`已添加词条「${comment}」`);
        }
        closeEntryModal();
        if (typeof state.options.onMutated === "function") await state.options.onMutated();
        else if (typeof global.loadState === "function") await global.loadState();
        await refresh();
      } catch (err) {
        notify(`保存失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = isEdit ? "保存修改" : "添加词条";
      }
    });
  }


  function toggleEntryExpand(entryKey) {
    if (state.expandedEntries.has(entryKey)) state.expandedEntries.delete(entryKey);
    else state.expandedEntries.add(entryKey);
    render();
  }

  function setFilterMode(mode) {
    state.filterMode = mode || "all";
    render();
  }

  function toggleSortByChars() {
    state.sortByChars = !state.sortByChars;
    render();
  }

  global.LoreManagerUI = {
    mount,
    refresh,
    toggleExpand,
    collapseAll,
    setSearchQuery,
    toggleConflictsDetail,
    toggleEmbeddedSection,
    batchToggle,
    toggleSingleEntry,
    deleteEntry,
    deleteBook,
    openExtractModal,
    closeExtractModal,
    renderConflictsBanner,
    renderEmbeddedCardsSection,
    openCreateBookModal,
    closeCreateBookModal,
    renameBook,
    openEntryModal,
    closeEntryModal,
    toggleEntryExpand,
    setFilterMode,
    toggleSortByChars,
  };
})(window);
