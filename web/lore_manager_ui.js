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
    expandedEmbeddedCards: new Set(),
    expandedEntries: new Set(),
    filterMode: "all", // all | constant | long | enabled
    sortByChars: false,
    searchQuery: "",
    showConflictsDetail: false,
    showEmbeddedSection: false, // Default-collapsed so embedded character_book list never hogs the screen
    loading: false,
    delegatedRoot: null,
    wl: {
      expanded: true,
      activeTab: "entries", // entries | memoirs | snapshots
      stateData: null,
      loadedKey: "",
      loading: false,
      proposing: false,
      error: "",
      selectedSnapshot: "",
      expandedEntries: new Set(),
      expandedMemoirs: new Set(),
    },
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
      .agy-lm-expand-btn.is-hidden { display: none; }
      .lm-adv-details {
        margin-bottom: 10px;
        border: 1px solid var(--border);
        border-radius: 10px;
        background: var(--bg-card);
        padding: 8px 11px;
      }
      .lm-adv-details > summary {
        cursor: pointer;
        font-size: 12.5px;
        font-weight: 600;
        color: var(--text-strong);
        user-select: none;
        list-style: none;
      }
      .lm-adv-details > summary::-webkit-details-marker { display: none; }
      .lm-adv-body { margin-top: 10px; display: flex; flex-direction: column; gap: 8px; }
      .agy-lm-embedded-entries {
        margin-top: 8px;
        display: flex;
        flex-direction: column;
        gap: 8px;
        padding-top: 8px;
        border-top: 1px dashed var(--border);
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

      /* Worldline Overlay, Memoirs & Snapshots */
      .agy-wl-box {
        border-radius: 14px;
        border: 1px solid var(--border-strong);
        background: var(--bg-elev);
        overflow: hidden;
      }
      .agy-wl-head {
        display: flex; align-items: center; justify-content: space-between;
        flex-wrap: wrap; gap: 10px; padding: 12px 14px; cursor: pointer;
        user-select: none; background: var(--accent-soft);
      }
      .agy-wl-head:hover { filter: brightness(1.04); }
      .agy-wl-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 14px; font-weight: 700; color: var(--text-strong); }
      .agy-wl-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
      .agy-wl-body { border-top: 1px solid var(--border); padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
      .agy-wl-tabs { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
      .agy-wl-tab {
        padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 600;
        border: 1px solid var(--border); background: var(--bg-card); color: var(--text-muted);
        cursor: pointer; transition: all 0.15s ease;
      }
      .agy-wl-tab:hover { color: var(--text-strong); border-color: var(--border-strong); }
      .agy-wl-tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
      .agy-wl-pending-tip {
        display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;
        padding: 8px 11px; border-radius: 10px; font-size: 12px;
        background: var(--badge-gold-bg); border: 1px solid var(--badge-gold-bd); color: var(--badge-gold-fg);
      }
      .agy-wl-list { display: flex; flex-direction: column; gap: 8px; }
      .agy-wl-card {
        padding: 10px 12px; border-radius: 10px;
        border: 1px solid var(--border); background: var(--bg-card);
      }
      .agy-wl-card.disabled { opacity: 0.55; }
      .agy-wl-card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 5px; }
      .agy-wl-snap-bar {
        display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
        padding: 10px 12px; border-radius: 10px;
        background: var(--bg-card); border: 1px solid var(--border);
      }
      .agy-wl-snap-select {
        flex: 1; min-width: 220px; padding: 6px 10px; border-radius: 9px;
        border: 1px solid var(--border); background: var(--bg-input, var(--bg-sub));
        color: var(--text); font-size: 12.5px;
      }
      .agy-wl-empty {
        text-align: center; padding: 18px 12px; font-size: 12.5px;
        color: var(--text-muted); border-radius: 10px; background: var(--bg-sub);
        border: 1px dashed var(--border);
      }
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

  function _normalizeEmbeddedEntries(ec) {
    if (Array.isArray(ec.entries)) return ec.entries;
    const data = global.DATA || {};
    const c = (data.characters || []).find((x) => x && String(x.id) === String(ec.char_id));
    if (c && c.character_book && Array.isArray(c.character_book.entries)) {
      return c.character_book.entries;
    }
    return [];
  }

  function renderEntryCardHtml(bookId, e) {
    const en = e.enabled !== false;
    const keysStr = (e.keys || []).length ? esc(e.keys.join(" · ")) : "（无，常驻触发）";
    const rawContent = String(e.content || "");
    const charLen = rawContent.length;
    const entryKey = `${bookId}::${e.uid}`;
    const isOpen = state.expandedEntries.has(entryKey);
    const sizeClass = charLen >= 3000 ? "danger" : charLen >= 1500 ? "warn" : "";
    const sizeLabel = (e.constant && charLen >= 1500) ? `🔴 常驻超长 ${charLen}字` : `${charLen}字`;
    return `
      <div class="agy-lm-entry ${en ? "" : "disabled"}" data-book-id="${escAttr(bookId)}" data-uid="${escAttr(e.uid)}">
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
              <input type="checkbox" data-lm-change="toggle-entry" data-book-id="${escAttr(bookId)}" data-uid="${escAttr(e.uid)}" ${en ? "checked" : ""} /> 启用
            </label>
            <button type="button" class="btn sm" data-lm-action="edit-entry" data-book-id="${escAttr(bookId)}" data-uid="${escAttr(e.uid)}" title="编辑此词条">✏️ 编辑</button>
            <button type="button" class="btn sm danger" data-lm-action="delete-entry" data-book-id="${escAttr(bookId)}" data-uid="${escAttr(e.uid)}" data-label="${escAttr(e.comment || e.uid)}" title="删除此词条">🗑️</button>
          </div>
        </div>
        <div class="agy-lm-entry-keys">关键词：${keysStr}</div>
        <div class="agy-lm-entry-content ${isOpen ? "" : "clamped"}" data-entry-content="${escAttr(entryKey)}">${esc(rawContent)}</div>
        <button type="button" class="agy-lm-expand-btn ${isOpen ? "" : "is-hidden"}" data-lm-action="toggle-entry-expand" data-entry-key="${escAttr(entryKey)}">${isOpen ? "▲ 收起正文" : `▼ 展开全文（${charLen}字）`}</button>
      </div>
    `;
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
        <div class="agy-lm-conflict-head" data-lm-action="toggle-conflicts">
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
          支持直接展开查看/编辑内嵌词条正文，或一键拆出为独立世界书并禁用内嵌副本防双倍 Token 注入
        </div>
        ${embeddedCards
          .map((ec) => {
            const cardExpanded = state.expandedEmbeddedCards.has(ec.char_id);
            const embBookId = `embedded::${ec.char_id}`;
            const entries = _normalizeEmbeddedEntries(ec);
            const entriesHtml = cardExpanded
              ? `
                <div class="agy-lm-embedded-entries">
                  ${entries.length
                    ? entries.map((e) => renderEntryCardHtml(embBookId, e)).join("")
                    : `<div style="font-size:12px;color:var(--text-muted,#9aa4b5);">（暂无词条，可点击下方「＋ 词条」新增）</div>`}
                </div>
              `
              : "";
            return `
            <div class="agy-lm-embedded-row" style="flex-direction:column;align-items:stretch;">
              <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;cursor:pointer;" data-lm-action="toggle-embedded-card" data-char-id="${escAttr(ec.char_id)}">
                  <span style="font-size:11px;opacity:0.8;">${cardExpanded ? "▼" : "▶"}</span>
                  <strong>${esc(ec.char_name)}</strong>
                  <span class="agy-lm-badge accent">${esc(ec.book_name)}</span>
                  <span class="agy-lm-badge ${ec.has_active_entries ? "ok" : ""}">${esc(ec.count_label || `${ec.enabled_entries}/${ec.total_entries} 已启用`)}</span>
                  ${
                    ec.extracted_lorebook_id
                      ? `<span class="agy-lm-badge ok">已提取 → ${esc(ec.extracted_lorebook_id)}</span>`
                      : ""
                  }
                </div>
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <button type="button" class="btn sm" data-lm-action="toggle-embedded-card" data-char-id="${escAttr(ec.char_id)}">${cardExpanded ? "收起词条" : "📖 查看/编辑词条"}</button>
                  <button type="button" class="btn sm" data-lm-action="add-entry" data-book-id="${escAttr(embBookId)}">＋ 词条</button>
                  <button type="button" class="btn sm primary" data-lm-action="open-extract" data-char-id="${escAttr(ec.char_id)}">📦 提取为独立世界书</button>
                </div>
              </div>
              ${entriesHtml}
            </div>
          `;
          })
          .join("")}
      `
      : "";
    return `
      <div class="agy-lm-embedded-box">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;cursor:pointer;user-select:none;" data-lm-action="toggle-embedded-section">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:13.5px;">🧩 检测到角色卡内嵌世界书（${embeddedCards.length} 张 · 共 ${totalEntries} 条）</strong>
            <span class="agy-lm-badge ${activeCards ? "ok" : ""}">${activeCards}/${embeddedCards.length} 张启用中</span>
          </div>
          <span style="font-size:12px;color:var(--accent,#7c5cff);font-weight:600;">${expanded ? "收起 ▲" : "展开查看 / 编辑 / 拆出 ▼"}</span>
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
                ? filtered.map((e) => renderEntryCardHtml(b.id, e)).join("")
                : `<div style="font-size:12.5px;color:var(--text-muted,#9aa4b5);padding:8px 0;">（当前无词条）</div>`
            }
          </div>
        `
        : "";

      htmlParts.push(`
        <div class="agy-lm-book ${isExpanded ? "expanded" : ""}" data-book-id="${escAttr(b.id)}">
          <div class="agy-lm-book-header" data-lm-action="toggle-book" data-book-id="${escAttr(b.id)}">
            <div class="agy-lm-book-title">
              <span class="agy-lm-caret">▶</span>
              <span>📚 ${esc(b.name || b.id)}</span>
              <span class="agy-lm-badge ${enabledCount > 0 ? "ok" : ""}">${esc(countLabel)}</span>
              ${b.mounted_in_session ? `<span class="agy-lm-badge accent">本局已挂载</span>` : ""}
              ${terms.length ? `<span class="agy-lm-badge warn">命中 ${filtered.length} 条</span>` : ""}
            </div>
            <div class="agy-lm-book-actions">
              <button type="button" class="btn sm primary" data-lm-action="add-entry" data-book-id="${escAttr(b.id)}" title="向此世界书新增一条词条">＋ 词条</button>
              <button type="button" class="btn sm" data-lm-action="rename-book" data-book-id="${escAttr(b.id)}" data-label="${escAttr(b.name || b.id)}" title="重命名此世界书">✏️ 改名</button>
              <button type="button" class="btn sm" data-lm-action="batch-enable" data-book-id="${escAttr(b.id)}" title="一键全部启用">✅ 全启用</button>
              <button type="button" class="btn sm" data-lm-action="batch-disable" data-book-id="${escAttr(b.id)}" title="一键全部禁用">⛔ 全禁用</button>
              <button type="button" class="btn sm danger" data-lm-action="delete-book" data-book-id="${escAttr(b.id)}" data-label="${escAttr(b.name || b.id)}" title="删除整本世界书">🗑️</button>
            </div>
          </div>
          ${entriesHtml}
        </div>
      `);
    }

    if (!htmlParts.length) {
      return `<div class="panel-box" style="text-align:center;color:var(--text-muted,#9aa4b5);padding:20px;">未找到与「${esc(q)}」匹配的词条。</div>`;
    }

    // Smart + player-customizable grouping when >= 1 lorebook exists and AssetGroups is available
    if (global.AssetGroups && htmlParts.length >= 1) {
      if (global.DATA && global.DATA.asset_groups) {
        global.AssetGroups.syncFromData(global.DATA.asset_groups);
      }
      const linkMaps = global.AssetGroups.buildScenarioLinkMaps(global.DATA);
      const bucketMap = new Map();
      const mgrItems = [];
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
          filtered = filtered.slice().sort((a, bb) => String(bb.content || "").length - String(a.content || "").length);
        }
        if (terms.length && !filtered.length && !String(b.name || "").toLowerCase().includes(q.toLowerCase())) {
          continue;
        }
        let autoG;
        if (b.mounted_in_session) {
          autoG = { key: "mounted", label: "本局已挂载世界书", icon: "⭐", order: 0, priority: true };
        } else if (linkMaps.loreToWorld[b.id]) {
          autoG = linkMaps.loreToWorld[b.id];
        } else if (/^(dr_|wl_)/i.test(String(b.id || "")) || /直读|原著|蒸馏/.test(String(b.name || ""))) {
          autoG = { key: "direct_read", label: "小说直读 / 蒸馏世界书", icon: "📖", order: 18 };
        } else {
          autoG = { key: "general", label: "通用与自定义世界书", icon: "📚", order: 40 };
        }
        mgrItems.push({
          id: String(b.id || ""),
          label: String(b.name || b.id || ""),
          autoLabel: String(autoG.label || "自动分类"),
          autoIcon: String(autoG.icon || "📚"),
        });
        const g = global.AssetGroups.resolveItemGroup("lorebooks", b.id, autoG);
        if (!bucketMap.has(g.key)) {
          bucketMap.set(g.key, { ...g, cards: [] });
        }
        if (g.custom) bucketMap.get(g.key).custom = true;
        const isExpanded = terms.length > 0 ? true : state.expandedBooks.has(b.id);
        const enabledCount = allEntries.filter((e) => e && e.enabled !== false).length;
        const countLabel = `${enabledCount}/${allEntries.length} 已启用`;
        const entriesHtml = isExpanded
          ? `<div class="agy-lm-book-body">${filtered.length ? filtered.map((e) => renderEntryCardHtml(b.id, e)).join("") : `<div style="font-size:12.5px;color:var(--text-muted,#9aa4b5);padding:8px 0;">（当前无词条）</div>`}</div>`
          : "";
        bucketMap.get(g.key).cards.push(`
          <div class="agy-lm-book ${isExpanded ? "expanded" : ""}" data-book-id="${escAttr(b.id)}">
            <div class="agy-lm-book-header" data-lm-action="toggle-book" data-book-id="${escAttr(b.id)}">
              <div class="agy-lm-book-title">
                <span class="agy-lm-caret">▶</span>
                <span>📚 ${esc(b.name || b.id)}</span>
                <span class="agy-lm-badge ${enabledCount > 0 ? "ok" : ""}">${esc(countLabel)}</span>
                ${b.mounted_in_session ? `<span class="agy-lm-badge accent">本局已挂载</span>` : ""}
                ${terms.length ? `<span class="agy-lm-badge warn">命中 ${filtered.length} 条</span>` : ""}
              </div>
              <div class="agy-lm-book-actions">
                <button type="button" class="btn sm primary" data-lm-action="add-entry" data-book-id="${escAttr(b.id)}" title="向此世界书新增一条词条">＋ 词条</button>
                <button type="button" class="btn sm" data-lm-action="rename-book" data-book-id="${escAttr(b.id)}" data-label="${escAttr(b.name || b.id)}" title="重命名此世界书">✏️ 改名</button>
                <button type="button" class="btn sm" data-lm-action="batch-enable" data-book-id="${escAttr(b.id)}" title="一键全部启用">✅ 全启用</button>
                <button type="button" class="btn sm" data-lm-action="batch-disable" data-book-id="${escAttr(b.id)}" title="一键全部禁用">⛔ 全禁用</button>
                <button type="button" class="btn sm danger" data-lm-action="delete-book" data-book-id="${escAttr(b.id)}" data-label="${escAttr(b.name || b.id)}" title="删除整本世界书">🗑️</button>
              </div>
            </div>
            ${entriesHtml}
          </div>
        `);
      }
      const groups = Array.from(bucketMap.values()).sort((a, b) => {
        if (Boolean(a.custom) !== Boolean(b.custom)) return a.custom ? -1 : 1;
        if (a.custom && b.custom) return a.order - b.order;
        if (Boolean(a.priority) !== Boolean(b.priority)) return a.priority ? -1 : 1;
        if (a.order !== b.order) return a.order - b.order;
        return String(a.label).localeCompare(String(b.label), "zh-CN");
      });
      const activeFilter = global.AssetGroups.getFilter("lorebooks");
      const validFilter = activeFilter === "all" || groups.some((g) => g.key === activeFilter) ? activeFilter : "all";
      const visibleGroups = groups.filter((g) => validFilter === "all" || g.key === validFilter);
      const customCnt = (global.AssetGroups.getViewConfig("lorebooks").groups || []).length;
      const totalCnt = groups.reduce((acc, g) => acc + g.cards.length, 0);
      const pillsHtml = groups.length > 1
        ? `<button type="button" class="ag-pill ${validFilter === "all" ? "active" : ""}" onclick="AssetGroups.setFilter('lorebooks','all');if(window.LoreManagerUI&&window.LoreManagerUI.rerenderBooks)window.LoreManagerUI.rerenderBooks();">全部 <span class="ag-pill-cnt">${totalCnt}</span></button>` +
          groups.map((g) => `<button type="button" class="ag-pill ${validFilter === g.key ? "active" : ""}" onclick="AssetGroups.setFilter('lorebooks','${escAttr(g.key)}');if(window.LoreManagerUI&&window.LoreManagerUI.rerenderBooks)window.LoreManagerUI.rerenderBooks();">${esc(g.icon || "📚")} ${esc(g.label)} <span class="ag-pill-cnt">${g.cards.length}</span></button>`).join("")
        : "";
      global.__agyLoreMgrItems = mgrItems;
      const toolbarHtml = `
        <div class="ag-toolbar">
          <div class="ag-search-row" style="justify-content:space-between;">
            <div class="ag-pills" style="flex:1;">${pillsHtml}</div>
            <button type="button" class="ag-manage-btn" onclick="AssetGroups.openManager('lorebooks', { viewTitle: '世界书', items: window.__agyLoreMgrItems || [], onRerender: function(){ if(window.LoreManagerUI&&window.LoreManagerUI.rerenderBooks)window.LoreManagerUI.rerenderBooks(); } })">🗂️ 自定义分类${customCnt ? ` <span class="ag-manage-cnt">${customCnt}</span>` : ""}</button>
          </div>
        </div>
      `;
      if (groups.length > 1 || (groups[0] && groups[0].custom)) {
        return toolbarHtml + `<div class="ag-groups">${visibleGroups.map((g, idx) => {
          const defCol = !terms.length && htmlParts.length >= 6 && !g.custom && !g.priority && idx > 0;
          const collapsed = terms.length ? false : global.AssetGroups.isGroupCollapsed("lorebooks", g.key, defCol);
          return `
            <section class="ag-group ${collapsed ? "is-collapsed" : "is-open"}" data-ag-group="${escAttr(g.key)}">
              <button type="button" class="ag-group-head" onclick="AssetGroups.toggleGroup('lorebooks','${escAttr(g.key)}',${defCol ? "true" : "false"});if(window.LoreManagerUI&&window.LoreManagerUI.rerenderBooks)window.LoreManagerUI.rerenderBooks();" aria-expanded="${collapsed ? "false" : "true"}">
                <span class="ag-caret">${collapsed ? "▶" : "▼"}</span>
                <span class="ag-group-icon">${esc(g.icon || "📚")}</span>
                <span class="ag-group-label">${esc(g.label)}</span>
                ${g.custom ? `<span class="ag-custom-badge">自定义</span>` : ""}
                <span class="ag-count">${g.cards.length}</span>
              </button>
              ${collapsed ? "" : `<div class="ag-group-body">${g.cards.join("")}</div>`}
            </section>
          `;
        }).join("")}</div>`;
      }
      return toolbarHtml + htmlParts.join("");
    }
    return htmlParts.join("");
  }

  function _getActiveSessionMeta() {
    const sess = global.DATA && global.DATA.active_session ? global.DATA.active_session : null;
    if (!sess || !sess.id) return null;
    return {
      session_id: String(sess.id),
      branch_id: String(sess.active_branch || "main"),
      title: String(sess.display_title || sess.character_name || sess.id),
      floor: Number(sess.current_floor != null ? sess.current_floor : (sess.floor || 0)),
      pendingCount: Array.isArray(sess.pending_worldline_diffs) ? sess.pending_worldline_diffs.length : 0,
    };
  }

  function _wlModeInfo(mode) {
    const m = String(mode || "override").toLowerCase();
    if (m === "suppress") return { label: "屏蔽", cls: "high", full: "屏蔽 suppress" };
    if (m === "append") return { label: "追加", cls: "accent", full: "追加 append" };
    if (m === "add") return { label: "新增", cls: "ok", full: "新增 add" };
    return { label: "覆写", cls: "warn", full: "覆写 override" };
  }

  function _formatWlTime(ts) {
    if (!ts) return "";
    const n = Number(ts);
    try {
      const d = Number.isFinite(n) && n > 1e9 ? new Date(n < 1e12 ? n * 1000 : n) : new Date(ts);
      if (!Number.isNaN(d.getTime())) return d.toLocaleString();
    } catch (_) {}
    return String(ts);
  }

  async function fetchWorldlineState() {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      state.wl.stateData = null;
      state.wl.loadedKey = "";
      state.wl.error = "";
      return null;
    }
    const key = `${meta.session_id}:${meta.branch_id}`;
    state.wl.loading = true;
    state.wl.error = "";
    try {
      const qs = `session_id=${encodeURIComponent(meta.session_id)}&branch_id=${encodeURIComponent(meta.branch_id)}`;
      const res = await apiCall(`/api/worldline/state?${qs}`);
      state.wl.stateData = res;
      state.wl.loadedKey = key;
      const snaps = Array.isArray(res && res.snapshots) ? res.snapshots : [];
      const snapNames = snaps.map((s) => String((s && (s.snapshot_name || s.name)) || "")).filter(Boolean);
      if (!snapNames.includes(state.wl.selectedSnapshot)) {
        state.wl.selectedSnapshot = snapNames[0] || "";
      }
      return res;
    } catch (err) {
      state.wl.error = err.message || "加载世界线状态失败";
      return null;
    } finally {
      state.wl.loading = false;
    }
  }

  async function _afterWorldlineMutation() {
    await fetchWorldlineState();
    if (typeof state.options.onMutated === "function") {
      await state.options.onMutated();
    } else if (typeof global.loadState === "function") {
      await global.loadState();
    }
    render();
  }

  function renderWorldlineSection() {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      return `
        <div id="agyWlSection" class="agy-wl-box">
          <div class="agy-wl-head" data-wl-action="toggle-section">
            <div class="agy-wl-title-row">
              <span>🌌 当前分支世界线覆写与人物回忆录</span>
              <span class="agy-lm-badge">未打开剧场存档</span>
            </div>
            <span style="font-size:12px;color:var(--text-muted);">前往「剧场大厅」或「角色卡库」开启存档后可用</span>
          </div>
        </div>
      `;
    }

    const wl = state.wl;
    const data = wl.stateData || {};
    const overlay = (data && data.overlay) || {};
    const entries = Array.isArray(overlay.entries) ? overlay.entries : [];
    const memoirs = Array.isArray(overlay.memoirs) ? overlay.memoirs : [];
    const snapshots = Array.isArray(data.snapshots) ? data.snapshots : [];
    const pendingDiffs = Array.isArray(data.pending_diffs) ? data.pending_diffs : [];
    const pendingN = pendingDiffs.length || meta.pendingCount;
    const expanded = Boolean(wl.expanded);

    let bodyHtml = "";
    if (expanded) {
      let tabBodyHtml = "";
      if (wl.error) {
        tabBodyHtml = `<div class="agy-wl-empty" style="color:var(--red);">加载世界线状态失败：${esc(wl.error)}</div>`;
      } else if (wl.activeTab === "entries") {
        tabBodyHtml = entries.length
          ? `<div class="agy-wl-list">
              ${entries.map((e) => {
                const uid = String(e.uid || "");
                const mi = _wlModeInfo(e.mode);
                const enabled = e.enabled !== false;
                const keys = Array.isArray(e.keys) ? e.keys : [];
                const keysStr = keys.length ? esc(keys.join(" · ")) : "（无关键词）";
                const content = String(e.content || "");
                const isOpen = wl.expandedEntries.has(uid);
                const longFlag = content.length > 220;
                const displayContent = (!longFlag || isOpen) ? content : `${content.slice(0, 220)}…`;
                return `
                  <div class="agy-wl-card ${enabled ? "" : "disabled"}" data-wl-uid="${escAttr(uid)}">
                    <div class="agy-wl-card-top">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                        <span class="agy-lm-badge ${mi.cls}">${esc(mi.label)}</span>
                        <strong>${esc(e.title || uid || "未命名覆写")}</strong>
                        ${e.category ? `<span class="agy-lm-chip">${esc(e.category)}</span>` : ""}
                        ${e.target_base_uid ? `<span class="agy-lm-chip" title="关联原著基础词条 UID">🎯 ${esc(e.target_base_uid)}</span>` : ""}
                        ${e.source_floor != null ? `<span class="agy-lm-chip">F${esc(e.source_floor)}</span>` : ""}
                      </div>
                      <div style="display:flex;align-items:center;gap:8px;">
                        <label style="font-size:12px;display:flex;align-items:center;gap:5px;cursor:pointer;">
                          <input type="checkbox" data-wl-change="toggle-entry" data-uid="${escAttr(uid)}" ${enabled ? "checked" : ""} /> 启用
                        </label>
                        <button type="button" class="btn sm" data-wl-action="edit-entry" data-uid="${escAttr(uid)}">✏️ 编辑</button>
                        <button type="button" class="btn sm danger" data-wl-action="delete-entry" data-uid="${escAttr(uid)}" data-label="${escAttr(e.title || uid)}">🗑️</button>
                      </div>
                    </div>
                    <div class="agy-lm-entry-keys">关键词：${keysStr}</div>
                    ${content ? `<div class="agy-lm-entry-content">${esc(displayContent)}</div>` : `<div style="font-size:12px;color:var(--text-muted);">（无覆写正文${String(e.mode || "").toLowerCase() === "suppress" ? " · 仅屏蔽原著词条" : ""}）</div>`}
                    ${longFlag ? `<button type="button" class="agy-lm-expand-btn" data-wl-action="toggle-wl-entry-expand" data-uid="${escAttr(uid)}">${isOpen ? "▲ 收起" : `▼ 展开全文（${content.length}字）`}</button>` : ""}
                  </div>
                `;
              }).join("")}
            </div>`
          : `<div class="agy-wl-empty">当前分支「${esc(meta.branch_id)}」暂无动态覆写条目。可点击上方「🔍 立即检测世界线冲突」或「➕ 新增覆写条目」。</div>`;
      } else if (wl.activeTab === "memoirs") {
        const memoirsHtml = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <span style="font-size:12px;color:var(--text-muted);">手动新建或编辑的回忆录会自动打上 <strong>🔒 防覆写锁</strong>，避免换幕沉淀时被 AI 覆盖；每次修改自动留存快照可回滚。</span>
        <button type="button" class="btn sm primary" data-wl-action="add-memoir">＋ 新增回忆录</button>
      </div>
    `;
        tabBodyHtml = memoirsHtml + (memoirs.length
          ? `<div class="agy-wl-list">
              ${memoirs.map((m, idx) => {
                const mId = String(m.uid || m.id || `${m.entity_name || "memoir"}_${idx}`);
                const entityName = String(m.entity_name || m.character_name || "未命名人物");
                const mTitle = String(m.title || "").trim();
                const keys = Array.isArray(m.keys) ? m.keys : [];
                const floorRange = Array.isArray(m.floor_range)
                  ? `F${m.floor_range[0]}-F${m.floor_range[1]}`
                  : String(m.floor_range || "");
                const content = String(m.content || "");
                const enabled = m.enabled !== false;
                const isLocked = Boolean(m.locked || m.user_edited);
                const isOpen = wl.expandedMemoirs.has(mId);
                const longFlag = content.length > 260;
                const displayContent = (!longFlag || isOpen) ? content : `${content.slice(0, 260)}…`;
                return `
                  <div class="agy-wl-card ${enabled ? "" : "disabled"}" data-wl-memoir-uid="${escAttr(mId)}">
                    <div class="agy-wl-card-top">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                        <span class="agy-lm-badge accent">📜 回忆录</span>
                        <strong>${esc(entityName)}${mTitle ? ` · ${esc(mTitle)}` : ""}</strong>
                        ${floorRange ? `<span class="agy-lm-chip">${esc(floorRange)}</span>` : ""}
                        ${isLocked ? `<span class="agy-lm-badge ok" title="已锁定，换幕自动沉淀不会覆盖此回忆录">🔒 防覆写</span>` : ""}
                      </div>
                      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                        <label style="font-size:12px;display:flex;align-items:center;gap:5px;cursor:pointer;">
                          <input type="checkbox" data-wl-change="toggle-memoir" data-uid="${escAttr(mId)}" ${enabled ? "checked" : ""} /> 启用
                        </label>
                        <button type="button" class="btn sm" data-wl-action="edit-memoir" data-uid="${escAttr(mId)}">✏️ 编辑</button>
                        <button type="button" class="btn sm danger" data-wl-action="delete-memoir" data-uid="${escAttr(mId)}" data-label="${escAttr(mTitle || entityName)}">🗑️</button>
                      </div>
                    </div>
                    ${keys.length ? `<div class="agy-lm-entry-keys">触发关键词：${esc(keys.join(" · "))}</div>` : ""}
                    <div class="agy-lm-entry-content">${esc(displayContent || "（暂无正文）")}</div>
                    ${longFlag ? `<button type="button" class="agy-lm-expand-btn" data-wl-action="toggle-memoir-expand" data-memoir-id="${escAttr(mId)}">${isOpen ? "▲ 收起" : `▼ 展开全文（${content.length}字）`}</button>` : ""}
                  </div>
                `;
              }).join("")}
            </div>`
          : `<div class="agy-wl-empty">当前分支「${esc(meta.branch_id)}」暂无人物回忆录。点击上方「＋ 新增回忆录」手动添加，或等待角色经历沉淀自动生成。</div>`);
      } else {
        const snapOptions = snapshots.map((s) => {
          const sName = String(s.snapshot_name || s.name || "");
          const sFloor = s.floor != null ? s.floor : (s.current_floor != null ? s.current_floor : "?");
          const sEntries = s.entry_count != null ? s.entry_count : (s.entries_count != null ? s.entries_count : 0);
          const sMemoirs = s.memoir_count != null ? s.memoir_count : (s.memoirs_count != null ? s.memoirs_count : 0);
          const sTime = _formatWlTime(s.timestamp || s.created_at || s.updated_at);
          return `<option value="${escAttr(sName)}" ${wl.selectedSnapshot === sName ? "selected" : ""}>${esc(sName)} · F${esc(sFloor)} · 覆写${sEntries} / 回忆${sMemoirs}${sTime ? ` · ${esc(sTime)}` : ""}</option>`;
        }).join("");
        tabBodyHtml = snapshots.length
          ? `
            <div class="agy-wl-snap-bar">
              <select class="agy-wl-snap-select" data-wl-change="select-snapshot">${snapOptions}</select>
              <button type="button" class="btn sm danger" data-wl-action="rollback-snapshot">⏪ 回滚到此快照</button>
            </div>
            <div class="agy-wl-list">
              ${snapshots.map((s) => {
                const sName = String(s.snapshot_name || s.name || "");
                const sFloor = s.floor != null ? s.floor : (s.current_floor != null ? s.current_floor : "?");
                const sEntries = s.entry_count != null ? s.entry_count : (s.entries_count != null ? s.entries_count : 0);
                const sMemoirs = s.memoir_count != null ? s.memoir_count : (s.memoirs_count != null ? s.memoirs_count : 0);
                const sTime = _formatWlTime(s.timestamp || s.created_at || s.updated_at);
                const selected = wl.selectedSnapshot === sName;
                return `
                  <div class="agy-wl-card" style="${selected ? "border-color:var(--accent);" : ""}">
                    <div class="agy-wl-card-top" style="margin-bottom:0;">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                        <span class="agy-lm-badge ${selected ? "accent" : ""}">📸 快照</span>
                        <strong>${esc(sName)}</strong>
                        <span class="agy-lm-chip">F${esc(sFloor)}</span>
                        <span class="agy-lm-chip">覆写 ${esc(sEntries)} · 回忆录 ${esc(sMemoirs)}</span>
                        ${sTime ? `<span style="font-size:11.5px;color:var(--text-muted);">${esc(sTime)}</span>` : ""}
                      </div>
                      <button type="button" class="btn sm" data-wl-action="rollback-snapshot-item" data-snapshot-name="${escAttr(sName)}">⏪ 回滚</button>
                    </div>
                  </div>
                `;
              }).join("")}
            </div>
          `
          : `<div class="agy-wl-empty">当前分支暂无历史快照。每次修改/采纳世界线或推进关键节点时会自动留存快照。</div>`;
      }

      bodyHtml = `
        <div class="agy-wl-body">
          ${pendingN > 0 ? `
            <div class="agy-wl-pending-tip">
              <span>⚡ 当前分支有 <strong>${pendingN}</strong> 条待审核的世界线变动建议，可在「剧场大厅」底部卡片逐条采纳或微调。</span>
              <button type="button" class="btn sm primary" data-wl-action="go-stage">🎭 前往剧场审核</button>
            </div>
          ` : ""}
          <div class="agy-wl-tabs">
            <button type="button" class="agy-wl-tab ${wl.activeTab === "entries" ? "active" : ""}" data-wl-action="switch-tab" data-wl-tab="entries">🧩 动态覆写条目 (${entries.length})</button>
            <button type="button" class="agy-wl-tab ${wl.activeTab === "memoirs" ? "active" : ""}" data-wl-action="switch-tab" data-wl-tab="memoirs">📜 人物回忆录 (${memoirs.length})</button>
            <button type="button" class="agy-wl-tab ${wl.activeTab === "snapshots" ? "active" : ""}" data-wl-action="switch-tab" data-wl-tab="snapshots">⏪ 历史快照回滚 (${snapshots.length})</button>
            ${overlay.updated_at ? `<span style="margin-left:auto;font-size:11px;color:var(--text-muted);">更新于 ${_formatWlTime(overlay.updated_at)}</span>` : ""}
          </div>
          ${tabBodyHtml}
        </div>
      `;
    }

    return `
      <div id="agyWlSection" class="agy-wl-box">
        <div class="agy-wl-head" data-wl-action="toggle-section">
          <div class="agy-wl-title-row">
            <span style="font-size:11px;opacity:0.8;">${expanded ? "▼" : "▶"}</span>
            <span>🌌 当前分支世界线覆写与人物回忆录</span>
            <span class="agy-lm-badge accent">${esc(meta.title)} · ${esc(meta.branch_id)} (F${esc(meta.floor)})</span>
            <span class="agy-lm-badge ${entries.length ? "ok" : ""}">覆写 ${entries.length}</span>
            <span class="agy-lm-badge ${memoirs.length ? "ok" : ""}">回忆录 ${memoirs.length}</span>
            ${pendingN > 0 ? `<span class="agy-lm-badge warn">待审 ${pendingN}</span>` : ""}
          </div>
          <div class="agy-wl-actions">
            <button type="button" class="btn sm primary" data-wl-action="propose" ${wl.proposing ? "disabled" : ""}>${wl.proposing ? "⏳ 检测中..." : "🔍 立即检测世界线冲突"}</button>
            <button type="button" class="btn sm" data-wl-action="add-entry">➕ 新增覆写条目</button>
            <button type="button" class="btn sm" data-wl-action="export">📤 导出世界线</button>
            <button type="button" class="btn sm" data-wl-action="import">📥 导入世界线</button>
            <input id="agyWlImportFileInput" type="file" accept=".json,application/json" data-wl-change="import-file" style="display:none;" />
          </div>
        </div>
        ${bodyHtml}
      </div>
    `;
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
        ${renderWorldlineSection()}
        <div class="agy-lm-toolbar">
          <input
            id="agyLoreSearchInput"
            class="agy-lm-search"
            type="search"
            value="${escAttr(state.searchQuery)}"
            placeholder="🔍 即时检索词条标题 / 关键词 / 正文内容（空格分隔多关键词）..."
          />
          <span class="agy-lm-badge accent">共 ${books.length} 本 · ${totalEnabled}/${totalEntries} 已启用</span>
          <select class="btn sm" style="padding:4px 8px;" data-lm-change="filter-mode" title="筛选词条类型">
            <option value="all" ${state.filterMode === "all" ? "selected" : ""}>全部词条</option>
            <option value="constant" ${state.filterMode === "constant" ? "selected" : ""}>仅看常驻 Constant</option>
            <option value="long" ${state.filterMode === "long" ? "selected" : ""}>仅看超长 (&ge;1500字)</option>
            <option value="enabled" ${state.filterMode === "enabled" ? "selected" : ""}>仅看已启用</option>
          </select>
          <button type="button" class="btn sm ${state.sortByChars ? "primary" : ""}" data-lm-action="toggle-sort" title="按字符数降序排序，快速揪出 Token 刺客">📏 字数排序</button>
          <button type="button" class="btn sm primary" data-lm-action="create-book">＋ 新建世界书</button>
          <button type="button" class="btn sm" data-lm-action="collapse-all">全部折叠</button>
          <button type="button" class="btn sm" data-lm-action="refresh">🔄 刷新检测</button>
        </div>
        ${renderConflictsBanner(ov.conflicts)}
        ${renderEmbeddedCardsSection(ov.embedded_cards)}
        <div class="agy-lm-books" style="display:flex;flex-direction:column;gap:10px;">
          ${renderBooksList(books)}
        </div>
      </div>
    `;

    bindDelegation();
    syncOverflowExpandButtons();

    const input = state.container.querySelector("#agyLoreSearchInput");
    if (input) {
      input.addEventListener("input", (ev) => {
        state.searchQuery = ev.target.value || "";
        const listEl = state.container.querySelector(".agy-lm-books");
        if (listEl) {
          listEl.innerHTML = renderBooksList((state.overview || buildFallbackOverviewFromData()).lorebooks || []);
          syncOverflowExpandButtons();
        }
      });
    }
  }

  function syncOverflowExpandButtons() {
    if (!state.container) return;
    const measure = () => {
      if (!state.container) return;
      state.container.querySelectorAll(".agy-lm-entry-content[data-entry-content]").forEach((el) => {
        const key = el.getAttribute("data-entry-content") || "";
        const btn = el.parentElement && el.parentElement.querySelector(".agy-lm-expand-btn");
        if (!btn) return;
        const isOpen = state.expandedEntries.has(key);
        const overflows = el.scrollHeight > el.clientHeight + 2;
        btn.classList.toggle("is-hidden", !isOpen && !overflows);
      });
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(measure);
    else setTimeout(measure, 0);
  }

  function bindDelegation() {
    if (!state.container || state.delegatedRoot === state.container) return;
    state.delegatedRoot = state.container;
    state.container.addEventListener("click", (ev) => {
      const wlTarget = ev.target && ev.target.closest ? ev.target.closest("[data-wl-action]") : null;
      if (wlTarget && state.container.contains(wlTarget)) {
        if (ev.target && ev.target.closest && ev.target.closest("input, select, label")) return;
        const wlAct = wlTarget.getAttribute("data-wl-action") || "";
        if (wlAct !== "toggle-section") ev.stopPropagation();
        switch (wlAct) {
          case "toggle-section":
            state.wl.expanded = !state.wl.expanded;
            render();
            break;
          case "switch-tab": {
            const tab = wlTarget.getAttribute("data-wl-tab") || "entries";
            state.wl.activeTab = tab;
            state.wl.expanded = true;
            render();
            break;
          }
          case "propose":
            proposeWorldlineDiffs();
            break;
          case "add-entry":
            openWorldlineEntryModal(null);
            break;
          case "edit-entry":
            openWorldlineEntryModal(wlTarget.getAttribute("data-uid") || "");
            break;
          case "delete-entry":
            deleteWorldlineEntry(
              wlTarget.getAttribute("data-uid") || "",
              wlTarget.getAttribute("data-label") || ""
            );
            break;
          case "add-memoir":
            openWorldlineMemoirModal(null);
            break;
          case "edit-memoir":
            openWorldlineMemoirModal(wlTarget.getAttribute("data-uid") || "");
            break;
          case "delete-memoir":
            deleteWorldlineMemoir(
              wlTarget.getAttribute("data-uid") || "",
              wlTarget.getAttribute("data-label") || ""
            );
            break;
          case "toggle-wl-entry-expand": {
            const uid = wlTarget.getAttribute("data-uid") || "";
            if (uid) {
              if (state.wl.expandedEntries.has(uid)) state.wl.expandedEntries.delete(uid);
              else state.wl.expandedEntries.add(uid);
              render();
            }
            break;
          }
          case "toggle-memoir-expand": {
            const mid = wlTarget.getAttribute("data-memoir-id") || "";
            if (mid) {
              if (state.wl.expandedMemoirs.has(mid)) state.wl.expandedMemoirs.delete(mid);
              else state.wl.expandedMemoirs.add(mid);
              render();
            }
            break;
          }
          case "export":
            exportWorldlineData();
            break;
          case "import": {
            const fi = state.container.querySelector("#agyWlImportFileInput");
            if (fi) {
              fi.value = "";
              fi.click();
            }
            break;
          }
          case "rollback-snapshot":
            rollbackWorldlineSnapshot(state.wl.selectedSnapshot);
            break;
          case "rollback-snapshot-item":
            rollbackWorldlineSnapshot(wlTarget.getAttribute("data-snapshot-name") || "");
            break;
          case "go-stage":
            if (typeof global.switchTab === "function") global.switchTab("stage");
            break;
          default:
            break;
        }
        return;
      }

      const target = ev.target && ev.target.closest ? ev.target.closest("[data-lm-action]") : null;
      if (!target || !state.container.contains(target)) return;
      if (ev.target && ev.target.closest && ev.target.closest("input, select, label")) return;
      const action = target.getAttribute("data-lm-action") || "";
      const bookId = target.getAttribute("data-book-id") || "";
      const uid = target.getAttribute("data-uid") || "";
      const charId = target.getAttribute("data-char-id") || "";
      const label = target.getAttribute("data-label") || "";
      const entryKey = target.getAttribute("data-entry-key") || "";
      if (action !== "toggle-book") ev.stopPropagation();
      switch (action) {
        case "toggle-conflicts": toggleConflictsDetail(); break;
        case "toggle-embedded-section": toggleEmbeddedSection(); break;
        case "toggle-embedded-card": toggleEmbeddedCard(charId); break;
        case "open-extract": openExtractModal(charId); break;
        case "toggle-book": toggleExpand(bookId); break;
        case "add-entry": openEntryModal(bookId, null); break;
        case "edit-entry": openEntryModal(bookId, uid); break;
        case "delete-entry": deleteEntry(bookId, uid, label || uid); break;
        case "rename-book": renameBook(bookId, label || bookId); break;
        case "batch-enable": batchToggle(bookId, true); break;
        case "batch-disable": batchToggle(bookId, false); break;
        case "delete-book": deleteBook(bookId, label || bookId); break;
        case "toggle-entry-expand": toggleEntryExpand(entryKey); break;
        case "toggle-sort": toggleSortByChars(); break;
        case "create-book": openCreateBookModal(); break;
        case "collapse-all": collapseAll(); break;
        case "refresh": refresh(); break;
        default: break;
      }
    });
    state.container.addEventListener("change", (ev) => {
      const target = ev.target;
      if (!target || !target.getAttribute) return;
      const wlKind = target.getAttribute("data-wl-change");
      if (wlKind === "toggle-entry") {
        toggleWorldlineEntry(target.getAttribute("data-uid") || "", Boolean(target.checked));
        return;
      }
      if (wlKind === "toggle-memoir") {
        toggleWorldlineMemoir(target.getAttribute("data-uid") || "", Boolean(target.checked));
        return;
      }
      if (wlKind === "select-snapshot") {
        state.wl.selectedSnapshot = target.value || "";
        render();
        return;
      }
      if (wlKind === "import-file") {
        const file = target.files && target.files[0];
        if (file) handleWorldlineImportFile(file);
        target.value = "";
        return;
      }
      const kind = target.getAttribute("data-lm-change");
      if (kind === "toggle-entry") {
        toggleSingleEntry(target.getAttribute("data-book-id") || "", target.getAttribute("data-uid") || "", Boolean(target.checked));
      } else if (kind === "filter-mode") {
        setFilterMode(target.value);
      }
    });
  }

  function toggleEmbeddedCard(charId) {
    if (!charId) return;
    if (state.expandedEmbeddedCards.has(charId)) state.expandedEmbeddedCards.delete(charId);
    else state.expandedEmbeddedCards.add(charId);
    render();
  }

  function openEmbeddedBook(charId) {
    state.showEmbeddedSection = true;
    if (charId) state.expandedEmbeddedCards.add(String(charId));
    render();
  }

  async function refresh() {
    state.loading = true;
    try {
      const [ov] = await Promise.all([
        apiCall("/api/lorebook/manager/overview").catch(() => buildFallbackOverviewFromData()),
        fetchWorldlineState(),
      ]);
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

  function _embeddedCharId(bookId) {
    const s = String(bookId || "");
    return s.startsWith("embedded::") ? s.slice("embedded::".length) : "";
  }

  async function _mutateEmbeddedBook(charId, mutatorFn) {
    const res = await apiCall(`/api/character/get?id=${encodeURIComponent(charId)}`);
    const card = (res && res.character) ? Object.assign({}, res.character) : null;
    if (!card) throw new Error("未找到对应角色卡");
    const cb = (card.character_book && typeof card.character_book === "object")
      ? Object.assign({}, card.character_book)
      : { id: `${charId}_book`, name: `${card.name || charId} 内嵌世界书`, entries: [] };
    const entries = Array.isArray(cb.entries) ? cb.entries.map((x) => Object.assign({}, x)) : [];
    cb.entries = mutatorFn(entries) || entries;
    card.character_book = cb;
    await apiCall("/api/character/save", card);
  }

  async function toggleSingleEntry(bookId, uid, enabled) {
    try {
      const embCid = _embeddedCharId(bookId);
      if (embCid) {
        await _mutateEmbeddedBook(embCid, (entries) => {
          for (const e of entries) {
            if (String(e.uid) === String(uid)) e.enabled = Boolean(enabled);
          }
          return entries;
        });
      } else {
        await apiCall("/api/lorebook/toggle", { book_id: bookId, uid, enabled: Boolean(enabled) });
      }
      if (typeof state.options.onMutated === "function") await state.options.onMutated();
      await refresh();
    } catch (err) {
      notify(`切换词条失败：${err.message}`, true);
    }
  }

  async function deleteEntry(bookId, uid, comment) {
    const embCid = _embeddedCharId(bookId);
    if (embCid) {
      if (!global.confirm(`确定删除内嵌词条「${comment}」？`)) return;
      try {
        await _mutateEmbeddedBook(embCid, (entries) => entries.filter((e) => String(e.uid) !== String(uid)));
        notify(`已删除内嵌词条「${comment}」`);
        if (typeof state.options.onMutated === "function") await state.options.onMutated();
        await refresh();
      } catch (err) {
        notify(`删除内嵌词条失败：${err.message}`, true);
      }
      return;
    }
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
    const embCid = _embeddedCharId(bookId);
    if (embCid) {
      const ec = (ov.embedded_cards || []).find((x) => String(x.char_id) === String(embCid));
      if (!ec) return { book: null, entry: null };
      const entries = _normalizeEmbeddedEntries(ec);
      const book = { id: bookId, name: `${ec.char_name} · ${ec.book_name || "内嵌世界书"}`, entries, _embeddedCharId: embCid };
      if (!uid) return { book, entry: null };
      const entry = entries.find((e) => String(e.uid) === String(uid)) || null;
      return { book, entry };
    }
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
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">词条标题 / 备注</label>
          <input id="agyLeComment" type="text" value="${escAttr(curComment)}" placeholder="例如：罗德岛医疗部设定" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">触发主关键词（逗号或换行分隔；常驻词条可留空）</label>
          <input id="agyLeKeys" type="text" value="${escAttr(curKeys)}" placeholder="例如：罗德岛, 医疗部, 凯尔希" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;margin-bottom:10px;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyLeEnabled" type="checkbox" ${curEnabled ? "checked" : ""} /> 启用
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyLeConstant" type="checkbox" ${curConstant ? "checked" : ""} /> 常驻 Constant
          </label>
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">词条设定正文</label>
          <textarea id="agyLeContent" rows="7" placeholder="输入触发时注入给模型的世界观、人物关系或规则设定..." style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;resize:vertical;line-height:1.55;">${esc(curContent)}</textarea>
        </div>
        <details class="lm-adv-details">
          <summary>⚙️ 高级触发参数（ST 兼容：次关键词 / 优先级 / Sticky / CD / 状态条件）${(curSecKeys || curSticky || curCooldown || curStateCond || Number(curOrder) !== 100) ? ` <span class="agy-lm-badge accent">已配置</span>` : ""}</summary>
          <div class="lm-adv-body">
            <div style="display:grid;grid-template-columns:1fr 150px;gap:10px;">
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
            <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;align-items:center;">
              <div>
                <label style="display:block;font-size:11px;color:var(--text-muted,#aeb7c6);">优先级 Order</label>
                <input id="agyLeOrder" type="number" min="0" max="10000" value="${escAttr(curOrder)}" style="width:100%;padding:5px 8px;border-radius:6px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
              </div>
              <div>
                <label style="display:block;font-size:11px;color:var(--text-muted,#aeb7c6);">Sticky 持续轮数</label>
                <input id="agyLeSticky" type="number" min="0" max="99" value="${escAttr(curSticky)}" style="width:100%;padding:5px 8px;border-radius:6px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
              </div>
              <div>
                <label style="display:block;font-size:11px;color:var(--text-muted,#aeb7c6);">CD 冷却轮数</label>
                <input id="agyLeCooldown" type="number" min="0" max="99" value="${escAttr(curCooldown)}" style="width:100%;padding:5px 8px;border-radius:6px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
              </div>
            </div>
            <div>
              <label style="display:block;font-size:12px;color:var(--text-muted,#aeb7c6);margin-bottom:4px;">⚡ 状态条件门控（可选 · 零 JS 安全条件，如 <code>location contains 妖怪之山 &amp;&amp; affection.阿求 &gt;= 10</code>）</label>
              <input id="agyLeStateCond" type="text" value="${escAttr(curStateCond)}" placeholder="留空表示不限制；支持 ==, !=, >=, <=, >, <, contains / 包含, && 组合" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
            </div>
          </div>
        </details>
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
        const embCid = _embeddedCharId(bookId);
        if (embCid) {
          await _mutateEmbeddedBook(embCid, (entries) => {
            const payload = {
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
            };
            if (isEdit) {
              return entries.map((e) => (String(e.uid) === String(entry.uid) ? Object.assign({}, e, payload) : e));
            }
            const nextUid = entries.reduce((mx, e) => Math.max(mx, Number.isFinite(Number(e.uid)) ? Number(e.uid) : 0), 0) + 1;
            entries.push(Object.assign({ uid: nextUid }, payload));
            return entries;
          });
          state.showEmbeddedSection = true;
          state.expandedEmbeddedCards.add(embCid);
          notify(isEdit ? `已保存内嵌词条「${comment}」` : `已添加内嵌词条「${comment}」`);
        } else if (isEdit) {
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


  const WL_ENTRY_MODAL_ID = "agyWlEntryModal";
  const WL_IMPORT_MODAL_ID = "agyWlImportModal";

  function closeWorldlineEntryModal() {
    const el = document.getElementById(WL_ENTRY_MODAL_ID);
    if (el) el.remove();
  }

  function closeWorldlineImportModal() {
    const el = document.getElementById(WL_IMPORT_MODAL_ID);
    if (el) el.remove();
  }

  function _collectBaseLoreOptions() {
    const ov = state.overview || buildFallbackOverviewFromData();
    const out = [];
    for (const b of ov.lorebooks || []) {
      for (const e of b.entries || []) {
        if (!e || e.uid == null) continue;
        out.push({
          uid: String(e.uid),
          title: String(e.comment || e.uid),
          bookName: String(b.name || b.id),
          keys: Array.isArray(e.keys) ? e.keys : [],
        });
      }
    }
    return out;
  }

  function openWorldlineEntryModal(uid) {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      notify("请先开启一个剧场存档后再添加世界线覆写", true);
      return;
    }
    closeWorldlineEntryModal();
    injectStyles();

    const entries = (state.wl.stateData && state.wl.stateData.overlay && state.wl.stateData.overlay.entries) || [];
    const existing = uid ? entries.find((e) => String(e.uid) === String(uid)) : null;
    const isEdit = Boolean(existing);

    const curMode = isEdit ? String(existing.mode || "override").toLowerCase() : "override";
    const curTarget = isEdit ? String(existing.target_base_uid || "") : "";
    const curCategory = isEdit ? String(existing.category || "设定") : "设定";
    const curTitle = isEdit ? String(existing.title || "") : "";
    const curKeys = isEdit ? (Array.isArray(existing.keys) ? existing.keys.join(", ") : String(existing.keys || "")) : "";
    const curContent = isEdit ? String(existing.content || "") : "";
    const curEnabled = isEdit ? existing.enabled !== false : true;

    const baseOpts = _collectBaseLoreOptions();
    const baseSelectHtml = baseOpts.length
      ? `<select id="agyWlTargetPick" style="width:100%;padding:6px 8px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;margin-top:4px;">
           <option value="">-- 可选：从现有原著世界书词条快捷选择目标 UID --</option>
           ${baseOpts.map((o) => `<option value="${escAttr(o.uid)}" data-title="${escAttr(o.title)}" data-keys="${escAttr(o.keys.join(", "))}" ${curTarget === o.uid ? "selected" : ""}>[${esc(o.bookName)}] ${esc(o.title)} (UID:${esc(o.uid)})</option>`).join("")}
         </select>`
      : "";

    const backdrop = document.createElement("div");
    backdrop.id = WL_ENTRY_MODAL_ID;
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" style="max-width:620px;max-height:88vh;overflow-y:auto;" onclick="event.stopPropagation()">
        <h3>${isEdit ? "✏️ 编辑分支世界线覆写条目" : "🌌 新增分支世界线覆写条目"}</h3>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">
          仅作用于当前分支「<strong>${esc(meta.branch_id)}</strong>」，不会污染原著世界书模板。
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px;">
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">覆写模式 (mode)</label>
            <select id="agyWlMode" style="width:100%;padding:7px 8px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;">
              <option value="override" ${curMode === "override" ? "selected" : ""}>🔄 覆写原设定 (override)</option>
              <option value="suppress" ${curMode === "suppress" ? "selected" : ""}>⛔ 屏蔽原设定 (suppress)</option>
              <option value="append" ${curMode === "append" ? "selected" : ""}>➕ 追加补充设定 (append)</option>
              <option value="add" ${curMode === "add" ? "selected" : ""}>✨ 分支新增设定 (add)</option>
            </select>
          </div>
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">分类 (category)</label>
            <input id="agyWlCategory" type="text" value="${escAttr(curCategory)}" placeholder="例如：设定 / 人物 / 势力" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">目标原著词条 UID（target_base_uid，override/suppress/append 时填写）</label>
          <input id="agyWlTargetUid" type="text" value="${escAttr(curTarget)}" placeholder="例如：12 或 lore_uid；add 模式可留空" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          ${baseSelectHtml}
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">条目标题 (title)</label>
          <input id="agyWlTitle" type="text" value="${escAttr(curTitle)}" placeholder="例如：乌萨斯局势变化 / 某角色提前离队" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">触发关键词（keys，逗号或换行分隔）</label>
          <input id="agyWlKeys" type="text" value="${escAttr(curKeys)}" placeholder="例如：切尔诺伯格, 整合运动" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">覆写设定正文 (content)</label>
          <textarea id="agyWlContent" rows="6" placeholder="输入覆写/追加/新增的设定正文（suppress 模式可简写屏蔽原因）..." style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;resize:vertical;line-height:1.55;">${esc(curContent)}</textarea>
        </div>
        <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
          <input id="agyWlEnabled" type="checkbox" ${curEnabled ? "checked" : ""} /> 启用此世界线覆写
        </label>
        <div class="agy-lm-modal-footer">
          <button type="button" class="btn sm" id="agyWlCancelBtn">取消</button>
          <button type="button" class="btn sm primary" id="agyWlSaveBtn">${isEdit ? "保存修改" : "保存条目"}</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeWorldlineEntryModal);
    document.body.appendChild(backdrop);

    const pickEl = document.getElementById("agyWlTargetPick");
    if (pickEl) {
      pickEl.addEventListener("change", () => {
        const opt = pickEl.options[pickEl.selectedIndex];
        if (!opt || !pickEl.value) return;
        document.getElementById("agyWlTargetUid").value = pickEl.value;
        const titleEl = document.getElementById("agyWlTitle");
        const keysEl = document.getElementById("agyWlKeys");
        if (titleEl && !titleEl.value.trim()) titleEl.value = opt.getAttribute("data-title") || "";
        if (keysEl && !keysEl.value.trim()) keysEl.value = opt.getAttribute("data-keys") || "";
      });
    }

    document.getElementById("agyWlCancelBtn").addEventListener("click", closeWorldlineEntryModal);
    document.getElementById("agyWlSaveBtn").addEventListener("click", async () => {
      const mode = document.getElementById("agyWlMode").value || "override";
      const category = document.getElementById("agyWlCategory").value.trim() || "设定";
      const target_base_uid = document.getElementById("agyWlTargetUid").value.trim();
      const title = document.getElementById("agyWlTitle").value.trim() || "未命名覆写";
      const keys = _splitKeysInput(document.getElementById("agyWlKeys").value);
      const content = document.getElementById("agyWlContent").value;
      const enabled = document.getElementById("agyWlEnabled").checked;

      if (mode !== "suppress" && !content.trim()) {
        notify("请填写覆写设定正文（仅 suppress 模式可留空）", true);
        return;
      }

      const btn = document.getElementById("agyWlSaveBtn");
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        const entryPayload = {
          mode,
          target_base_uid,
          category,
          keys,
          title,
          content,
          enabled,
        };
        if (isEdit && existing.uid) entryPayload.uid = existing.uid;
        await apiCall("/api/worldline/entry/save", {
          session_id: meta.session_id,
          branch_id: meta.branch_id,
          entry: entryPayload,
        });
        closeWorldlineEntryModal();
        notify(isEdit ? `已更新世界线覆写「${title}」` : `已新增世界线覆写「${title}」`);
        state.wl.expanded = true;
        state.wl.activeTab = "entries";
        await _afterWorldlineMutation();
      } catch (err) {
        notify(`保存世界线条目失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = isEdit ? "保存修改" : "保存条目";
      }
    });
  }

  async function toggleWorldlineEntry(uid, enabled) {
    const meta = _getActiveSessionMeta();
    if (!meta || !uid) return;
    const entries = (state.wl.stateData && state.wl.stateData.overlay && state.wl.stateData.overlay.entries) || [];
    const cur = entries.find((e) => String(e.uid) === String(uid));
    if (!cur) return;
    try {
      await apiCall("/api/worldline/entry/save", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
        entry: {
          uid: cur.uid,
          mode: cur.mode || "override",
          target_base_uid: cur.target_base_uid || "",
          category: cur.category || "",
          keys: Array.isArray(cur.keys) ? cur.keys : [],
          title: cur.title || "",
          content: cur.content || "",
          enabled: Boolean(enabled),
        },
      });
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`切换覆写状态失败：${err.message}`, true);
    }
  }

  async function deleteWorldlineEntry(uid, label) {
    const meta = _getActiveSessionMeta();
    if (!meta || !uid) return;
    if (!global.confirm(`确定删除世界线覆写条目「${label || uid}」？`)) return;
    try {
      await apiCall("/api/worldline/entry/delete", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
        uid,
      });
      notify(`已删除世界线覆写「${label || uid}」`);
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`删除失败：${err.message}`, true);
    }
  }

  async function proposeWorldlineDiffs() {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      notify("请先开启一个剧场存档", true);
      return;
    }
    if (state.wl.proposing) return;
    state.wl.proposing = true;
    render();
    try {
      const res = await apiCall("/api/worldline/propose", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
      });
      const added = Number((res && res.added) || 0);
      const total = Array.isArray(res && res.pending_diffs) ? res.pending_diffs.length : 0;
      if (added > 0) {
        notify(`🌌 检测到 ${added} 条新的世界线变动建议（共 ${total} 条待审核，可在剧场大厅底部卡片审核）`);
      } else {
        notify(total > 0 ? `🌌 暂无新增冲突（当前共有 ${total} 条待审核建议）` : "🌌 暂未检测到新的世界线冲突或变动");
      }
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`世界线冲突检测失败：${err.message}`, true);
    } finally {
      state.wl.proposing = false;
      render();
    }
  }

  async function rollbackWorldlineSnapshot(snapshotName) {
    const meta = _getActiveSessionMeta();
    const targetName = String(snapshotName || state.wl.selectedSnapshot || "").trim();
    if (!meta || !targetName) {
      notify("请先选择要回滚的历史快照", true);
      return;
    }
    if (!global.confirm(`确定将当前分支「${meta.branch_id}」的世界线覆写与回忆录回滚到快照「${targetName}」？`)) return;
    try {
      await apiCall("/api/worldline/snapshot/rollback", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
        snapshot_name: targetName,
      });
      notify(`⏪ 已回滚世界线至快照「${targetName}」`);
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`快照回滚失败：${err.message}`, true);
    }
  }

  async function exportWorldlineData() {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      notify("请先开启一个剧场存档", true);
      return;
    }
    try {
      const qs = `session_id=${encodeURIComponent(meta.session_id)}&branch_id=${encodeURIComponent(meta.branch_id)}`;
      const res = await apiCall(`/api/worldline/export?${qs}`);
      const payload = res && res.export_data ? res.export_data : res;
      const jsonText = JSON.stringify(payload, null, 2);
      const blob = new Blob([jsonText], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeSid = meta.session_id.replace(/[^a-zA-Z0-9_-]+/g, "_");
      const safeBid = meta.branch_id.replace(/[^a-zA-Z0-9_-]+/g, "_");
      a.href = url;
      a.download = `worldline_${safeSid}_${safeBid}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify("📤 已导出当前分支世界线档案 JSON");
    } catch (err) {
      notify(`导出失败：${err.message}`, true);
    }
  }

  async function handleWorldlineImportFile(file) {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      notify("请先开启一个剧场存档", true);
      return;
    }
    let parsed = null;
    try {
      const txt = await file.text();
      parsed = JSON.parse(txt);
    } catch (err) {
      notify(`解析 JSON 失败：${err.message}`, true);
      return;
    }
    const payload = (parsed && parsed.export_data && typeof parsed.export_data === "object") ? parsed.export_data : parsed;
    if (!payload || typeof payload !== "object") {
      notify("导入文件格式无效：需要 JSON 对象", true);
      return;
    }

    closeWorldlineImportModal();
    injectStyles();
    const entryCount = Array.isArray(payload.entries)
      ? payload.entries.length
      : (payload.overlay && Array.isArray(payload.overlay.entries) ? payload.overlay.entries.length : 0);
    const memoirCount = Array.isArray(payload.memoirs)
      ? payload.memoirs.length
      : (payload.overlay && Array.isArray(payload.overlay.memoirs) ? payload.overlay.memoirs.length : 0);

    const backdrop = document.createElement("div");
    backdrop.id = WL_IMPORT_MODAL_ID;
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" onclick="event.stopPropagation()">
        <h3>📥 导入世界线档案</h3>
        <div style="font-size:12.5px;color:var(--text-muted);margin-bottom:12px;">
          文件：<strong>${esc(file.name)}</strong><br/>
          检测到覆写条目 ${entryCount} 条 · 人物回忆录 ${memoirCount} 条，目标分支：<strong>${esc(meta.branch_id)}</strong>
        </div>
        <label class="agy-lm-modal-check" style="cursor:pointer;">
          <input id="agyWlImportMerge" type="checkbox" checked />
          <span>
            <strong>合并模式（merge: true，推荐）</strong><br/>
            <span style="font-size:11.5px;color:var(--text-muted);">保留当前分支已有覆写与回忆录并增量合并；取消勾选将直接覆盖当前分支。</span>
          </span>
        </label>
        <div class="agy-lm-modal-footer">
          <button type="button" class="btn sm" id="agyWlImportCancelBtn">取消</button>
          <button type="button" class="btn sm primary" id="agyWlImportConfirmBtn">确认导入</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeWorldlineImportModal);
    document.body.appendChild(backdrop);

    document.getElementById("agyWlImportCancelBtn").addEventListener("click", closeWorldlineImportModal);
    document.getElementById("agyWlImportConfirmBtn").addEventListener("click", async () => {
      const merge = Boolean(document.getElementById("agyWlImportMerge").checked);
      const btn = document.getElementById("agyWlImportConfirmBtn");
      btn.disabled = true;
      btn.textContent = "导入中...";
      try {
        await apiCall("/api/worldline/import", {
          session_id: meta.session_id,
          branch_id: meta.branch_id,
          payload,
          merge,
        });
        closeWorldlineImportModal();
        notify(`📥 世界线导入成功（${merge ? "合并模式" : "覆盖模式"}）`);
        state.wl.expanded = true;
        await _afterWorldlineMutation();
      } catch (err) {
        notify(`导入失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = "确认导入";
      }
    });
  }

  function closeWorldlineMemoirModal() {
    const old = document.getElementById("agyWlMemoirModal");
    if (old) old.remove();
  }

  function openWorldlineMemoirModal(uid) {
    const meta = _getActiveSessionMeta();
    if (!meta) {
      notify("请先开启一个剧场存档后再管理人物回忆录", true);
      return;
    }
    closeWorldlineMemoirModal();
    injectStyles();

    const memoirs = (state.wl.stateData && state.wl.stateData.overlay && state.wl.stateData.overlay.memoirs) || [];
    const existing = uid ? memoirs.find((m) => String(m.uid) === String(uid)) : null;
    const isEdit = Boolean(existing);

    const curEntity = isEdit ? String(existing.entity_name || "") : "";
    const curTitle = isEdit ? String(existing.title || "") : "";
    const curKeys = isEdit ? (Array.isArray(existing.keys) ? existing.keys.join(", ") : String(existing.keys || "")) : "";
    const curContent = isEdit ? String(existing.content || "") : "";
    const curEnabled = isEdit ? existing.enabled !== false : true;
    const curLocked = isEdit ? Boolean(existing.locked !== false) : true;

    const backdrop = document.createElement("div");
    backdrop.id = "agyWlMemoirModal";
    backdrop.className = "agy-lm-modal-backdrop";
    backdrop.innerHTML = `
      <div class="agy-lm-modal" style="max-width:600px;max-height:88vh;overflow-y:auto;" onclick="event.stopPropagation()">
        <h3>${isEdit ? "✏️ 编辑人物回忆录" : "📜 新增人物回忆录"}</h3>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">
          仅作用于当前分支「<strong>${esc(meta.branch_id)}</strong>」。保存后自动留存历史快照支持回滚。
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px;">
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">关联角色（entity_name）</label>
            <input id="agyWlMemEntity" type="text" value="${escAttr(curEntity)}" placeholder="例如：阿米娅 / 凯尔希" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
          <div>
            <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">回忆录标题（可选）</label>
            <input id="agyWlMemTitle" type="text" value="${escAttr(curTitle)}" placeholder="例如：切城初遇的约定" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
          </div>
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">触发关键词（逗号、顿号或换行分隔）</label>
          <input id="agyWlMemKeys" type="text" value="${escAttr(curKeys)}" placeholder="例如：阿米娅, 戒指, 切城" style="width:100%;padding:7px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="display:block;font-size:12px;color:var(--text-muted);margin-bottom:4px;">回忆录正文</label>
          <textarea id="agyWlMemContent" rows="6" placeholder="记录这段角色专属的经历、约定或心境转折..." style="width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--border,rgba(255,255,255,0.14));background:var(--bg-input,rgba(0,0,0,0.28));color:inherit;box-sizing:border-box;resize:vertical;line-height:1.55;">${esc(curContent)}</textarea>
        </div>
        <div style="display:flex;gap:14px;flex-wrap:wrap;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyWlMemEnabled" type="checkbox" ${curEnabled ? "checked" : ""} /> 启用此回忆录
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
            <input id="agyWlMemLocked" type="checkbox" ${curLocked ? "checked" : ""} /> 🔒 防 AI 覆写锁（换幕沉淀不覆盖）
          </label>
        </div>
        <div class="agy-lm-modal-footer">
          <button type="button" class="btn sm" id="agyWlMemCancelBtn">取消</button>
          <button type="button" class="btn sm primary" id="agyWlMemSaveBtn">${isEdit ? "保存修改" : "保存回忆录"}</button>
        </div>
      </div>
    `;
    backdrop.addEventListener("click", closeWorldlineMemoirModal);
    document.body.appendChild(backdrop);

    document.getElementById("agyWlMemCancelBtn").onclick = closeWorldlineMemoirModal;
    document.getElementById("agyWlMemSaveBtn").onclick = async () => {
      const entity_name = document.getElementById("agyWlMemEntity").value.trim();
      const title = document.getElementById("agyWlMemTitle").value.trim();
      const rawKeys = document.getElementById("agyWlMemKeys").value;
      const keys = rawKeys.split(/[,，、\n]+/).map((s) => s.trim()).filter(Boolean);
      const content = document.getElementById("agyWlMemContent").value.trim();
      const enabled = Boolean(document.getElementById("agyWlMemEnabled").checked);
      const locked = Boolean(document.getElementById("agyWlMemLocked").checked);
      if (!content) {
        notify("回忆录正文不能为空", true);
        return;
      }
      const btn = document.getElementById("agyWlMemSaveBtn");
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        const memoirPayload = {
          uid: isEdit ? existing.uid : undefined,
          entity_name: entity_name || "通用回忆",
          title,
          keys,
          content,
          enabled,
          locked,
          floor_range: isEdit && Array.isArray(existing.floor_range) ? existing.floor_range : [meta.floor || 0, meta.floor || 0],
        };
        await apiCall("/api/worldline/memoir/save", {
          session_id: meta.session_id,
          branch_id: meta.branch_id,
          memoir: memoirPayload,
          mark_user_edited: true,
        });
        closeWorldlineMemoirModal();
        notify(isEdit ? "📜 已更新人物回忆录（已留存快照）" : "📜 已新增人物回忆录（已留存快照）");
        state.wl.expanded = true;
        state.wl.activeTab = "memoirs";
        await _afterWorldlineMutation();
      } catch (err) {
        notify(`保存回忆录失败：${err.message}`, true);
        btn.disabled = false;
        btn.textContent = isEdit ? "保存修改" : "保存回忆录";
      }
    };
  }

  async function toggleWorldlineMemoir(uid, enabled) {
    const meta = _getActiveSessionMeta();
    if (!meta || !uid) return;
    const memoirs = (state.wl.stateData && state.wl.stateData.overlay && state.wl.stateData.overlay.memoirs) || [];
    const target = memoirs.find((m) => String(m.uid) === String(uid));
    if (!target) return;
    try {
      await apiCall("/api/worldline/memoir/save", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
        memoir: { ...target, enabled: Boolean(enabled) },
        mark_user_edited: true,
      });
      notify(enabled ? "已启用回忆录" : "已停用回忆录");
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`切换回忆录状态失败：${err.message}`, true);
    }
  }

  async function deleteWorldlineMemoir(uid, label) {
    const meta = _getActiveSessionMeta();
    if (!meta || !uid) return;
    if (!confirm(`确定删除人物回忆录「${label || uid}」？\n（删除前会自动留存世界线快照，可随时回滚）`)) return;
    try {
      await apiCall("/api/worldline/memoir/delete", {
        session_id: meta.session_id,
        branch_id: meta.branch_id,
        uid,
      });
      notify("🗑️ 已删除回忆录（已留存快照）");
      await _afterWorldlineMutation();
    } catch (err) {
      notify(`删除回忆录失败：${err.message}`, true);
    }
  }

  function openWorldlineSection(tab) {
    state.wl.expanded = true;
    if (tab === "entries" || tab === "memoirs" || tab === "snapshots") {
      state.wl.activeTab = tab;
    }
    render();
    const el = document.getElementById("agyWlSection");
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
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
    toggleEmbeddedCard,
    openEmbeddedBook,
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
    openWorldlineSection,
    refreshWorldline: fetchWorldlineState,
    openWorldlineEntryModal,
    closeWorldlineEntryModal,
    rerenderBooks: function () {
      const listEl = state.container && state.container.querySelector(".agy-lm-books");
      if (listEl) {
        listEl.innerHTML = renderBooksList((state.overview || buildFallbackOverviewFromData()).lorebooks || []);
        syncOverflowExpandButtons();
      }
    },
  };
})(window);
