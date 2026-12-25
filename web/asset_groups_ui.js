/* AGY-Tavern Unified Smart + Player-Customizable Asset Grouping Engine (zero deps)
 * Players can create/rename/reorder/delete custom folders, move single or batch items,
 * or restore items back to smart auto-grouping. Persisted in backend data/asset_groups.json.
 */
(function (global) {
  "use strict";

  const STATE_KEY = "agy_asset_groups_state_v1";
  const CUSTOM_CACHE_KEY = "agy_asset_groups_custom_v1";
  const QUICK_ICONS = ["⭐", "📁", "🔥", "🌙", "⚔️", "🛰️", "☯️", "🌆", "🎭", "📚", "💖", "🧩"];

  const _callbacks = Object.create(null);
  const _searchMap = Object.create(null);
  const _viewMeta = Object.create(null);

  let _mgrState = {
    open: false,
    viewId: "",
    editingGroupId: "",
    newIcon: "⭐",
    itemQuery: "",
    selectedIds: new Set(),
    busy: false,
  };

  function _loadState() {
    try {
      const raw = localStorage.getItem(STATE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      if (parsed && typeof parsed === "object") {
        return {
          collapsed: (parsed.collapsed && typeof parsed.collapsed === "object") ? parsed.collapsed : {},
          filter: (parsed.filter && typeof parsed.filter === "object") ? parsed.filter : {},
        };
      }
    } catch (_) {}
    return { collapsed: {}, filter: {} };
  }

  function _loadCustomCache() {
    try {
      const raw = localStorage.getItem(CUSTOM_CACHE_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      if (parsed && typeof parsed === "object" && parsed.views && typeof parsed.views === "object") {
        return { version: 1, views: parsed.views };
      }
    } catch (_) {}
    return { version: 1, views: {} };
  }

  let _state = _loadState();
  let _customData = _loadCustomCache();

  function _saveState() {
    try {
      localStorage.setItem(STATE_KEY, JSON.stringify(_state));
    } catch (_) {}
  }

  function _saveCustomCache() {
    try {
      localStorage.setItem(CUSTOM_CACHE_KEY, JSON.stringify(_customData));
    } catch (_) {}
  }

  function syncFromData(serverData) {
    if (!serverData || typeof serverData !== "object") return;
    if (serverData.views && typeof serverData.views === "object") {
      _customData = { version: 1, views: serverData.views };
      _saveCustomCache();
    }
  }

  function getViewConfig(viewId) {
    const vid = String(viewId || "").trim().toLowerCase();
    const v = (_customData.views && _customData.views[vid]) || null;
    if (!v || typeof v !== "object") return { groups: [], assignments: {} };
    const groups = Array.isArray(v.groups) ? v.groups : [];
    const assignments = (v.assignments && typeof v.assignments === "object") ? v.assignments : {};
    return { groups, assignments };
  }

  function hasCustomConfig(viewId) {
    const cfg = getViewConfig(viewId);
    return cfg.groups.length > 0 || Object.keys(cfg.assignments).length > 0;
  }

  function _toast(msg) {
    if (typeof global.toast === "function") {
      global.toast(msg);
    }
  }

  function _esc(s) {
    if (typeof global.esc === "function") return global.esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function _escJs(s) {
    if (typeof global.escJs === "function") return global.escJs(String(s == null ? "" : s));
    return _esc(
      String(s == null ? "" : s)
        .replace(/\\/g, "\\\\")
        .replace(/'/g, "\\'")
        .replace(/"/g, '\\"')
        .replace(/\r/g, "\\r")
        .replace(/\n/g, "\\n")
    );
  }

  function normalizeWorldGroup(raw) {
    const text = String(raw || "").trim();
    if (!text) return { key: "general", label: "通用 / 未分类", icon: "📁", order: 60 };
    const low = text.toLowerCase();
    if (/明日方舟|泰拉|罗德岛|arknights|terra|rhodes/.test(low)) {
      return { key: "arknights", label: "明日方舟 · 泰拉", icon: "🛰️", order: 5 };
    }
    if (/原神|提瓦特|genshin|teyvat/.test(low)) {
      return { key: "genshin", label: "原神 · 提瓦特", icon: "✨", order: 6 };
    }
    if (/星铁|崩铁|星穹铁道|honkai.*star|hsr/.test(low)) {
      return { key: "hsr", label: "崩坏：星穹铁道", icon: "🚂", order: 7 };
    }
    if (/修仙|仙侠|修真|玄幻|宗门|武侠|江湖|xianxia/.test(low)) {
      return { key: "xianxia", label: "修仙玄幻", icon: "☯️", order: 10 };
    }
    if (/西幻|剑与魔法|异世界|地下城|龙与地下城|trpg|fantasy|dnd/.test(low)) {
      return { key: "fantasy", label: "西幻冒险", icon: "⚔️", order: 12 };
    }
    if (/赛博|科幻|星际|太空|机甲|废土|cyber|scifi/.test(low)) {
      return { key: "scifi", label: "科幻赛博", icon: "🚀", order: 14 };
    }
    if (/都市|现代|雾港|校园|职场|恋爱|日常|galgame|悬疑|侦探|公寓|urban/.test(low)) {
      return { key: "urban", label: "现代都市", icon: "🌆", order: 16 };
    }
    if (/通用|自定义|default|general|common/.test(low)) {
      return { key: "general", label: "通用 / 自定义", icon: "📁", order: 60 };
    }
    const short = text.split(/[·•—–|｜/／（(]/)[0].trim().slice(0, 18) || text.slice(0, 18);
    const key = "w_" + short.toLowerCase().replace(/[^a-z0-9\u4e00-\u9fa5_-]/g, "_").slice(0, 32);
    return { key, label: short, icon: "🌌", order: 30 };
  }

  function buildScenarioLinkMaps(data) {
    const d = data || global.DATA || {};
    const charToWorld = Object.create(null);
    const loreToWorld = Object.create(null);
    const personaToWorld = Object.create(null);
    const presetToWorld = Object.create(null);
    const scenarios = Array.isArray(d.scenarios) ? d.scenarios : [];

    for (const sc of scenarios) {
      if (!sc || typeof sc !== "object") continue;
      const wg = sc.direct_read_mode
        ? { key: "direct_read", label: "极速直读 / 穿书", icon: "⚡", order: 20 }
        : normalizeWorldGroup(sc.world || sc.name || "通用");

      ["lead_character_id", "recommended_char"].forEach((k) => {
        const id = String(sc[k] || "").trim();
        if (id && !charToWorld[id]) charToWorld[id] = wg;
      });
      if (Array.isArray(sc.recommended_cast)) {
        sc.recommended_cast.forEach((cid) => {
          const id = String(cid || "").trim();
          if (id && !charToWorld[id]) charToWorld[id] = wg;
        });
      }
      ["lorebook_ids", "recommended_lorebooks"].forEach((k) => {
        if (Array.isArray(sc[k])) {
          sc[k].forEach((lid) => {
            const id = String(lid || "").trim();
            if (id && !loreToWorld[id]) loreToWorld[id] = wg;
          });
        }
      });
      const recPe = String(sc.recommended_persona || "").trim();
      if (recPe && recPe !== "default_user" && !personaToWorld[recPe]) personaToWorld[recPe] = wg;
      const recPr = String(sc.recommended_preset || "").trim();
      if (recPr && !presetToWorld[recPr]) presetToWorld[recPr] = wg;
    }

    return { charToWorld, loreToWorld, personaToWorld, presetToWorld };
  }

  function resolveItemGroup(viewId, itemId, autoGroup) {
    const vid = String(viewId || "").trim().toLowerCase();
    const iid = String(itemId || "").trim();
    const fallback = autoGroup || { key: "other", label: "未分类", icon: "📁", order: 99 };
    if (!vid || !iid) return fallback;
    const cfg = getViewConfig(vid);
    const gid = cfg.assignments[iid];
    if (!gid) return fallback;
    const idx = cfg.groups.findIndex((g) => g.id === gid);
    if (idx < 0) return fallback;
    const cg = cfg.groups[idx];
    return {
      key: cg.id,
      label: cg.label,
      icon: cg.icon || "📁",
      order: -50 + idx,
      custom: true,
      priority: Boolean(fallback.priority),
    };
  }

  function isGroupCollapsed(viewId, groupKey, defaultCollapsed) {
    const map = _state.collapsed[viewId];
    if (map && Object.prototype.hasOwnProperty.call(map, groupKey)) {
      return Boolean(map[groupKey]);
    }
    return Boolean(defaultCollapsed);
  }

  function setGroupCollapsed(viewId, groupKey, collapsed) {
    if (!_state.collapsed[viewId] || typeof _state.collapsed[viewId] !== "object") {
      _state.collapsed[viewId] = {};
    }
    _state.collapsed[viewId][groupKey] = Boolean(collapsed);
    _saveState();
  }

  function _rerender(viewId) {
    const fn = _callbacks[viewId];
    if (typeof fn === "function") fn();
  }

  function toggleGroup(viewId, groupKey, currentDefaultCollapsed) {
    const cur = isGroupCollapsed(viewId, groupKey, currentDefaultCollapsed);
    setGroupCollapsed(viewId, groupKey, !cur);
    _rerender(viewId);
  }

  function setFilter(viewId, filterKey) {
    const next = String(filterKey || "all");
    _state.filter[viewId] = next;
    _saveState();
    _rerender(viewId);
  }

  function getFilter(viewId) {
    return String(_state.filter[viewId] || "all");
  }

  function setSearch(viewId, val) {
    _searchMap[viewId] = String(val || "");
    const pos = document.activeElement && document.activeElement.id === `agSearch_${viewId}`
      ? document.activeElement.selectionStart
      : null;
    _rerender(viewId);
    const inp = document.getElementById(`agSearch_${viewId}`);
    if (inp) {
      inp.focus();
      if (pos !== null && typeof inp.setSelectionRange === "function") {
        try { inp.setSelectionRange(pos, pos); } catch (_) {}
      }
    }
  }

  function getSearch(viewId) {
    return String(_searchMap[viewId] || "");
  }

  function toggleAll(viewId, keysCsv, shouldCollapse) {
    const keys = String(keysCsv || "").split(",").map((k) => k.trim()).filter(Boolean);
    if (!_state.collapsed[viewId] || typeof _state.collapsed[viewId] !== "object") {
      _state.collapsed[viewId] = {};
    }
    keys.forEach((k) => {
      _state.collapsed[viewId][k] = Boolean(shouldCollapse);
    });
    _saveState();
    _rerender(viewId);
  }

  async function mutate(action, payload) {
    const body = Object.assign({ action }, payload || {});
    let res;
    if (typeof global.api === "function") {
      res = await global.api("/api/asset_groups", body);
    } else {
      const resp = await fetch("/api/asset_groups", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const json = await resp.json().catch(() => ({}));
      if (!resp.ok || json.error) {
        throw new Error(json.error || `HTTP ${resp.status}`);
      }
      res = json;
    }
    if (res && res.asset_groups) {
      syncFromData(res.asset_groups);
      if (global.DATA && typeof global.DATA === "object") {
        global.DATA.asset_groups = res.asset_groups;
      }
    }
    const vid = body.view_id;
    if (vid) _rerender(vid);
    return res;
  }

  function _defaultGetItemId(item) {
    if (!item || typeof item !== "object") return "";
    return String(item.id || item.uid || item.novel_id || "").trim();
  }

  function _defaultGetItemLabel(item) {
    if (!item || typeof item !== "object") return "";
    return String(item.name || item.title || item.display_title || item.id || "").trim();
  }

  function renderGroupedView(opts) {
    const viewId = String(opts.viewId || "default").toLowerCase();
    const items = Array.isArray(opts.items) ? opts.items : [];
    const enableCustom = opts.enableCustom !== false;
    const getItemId = opts.getItemId || _defaultGetItemId;
    const getItemLabel = opts.getItemLabel || _defaultGetItemLabel;
    const getGroup = opts.getGroup || (() => ({ key: "all", label: "全部", icon: "📁", order: 0 }));
    const getSearchText = opts.getSearchText || (() => "");

    if (global.DATA && global.DATA.asset_groups) {
      syncFromData(global.DATA.asset_groups);
    }
    if (typeof opts.onRerender === "function") {
      _callbacks[viewId] = opts.onRerender;
    }

    _viewMeta[viewId] = {
      viewTitle: String(opts.viewTitle || viewId),
      items: items.map((it) => {
        const auto = getGroup(it) || { key: "other", label: "未分类", icon: "📁", order: 99 };
        return {
          id: String(getItemId(it) || ""),
          label: String(getItemLabel(it) || getItemId(it) || "未命名"),
          autoLabel: String(auto.label || "自动分类"),
          autoIcon: String(auto.icon || "📁"),
        };
      }).filter((x) => x.id),
    };

    if (!items.length) {
      return opts.emptyText ? `<div class="ag-empty">${_esc(opts.emptyText)}</div>` : "";
    }

    const q = getSearch(viewId).trim().toLowerCase();
    const activeFilter = getFilter(viewId);
    const compact = Boolean(opts.compact);
    const showToolbar = opts.showToolbar !== undefined ? Boolean(opts.showToolbar) : items.length >= 1;
    const viewCfg = getViewConfig(viewId);
    const customCnt = viewCfg.groups.length;

    const allGroupMap = new Map();
    for (const item of items) {
      const autoG = getGroup(item) || { key: "other", label: "未分类", icon: "📁", order: 99 };
      const g = enableCustom
        ? resolveItemGroup(viewId, getItemId(item), autoG)
        : autoG;
      const gKey = String(g.key || "other");
      if (!allGroupMap.has(gKey)) {
        allGroupMap.set(gKey, {
          key: gKey,
          label: String(g.label || gKey),
          icon: String(g.icon || "📁"),
          order: Number.isFinite(Number(g.order)) ? Number(g.order) : 50,
          priority: Boolean(g.priority),
          custom: Boolean(g.custom),
          allCount: 0,
          items: [],
        });
      }
      const bucket = allGroupMap.get(gKey);
      bucket.allCount += 1;
      if (g.priority) bucket.priority = true;
      if (g.custom) bucket.custom = true;
      if (!q || String(getSearchText(item) || "").toLowerCase().includes(q)) {
        bucket.items.push(item);
      }
    }

    const allGroups = Array.from(allGroupMap.values()).sort((a, b) => {
      if (a.custom !== b.custom) return a.custom ? -1 : 1;
      if (a.custom && b.custom) return a.order - b.order;
      if (a.priority !== b.priority) return a.priority ? -1 : 1;
      if (a.order !== b.order) return a.order - b.order;
      return a.label.localeCompare(b.label, "zh-CN");
    });

    const validFilter = activeFilter === "all" || allGroups.some((g) => g.key === activeFilter)
      ? activeFilter
      : "all";

    const visibleGroups = allGroups.filter((g) => {
      if (validFilter !== "all" && g.key !== validFilter) return false;
      return g.items.length > 0;
    });

    const totalItems = items.length;
    const anyCollapsed = visibleGroups.some((g, idx) => {
      const defCol = !q && allGroups.length > 1 && totalItems >= 6 && !g.custom && !g.priority && idx > 0;
      return isGroupCollapsed(viewId, g.key, defCol);
    });
    const allKeysCsv = visibleGroups.map((g) => g.key).join(",");

    let toolbarHtml = "";
    if (showToolbar && (allGroups.length > 1 || totalItems >= 4 || (enableCustom && !compact))) {
      const pillsHtml = (!compact && allGroups.length > 1)
        ? (
          `<button type="button" class="ag-pill ${validFilter === "all" ? "active" : ""}" onclick="AssetGroups.setFilter('${_escJs(viewId)}','all')">全部 <span class="ag-pill-cnt">${totalItems}</span></button>` +
          allGroups.map((g) =>
            `<button type="button" class="ag-pill ${validFilter === g.key ? "active" : ""}" onclick="AssetGroups.setFilter('${_escJs(viewId)}','${_escJs(g.key)}')">${_esc(g.icon)} ${_esc(g.label)} <span class="ag-pill-cnt">${g.allCount}</span></button>`
          ).join("")
        )
        : "";
      const toggleAllBtn = visibleGroups.length > 1
        ? `<button type="button" class="ag-toggle-all" title="${anyCollapsed ? "展开全部分组" : "折叠全部分组"}" onclick="AssetGroups.toggleAll('${_escJs(viewId)}','${_escJs(allKeysCsv)}',${anyCollapsed ? "false" : "true"})">${compact ? (anyCollapsed ? "⊞" : "⊟") : (anyCollapsed ? "⊞ 全展开" : "⊟ 全折叠")}</button>`
        : "";
      const manageBtn = enableCustom
        ? `<button type="button" class="ag-manage-btn" title="新建、重命名自定义分类，并自由拖动/分配条目归属" onclick="AssetGroups.openManager('${_escJs(viewId)}')">${compact ? "🗂️" : "🗂️ 自定义分类"}${customCnt ? ` <span class="ag-manage-cnt">${customCnt}</span>` : ""}</button>`
        : "";
      toolbarHtml = `
        <div class="ag-toolbar ${compact ? "compact" : ""}">
          <div class="ag-search-row">
            <input id="agSearch_${_esc(viewId)}" class="ag-search" type="search" value="${_esc(getSearch(viewId))}" placeholder="${_esc(opts.searchPlaceholder || "筛选名称、世界观、标签…")}" oninput="AssetGroups.setSearch('${_escJs(viewId)}', this.value)" />
            ${toggleAllBtn}
            ${manageBtn}
          </div>
          ${pillsHtml ? `<div class="ag-pills">${pillsHtml}</div>` : ""}
        </div>
      `;
    }

    if (!visibleGroups.length) {
      return `${toolbarHtml}<div class="ag-empty">未找到符合筛选条件的条目 🐾</div>`;
    }

    if (allGroups.length === 1 && !opts.alwaysShowHeader && !allGroups[0].custom) {
      return `${toolbarHtml}${opts.renderItems(visibleGroups[0].items, visibleGroups[0])}`;
    }

    const groupsHtml = visibleGroups.map((g, idx) => {
      const defCol = !q && allGroups.length > 1 && totalItems >= 6 && !g.custom && !g.priority && idx > 0;
      const collapsed = q ? false : isGroupCollapsed(viewId, g.key, defCol);
      return `
        <section class="ag-group ${compact ? "compact" : ""} ${collapsed ? "is-collapsed" : "is-open"}" data-ag-group="${_esc(g.key)}">
          <button type="button" class="ag-group-head" onclick="AssetGroups.toggleGroup('${_escJs(viewId)}','${_escJs(g.key)}',${defCol ? "true" : "false"})" aria-expanded="${collapsed ? "false" : "true"}">
            <span class="ag-caret">${collapsed ? "▶" : "▼"}</span>
            <span class="ag-group-icon">${_esc(g.icon)}</span>
            <span class="ag-group-label">${_esc(g.label)}</span>
            ${!compact && g.custom ? `<span class="ag-custom-badge">自定义</span>` : ""}
            <span class="ag-count">${g.items.length}</span>
          </button>
          ${collapsed ? "" : `<div class="ag-group-body">${opts.renderItems(g.items, g)}</div>`}
        </section>
      `;
    }).join("");

    return `<div class="ag-wrap ${compact ? "compact" : ""}">${toolbarHtml}<div class="ag-groups">${groupsHtml}</div></div>`;
  }

  /* ---- Interactive Custom Category Manager Modal ---- */
  function _ensureManagerEl() {
    let el = document.getElementById("agManagerBackdrop");
    if (el) return el;
    el = document.createElement("div");
    el.id = "agManagerBackdrop";
    el.className = "ag-modal-backdrop hidden";
    el.innerHTML = `<div class="ag-modal" role="dialog" aria-modal="true" aria-label="自定义分类管理"></div>`;
    el.addEventListener("click", (ev) => {
      if (ev.target === el) closeManager();
    });
    document.body.appendChild(el);
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && _mgrState.open) {
        closeManager();
      }
    });
    return el;
  }

  function openManager(viewId, overrideMeta) {
    const vid = String(viewId || "").trim().toLowerCase();
    if (!vid) return;
    if (overrideMeta && typeof overrideMeta === "object") {
      if (typeof overrideMeta.onRerender === "function") {
        _callbacks[vid] = overrideMeta.onRerender;
      }
      _viewMeta[vid] = {
        viewTitle: String(overrideMeta.viewTitle || (_viewMeta[vid] && _viewMeta[vid].viewTitle) || vid),
        items: Array.isArray(overrideMeta.items) ? overrideMeta.items : ((_viewMeta[vid] && _viewMeta[vid].items) || []),
      };
    }
    _mgrState.open = true;
    _mgrState.viewId = vid;
    _mgrState.editingGroupId = "";
    _mgrState.itemQuery = "";
    _mgrState.selectedIds = new Set();
    _mgrState.busy = false;
    const backdrop = _ensureManagerEl();
    backdrop.classList.remove("hidden");
    _renderManager();
  }

  function closeManager() {
    _mgrState.open = false;
    const backdrop = document.getElementById("agManagerBackdrop");
    if (backdrop) backdrop.classList.add("hidden");
  }

  function _pickIcon(icon) {
    _mgrState.newIcon = String(icon || "📁");
    const inp = document.getElementById("agNewGroupIcon");
    if (inp) inp.value = _mgrState.newIcon;
    document.querySelectorAll(".ag-icon-chip").forEach((b) => {
      b.classList.toggle("active", b.dataset.icon === _mgrState.newIcon);
    });
  }

  function _renderManager() {
    const backdrop = _ensureManagerEl();
    const modal = backdrop.querySelector(".ag-modal");
    if (!modal) return;
    const prevBody = modal.querySelector(".ag-modal-body");
    const prevItemList = modal.querySelector(".ag-mgr-item-list");
    const savedBodyScroll = prevBody ? prevBody.scrollTop : 0;
    const savedItemScroll = prevItemList ? prevItemList.scrollTop : 0;
    const vid = _mgrState.viewId;
    const meta = _viewMeta[vid] || { viewTitle: vid, items: [] };
    const cfg = getViewConfig(vid);
    const groups = cfg.groups;
    const assignments = cfg.assignments;
    const countByGid = Object.create(null);
    Object.keys(assignments).forEach((iid) => {
      const gid = assignments[iid];
      countByGid[gid] = (countByGid[gid] || 0) + 1;
    });

    const itemQ = _mgrState.itemQuery.trim().toLowerCase();
    const allItems = meta.items || [];
    const shownItems = allItems.filter((it) => {
      if (!itemQ) return true;
      return `${it.label} ${it.id} ${it.autoLabel}`.toLowerCase().includes(itemQ);
    });

    const groupRowsHtml = groups.length
      ? groups.map((g, idx) => {
          const isEdit = _mgrState.editingGroupId === g.id;
          const cnt = countByGid[g.id] || 0;
          if (isEdit) {
            return `
              <div class="ag-mgr-group-row editing">
                <input id="agEditIcon_${_esc(g.id)}" class="ag-icon-inp" type="text" value="${_esc(g.icon || "📁")}" maxlength="8" />
                <input id="agEditLabel_${_esc(g.id)}" class="ag-text-inp" type="text" value="${_esc(g.label)}" maxlength="24" onkeydown="if(event.key==='Enter')AssetGroups._saveEditGroup('${_escJs(g.id)}')" />
                <button type="button" class="btn sm primary" onclick="AssetGroups._saveEditGroup('${_escJs(g.id)}')">保存</button>
                <button type="button" class="btn sm" onclick="AssetGroups._cancelEditGroup()">取消</button>
              </div>
            `;
          }
          return `
            <div class="ag-mgr-group-row">
              <span class="ag-mgr-gicon">${_esc(g.icon || "📁")}</span>
              <span class="ag-mgr-glabel">${_esc(g.label)}</span>
              <span class="ag-count">${cnt} 项</span>
              <div class="ag-mgr-gactions">
                <button type="button" class="btn sm" ${idx === 0 ? "disabled" : ""} title="上移" onclick="AssetGroups._moveGroup('${_escJs(g.id)}', -1)">↑</button>
                <button type="button" class="btn sm" ${idx === groups.length - 1 ? "disabled" : ""} title="下移" onclick="AssetGroups._moveGroup('${_escJs(g.id)}', 1)">↓</button>
                <button type="button" class="btn sm" title="重命名 / 改图标" onclick="AssetGroups._startEditGroup('${_escJs(g.id)}')">✏️</button>
                <button type="button" class="btn sm danger" title="删除分组（不会删除任何资产）" onclick="AssetGroups._deleteGroup('${_escJs(g.id)}','${_escJs(g.label)}')">🗑️</button>
              </div>
            </div>
          `;
        }).join("")
      : `<div class="ag-empty">还没有自定义分组～在上方输入名称点「＋ 新建分组」就能开始自己分类啦 🐾</div>`;

    const selCount = _mgrState.selectedIds.size;
    const itemRowsHtml = shownItems.length
      ? shownItems.map((it) => {
          const curGid = assignments[it.id] || "";
          const validCurGid = groups.some((g) => g.id === curGid) ? curGid : "";
          const checked = _mgrState.selectedIds.has(it.id);
          const optHtml = `<option value="" ${!validCurGid ? "selected" : ""}>自动：${_esc(it.autoLabel)}</option>` +
            groups.map((g) => `<option value="${_esc(g.id)}" ${validCurGid === g.id ? "selected" : ""}>${_esc(g.icon || "📁")} ${_esc(g.label)}</option>`).join("");
          return `
            <div class="ag-mgr-item-row ${validCurGid ? "is-assigned" : ""}">
              <label class="ag-mgr-item-check">
                <input type="checkbox" ${checked ? "checked" : ""} onchange="AssetGroups._toggleSelectItem('${_escJs(it.id)}', this.checked)" />
                <span class="ag-mgr-item-name" title="${_esc(it.label)}">${_esc(it.label)}</span>
              </label>
              <select class="ag-mgr-item-sel" onchange="AssetGroups._assignSingle('${_escJs(it.id)}', this.value)" ${!groups.length ? "disabled" : ""}>
                ${optHtml}
              </select>
            </div>
          `;
        }).join("")
      : `<div class="ag-empty">当前筛选无匹配条目</div>`;

    modal.innerHTML = `
      <div class="ag-modal-head">
        <div>
          <div class="ag-modal-title">🗂️ 自定义分类 · ${_esc(meta.viewTitle)}</div>
          <div class="ag-modal-sub">自由新建/排序分组，把条目归进你喜欢的文件夹；删除分组不会删除任何资产。</div>
        </div>
        <button type="button" class="ag-modal-close" aria-label="关闭" onclick="AssetGroups.closeManager()">✕</button>
      </div>
      <div class="ag-modal-body">
        <div class="ag-mgr-section">
          <div class="ag-mgr-sec-title">① 新建与管理自定义分组</div>
          <div class="ag-create-row">
            <input id="agNewGroupIcon" class="ag-icon-inp" type="text" value="${_esc(_mgrState.newIcon)}" maxlength="8" title="分组图标" oninput="AssetGroups._setNewIcon(this.value)" />
            <input id="agNewGroupLabel" class="ag-text-inp" type="text" maxlength="24" placeholder="输入新分组名，如：最爱常玩 / 二创自设" onkeydown="if(event.key==='Enter')AssetGroups._createGroup()" />
            <button type="button" class="btn primary sm" onclick="AssetGroups._createGroup()">＋ 新建分组</button>
          </div>
          <div class="ag-icon-chips">
            ${QUICK_ICONS.map((ic) => `<button type="button" class="ag-icon-chip ${ic === _mgrState.newIcon ? "active" : ""}" data-icon="${_esc(ic)}" onclick="AssetGroups._pickIcon('${_escJs(ic)}')">${_esc(ic)}</button>`).join("")}
          </div>
          <div class="ag-mgr-group-list">${groupRowsHtml}</div>
        </div>

        <div class="ag-mgr-section">
          <div class="ag-mgr-sec-title">② 分配条目归属（共 ${allItems.length} 项）</div>
          ${!groups.length ? `<div class="ag-mgr-hint">💡 先在上方新建至少一个分组，即可逐条或批量移动条目。</div>` : `
            <div class="ag-batch-bar">
              <input id="agMgrItemSearch" class="ag-text-inp" type="search" value="${_esc(_mgrState.itemQuery)}" placeholder="搜索本页条目…" oninput="AssetGroups._setItemQuery(this.value)" />
              <div class="ag-batch-actions">
                <button type="button" class="btn sm" onclick="AssetGroups._selectAllShown(true)">全选</button>
                <button type="button" class="btn sm" onclick="AssetGroups._selectAllShown(false)">清空</button>
                <select id="agBatchTarget" class="ag-mgr-item-sel">
                  <option value="">恢复智能自动分类</option>
                  ${groups.map((g) => `<option value="${_esc(g.id)}">${_esc(g.icon || "📁")} ${_esc(g.label)}</option>`).join("")}
                </select>
                <button type="button" class="btn sm primary" id="agBatchApplyBtn" ${selCount === 0 ? "disabled" : ""} onclick="AssetGroups._applyBatchAssign()">移入所选 (${selCount})</button>
              </div>
            </div>
          `}
          <div class="ag-mgr-item-list">${itemRowsHtml}</div>
        </div>
      </div>
      <div class="ag-modal-foot">
        ${hasCustomConfig(vid)
          ? `<button type="button" class="btn sm danger" onclick="AssetGroups._resetView()">↺ 恢复本页全自动分类</button>`
          : `<span class="ag-modal-foot-tip">所有自定义分类自动同步 PC 与手机端</span>`}
        <button type="button" class="btn primary sm" onclick="AssetGroups.closeManager()">完成</button>
      </div>
    `;
    const nextBody = modal.querySelector(".ag-modal-body");
    const nextItemList = modal.querySelector(".ag-mgr-item-list");
    if (nextBody && savedBodyScroll > 0) nextBody.scrollTop = savedBodyScroll;
    if (nextItemList && savedItemScroll > 0) nextItemList.scrollTop = savedItemScroll;
  }

  async function _createGroup() {
    const labelEl = document.getElementById("agNewGroupLabel");
    const iconEl = document.getElementById("agNewGroupIcon");
    const label = labelEl ? labelEl.value.trim() : "";
    const icon = iconEl ? iconEl.value.trim() : _mgrState.newIcon;
    if (!label) {
      _toast("请输入新分组名称");
      if (labelEl) labelEl.focus();
      return;
    }
    try {
      await mutate("create_group", { view_id: _mgrState.viewId, label, icon: icon || "📁" });
      _toast(`已新建分组「${icon || "📁"} ${label}」`);
      _renderManager();
      const nextInp = document.getElementById("agNewGroupLabel");
      if (nextInp) nextInp.focus();
    } catch (e) {
      _toast(e.message || "新建分组失败");
    }
  }

  function _startEditGroup(gid) {
    _mgrState.editingGroupId = gid;
    _renderManager();
  }

  function _cancelEditGroup() {
    _mgrState.editingGroupId = "";
    _renderManager();
  }

  async function _saveEditGroup(gid) {
    const iconEl = document.getElementById(`agEditIcon_${gid}`);
    const labelEl = document.getElementById(`agEditLabel_${gid}`);
    const label = labelEl ? labelEl.value.trim() : "";
    const icon = iconEl ? iconEl.value.trim() : "📁";
    if (!label) return _toast("分组名称不能为空");
    try {
      await mutate("rename_group", { view_id: _mgrState.viewId, group_id: gid, label, icon: icon || "📁" });
      _mgrState.editingGroupId = "";
      _toast("已更新分组");
      _renderManager();
    } catch (e) {
      _toast(e.message || "更新失败");
    }
  }

  async function _deleteGroup(gid, label) {
    if (!confirm(`确定删除分组「${label}」吗？\n\n放心：不会删除任何剧本/角色/书本，原条目会自动回到智能分类。`)) return;
    try {
      await mutate("delete_group", { view_id: _mgrState.viewId, group_id: gid });
      if (getFilter(_mgrState.viewId) === gid) setFilter(_mgrState.viewId, "all");
      _toast(`已删除分组「${label}」`);
      _renderManager();
    } catch (e) {
      _toast(e.message || "删除失败");
    }
  }

  async function _moveGroup(gid, delta) {
    const cfg = getViewConfig(_mgrState.viewId);
    const ids = cfg.groups.map((g) => g.id);
    const idx = ids.indexOf(gid);
    const target = idx + delta;
    if (idx < 0 || target < 0 || target >= ids.length) return;
    ids.splice(idx, 1);
    ids.splice(target, 0, gid);
    try {
      await mutate("reorder_groups", { view_id: _mgrState.viewId, group_ids: ids });
      _renderManager();
    } catch (e) {
      _toast(e.message || "排序失败");
    }
  }

  async function _assignSingle(itemId, groupId) {
    try {
      await mutate("assign_items", {
        view_id: _mgrState.viewId,
        item_ids: [itemId],
        group_id: groupId || "",
      });
      _renderManager();
    } catch (e) {
      _toast(e.message || "移动失败");
    }
  }

  function _toggleSelectItem(itemId, checked) {
    if (checked) _mgrState.selectedIds.add(itemId);
    else _mgrState.selectedIds.delete(itemId);
    const btn = document.getElementById("agBatchApplyBtn");
    if (btn) {
      const n = _mgrState.selectedIds.size;
      btn.disabled = n === 0;
      btn.textContent = `移入所选 (${n})`;
    }
  }

  function _selectAllShown(flag) {
    const meta = _viewMeta[_mgrState.viewId] || { items: [] };
    const q = _mgrState.itemQuery.trim().toLowerCase();
    for (const it of meta.items) {
      if (!q || `${it.label} ${it.id} ${it.autoLabel}`.toLowerCase().includes(q)) {
        if (flag) _mgrState.selectedIds.add(it.id);
        else _mgrState.selectedIds.delete(it.id);
      }
    }
    _renderManager();
  }

  async function _applyBatchAssign() {
    const sel = document.getElementById("agBatchTarget");
    const targetGid = sel ? sel.value : "";
    const ids = Array.from(_mgrState.selectedIds);
    if (!ids.length) return;
    try {
      await mutate("assign_items", {
        view_id: _mgrState.viewId,
        item_ids: ids,
        group_id: targetGid || "",
      });
      _mgrState.selectedIds.clear();
      _toast(targetGid ? `已将 ${ids.length} 项移入自定义分组` : `已将 ${ids.length} 项恢复智能自动分类`);
      _renderManager();
    } catch (e) {
      _toast(e.message || "批量移动失败");
    }
  }

  async function _resetView() {
    const meta = _viewMeta[_mgrState.viewId] || { viewTitle: _mgrState.viewId };
    if (!confirm(`确定清空「${meta.viewTitle}」的所有自定义分组并恢复全自动分类吗？\n\n不会删除任何实际资产。`)) return;
    try {
      await mutate("reset_view", { view_id: _mgrState.viewId });
      setFilter(_mgrState.viewId, "all");
      _toast("已恢复本页全自动分类");
      _renderManager();
    } catch (e) {
      _toast(e.message || "重置失败");
    }
  }

  function _setItemQuery(val) {
    _mgrState.itemQuery = String(val || "");
    const pos = document.activeElement && document.activeElement.id === "agMgrItemSearch"
      ? document.activeElement.selectionStart
      : null;
    _renderManager();
    const inp = document.getElementById("agMgrItemSearch");
    if (inp) {
      inp.focus();
      if (pos !== null && typeof inp.setSelectionRange === "function") {
        try { inp.setSelectionRange(pos, pos); } catch (_) {}
      }
    }
  }

  function _setNewIcon(val) {
    _mgrState.newIcon = String(val || "📁").slice(0, 8);
  }

  global.AssetGroups = {
    syncFromData,
    getViewConfig,
    hasCustomConfig,
    resolveItemGroup,
    normalizeWorldGroup,
    buildScenarioLinkMaps,
    isGroupCollapsed,
    setGroupCollapsed,
    toggleGroup,
    setFilter,
    getFilter,
    setSearch,
    getSearch,
    toggleAll,
    mutate,
    renderGroupedView,
    openManager,
    closeManager,
    _pickIcon,
    _setNewIcon,
    _createGroup,
    _startEditGroup,
    _cancelEditGroup,
    _saveEditGroup,
    _deleteGroup,
    _moveGroup,
    _assignSingle,
    _toggleSelectItem,
    _selectAllShown,
    _applyBatchAssign,
    _resetView,
    _setItemQuery,
  };
})(window);
