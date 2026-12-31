(function () {
  "use strict";

  const THEME_KEY = "agy_tavern_theme_v1";
  const PREFS_KEY = "agy_reader_prefs_v1";
  const GUIDE_KEY = "agy_reader_guide_v1";
  const THEMES = [
    { id: "midnight", label: "午夜", swatch: "#0c0e17", night: true },
    { id: "dusk", label: "暮灰", swatch: "#1c1f2b", night: true },
    { id: "parchment", label: "羊皮纸", swatch: "#f3ede0", night: false },
    { id: "daylight", label: "日间", swatch: "#f2f5fb", night: false },
    { id: "matcha", label: "抹茶", swatch: "#e8f0e7", night: false },
  ];
  const PAGE_MODES = [
    { id: "scroll", label: "上下滚动" },
    { id: "slide", label: "左右平移" },
    { id: "cover", label: "左右覆盖" },
    { id: "none", label: "无动画" },
  ];
  const FONT_FAMILIES = [
    { id: "sans", label: "黑体" },
    { id: "serif", label: "宋体" },
    { id: "kaiti", label: "楷体" },
  ];
  const ORIENTATIONS = [
    { id: "portrait", label: "竖屏" },
    { id: "landscape", label: "横屏" },
    { id: "auto", label: "跟随系统" },
  ];
  const COVER_PALETTES = [
    ["#3e366b", "#1d1836"], ["#2f4c68", "#162536"], ["#5a3b52", "#2a1927"],
    ["#2d574c", "#152b25"], ["#634a2e", "#2e2114"], ["#3e4666", "#1d2236"],
  ];

  const S = {
    view: "shelf", shelfTab: "novels", shelfCat: "all", theaterCollapsed: {}, live: null, progressMap: {}, metaMap: {},
    coverTargetNovelId: "", novel: null, novelReqSeq: 0, tocCache: {}, menuVisible: false, moreOpen: false,
    streaming: false, abortCtrl: null, toastTimer: null, saveTimer: null, lastScrollY: 0, isComposing: false,
    prefs: {
      fontSize: 18, customFontSize: false, lineHeight: 1.75, fontFamily: "sans", moyu: false,
      pageMode: "scroll", brightness: 100, eyeCare: false, hideStatusBar: false,
      lastDayTheme: "parchment", lastNightTheme: "midnight", tocOrder: "asc",
      orientation: "auto", wideLayout: "single", landscapeAvoidCutout: false, pagerHeaderBar: true,
    },
  };
  const defaultFontSize = () => (window.matchMedia && window.matchMedia("(min-width: 900px) and (hover: hover)").matches ? 17 : 18);

  const $ = (id) => document.getElementById(id);
  const clampNum = (v, lo, hi, fb) => {
    if (v === null || v === undefined || v === "" || typeof v === "boolean" || (typeof v === "string" && !v.trim())) return fb;
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : fb;
  };

  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === undefined || v === null || v === false) continue;
        if (k === "cls") node.className = String(v);
        else if (k === "data") Object.assign(node.dataset, v);
        else if (k === "style") Object.assign(node.style, v);
        else if (k === "on") Object.entries(v).forEach(([ev, fn]) => node.addEventListener(ev, fn));
        else if (k in node) node[k] = v;
        else node.setAttribute(k, String(v));
      }
    }
    for (const ch of children.flat()) {
      if (ch === undefined || ch === null || ch === false) continue;
      node.appendChild(typeof ch === "string" || typeof ch === "number" ? document.createTextNode(String(ch)) : ch);
    }
    return node;
  }

  const clearEl = (node) => { while (node && node.firstChild) node.removeChild(node.firstChild); };
  function showToast(msg, ms) {
    const box = $("readerToast");
    if (!box) return;
    box.textContent = String(msg || "");
    box.classList.remove("hidden");
    if (S.toastTimer) clearTimeout(S.toastTimer);
    S.toastTimer = setTimeout(() => box.classList.add("hidden"), ms || 2400);
  }

  function readPersistentItem(key) {
    try {
      const bridge = window.AgyAndroid;
      if (bridge && typeof bridge.getSharedPref === "function") {
        const nativeVal = String(bridge.getSharedPref(key) || "");
        if (nativeVal) {
          try { localStorage.setItem(key, nativeVal); } catch (_) {}
          return nativeVal;
        }
      }
    } catch (_) {}
    try {
      const localVal = localStorage.getItem(key);
      if (localVal) {
        try {
          const bridge = window.AgyAndroid;
          if (bridge && typeof bridge.setSharedPref === "function") {
            bridge.setSharedPref(key, localVal);
          }
        } catch (_) {}
        return localVal;
      }
    } catch (_) {}
    return null;
  }

  function writePersistentItem(key, value) {
    const strVal = String(value == null ? "" : value);
    try { localStorage.setItem(key, strVal); } catch (_) {}
    try {
      const bridge = window.AgyAndroid;
      if (bridge && typeof bridge.setSharedPref === "function") {
        bridge.setSharedPref(key, strVal);
      }
    } catch (_) {}
  }

  function loadPrefs() {
    S.prefs.fontSize = defaultFontSize();
    try {
      const raw = readPersistentItem(PREFS_KEY);
      const p = JSON.parse(raw || "null");
      if (p && typeof p === "object") {
        S.prefs.customFontSize = Boolean(p.customFontSize);
        if (S.prefs.customFontSize) S.prefs.fontSize = clampNum(p.fontSize, 14, 36, S.prefs.fontSize);
        S.prefs.lineHeight = clampNum(p.lineHeight, 1.5, 2.2, 1.75);
        S.prefs.fontFamily = FONT_FAMILIES.some((f) => f.id === p.fontFamily) ? p.fontFamily : "sans";
        S.prefs.moyu = Boolean(p.moyu);
        S.prefs.pageMode = PAGE_MODES.some((m) => m.id === p.pageMode) ? p.pageMode : "scroll";
        S.prefs.brightness = clampNum(p.brightness, 35, 100, 100);
        S.prefs.eyeCare = Boolean(p.eyeCare);
        S.prefs.hideStatusBar = Boolean(p.hideStatusBar);
        if (THEMES.some((t) => t.id === p.lastDayTheme && !t.night)) S.prefs.lastDayTheme = p.lastDayTheme;
        if (THEMES.some((t) => t.id === p.lastNightTheme && t.night)) S.prefs.lastNightTheme = p.lastNightTheme;
        S.prefs.tocOrder = p.tocOrder === "desc" ? "desc" : "asc";
        S.prefs.orientation = ORIENTATIONS.some((o) => o.id === p.orientation) ? p.orientation : "auto";
        S.prefs.wideLayout = p.wideLayout === "dual" ? "dual" : "single";
        S.prefs.landscapeAvoidCutout = Boolean(p.landscapeAvoidCutout);
        S.prefs.pagerHeaderBar = p.pagerHeaderBar !== false;
      }
    } catch (_) {}
    applyPrefs();
  }

  function applyPrefs() {
    const root = document.documentElement;
    if (S.prefs.customFontSize) root.style.setProperty("--reader-font-size", clampNum(S.prefs.fontSize, 14, 36, 18) + "px");
    else root.style.removeProperty("--reader-font-size");
    root.style.setProperty("--reader-line-height", String(S.prefs.lineHeight));
    if (S.prefs.fontFamily === "serif" || S.prefs.fontFamily === "kaiti") root.dataset.readerFont = S.prefs.fontFamily;
    else delete root.dataset.readerFont;
    if (S.prefs.moyu) root.dataset.moyu = "1";
    else delete root.dataset.moyu;
    const baseDim = (100 - clampNum(S.prefs.brightness, 35, 100, 100)) / 100;
    const totalDim = S.prefs.eyeCare ? Math.min(0.75, baseDim + 0.16) : baseDim;
    root.style.setProperty("--reader-dim-opacity", totalDim.toFixed(3));
    if (S.prefs.eyeCare) root.dataset.eyeCare = "1";
    else delete root.dataset.eyeCare;
    root.classList.toggle("landscape-avoid-cutout", Boolean(S.prefs.landscapeAvoidCutout));
    root.classList.toggle("pager-classic-minimal", S.prefs.pagerHeaderBar === false);
    writePersistentItem(PREFS_KEY, JSON.stringify(S.prefs));
    syncNativeSystemBars();
    const rv = $("readerView");
    const isNovelReading = S.view === "novel" || Boolean(rv && !rv.classList.contains("hidden") && rv.dataset.legadoOnline === "1");
    if (window.ReaderPager && isNovelReading) window.ReaderPager.relayoutPreserve();
  }

  window.__agyReaderPrefs = {
    getPageMode() {
      return PAGE_MODES.some((m) => m.id === S.prefs.pageMode) ? S.prefs.pageMode : "scroll";
    },
    setPageMode(mode) {
      if (!PAGE_MODES.some((m) => m.id === mode)) return S.prefs.pageMode;
      S.prefs.pageMode = mode;
      writePersistentItem(PREFS_KEY, JSON.stringify(S.prefs));
      return S.prefs.pageMode;
    },
    readItem: readPersistentItem,
    writeItem: writePersistentItem,
    getOrientation() {
      return ORIENTATIONS.some((o) => o.id === S.prefs.orientation) ? S.prefs.orientation : "auto";
    },
    getWideLayout() {
      return S.prefs.wideLayout === "dual" ? "dual" : "single";
    },
    getPagerHeaderBar() {
      return S.prefs.pagerHeaderBar !== false;
    },
  };

  function _getEffectiveDimAlpha() {
    const baseDim = (100 - clampNum(S.prefs.brightness, 35, 100, 100)) / 100;
    return S.prefs.eyeCare ? Math.min(0.75, baseDim + 0.16) : baseDim;
  }

  function _blendDimmedHex(hex, dimAlpha, eyeCare) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
    if (!m) return { hex: "#0c0e17", isLight: false };
    const n = parseInt(m[1], 16);
    const r0 = (n >> 16) & 255;
    const g0 = (n >> 8) & 255;
    const b0 = n & 255;
    const a = clampNum(dimAlpha, 0, 0.85, 0);
    const ovR = eyeCare ? 24 : 0;
    const ovG = eyeCare ? 16 : 0;
    const ovB = eyeCare ? 6 : 0;
    const r = Math.min(255, Math.max(0, Math.round(r0 * (1 - a) + ovR * a)));
    const g = Math.min(255, Math.max(0, Math.round(g0 * (1 - a) + ovG * a)));
    const b = Math.min(255, Math.max(0, Math.round(b0 * (1 - a) + ovB * a)));
    const toHex = (c) => c.toString(16).padStart(2, "0");
    const luma = 0.299 * r + 0.587 * g + 0.114 * b;
    return { hex: "#" + toHex(r) + toHex(g) + toHex(b), isLight: luma >= 150 };
  }

  function syncNativeSystemBars() {
    const themeId = getCurrentTheme();
    const found = THEMES.find((x) => x.id === themeId) || THEMES[0];
    const rawHex = found ? found.swatch : "#0c0e17";
    const dimmed = _blendDimmedHex(rawHex, _getEffectiveDimAlpha(), Boolean(S.prefs.eyeCare));
    const bgHex = dimmed.hex;
    const isLightBg = dimmed.isLight;
    const tcMeta = document.getElementById("themeColorMeta");
    if (tcMeta) tcMeta.setAttribute("content", bgHex);
    const bridge = window.AgyAndroid;
    if (!bridge) return;
    try {
      if (typeof bridge.setSystemBarStyle === "function") {
        bridge.setSystemBarStyle(bgHex, isLightBg);
      }
      if (typeof bridge.setImmersiveStatusBar === "function") {
        const rv = $("readerView");
        const inReading = Boolean(rv && !rv.classList.contains("hidden"));
        bridge.setImmersiveStatusBar(Boolean(S.prefs.hideStatusBar && inReading));
      }
    } catch (_) {}
  }
  window.__agySyncNativeBars = syncNativeSystemBars;

  function isNightTheme(themeId) {
    const found = THEMES.find((t) => t.id === themeId);
    return found ? Boolean(found.night) : true;
  }

  function getCurrentTheme() {
    try {
      const t = readPersistentItem(THEME_KEY);
      if (t && THEMES.some((x) => x.id === t)) return t;
    } catch (_) {}
    return "midnight";
  }

  function setTheme(themeId) {
    const found = THEMES.find((x) => x.id === themeId);
    if (!found) return;
    if (themeId === "midnight") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = themeId;
    if (found.night) S.prefs.lastNightTheme = themeId;
    else S.prefs.lastDayTheme = themeId;
    writePersistentItem(THEME_KEY, themeId);
    writePersistentItem(PREFS_KEY, JSON.stringify(S.prefs));
    syncNativeSystemBars();
    if (S.view === "novel") renderReaderBottomBar();
  }

  function toggleDayNightTheme() {
    const cur = getCurrentTheme();
    const next = isNightTheme(cur) ? S.prefs.lastDayTheme : S.prefs.lastNightTheme;
    setTheme(next);
    showToast(isNightTheme(next) ? "已切换夜间护眼主题" : "已切换日间阅读主题", 1600);
  }

  function paletteFor(seed) {
    let hash = 0;
    const str = String(seed || "");
    for (let i = 0; i < str.length; i++) hash = ((hash << 5) - hash + str.charCodeAt(i)) | 0;
    return COVER_PALETTES[Math.abs(hash) % COVER_PALETTES.length];
  }

  function formatRelTime(iso) {
    if (!iso) return "";
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts)) return String(iso).slice(0, 10);
    const diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return "刚刚";
    if (diff < 3600) return Math.floor(diff / 60) + " 分钟前";
    if (diff < 86400) return Math.floor(diff / 3600) + " 小时前";
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + " 天前";
    return String(iso).slice(0, 10);
  }

  async function apiGet(url) {
    const resp = await fetch(url, { credentials: "same-origin", cache: "no-store" });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || "请求失败 (" + resp.status + ")");
    return data;
  }

  async function apiPost(url, payload) {
    const resp = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || "请求失败 (" + resp.status + ")");
    return data;
  }

  async function refreshLiveState() { S.live = await apiGet("/api/live"); if (S.live && S.live.asset_groups) S.assetGroups = S.live.asset_groups; return S.live; }
  function _getAssetViewCfg(viewId) {
    const vid = String(viewId || "novels").toLowerCase();
    const src = (S.assetGroups && S.assetGroups.views) || (S.live && S.live.asset_groups && S.live.asset_groups.views) || {};
    const v = src[vid];
    if (!v || typeof v !== "object") return { groups: [], assignments: {} };
    return {
      groups: Array.isArray(v.groups) ? v.groups : [],
      assignments: (v.assignments && typeof v.assignments === "object") ? v.assignments : {},
    };
  }
  async function _mutateAssetGroups(action, payload) {
    const res = await apiPost("/api/asset_groups", Object.assign({ action }, payload || {}));
    if (res && res.asset_groups) {
      S.assetGroups = res.asset_groups;
      if (S.live) S.live.asset_groups = res.asset_groups;
    }
    return res;
  }
  function _applyShelfCatFilter() {
    const cat = S.shelfCat || "all";
    const gridEl = $("shelfGrid");
    if (!gridEl) return;
    const isCustomCat = String(cat).startsWith("cg_");
    const novelCfg = _getAssetViewCfg("novels");
    let visibleOnline = 0;
    gridEl.querySelectorAll(".legado-online-book-wrap, .book-card-wrap, .book-card").forEach((el) => {
      if (el.classList.contains("book-card") && (el.closest(".book-card-wrap") || el.closest(".legado-online-book-wrap"))) return;
      let itemCat = el.dataset.shelfCat || "";
      if (!itemCat) {
        if (el.classList.contains("legado-online-book-wrap") || el.dataset.origin === "online" || el.classList.contains("online-book-wrap") || el.querySelector("[data-online-book-id]")) {
          itemCat = "online";
        } else {
          itemCat = "local";
        }
      }
      const bookKey = el.dataset.bookKey || "";
      const assignedGid = (bookKey && novelCfg.assignments[bookKey]) || "";
      const show = isCustomCat
        ? (assignedGid === cat)
        : (cat === "all" || itemCat === cat);
      el.style.display = show ? "" : "none";
      if (show && itemCat === "online") visibleOnline += 1;
    });
    gridEl.querySelectorAll(".legado-online-bar").forEach((bar) => {
      bar.style.display = (cat === "all" || (cat === "online" && visibleOnline > 0) || (isCustomCat && visibleOnline > 0)) ? "" : "none";
    });
  }
  function openGroupsSheet(viewId) {
    const vid = String(viewId || "novels").toLowerCase();
    const isNovels = vid === "novels";
    const title = isNovels ? "🗂️ 自定义书架分组" : "🗂️ 自定义剧场分组";
    const quickIcons = ["⭐", "📁", "🔥", "🌙", "⚔️", "☯️", "🌆", "🎭", "📚", "💖"];
    let pickedIcon = "⭐";
    openSheet(title, (body) => {
      const cfg = _getAssetViewCfg(vid);
      const groups = cfg.groups;
      const assignments = cfg.assignments;
      const iconInp = h("input", { cls: "field-input rg-icon-inp", type: "text", value: pickedIcon, maxLength: 8 });
      const nameInp = h("input", {
        cls: "field-input",
        type: "text",
        maxLength: 24,
        placeholder: isNovels ? "新建书架分组（如 追更 / 最爱）" : "新建剧场分组（如 常玩 / 二创）",
        on: {
          keydown: (ev) => {
            if (ev.key === "Enter") {
              ev.preventDefault();
              addBtn.click();
            }
          },
        },
      });
      const addBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        on: {
          click: async () => {
            const label = nameInp.value.trim();
            if (!label) { showToast("请输入分组名称"); nameInp.focus(); return; }
            try {
              await _mutateAssetGroups("create_group", { view_id: vid, label, icon: iconInp.value.trim() || "📁" });
              showToast("已新建分组「" + label + "」");
              renderShelf();
              if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false);
              openGroupsSheet(vid);
            } catch (e) { showToast("新建失败：" + e.message, 3200); }
          },
        },
      }, "＋ 新建");

      const iconRow = h("div", { cls: "rg-icon-chips" }, quickIcons.map((ic) => h("button", {
        cls: "rg-icon-chip" + (ic === pickedIcon ? " active" : ""),
        type: "button",
        on: {
          click: () => {
            pickedIcon = ic;
            iconInp.value = ic;
            iconRow.querySelectorAll(".rg-icon-chip").forEach((b) => b.classList.toggle("active", b.textContent === ic));
          },
        },
      }, ic)));

      const groupList = h("div", { cls: "rg-group-list" });
      if (!groups.length) {
        groupList.append(h("div", { cls: "entity-sub" }, "还没有自定义分组～在上方输入名称新建一个就能自由归类啦。"));
      } else {
        groups.forEach((g) => {
          const cnt = Object.values(assignments).filter((v) => v === g.id).length;
          groupList.append(h("div", { cls: "rg-group-row" },
            h("span", { cls: "rg-glabel" }, (g.icon || "📁") + " " + g.label + " (" + cnt + ")"),
            h("button", {
              cls: "pill-opt", type: "button",
              on: {
                click: async () => {
                  const next = window.prompt("重命名分组：", g.label);
                  if (!next || !next.trim() || next.trim() === g.label) return;
                  try {
                    await _mutateAssetGroups("rename_group", { view_id: vid, group_id: g.id, label: next.trim(), icon: g.icon || "📁" });
                    renderShelf();
                    if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false);
                    openGroupsSheet(vid);
                  } catch (e) { showToast("改名失败：" + e.message, 3200); }
                },
              },
            }, "改名"),
            h("button", {
              cls: "pill-opt", type: "button",
              on: {
                click: async () => {
                  if (!window.confirm("确定删除分组「" + g.label + "」？\n不会删除任何书籍/存档，条目会回到默认分类。")) return;
                  try {
                    await _mutateAssetGroups("delete_group", { view_id: vid, group_id: g.id });
                    if (S.shelfCat === g.id) S.shelfCat = "all";
                    renderShelf();
                    if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false);
                    openGroupsSheet(vid);
                  } catch (e) { showToast("删除失败：" + e.message, 3200); }
                },
              },
            }, "删除")
          ));
        });
      }

      const items = [];
      const live = S.live || {};
      if (isNovels) {
        (Array.isArray(live.novels) ? live.novels : []).forEach((nv) => {
          const nid = nv.id || nv.novel_id;
          items.push({ key: nid, label: "📚 " + getNovelDisplayTitle(nid, nv.title || nid) });
        });
        const onlineList = (typeof window.__AGY_LEGADO_GET_SHELF_BOOKS === "function") ? window.__AGY_LEGADO_GET_SHELF_BOOKS() : [];
        onlineList.forEach((bk) => {
          if (bk && bk.origin !== "local") items.push({ key: "online:" + bk.book_id, label: "🌐 " + (bk.name || bk.book_id) });
        });
      } else {
        (Array.isArray(live.sessions) ? live.sessions : []).forEach((sess) => {
          items.push({ key: sess.id, label: String(sess.display_title || sess.char_label || sess.id).replace(/^📜\s*/, "") });
        });
      }

      const itemList = h("div", { cls: "rg-item-list" });
      items.forEach((it) => {
        const curGid = groups.some((g) => g.id === assignments[it.key]) ? assignments[it.key] : "";
        const sel = h("select", {
          cls: "rg-item-sel",
          disabled: !groups.length,
          on: {
            change: async () => {
              try {
                await _mutateAssetGroups("assign_items", { view_id: vid, item_ids: [it.key], group_id: sel.value || "" });
                renderShelf();
                if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false);
                _applyShelfCatFilter();
                showToast(sel.value ? "已移动分组" : "已恢复默认分类");
              } catch (e) { showToast("移动失败：" + e.message, 3200); }
            },
          },
        },
        h("option", { value: "", selected: !curGid }, "默认自动分类"),
        groups.map((g) => h("option", { value: g.id, selected: curGid === g.id }, (g.icon || "📁") + " " + g.label)));
        itemList.append(h("div", { cls: "rg-item-row" }, h("span", { cls: "rg-item-name" }, it.label), sel));
      });

      body.append(
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "新建自定义分组（PC 与手机实时同步）"), h("div", { cls: "rg-create-row" }, iconInp, nameInp, addBtn), iconRow),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "已有分组 (" + groups.length + ")"), groupList),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "分配归属 (" + items.length + " 项)"), items.length ? itemList : h("div", { cls: "entity-sub" }, "暂无可分配条目"))
      );
    });
  }
  window.__AGY_READER_GROUPS = {
    getGroups: (vid) => _getAssetViewCfg(vid).groups,
    getAssignment: (vid, itemKey) => _getAssetViewCfg(vid).assignments[itemKey] || "",
    mutate: _mutateAssetGroups,
    openGroupsSheet,
    applyShelfFilter: _applyShelfCatFilter,
  };
  async function refreshProgressMap() { try { S.progressMap = (await apiGet("/api/novel/progress")).progress || {}; } catch (_) { S.progressMap = {}; } return S.progressMap; }
  async function refreshMetaMap() { try { S.metaMap = (await apiGet("/api/novel/reader_meta")).meta || {}; } catch (_) { S.metaMap = {}; } return S.metaMap; }
  function getNovelDisplayTitle(novelId, fallbackTitle) { const m = S.metaMap[novelId]; return (m && m.custom_title) || fallbackTitle || novelId || ""; }
  function scrollPageTo(y) {
    const top = Math.max(0, Math.round(Number(y) || 0));
    try { window.scrollTo({ top, left: 0, behavior: "auto" }); } catch (_) { window.scrollTo(0, top); }
    document.documentElement.scrollTop = top;
    if (document.body) document.body.scrollTop = top;
  }

  async function persistNovelProgress(novelId, chapterIndex, scrollRatio) {
    if (!novelId) return;
    const ratio = clampNum(scrollRatio, 0, 1, 0);
    S.progressMap[novelId] = { chapter_index: chapterIndex, scroll_ratio: ratio, updated_at: new Date().toISOString() };
    try {
      await apiPost("/api/novel/progress", { novel_id: novelId, chapter_index: chapterIndex, scroll_ratio: ratio });
    } catch (_) {}
  }

  function makeTypoCover(title, tagText, footText, seed) {
    const [c1, c2] = paletteFor(seed || title);
    const wrap = h("div", { cls: "book-cover-typo" },
      h("div", { cls: "book-cover-tag" }, tagText),
      h("div", { cls: "book-cover-name" }, title),
      h("div", { cls: "book-cover-foot" }, footText)
    );
    wrap.style.setProperty("--cover-a", c1);
    wrap.style.setProperty("--cover-b", c2);
    return wrap;
  }

  function renderShelf() {
    S.view = "shelf";
    if (window.ReaderPrefetch) window.ReaderPrefetch.stopPoll();
    if ($("theaterPrefetchBar")) $("theaterPrefetchBar").classList.add("hidden");
    if (window.ReaderTTS) window.ReaderTTS.stop(true);
    if (window.ReaderPager) window.ReaderPager.setActive(false);
    closeSheet();
    setMenuVisible(false);
    $("shelfView").classList.remove("hidden");
    $("readerView").classList.add("hidden");
    window.__agyOnlineMenuVisible = false;
    syncNativeSystemBars();
    $("shelfImportBtn").classList.toggle("hidden", S.shelfTab !== "novels");
    syncApiBadge();
    document.querySelectorAll(".shelf-tab").forEach((b) => b.classList.toggle("active", b.dataset.shelfTab === S.shelfTab));

    const grid = $("shelfGrid");
    const empty = $("shelfEmpty");
    clearEl(grid);
    clearEl(empty);
    const live = S.live || {};

    const oldCatBar = $("shelfCatBar");
    if (oldCatBar) oldCatBar.remove();

    if (S.shelfTab === "theaters") {
      const sessions = Array.isArray(live.sessions) ? live.sessions : [];
      const sessCfg = _getAssetViewCfg("sessions");
      const customSessGroups = sessCfg.groups;
      const thBar = h("div", { id: "shelfCatBar", cls: "shelf-cat-bar" },
        h("button", {
          cls: "shelf-cat-pill" + (S.shelfCat === "all" || !String(S.shelfCat || "").startsWith("cg_") ? " active" : ""),
          type: "button",
          on: { click: () => { S.shelfCat = "all"; renderShelf(); } },
        }, "全部"),
        customSessGroups.map((g) => h("button", {
          cls: "shelf-cat-pill" + (S.shelfCat === g.id ? " active" : ""),
          type: "button",
          on: { click: () => { S.shelfCat = g.id; renderShelf(); } },
        }, (g.icon || "📁") + " " + g.label)),
        h("button", {
          cls: "shelf-cat-pill shelf-cat-manage-btn",
          type: "button",
          on: { click: () => openGroupsSheet("sessions") },
        }, "🗂️ 分组")
      );
      if (sessions.length) grid.parentNode.insertBefore(thBar, grid);
      if (!sessions.length) {
        grid.classList.add("hidden"); empty.classList.remove("hidden");
        empty.append(
          h("div", { cls: "shelf-empty-title" }, "欢迎来到 AGY-Tavern 极简书架 ✨"),
          h("div", { cls: "guide-steps" },
            h("div", { cls: "guide-step" }, h("strong", null, "① 10 秒原地接入 AI 模型"), "点上方「⚡ 接 AI」即可填入智谱免费 / 硅基流动 / DeepSeek 等 API Key 并原地测通。"),
            h("div", { cls: "guide-step" }, h("strong", null, "② 直接玩内置剧本，或看书穿书"), "没带小说也能直接开一局内置剧本；去「发现找书」或「我的书库」看小说，任意章节都能一键穿书。"),
            h("div", { cls: "guide-step" }, h("strong", null, "③ 离线听书 & 横屏双栏翻页"), "阅读时轻点正文中间呼出排版、横屏双栏、系统离线听书 TTS 与摸鱼开关。")
          ),
          h("div", { cls: "shelf-empty-actions" },
            h("button", { cls: "btn-primary", type: "button", data: { action: "open-quick-scenarios" } }, "🎭 选一部内置剧本开玩"),
            h("button", { cls: "btn-outline", type: "button", data: { action: "open-api" } }, "⚡ 接入 AI 模型"),
            h("button", { cls: "btn-outline", type: "button", data: { action: "open-discover" } }, "🔍 发现找书"),
            h("button", { cls: "btn-outline", type: "button", data: { shelfTab: "novels" } }, "📚 去书库")
          )
        );
        return;
      }
      grid.classList.remove("hidden");
      empty.classList.add("hidden");
      const _makeSessCard = (sess) => {
        const cleanTitle = String(sess.display_title || sess.char_label || sess.id).replace(/^📜\s*/, "");
        const cover = h("div", { cls: "book-cover" });
        if (sess.avatar) {
          cover.append(h("img", {
            src: sess.avatar, alt: cleanTitle, loading: "lazy",
            on: { error: () => { clearEl(cover); cover.append(makeTypoCover(cleanTitle, "互动剧场", "第 " + (sess.floor || 0) + " 楼", sess.id), h("span", { cls: "book-badge" }, "F" + (sess.floor || 0))); } },
          }));
        } else {
          cover.append(makeTypoCover(cleanTitle, "互动剧场", "第 " + (sess.floor || 0) + " 楼", sess.id));
        }
        cover.append(h("span", { cls: "book-badge" }, "F" + (sess.floor || 0)));
        return h("button", { cls: "book-card", type: "button", data: { action: "open-session", sessionId: sess.id } },
          cover,
          h("div", { cls: "book-meta" },
            h("div", { cls: "book-title" }, cleanTitle),
            h("div", { cls: "book-sub" }, sess.act_title || ("当前第 " + (sess.floor || 0) + " 楼")),
            h("div", { cls: "book-time" }, formatRelTime(sess.updated_at) || "点击继续游玩")
          )
        );
      };
      const activeCustomSess = String(S.shelfCat || "").startsWith("cg_") && customSessGroups.some((g) => g.id === S.shelfCat) ? S.shelfCat : "";
      const filteredSessions = activeCustomSess
        ? sessions.filter((x) => sessCfg.assignments[x.id] === activeCustomSess)
        : sessions;
      if (sessions.length >= 4 || customSessGroups.length > 0) {
        const gMap = new Map();
        filteredSessions.forEach((sess) => {
          const assignedGid = sessCfg.assignments[sess.id] || "";
          const cg = customSessGroups.find((g) => g.id === assignedGid);
          let key, label, order;
          if (cg) {
            key = cg.id; label = (cg.icon || "📁") + " " + cg.label; order = 0;
          } else if (sess.scenario_id) {
            key = "scenario"; label = "📜 剧本存档"; order = 10;
          } else {
            key = "free"; label = "🎭 自由角色存档"; order = 20;
          }
          if (!gMap.has(key)) gMap.set(key, { key, label, order, items: [] });
          gMap.get(key).items.push(sess);
        });
        const groups = Array.from(gMap.values()).sort((a, b) => a.order - b.order);
        if (!groups.length) {
          grid.append(h("div", { cls: "entity-sub", style: { gridColumn: "1 / -1", textAlign: "center", padding: "18px 0" } }, "该分组下暂无存档"));
        }
        groups.forEach((g) => {
          const isCol = Boolean(S.theaterCollapsed[g.key]);
          grid.append(h("button", {
            cls: "shelf-group-head",
            type: "button",
            on: { click: () => { S.theaterCollapsed[g.key] = !isCol; renderShelf(); } },
          }, (isCol ? "▶ " : "▼ ") + g.label + " (" + g.items.length + ")"));
          if (!isCol) g.items.forEach((sess) => grid.append(_makeSessCard(sess)));
        });
      } else {
        filteredSessions.forEach((sess) => grid.append(_makeSessCard(sess)));
      }
      return;
    }

    const novels = Array.isArray(live.novels) ? live.novels : [];
    const novelCfg = _getAssetViewCfg("novels");
    const catDefs = [
      { id: "all", label: "全部" },
      { id: "story", label: "✍️ 跑团作品" },
      { id: "local", label: "📚 本地小说" },
      { id: "online", label: "🌐 在线书源" },
    ].concat(novelCfg.groups.map((g) => ({ id: g.id, label: (g.icon || "📁") + " " + g.label })));
    const catBar = h("div", { id: "shelfCatBar", cls: "shelf-cat-bar" },
      catDefs.map((cd) => h("button", {
        cls: "shelf-cat-pill" + (S.shelfCat === cd.id ? " active" : ""),
        type: "button",
        on: {
          click: () => {
            S.shelfCat = cd.id;
            catBar.querySelectorAll(".shelf-cat-pill:not(.shelf-cat-manage-btn)").forEach((b, i) => b.classList.toggle("active", catDefs[i] && catDefs[i].id === S.shelfCat));
            _applyShelfCatFilter();
          },
        },
      }, cd.label)),
      h("button", {
        cls: "shelf-cat-pill shelf-cat-manage-btn",
        type: "button",
        on: { click: () => openGroupsSheet("novels") },
      }, "🗂️ 分组")
    );
    grid.parentNode.insertBefore(catBar, grid);

    if (!novels.length) {
      grid.classList.add("hidden"); empty.classList.remove("hidden");
      empty.append(
        h("div", { cls: "shelf-empty-title" }, "书库还是空的 📚"),
        h("div", { cls: "shelf-empty-desc" }, "可以去「发现找书」导入 Legado 书源在线追更，或导入本地 .txt / .epub / .docx 小说；手头没小说也能直接开一局内置剧本！"),
        h("div", { cls: "shelf-empty-actions" },
          h("button", { cls: "btn-primary", type: "button", data: { action: "open-discover" } }, "🔍 发现找书（在线书源）"),
          h("button", { cls: "btn-outline", type: "button", data: { action: "trigger-import" } }, "+ 导入本地小说"),
          h("button", { cls: "btn-outline", type: "button", data: { action: "open-quick-scenarios" } }, "🎭 直接玩内置剧本"),
          h("button", { cls: "btn-outline", type: "button", data: { action: "open-guide" } }, "❓ 上手指南")
        )
      );
      return;
    }
    grid.classList.remove("hidden");
    empty.classList.add("hidden");
    novels.forEach((nv) => {
      const nid = nv.id || nv.novel_id;
      const isStory = nv.source_format === "tavern_story";
      const prog = S.progressMap[nid];
      const meta = S.metaMap[nid] || {};
      const dispTitle = getNovelDisplayTitle(nid, nv.title || nid);
      const totalCh = Number(nv.chapter_count || nv.chapters_count || nv.total_chapters || (Array.isArray(nv.chapters) ? nv.chapters.length : 0));
      const lastCh = prog && prog.chapter_index ? Number(prog.chapter_index) : 0;
      const cover = h("div", { cls: "book-cover" });
      if (meta.cover_url) {
        cover.append(h("img", {
          src: meta.cover_url, alt: dispTitle, loading: "lazy",
          on: { error: () => { clearEl(cover); cover.append(makeTypoCover(dispTitle, isStory ? "跑团作品" : "本地书库", "共 " + totalCh + " 章", nid), lastCh > 0 ? h("span", { cls: "book-badge" }, "第 " + lastCh + " 章") : null); } },
        }));
      } else {
        cover.append(makeTypoCover(dispTitle, isStory ? "跑团作品" : "本地书库", "共 " + totalCh + " 章", nid));
      }
      if (lastCh > 0) cover.append(h("span", { cls: "book-badge" }, "第 " + lastCh + " 章"));
      const cardBtn = h("button", { cls: "book-card", type: "button", data: { action: "open-novel", novelId: nid } },
        cover,
        h("div", { cls: "book-meta" },
          h("div", { cls: "book-title" }, dispTitle),
          h("div", { cls: "book-sub" }, lastCh > 0 ? ("上次读到第 " + lastCh + " / " + totalCh + " 章") : ("共 " + totalCh + " 章 · 尚未开读")),
          h("div", { cls: "book-time" }, prog && prog.updated_at ? formatRelTime(prog.updated_at) : "点击开始阅读")
        )
      );
      const moreBtn = h("button", { cls: "book-more-btn", type: "button", title: "管理书籍（封面/重命名/删除）", "aria-label": "管理书籍", data: { action: "manage-novel", novelId: nid } }, "⋯");
      grid.append(h("div", { cls: "book-card-wrap", data: { shelfCat: isStory ? "story" : "local", bookKey: nid } }, cardBtn, moreBtn));
    });
    _applyShelfCatFilter();
    setTimeout(_applyShelfCatFilter, 250);
  }

  async function handleImportNovelFile(file) {
    if (!file) return;
    showToast("正在导入《" + file.name + "》…", 4000);
    try {
      const resp = await fetch("/api/import/novel?filename=" + encodeURIComponent(file.name), {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/octet-stream" }, body: file,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || "导入失败");
      await refreshLiveState();
      S.shelfTab = "novels";
      renderShelf();
      showToast("已导入《" + ((data.novel && data.novel.title) || file.name) + "》");
    } catch (err) {
      showToast("导入失败：" + err.message, 3500);
    }
  }

  function closeMorePopover() {
    S.moreOpen = false;
    const pop = $("morePopover");
    if (pop) { pop.classList.add("hidden"); pop.setAttribute("aria-hidden", "true"); }
  }
  function toggleMorePopover() {
    const pop = $("morePopover");
    if (!pop) return;
    if (S.moreOpen) { closeMorePopover(); return; }
    clearEl(pop);
    const items = S.view === "novel"
      ? [
          { text: "✨ 从本章穿书开团", action: "open-isekai" },
          { text: "📖 管理本书（封面/改名）", action: "manage-current-novel" },
          { text: "⚡ 接入或切换 AI", action: "open-api" },
          { text: "⚙️ 切回完整控制台", href: "/" },
        ]
      : [
          { text: "🧭 人物与状态速览", action: "open-status" },
          { text: "⚡ 切换驱动引擎", action: "open-engine" },
          { text: "⚙️ 切回完整控制台", href: "/" },
        ];
    items.forEach((it) => {
      if (it.href) pop.append(h("a", { cls: "more-item", href: it.href, role: "menuitem" }, it.text));
      else pop.append(h("button", { cls: "more-item", type: "button", role: "menuitem", data: { action: it.action } }, it.text));
    });
    S.moreOpen = true;
    pop.classList.remove("hidden");
    pop.setAttribute("aria-hidden", "false");
  }
  function setMenuVisible(flag) {
    S.menuVisible = Boolean(flag);
    if (!S.menuVisible) closeMorePopover();
    ["readerTopBar", "readerBottomBar"].forEach((id) => { $(id).classList.toggle("visible", S.menuVisible); $(id).setAttribute("aria-hidden", String(!S.menuVisible)); });
    syncNativeSystemBars();
    if (S.menuVisible && S.view === "novel") renderReaderBottomBar();
  }
  function openSheet(title, renderFn, extraClass) {
    setMenuVisible(false);
    $("sheetTitle").textContent = title;
    const panel = $("sheetPanel");
    if (panel) {
      panel.classList.remove("toc-half-sheet");
      if (extraClass) panel.classList.add(extraClass);
    }
    const body = $("sheetBody");
    clearEl(body);
    if (typeof renderFn === "function") renderFn(body);
    $("sheetBackdrop").classList.remove("hidden");
  }
  const closeSheet = () => {
    $("sheetBackdrop").classList.add("hidden");
    const panel = $("sheetPanel");
    if (panel) panel.classList.remove("toc-half-sheet");
  };
  function getScrollRatio() {
    if (S.view === "novel" && window.ReaderPager && window.ReaderPager.isPaged()) return window.ReaderPager.getRatio();
    const y = window.scrollY || document.documentElement.scrollTop || (document.body ? document.body.scrollTop : 0) || 0;
    const maxS = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    return maxS <= 10 ? 0 : clampNum(y / maxS, 0, 1, 0);
  }
  function formatCharsCount(n) {
    const num = Math.max(0, Number(n || 0));
    if (!num) return "";
    if (num >= 10000) return (num / 10000).toFixed(1) + "万字";
    if (num >= 1000) return (num / 1000).toFixed(1) + "千字";
    return num + "字";
  }

  async function handleUploadCoverFile(file) {
    const nid = S.coverTargetNovelId;
    if (!file || !nid) return;
    if (file.size > 5 * 1024 * 1024) { showToast("封面图片不能超过 5MB", 3200); return; }
    showToast("正在上传封面…", 3000);
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result || ""));
        fr.onerror = () => reject(new Error("读取本地图片失败"));
        fr.readAsDataURL(file);
      });
      const data = await apiPost("/api/novel/reader_cover", { novel_id: nid, data_base64: dataUrl });
      S.metaMap = data.meta || (await refreshMetaMap());
      if (S.view === "shelf") renderShelf();
      openManageNovelSheet(nid);
      showToast("封面已更新（仅极简书库显示）");
    } catch (err) {
      showToast("封面上传失败：" + err.message, 3500);
    }
  }

  function openSearchCoverSheet(novelId, origTitle) {
    let engine = "magius";
    let subSource = "pixiv";
    let page = 1;
    let nextPage = 2;
    openSheet("🔍 搜图选封面", (body) => {
      const qInp = h("input", { cls: "field-input", type: "search", placeholder: "输入书名、角色或日/英文标签…", value: getNovelDisplayTitle(novelId, origTitle) });
      const engRow = h("div", { cls: "pill-group" });
      const subRow = h("div", { cls: "pill-group" });
      const statusEl = h("div", { cls: "entity-sub" }, "默认使用 Pixiv/Magius 精搜引擎，也可切到综合图源。");
      const grid = h("div", { cls: "cover-cand-grid" });

      const syncBars = () => {
        engRow.querySelectorAll(".pill-opt").forEach((b) => b.classList.toggle("active", b.dataset.eng === engine));
        subRow.classList.toggle("hidden", engine !== "magius");
        subRow.querySelectorAll(".pill-opt").forEach((b) => b.classList.toggle("active", b.dataset.sub === subSource));
      };

      async function runSearch(resetPage) {
        const q = qInp.value.trim();
        if (!q) { showToast("请输入搜图关键词"); return; }
        if (resetPage) { page = engine === "magius" ? 1 : 0; nextPage = page + 1; }
        else { page = engine === "magius" ? nextPage : page + 1; }
        statusEl.textContent = "正在通过 " + (engine === "magius" ? ("Magius · " + subSource) : "综合图源") + " 搜图…";
        clearEl(grid);
        try {
          const res = engine === "magius"
            ? await apiPost("/api/media/magius_search", { query: q, kind: "sprite", source: subSource, order: "popular_d", mode: "safe", page, chunk_pages: 2, limit: 18, auto_map_jp: true })
            : await apiPost("/api/media/search_candidates", { kind: "sprite", query: q, name: q, limit: 15, page, search_mode: "name" });
          if (engine === "magius" && res.next_page) nextPage = Number(res.next_page);
          const cands = Array.isArray(res.candidates) ? res.candidates : [];
          if (!cands.length) { statusEl.textContent = "未搜到候选图，可切换引擎/子源或换个关键词试试。"; return; }
          const note = res.mapped_note ? (" · " + res.mapped_note) : "";
          statusEl.textContent = "找到 " + cands.length + " 张候选图" + note + "，点击直接设为封面：";
          cands.forEach((c) => {
            const imgUrl = String(c.url || "").trim();
            const thumb = String(c.thumb_url || imgUrl).trim();
            const fbUrl = String(c.fallback_url || thumb || imgUrl).trim();
            if (!imgUrl) return;
            const proxySrc = "/api/media/proxy?url=" + encodeURIComponent(thumb) + (fbUrl !== thumb ? "&fallback=" + encodeURIComponent(fbUrl) : "");
            const badge = c.bookmark_count ? ("♥ " + c.bookmark_count) : (c.source_name || "搜图");
            const card = h("button", {
              cls: "cover-cand-card", type: "button", title: c.title || badge,
              on: { click: async () => {
                card.disabled = true;
                showToast("正在拉取并保存封面…", 4000);
                try {
                  const r = await apiPost("/api/novel/reader_cover", { novel_id: novelId, image_url: imgUrl, fallback_url: fbUrl });
                  S.metaMap = r.meta || (await refreshMetaMap());
                  if (S.view === "shelf") renderShelf();
                  openManageNovelSheet(novelId);
                  showToast("封面已设为极简书库封面");
                } catch (err) { card.disabled = false; showToast("设置封面失败：" + err.message, 3500); }
              } },
            }, h("img", { src: proxySrc, alt: c.title || "候选封面", loading: "lazy", on: { error: () => card.remove() } }), h("span", { cls: "cover-cand-src" }, badge));
            grid.append(card);
          });
        } catch (err) { statusEl.textContent = "搜图失败：" + err.message; }
      }

      [{ id: "magius", label: "🎨 Pixiv / Magius" }, { id: "general", label: "🌐 综合图源" }].forEach((it) => {
        engRow.append(h("button", { cls: "pill-opt", type: "button", data: { eng: it.id }, on: { click: () => { engine = it.id; syncBars(); runSearch(true); } } }, it.label));
      });
      [{ id: "pixiv", label: "Pixiv" }, { id: "yandere", label: "Yande" }, { id: "danbooru", label: "Danbooru" }, { id: "gelbooru", label: "Gelbooru" }].forEach((it) => {
        subRow.append(h("button", { cls: "pill-opt", type: "button", data: { sub: it.id }, on: { click: () => { subSource = it.id; syncBars(); runSearch(true); } } }, it.label));
      });
      syncBars();
      qInp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); runSearch(true); } });
      body.append(
        engRow, subRow,
        h("div", { cls: "cover-search-bar" },
          qInp,
          h("button", { cls: "pill-opt active", type: "button", on: { click: () => runSearch(true) } }, "搜图"),
          h("button", { cls: "pill-opt", type: "button", on: { click: () => runSearch(false) } }, "换一批")
        ),
        statusEl, grid,
        h("button", { cls: "btn-outline", type: "button", on: { click: () => openManageNovelSheet(novelId) } }, "← 返回书籍管理")
      );
      runSearch(true);
    });
  }

  function openManageNovelSheet(novelId) {
    const nv = ((S.live && Array.isArray(S.live.novels)) ? S.live.novels : []).find((x) => (x.id || x.novel_id) === novelId);
    if (!nv) return;
    const origTitle = nv.title || novelId;
    const meta = S.metaMap[novelId] || {};
    openSheet("📖 管理书籍", (body) => {
      const thumb = h("div", { cls: "cover-preview-thumb" }, meta.cover_url ? h("img", { src: meta.cover_url, alt: origTitle }) : "默认封面");
      const upBtn = h("button", { cls: "pill-opt", type: "button", on: { click: () => { S.coverTargetNovelId = novelId; $("coverFileInput").click(); } } }, "🖼️ 本地上传");
      const searchBtn = h("button", { cls: "pill-opt active", type: "button", on: { click: () => openSearchCoverSheet(novelId, origTitle) } }, "🔍 搜图选封面");
      const clrBtn = meta.cover_url ? h("button", {
        cls: "pill-opt", type: "button",
        on: { click: async () => { try { const r = await apiPost("/api/novel/reader_meta", { novel_id: novelId, clear_cover: true }); S.metaMap = r.meta || {}; if (S.view === "shelf") renderShelf(); openManageNovelSheet(novelId); showToast("已恢复默认封面"); } catch (e) { showToast("操作失败：" + e.message); } } },
      }, "恢复默认") : null;
      const nameInp = h("input", { cls: "field-input", type: "text", maxLength: 80, placeholder: origTitle, value: meta.custom_title || "" });
      const saveNameBtn = h("button", {
        cls: "btn-primary", type: "button",
        on: { click: async () => { try { const r = await apiPost("/api/novel/reader_meta", { novel_id: novelId, custom_title: nameInp.value.trim() }); S.metaMap = r.meta || {}; if (S.view === "shelf") renderShelf(); else if (S.view === "novel") updateNovelStatusStrip(); closeSheet(); showToast(nameInp.value.trim() ? "书库显示名已更新" : "已恢复原著书名"); } catch (e) { showToast("保存失败：" + e.message); } } },
      }, "保存书库显示名");
      const delBtn = h("button", {
        cls: "btn-danger", type: "button",
        on: { click: async () => {
          if (!window.confirm("确定删除《" + getNovelDisplayTitle(novelId, origTitle) + "》？\n将同步从「小说工坊」中永久删除该本地小说文件。")) return;
          try { await apiPost("/api/novel/delete", { novel_id: novelId }); delete S.tocCache[novelId]; await Promise.all([refreshLiveState(), refreshProgressMap(), refreshMetaMap()]); closeSheet(); renderShelf(); showToast("已同步删除该小说"); }
          catch (e) { showToast("删除失败：" + e.message, 3500); }
        } },
      }, "🗑️ 删除小说（与小说工坊同步）");
      const novelCfg = _getAssetViewCfg("novels");
      const curGid = novelCfg.groups.some((g) => g.id === novelCfg.assignments[novelId]) ? novelCfg.assignments[novelId] : "";
      const grpSel = h("select", {
        cls: "field-input",
        on: {
          change: async () => {
            try {
              await _mutateAssetGroups("assign_items", { view_id: "novels", item_ids: [novelId], group_id: grpSel.value || "" });
              if (S.view === "shelf") { renderShelf(); if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false); }
              showToast(grpSel.value ? "已移入自定义分组" : "已恢复默认分类");
            } catch (e) { showToast("移动失败：" + e.message, 3200); }
          },
        },
      },
      h("option", { value: "", selected: !curGid }, "跟随默认分类"),
      novelCfg.groups.map((g) => h("option", { value: g.id, selected: curGid === g.id }, (g.icon || "📁") + " " + g.label)));
      const newGrpBtn = h("button", { cls: "pill-opt", type: "button", on: { click: () => openGroupsSheet("novels") } }, "🗂️ 管理分组");
      body.append(
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "极简书库封面（不影响完整版小说工坊）"), h("div", { cls: "cover-preview-row" }, thumb, h("div", { cls: "pill-group" }, searchBtn, upBtn, clrBtn))),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "自定义书架分组（与 PC 同步）"), h("div", { cls: "rg-inline-row" }, grpSel, newGrpBtn)),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "极简书库重命名（留空恢复原著名：" + origTitle + "）"), nameInp, saveNameBtn),
        h("div", { cls: "set-row" }, h("div", { cls: "entity-sub" }, "说明：封面与重命名仅作用于极简阅读前端；新增与删除与小说工坊实时同步。"), delBtn)
      );
    });
  }

  function scheduleSaveNovelProgress() {
    if (S.view !== "novel" || !S.novel) return;
    if (S.saveTimer) clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(() => { if (S.view === "novel" && S.novel) persistNovelProgress(S.novel.novel_id, S.novel.index, getScrollRatio()); }, 1200);
  }
  function flushNovelProgressNow() {
    if (S.saveTimer) { clearTimeout(S.saveTimer); S.saveTimer = null; }
    if (S.view === "novel" && S.novel) return persistNovelProgress(S.novel.novel_id, S.novel.index, getScrollRatio());
    return Promise.resolve();
  }

  function renderReaderBottomBar() {
    const bar = $("readerBottomBar");
    clearEl(bar);
    if (S.view === "novel" && S.novel) {
      const nv = S.novel;
      const toc = S.tocCache[nv.novel_id] || [];
      const total = Math.max(1, Number(nv.total_chapters || toc.length || 1));
      const curPos = toc.length ? Math.max(0, toc.findIndex((c) => Number(c.index) === Number(nv.index))) : Math.max(0, Number(nv.index || 1) - 1);
      const hasPrev = nv.prev_index !== null && nv.prev_index !== undefined;
      const hasNext = nv.next_index !== null && nv.next_index !== undefined;

      const prevTitleEl = h("span", { cls: "chapter-scrub-preview-title" }, nv.chapter_title);
      const prevPctEl = h("span", { cls: "chapter-scrub-preview-pct" }, Math.round(((curPos + 1) / total) * 100) + "%");
      const scrub = h("input", {
        cls: "chapter-scrub-range", type: "range", min: "1", max: String(total), step: "1", value: String(curPos + 1),
        on: {
          input: (e) => {
            const p = clampNum(e.target.value, 1, total, 1);
            const item = toc[p - 1];
            prevTitleEl.textContent = item ? item.title : ("第 " + p + " 章");
            prevPctEl.textContent = Math.round((p / total) * 100) + "%";
          },
          change: (e) => {
            const p = clampNum(e.target.value, 1, total, 1);
            const item = toc[p - 1];
            const targetIdx = item ? Number(item.index) : p;
            if (targetIdx !== Number(nv.index)) openNovel(nv.novel_id, targetIdx, "first");
          },
        },
      });
      bar.append(
        h("div", { cls: "chapter-scrub-wrap" },
          h("div", { cls: "chapter-scrub-preview" }, prevTitleEl, prevPctEl),
          h("div", { cls: "chapter-scrub-row" },
            h("button", { cls: "scrub-step-btn", type: "button", disabled: !hasPrev, data: hasPrev ? { action: "goto-chapter", chapterIndex: String(nv.prev_index) } : null }, "上一章"),
            scrub,
            h("button", { cls: "scrub-step-btn", type: "button", disabled: !hasNext, data: hasNext ? { action: "goto-chapter", chapterIndex: String(nv.next_index) } : null }, "下一章")
          )
        )
      );
      const nightNow = isNightTheme(getCurrentTheme());
      const navRow = h("div", { cls: "float-bottom-nav" });
      [
        { ico: "📑", text: "目录", action: "open-toc" },
        { ico: "🎧", text: "听书", action: "toggle-tts" },
        { ico: nightNow ? "☀️" : "🌙", text: nightNow ? "日间" : "夜间", action: "toggle-day-night" },
        { ico: "Aa", text: "设置", action: "open-settings" },
      ].forEach((it) => navRow.append(h("button", { cls: "float-nav-btn", type: "button", data: { action: it.action } }, h("span", { cls: "float-nav-ico" }, it.ico), h("span", null, it.text))));
      bar.append(navRow);
      return;
    }

    const navRow = h("div", { cls: "float-bottom-nav" });
    [
      { ico: "🧭", text: "人物状态", action: "open-status" },
      { ico: "Aa", text: "设置", action: "open-settings" },
      { ico: "⚡", text: "引擎", action: "open-engine" },
      { ico: "📚", text: "书架", action: "back-shelf" },
    ].forEach((it) => navRow.append(h("button", { cls: "float-nav-btn", type: "button", data: { action: it.action } }, h("span", { cls: "float-nav-ico" }, it.ico), h("span", null, it.text))));
    bar.append(navRow);
  }

  function locateKeywordInChapter(query) {
    const q = String(query || "").trim().toLowerCase();
    if (!q) return;
    const paras = Array.from(document.querySelectorAll("#readerArticle .novel-para, #readerArticle .chapter-heading"));
    const hit = paras.find((el) => (el.textContent || "").toLowerCase().includes(q));
    if (!hit) return;
    if (window.ReaderPager && window.ReaderPager.isPaged()) window.ReaderPager.revealElement(hit);
    else { try { hit.scrollIntoView({ behavior: "smooth", block: "center" }); } catch (_) { hit.scrollIntoView(); } }
    hit.classList.add("tts-active");
    setTimeout(() => hit.classList.remove("tts-active"), 2200);
  }

  async function openNovel(novelId, chapterIndex, restoreSpec, opts) {
    if (!novelId) return;
    const options = opts || {};
    if (S.saveTimer) { clearTimeout(S.saveTimer); S.saveTimer = null; }
    if (window.ReaderTTS && !options.autoContinueTts) window.ReaderTTS.stop(false);
    const reqSeq = ++S.novelReqSeq;
    if (document.activeElement && typeof document.activeElement.blur === "function") document.activeElement.blur();
    const prog = S.progressMap[novelId];
    const targetIdx = chapterIndex || (prog && prog.chapter_index) || 1;
    const qs = "?novel_id=" + encodeURIComponent(novelId) + "&index=" + encodeURIComponent(String(targetIdx)) + (S.tocCache[novelId] ? "" : "&include_toc=1");
    showToast("正在加载章节…", 1800);
    try {
      const data = await apiGet("/api/novel/chapter" + qs);
      if (reqSeq !== S.novelReqSeq) return;
      if (Array.isArray(data.toc)) S.tocCache[novelId] = data.toc;
      S.novel = data; S.view = "novel";
      closeSheet(); setMenuVisible(false);
      $("shelfView").classList.add("hidden"); $("readerView").classList.remove("hidden");
      syncNativeSystemBars();
      $("theaterDock").classList.add("hidden");
      if (window.ReaderPrefetch) window.ReaderPrefetch.stopPoll();
      if ($("theaterPrefetchBar")) $("theaterPrefetchBar").classList.add("hidden");
      $("readerScroll").classList.remove("theater-mode", "dock-expanded");
      const topSearch = $("topSearchBtn");
      if (topSearch) topSearch.classList.remove("hidden");
      if (window.ReaderPager) {
        window.ReaderPager.setActive(true);
        window.ReaderPager.setMode(S.prefs.pageMode, 0);
      }
      renderReaderBottomBar(); renderNovelChapter();

      const savedRatio = (restoreSpec === true && prog && prog.chapter_index === data.index) ? Number(prog.scroll_ratio || 0) : (restoreSpec === "last" ? 1 : 0);
      const applyPos = () => {
        if (window.ReaderPager && window.ReaderPager.isPaged()) {
          const spec = restoreSpec === "last" ? "last" : (restoreSpec === true && savedRatio > 0.01 ? savedRatio : "first");
          window.ReaderPager.layout(spec);
        } else {
          if (restoreSpec === "last") scrollPageTo(document.documentElement.scrollHeight);
          else if (savedRatio > 0.01) scrollPageTo(Math.round(Math.max(0, document.documentElement.scrollHeight - window.innerHeight) * savedRatio));
          else scrollPageTo(0);
        }
        updateNovelStatusStrip();
        if (options.highlightQuery) locateKeywordInChapter(options.highlightQuery);
      };
      applyPos();
      requestAnimationFrame(() => requestAnimationFrame(() => {
        applyPos();
        if (window.ReaderTTS && window.ReaderTTS.isOpen()) window.ReaderTTS.onChapterChanged(Boolean(options.autoContinueTts));
      }));
      persistNovelProgress(data.novel_id, data.index, savedRatio);
    } catch (err) {
      if (reqSeq === S.novelReqSeq) showToast("加载章节失败：" + err.message, 3200);
    }
  }

  function updateNovelStatusStrip() {
    if (S.view !== "novel" || !S.novel) return;
    const dispTitle = getNovelDisplayTitle(S.novel.novel_id, S.novel.title);
    const total = Math.max(1, Number(S.novel.total_chapters || 1));
    const pct = Math.min(100, Math.max(1, Math.round((Number(S.novel.index || 1) / total) * 100)));
    $("stripBookTitle").textContent = dispTitle + " · " + S.novel.chapter_title;
    $("stripChapterMeta").textContent = S.novel.index + "/" + total + " · " + pct + "%";
    $("readerTitle").textContent = S.novel.chapter_title;
    $("readerSub").textContent = dispTitle + " · " + pct + "%";
    if (window.ReaderPager && window.ReaderPager.isPaged()) window.ReaderPager.updateFooter();
  }

  function renderNovelChapter() {
    const nv = S.novel;
    if (!nv) return;
    updateNovelStatusStrip();
    const article = $("readerArticle");
    clearEl(article);
    article.append(h("h1", { cls: "chapter-heading" }, nv.chapter_title));
    const paras = String(nv.content || "").replace(/\r\n/g, "\n").split("\n").map((s) => s.trim()).filter(Boolean);
    const normTitle = String(nv.chapter_title || "").replace(/\s+/g, "");
    if (paras.length > 1 && paras[0].replace(/\s+/g, "") === normTitle) paras.shift();
    if (!paras.length) article.append(h("p", { cls: "novel-para" }, "（本章暂无正文内容）"));
    else paras.forEach((line) => article.append(h("p", { cls: "novel-para" }, line)));

    const nav = $("novelFooterNav");
    clearEl(nav);
    const hasPrev = nv.prev_index !== null && nv.prev_index !== undefined;
    const hasNext = nv.next_index !== null && nv.next_index !== undefined;
    nav.append(
      h("div", { cls: "novel-pager-row" },
        h("button", { cls: "btn-outline", type: "button", disabled: !hasPrev, data: hasPrev ? { action: "goto-chapter", chapterIndex: String(nv.prev_index) } : null }, "← 上一章"),
        h("button", { cls: "btn-outline", type: "button", disabled: !hasNext, data: hasNext ? { action: "goto-chapter", chapterIndex: String(nv.next_index) } : null }, "下一章 →")
      ),
      h("button", { cls: "btn-primary", type: "button", data: { action: "open-isekai" } }, "✨ 从本章穿书开团")
    );
    const isPaged = window.ReaderPager && window.ReaderPager.isPaged();
    $("novelStatusStrip").classList.toggle("hidden", isPaged);
    nav.classList.toggle("hidden", isPaged);
  }

  function renderHighlightedSnippet(text, query) {
    const frag = document.createDocumentFragment();
    const str = String(text || "");
    const q = String(query || "").trim();
    if (!q) { frag.append(document.createTextNode(str)); return frag; }
    const low = str.toLowerCase();
    const qLow = q.toLowerCase();
    let pos = 0;
    while (pos < str.length) {
      const hit = low.indexOf(qLow, pos);
      if (hit === -1) { frag.append(document.createTextNode(str.slice(pos))); break; }
      if (hit > pos) frag.append(document.createTextNode(str.slice(pos, hit)));
      frag.append(h("span", { cls: "search-hit-mark" }, str.slice(hit, hit + q.length)));
      pos = hit + q.length;
    }
    return frag;
  }

  async function runNovelSearchInto(novelId, query, container) {
    const q = String(query || "").trim();
    clearEl(container);
    if (!q) { container.append(h("div", { cls: "entity-sub" }, "输入关键词后可搜索全书正文与章节名。")); return; }
    container.append(h("div", { cls: "entity-sub" }, "正在全书检索「" + q + "」…"));
    try {
      const res = await apiGet("/api/novel/search?novel_id=" + encodeURIComponent(novelId) + "&q=" + encodeURIComponent(q) + "&limit=40");
      clearEl(container);
      const matches = Array.isArray(res.matches) ? res.matches : [];
      if (!matches.length) { container.append(h("div", { cls: "entity-sub" }, "全书未找到包含「" + q + "」的内容")); return; }
      container.append(h("div", { cls: "entity-sub" }, "找到 " + (res.total_matches || matches.length) + " 处匹配（展示前 " + matches.length + " 章），点击直达："));
      matches.forEach((m) => {
        const snip = h("div", { cls: "search-hit-snippet" });
        snip.append(renderHighlightedSnippet(m.snippet || "", q));
        const item = h("button", {
          cls: "search-hit-item", type: "button",
          on: { click: () => openNovel(novelId, Number(m.index), "first", { highlightQuery: q }) },
        },
          h("div", { cls: "search-hit-head" }, h("span", null, m.title), h("span", { cls: "toc-item-badge" }, m.count + " 处")),
          snip
        );
        container.append(item);
      });
    } catch (_) {
      clearEl(container);
      const toc = S.tocCache[novelId] || [];
      const hits = toc.filter((c) => String(c.title).toLowerCase().includes(q.toLowerCase()));
      if (!hits.length) { container.append(h("div", { cls: "entity-sub" }, "未找到匹配章节")); return; }
      hits.slice(0, 50).forEach((ch) => {
        container.append(h("button", {
          cls: "toc-item", type: "button",
          on: { click: () => openNovel(novelId, Number(ch.index), "first", { highlightQuery: q }) },
        }, h("span", null, ch.title), h("span", { cls: "toc-item-badge" }, "#" + ch.index)));
      });
    }
  }

  function openSearchSheet() {
    if (!S.novel) return;
    const nv = S.novel;
    openSheet("🔍 全文搜索", (body) => {
      const results = h("div", { cls: "toc-list" });
      const inp = h("input", { cls: "field-input", type: "search", placeholder: "输入人名、台词或关键词搜索全书…" });
      const goBtn = h("button", { cls: "pill-opt active", type: "button", on: { click: () => runNovelSearchInto(nv.novel_id, inp.value, results) } }, "搜索");
      inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); runNovelSearchInto(nv.novel_id, inp.value, results); } });
      body.append(h("div", { cls: "toc-search-row" }, inp, goBtn), results);
      results.append(h("div", { cls: "entity-sub" }, "支持全书正文与章节名检索，命中后点击直接定位到对应段落。"));
      requestAnimationFrame(() => inp.focus());
    }, "toc-half-sheet");
  }

  async function openTocSheet() {
    if (!S.novel) return;
    const nid = S.novel.novel_id;
    if (!S.tocCache[nid]) {
      try {
        const res = await apiGet("/api/novel/chapter?novel_id=" + encodeURIComponent(nid) + "&index=" + encodeURIComponent(String(S.novel.index)) + "&include_toc=1");
        S.tocCache[nid] = Array.isArray(res.toc) ? res.toc : [];
      } catch (err) {
        showToast("加载目录失败：" + err.message);
        return;
      }
    }
    const toc = S.tocCache[nid] || [];
    const dispTitle = getNovelDisplayTitle(nid, S.novel.title);
    const total = Math.max(1, toc.length || Number(S.novel.total_chapters || 1));
    const curPos = Math.max(0, toc.findIndex((c) => Number(c.index) === Number(S.novel.index)));
    const curPct = Math.min(100, Math.max(1, Math.round(((curPos + 1) / total) * 100)));
    const curChars = Number(S.novel.chars || String(S.novel.content || "").replace(/\s+/g, "").length || 0);

    openSheet("章节目录", (body) => {
      const list = h("div", { cls: "toc-list" });
      const orderBtn = h("button", { cls: "toc-order-btn", type: "button" }, S.prefs.tocOrder === "desc" ? "⇅ 倒序" : "⇅ 正序");
      const search = h("input", { cls: "field-input", type: "search", placeholder: "筛章节名 / 回车搜全书正文…" });
      const fullBtn = h("button", { cls: "pill-opt", type: "button" }, "搜全文");

      const drawToc = (qRaw) => {
        clearEl(list);
        const q = String(qRaw || "").trim().toLowerCase();
        const ordered = S.prefs.tocOrder === "desc" ? toc.slice().reverse() : toc;
        const filtered = q ? ordered.filter((c) => String(c.title).toLowerCase().includes(q) || String(c.index).includes(q)) : ordered;
        const limit = q ? 200 : 350;
        filtered.slice(0, limit).forEach((ch) => {
          const isCur = Number(ch.index) === Number(S.novel.index);
          const chChars = isCur ? (curChars || Number(ch.chars || 0)) : Number(ch.chars || 0);
          const charLabel = formatCharsCount(chChars);
          const subText = isCur ? ("正在读 · 进度 " + curPct + "%" + (charLabel ? " · " + charLabel : "")) : (charLabel || ("第 " + ch.index + " 章"));
          list.append(h("button", {
            cls: "toc-item" + (isCur ? " active" : ""),
            type: "button", data: { action: "goto-chapter", chapterIndex: String(ch.index) },
          },
            h("div", { cls: "toc-item-main" },
              h("span", { cls: "toc-item-title" }, ch.title),
              h("span", { cls: "toc-item-sub" }, subText)
            ),
            h("span", { cls: "toc-item-badge" }, isCur ? (curPct + "%") : ("#" + ch.index))
          ));
        });
        if (!filtered.length) list.append(h("div", { cls: "entity-sub" }, "没有匹配的章节标题，可点击「搜全文」在全书正文中检索"));
        else if (filtered.length > limit) list.append(h("div", { cls: "entity-sub" }, "共 " + filtered.length + " 章匹配，输入更具体关键词可精准定位"));
      };

      orderBtn.addEventListener("click", () => {
        S.prefs.tocOrder = S.prefs.tocOrder === "desc" ? "asc" : "desc";
        applyPrefs();
        orderBtn.textContent = S.prefs.tocOrder === "desc" ? "⇅ 倒序" : "⇅ 正序";
        drawToc(search.value);
      });
      search.addEventListener("input", (e) => drawToc(e.target.value));
      search.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing && search.value.trim()) {
          e.preventDefault();
          runNovelSearchInto(nid, search.value, list);
        }
      });
      fullBtn.addEventListener("click", () => runNovelSearchInto(nid, search.value, list));

      body.append(
        h("div", { cls: "toc-meta-bar" },
          h("div", { cls: "toc-book-info" },
            h("div", { cls: "toc-book-name" }, dispTitle),
            h("div", { cls: "toc-book-stats" }, "共 " + total + " 章 · 已读 " + curPct + "%" + (curChars ? " · 本章 " + formatCharsCount(curChars) : ""))
          ),
          orderBtn
        ),
        h("div", { cls: "toc-search-row" }, search, fullBtn),
        list
      );
      drawToc("");
      requestAnimationFrame(() => { const act = list.querySelector(".toc-item.active"); if (act) act.scrollIntoView({ block: "center" }); });
    }, "toc-half-sheet");
  }

  function getDefaultProtagonistName() {
    const live = S.live || {};
    if (live.active_session && live.active_session.persona_name) return live.active_session.persona_name;
    const personas = Array.isArray(live.personas) ? live.personas : [];
    const hit = personas.find((p) => p.id === (live.config && live.config.active_persona)) || personas[0];
    return (hit && hit.name) || "";
  }

  function getCurrentLocalBookContext() {
    if (S.view !== "novel" || !S.novel || !S.novel.novel_id) return null;
    const nid = String(S.novel.novel_id);
    const chIdx = Math.max(0, Number(S.novel.index || 1) - 1);
    return {
      book_id: "local:" + nid,
      local_novel_id: nid,
      book_name: getNovelDisplayTitle(nid, S.novel.title),
      origin: "local",
      chapter_index: chIdx,
      chapter_title: String(S.novel.chapter_title || ("第 " + (S.novel.index || 1) + " 章")),
      total_chapters: Math.max(1, Number(S.novel.total_chapters || 1)),
    };
  }

  window.ReaderLocalBridge = {
    isActive: () => S.view === "novel" && Boolean(S.novel && S.novel.novel_id),
    getContext: getCurrentLocalBookContext,
  };

  function openIsekaiSheet() {
    if (!S.novel) return;
    if (window.ReaderToolsUI && typeof window.ReaderToolsUI.openTransmigrateSetupSheet === "function") {
      const localCtx = getCurrentLocalBookContext();
      window.ReaderToolsUI.openTransmigrateSetupSheet({
        bookContext: localCtx,
        chapterIndex: localCtx ? localCtx.chapter_index : Math.max(0, Number(S.novel.index || 1) - 1),
        chapterTitle: localCtx ? localCtx.chapter_title : (S.novel.chapter_title || ("第 " + S.novel.index + " 章")),
      });
      return;
    }
    const nv = S.novel;
    openSheet("✨ 从本章穿书开团", (body) => {
      const inp = h("input", { cls: "field-input", type: "text", maxLength: 40, placeholder: "留空则自动识别原著主角或默认人设", value: "" });
      const goBtn = h("button", { cls: "btn-primary", type: "button" }, "🚀 立即穿书进入互动剧场");
      goBtn.addEventListener("click", async () => {
        goBtn.disabled = true;
        goBtn.textContent = "正在构建世界线…";
        try {
          const res = await apiPost("/api/novel/direct_read_create", {
            novel_id: nv.novel_id, start_chapter: nv.index, protagonist_name: inp.value.trim(), auto_start: true,
          });
          await refreshLiveState();
          closeSheet();
          showToast("穿书成功！欢迎来到《" + nv.title + "》");
          if (res.session_id) await openSession(res.session_id, true);
          else if (S.live && S.live.active_session) enterTheaterView();
        } catch (err) {
          goBtn.disabled = false;
          goBtn.textContent = "🚀 立即穿书进入互动剧场";
          showToast("穿书失败：" + err.message, 3500);
        }
      });
      body.append(
        h("div", { cls: "entity-sub" }, "将以《" + nv.title + "》的「" + nv.chapter_title + "」（第 " + nv.index + " 章）作为切入点，零消耗极速建档并直接进入互动跑团。"),
        h("div", { cls: "set-row" }, h("label", { cls: "set-label" }, "主角称呼（默认继承当前人设）"), inp),
        goBtn
      );
    });
  }

  function renderSafeInline(parent, text) {
    const str = String(text || "");
    const re = /(\*\*[^*]+\*\*|\*[^*\n]+\*)/g;
    let last = 0;
    let m;
    while ((m = re.exec(str)) !== null) {
      if (m.index > last) parent.append(document.createTextNode(str.slice(last, m.index)));
      const tok = m[0];
      parent.append(tok.startsWith("**") && tok.endsWith("**") ? h("strong", null, tok.slice(2, -2)) : h("em", null, tok.slice(1, -1)));
      last = m.index + tok.length;
    }
    if (last < str.length) parent.append(document.createTextNode(str.slice(last)));
  }

  function renderProseInto(container, rawText) {
    clearEl(container);
    String(rawText || "").replace(/\r\n/g, "\n").split("\n").forEach((raw) => {
      const line = raw.trim();
      if (!line) return;
      if (/^[-*_]{3,}$/.test(line)) { container.append(document.createElement("hr")); return; }
      const p = document.createElement("p");
      renderSafeInline(p, line);
      container.append(p);
    });
  }

  const getActiveEngine = () => ((S.live && S.live.api_config && S.live.api_config.engine_mode) === "api" ? "api" : "antigravity");
  async function openSession(sessionId, skipResume) {
    try { if (!skipResume && sessionId) await apiPost("/api/session/resume", { session_id: sessionId }); await refreshLiveState(); enterTheaterView(); }
    catch (err) { showToast("打开剧场失败：" + err.message, 3200); }
  }

  function enterTheaterView() {
    const sess = S.live && S.live.active_session;
    if (!sess) { showToast("未找到有效剧场存档"); renderShelf(); return; }
    S.view = "theater";
    if (window.ReaderTTS) window.ReaderTTS.stop(true);
    if (window.ReaderPager) window.ReaderPager.setActive(false);
    closeSheet();
    setMenuVisible(false);
    $("shelfView").classList.add("hidden");
    $("readerView").classList.remove("hidden");
    syncNativeSystemBars();
    $("novelStatusStrip").classList.add("hidden");
    $("novelFooterNav").classList.add("hidden");
    $("theaterDock").classList.remove("hidden");
    $("readerScroll").classList.add("theater-mode");
    $("readerView").classList.remove("paged-active");
    $("readerScroll").classList.remove("paged-mode", "anim-slide", "anim-none", "anim-cover");
    const _art = $("readerArticle");
    if (_art) {
      _art.style.transform = "";
      _art.style.columnWidth = "";
      _art.style.columnGap = "";
      _art.style.columnFill = "";
    }
    const topSearch = $("topSearchBtn");
    if (topSearch) topSearch.classList.add("hidden");
    renderReaderBottomBar();
    renderTheaterMessages(true);
  }

  function _pfCtx() {
    return { h, openSheet, closeSheet, showToast, apiGet, apiPost, getLive: () => S.live, getView: () => S.view };
  }
  if (typeof window.triggerActPrefetchSilent !== "function") {
    window.triggerActPrefetchSilent = (sid, actIdx) => (window.ReaderPrefetch ? window.ReaderPrefetch.triggerSilent(_pfCtx(), sid, actIdx) : Promise.resolve(null));
  }
  function openPrefetchConfigSheet() {
    if (window.ReaderPrefetch) return window.ReaderPrefetch.openSheet(_pfCtx());
  }

  function renderTheaterMessages(scrollBottom) {
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    if (window.ReaderPrefetch) {
      const pctx = _pfCtx();
      window.ReaderPrefetch.renderBar(pctx);
      if (window.ReaderPrefetch.isDirectReadSession(sess)) window.ReaderPrefetch.syncStatus(pctx, sess.id, false).catch(() => {});
    }
    const cleanTitle = String((sess.scenario && sess.scenario.name) || sess.character_name || sess.id).replace(/^📜\s*/, "");
    const activeAct = sess.scenario && Array.isArray(sess.scenario.acts) ? sess.scenario.acts.find((a) => a && a.status === "active") : null;
    $("readerTitle").textContent = cleanTitle;
    $("readerSub").textContent = (activeAct ? activeAct.title + " · " : "") + "F" + (sess.current_floor || 0) + " · " + (getActiveEngine() === "api" ? "API" : "AGY CLI");

    const article = $("readerArticle");
    clearEl(article);
    if (sess.character_avatar) {
      const fig = h("figure", { cls: "story-illus" });
      fig.append(h("img", { src: sess.character_avatar, alt: cleanTitle, loading: "lazy", on: { error: () => fig.remove() } }));
      article.append(fig);
    }

    const msgs = Array.isArray(sess.messages) ? sess.messages : [];
    let lastAiIdx = -1;
    for (let i = msgs.length - 1; i >= 0; i--) { if (msgs[i].role === "assistant") { lastAiIdx = i; break; } }

    let lastDivider = "";
    msgs.forEach((m, idx) => {
      if (m.role === "user") {
        article.append(h("div", { cls: "turn-user" }, h("div", { cls: "turn-user-label" }, "▸ 你的行动"), h("div", null, m.content || "")));
        return;
      }
      const divTitle = m.title && m.title !== "F" + m.floor ? "第 " + m.floor + " 节 · " + m.title : "";
      if (divTitle && divTitle !== lastDivider) { article.append(h("div", { cls: "scene-divider" }, divTitle)); lastDivider = divTitle; }
      const proseBox = h("div", { cls: "turn-ai-body" });
      renderProseInto(proseBox, m.content || "");
      const wrap = h("section", { cls: "turn-ai" }, proseBox);

      if (idx === lastAiIdx && !S.streaming) {
        const tools = h("div", { cls: "turn-tools" });
        const sc = Number(m.swipe_count || 1);
        const si = Number(m.swipe_index || 0);
        if (sc > 1) {
          tools.append(
            h("button", { cls: "turn-tool-btn", type: "button", disabled: si <= 0, data: { action: "select-swipe", swipeIndex: String(si - 1) } }, "◀"),
            h("span", { cls: "turn-swipe-meta" }, si + 1 + "/" + sc),
            h("button", { cls: "turn-tool-btn", type: "button", disabled: si >= sc - 1, data: { action: "select-swipe", swipeIndex: String(si + 1) } }, "▶")
          );
        }
        if (Number(m.floor || 0) > 0) {
          tools.append(
            h("button", { cls: "turn-tool-btn", type: "button", data: { action: "regen-turn" } }, "↻ 重写本段"),
            h("button", { cls: "turn-tool-btn", type: "button", data: { action: "rewind-turn", floor: String(Math.max(0, Number(m.floor) - 2)) } }, "↶ 撤回本轮")
          );
        }
        if (tools.childNodes.length) wrap.append(tools);
      }
      article.append(wrap);
    });

    renderQuickChoices(sess.latest_choices || []);
    if (scrollBottom) requestAnimationFrame(() => window.scrollTo(0, document.documentElement.scrollHeight));
  }

  function renderQuickChoices(choices) {
    const row = $("quickChoicesRow");
    clearEl(row);
    const list = Array.isArray(choices) ? choices.filter(Boolean).slice(0, 3) : [];
    if (!list.length || !$("theaterDock").classList.contains("expanded")) { row.classList.add("hidden"); return; }
    row.classList.remove("hidden");
    list.forEach((ch) => row.append(h("button", { cls: "choice-chip", type: "button", data: { action: "pick-choice", choiceText: String(ch) } }, ch)));
  }

  function setDockExpanded(flag) {
    const exp = Boolean(flag);
    $("theaterDock").classList.toggle("expanded", exp);
    $("readerScroll").classList.toggle("dock-expanded", exp && S.view === "theater");
    renderQuickChoices((S.live && S.live.active_session && S.live.active_session.latest_choices) || []);
  }

  function updateSendButton() {
    const btn = $("theaterSendBtn");
    if (!btn) return;
    btn.textContent = S.streaming ? "停止" : "发送";
    btn.classList.toggle("stop", S.streaming);
    btn.dataset.action = S.streaming ? "stop-stream" : "send-turn";
  }

  let _bgGenPollTimer = null;
  let _bgGenNotified = false;

  function stopTheaterBgSyncPoll() {
    if (_bgGenPollTimer) { clearTimeout(_bgGenPollTimer); _bgGenPollTimer = null; }
    _bgGenNotified = false;
  }

  function startTheaterBgSyncPoll() {
    if (_bgGenPollTimer || S.streaming) return;
    _bgGenPollTimer = setTimeout(async () => {
      _bgGenPollTimer = null;
      if (document.visibilityState === "hidden" || S.streaming) return;
      await syncTheaterAfterForegroundReturn({ fromPoll: true });
    }, 2000);
  }

  async function syncTheaterAfterForegroundReturn(opts) {
    if (S.streaming) return;
    const o = opts || {};
    const pending = S.bgGenPending || null;
    if (!pending && S.view !== "theater") return;
    try {
      await refreshLiveState();
    } catch (_) {
      return;
    }
    const sess = S.live && S.live.active_session;
    const isGen = Boolean((sess && sess.generating) || (S.live && S.live.generating));
    if (isGen) {
      if (!_bgGenNotified) {
        _bgGenNotified = true;
        showToast("⏳ 后台仍在生成剧情，完成后自动同步…", 2800);
      }
      startTheaterBgSyncPoll();
      return;
    }
    stopTheaterBgSyncPoll();
    if (pending) {
      const sameSess = sess && String(sess.id || "") === String(pending.sessionId || "");
      const committed = Boolean(sameSess && Number(sess.current_floor || 0) > Number(pending.floorBefore || 0));
      S.bgGenPending = null;
      if (committed) {
        if (S.view === "theater") renderTheaterMessages(true);
        showToast("✅ 后台生成的回复已自动同步", 2400);
      } else if (pending.draft && !pending.asSwipe && !o.fromDisconnect) {
        const inp = $("theaterInput");
        if (inp && !inp.value.trim()) inp.value = pending.draft;
      }
    } else if (S.view === "theater") {
      renderTheaterMessages(false);
    }
  }

  async function runStreamTurn(userText, asSwipe) {
    if (S.streaming) return;
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    const text = String(userText || "").trim();
    if (!asSwipe && !text) return;

    const eng = getActiveEngine();
    const endpoint = eng === "antigravity" ? "/api/agy_cli/chat_stream" : "/api/llm/chat_stream";
    if (eng === "antigravity" && S.live.agy_cli && S.live.agy_cli.lan_restricted) {
      const inp = $("theaterInput");
      if (!asSwipe && inp && !inp.value.trim()) inp.value = text;
      showToast("当前局域网伴侣未开放 AGY CLI，请先配置或切换为 API 引擎", 3400);
      openApiSheet();
      return;
    }
    if (eng === "api" && window.ReaderApiSheet && !window.ReaderApiSheet.hasReadyEngine(S.live)) {
      const inp = $("theaterInput");
      if (!asSwipe && inp && !inp.value.trim()) inp.value = text;
      showToast("⚡ 还没填 AI 密钥哦（已保留输入），10 秒快配即可开玩", 3200);
      openApiSheet();
      return;
    }

    S.bgGenPending = {
      sessionId: String(sess.id || ""),
      floorBefore: Number(sess.current_floor || 0),
      draft: asSwipe ? "" : text,
      asSwipe: Boolean(asSwipe),
    };
    stopTheaterBgSyncPoll();
    S.streaming = true;
    S.abortCtrl = new AbortController();
    updateSendButton();
    setDockExpanded(false);

    const article = $("readerArticle");
    if (!asSwipe) article.append(h("div", { cls: "turn-user" }, h("div", { cls: "turn-user-label" }, "▸ 你的行动"), h("div", null, text)));
    const aiBody = h("div", { cls: "turn-ai-body turn-streaming-cursor" }, asSwipe ? "正在重新演绎本段…" : "正在生成剧情…");
    article.append(h("section", { cls: "turn-ai" }, aiBody));
    window.scrollTo(0, document.documentElement.scrollHeight);

    let accText = "";
    const finishStreaming = () => { S.streaming = false; S.abortCtrl = null; updateSendButton(); };
    try {
      const resp = await fetch(endpoint, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: asSwipe ? "" : text, session_id: sess.id, as_swipe: Boolean(asSwipe) }),
        signal: S.abortCtrl.signal,
      });
      if (!resp.ok || !(resp.headers.get("content-type") || "").toLowerCase().includes("text/event-stream")) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || "请求失败 (" + resp.status + ")");
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buf = "";
      const processChunks = (chunks) => {
        for (const chunk of chunks) {
          const dataLines = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim());
          if (!dataLines.length) continue;
          let ev = null;
          try { ev = JSON.parse(dataLines.join("\n")); } catch (_) { continue; }
          if (ev && ev.type === "delta" && ev.text) {
            accText += ev.text;
            renderProseInto(aiBody, accText);
            window.scrollTo(0, document.documentElement.scrollHeight);
          } else if (ev && ev.type === "error") {
            throw new Error(ev.error || "流式生成出错");
          }
        }
      };
      while (true) {
        const { value, done } = await reader.read();
        buf = (buf + (done ? decoder.decode() : decoder.decode(value, { stream: true }))).replace(/\r\n/g, "\n");
        const parts = buf.split("\n\n");
        buf = done ? "" : (parts.pop() || "");
        processChunks(parts);
        if (done) break;
      }
      S.bgGenPending = null;
      await refreshLiveState();
      finishStreaming();
      renderTheaterMessages(true);
    } catch (err) {
      const isAbort = Boolean(err && err.name === "AbortError");
      const msg = (err && err.message) || String(err);
      const isNetworkDisconnect = !isAbort && /failed to fetch|networkerror|errno\s*110|timed?\s*out|load failed|connection|aborted/i.test(msg);
      if (isAbort) S.bgGenPending = null;
      if (!isAbort && !asSwipe && text && $("theaterInput") && !$("theaterInput").value.trim()) $("theaterInput").value = text;
      const niceMsg = (window.ReaderApiSheet && typeof window.ReaderApiSheet.diagnoseError === "function")
        ? window.ReaderApiSheet.diagnoseError(msg)
        : msg;
      showToast(isAbort ? "已停止生成" : (isNetworkDisconnect ? "⏳ 连接中断，正在检查后台是否已生成完成…" : ("生成失败：" + niceMsg)), 3800);
      finishStreaming();
      if (isNetworkDisconnect && S.bgGenPending) {
        await syncTheaterAfterForegroundReturn({ fromDisconnect: true });
      } else {
        await refreshLiveState().catch(() => {});
        renderTheaterMessages(false);
        if (!isAbort && /api\s*key|密钥|未配置|profile|401|402/i.test(msg)) openApiSheet();
      }
    } finally {
      if (S.streaming || S.abortCtrl) finishStreaming();
    }
  }

  function openSettingsSheet() {
    openSheet("阅读设置", (body) => {
      const curFs = () => clampNum(S.prefs.customFontSize ? S.prefs.fontSize : defaultFontSize(), 14, 36, 18);
      const fsVal = h("span", { cls: "stepper-val" }, curFs() + "px");
      const minusBtn = h("button", { cls: "stepper-btn", type: "button", "aria-label": "减小字号" }, "A-");
      const plusBtn = h("button", { cls: "stepper-btn", type: "button", "aria-label": "增大字号" }, "A+");
      const syncFsBtns = () => {
        const v = curFs();
        fsVal.textContent = v + "px";
        minusBtn.disabled = v <= 14;
        plusBtn.disabled = v >= 36;
      };
      const stepFs = (delta) => {
        S.prefs.customFontSize = true;
        S.prefs.fontSize = clampNum(curFs() + delta, 14, 36, 18);
        applyPrefs();
        syncFsBtns();
      };
      minusBtn.addEventListener("click", () => stepFs(-1));
      plusBtn.addEventListener("click", () => stepFs(1));
      syncFsBtns();

      const ffGroup = h("div", { cls: "seg-group" });
      FONT_FAMILIES.forEach((f) => {
        const b = h("button", { cls: "seg-btn" + (S.prefs.fontFamily === f.id ? " active" : ""), type: "button" }, f.label);
        b.addEventListener("click", () => {
          S.prefs.fontFamily = f.id;
          applyPrefs();
          ffGroup.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
        });
        ffGroup.append(b);
      });

      const lhVal = h("span", { cls: "range-val" }, S.prefs.lineHeight.toFixed(2));
      const lhRange = h("input", {
        type: "range", min: "1.5", max: "2.2", step: "0.05", value: String(S.prefs.lineHeight),
        on: { input: (e) => { S.prefs.lineHeight = Number(e.target.value); lhVal.textContent = S.prefs.lineHeight.toFixed(2); applyPrefs(); } },
      });

      const brVal = h("span", { cls: "range-val" }, Math.round(S.prefs.brightness) + "%");
      const brRange = h("input", {
        type: "range", min: "35", max: "100", step: "5", value: String(S.prefs.brightness),
        on: { input: (e) => { S.prefs.brightness = clampNum(e.target.value, 35, 100, 100); brVal.textContent = Math.round(S.prefs.brightness) + "%"; applyPrefs(); } },
      });
      const eyeBtn = h("button", { cls: "pill-opt" + (S.prefs.eyeCare ? " active" : ""), type: "button" }, S.prefs.eyeCare ? "已开启" : "已关闭");
      eyeBtn.addEventListener("click", () => {
        S.prefs.eyeCare = !S.prefs.eyeCare;
        applyPrefs();
        eyeBtn.classList.toggle("active", S.prefs.eyeCare);
        eyeBtn.textContent = S.prefs.eyeCare ? "已开启" : "已关闭";
      });

      const curTheme = getCurrentTheme();
      const tRow = h("div", { cls: "theme-dots-row" });
      THEMES.forEach((th) => {
        const b = h("button", { cls: "theme-dot-btn" + (th.id === curTheme ? " active" : ""), type: "button", title: th.label },
          h("span", { cls: "theme-swatch", style: { background: th.swatch } }),
          h("span", { cls: "theme-dot-label" }, th.label)
        );
        b.addEventListener("click", () => {
          setTheme(th.id);
          tRow.querySelectorAll(".theme-dot-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
        });
        tRow.append(b);
      });

      const pmGroup = h("div", { cls: "seg-group" });
      PAGE_MODES.forEach((pm) => {
        const b = h("button", { cls: "seg-btn" + (S.prefs.pageMode === pm.id ? " active" : ""), type: "button" }, pm.label);
        b.addEventListener("click", () => {
          const prevRatio = getScrollRatio();
          S.prefs.pageMode = pm.id;
          applyPrefs();
          pmGroup.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          if (S.view === "novel" && window.ReaderPager) {
            window.ReaderPager.setMode(pm.id, prevRatio);
            if (pm.id === "scroll") {
              requestAnimationFrame(() => scrollPageTo(Math.round(Math.max(0, document.documentElement.scrollHeight - window.innerHeight) * prevRatio)));
            }
          }
        });
        pmGroup.append(b);
      });

      const moyuBtn = h("button", { cls: "pill-opt" + (S.prefs.moyu ? " active" : ""), type: "button" }, S.prefs.moyu ? "已开启" : "已关闭");
      moyuBtn.addEventListener("click", () => { S.prefs.moyu = !S.prefs.moyu; applyPrefs(); moyuBtn.classList.toggle("active", S.prefs.moyu); moyuBtn.textContent = S.prefs.moyu ? "已开启" : "已关闭"; });

      const hideBarBtn = h("button", { cls: "pill-opt" + (S.prefs.hideStatusBar ? " active" : ""), type: "button" }, S.prefs.hideStatusBar ? "已隐藏" : "随背景融色");
      hideBarBtn.addEventListener("click", () => {
        S.prefs.hideStatusBar = !S.prefs.hideStatusBar;
        applyPrefs();
        hideBarBtn.classList.toggle("active", S.prefs.hideStatusBar);
        hideBarBtn.textContent = S.prefs.hideStatusBar ? "已隐藏" : "随背景融色";
        showToast(S.prefs.hideStatusBar ? "已开启极简沉浸：隐藏系统状态栏（顶部下拉随时查看）" : "已恢复显示系统状态栏（自动融入背景色）", 2200);
      });

      const orGroup = h("div", { cls: "seg-group" });
      ORIENTATIONS.forEach((o) => {
        const b = h("button", { cls: "seg-btn" + (S.prefs.orientation === o.id ? " active" : ""), type: "button" }, o.label);
        b.addEventListener("click", () => {
          S.prefs.orientation = o.id;
          applyPrefs();
          orGroup.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          if (window.ReaderPager && typeof window.ReaderPager.applyOrientation === "function") window.ReaderPager.applyOrientation();
          const bridge = window.AgyAndroid;
          if (!bridge || typeof bridge.setScreenOrientation !== "function") {
            showToast("当前环境不支持锁定屏幕方向（仅安卓 App 生效），双栏排版仍会在宽屏下生效", 2600);
          }
        });
        orGroup.append(b);
      });

      const wlGroup = h("div", { cls: "seg-group" });
      [{ id: "single", label: "居中限宽单栏" }, { id: "dual", label: "横屏双栏（左右两页）" }].forEach((wl) => {
        const b = h("button", { cls: "seg-btn" + (S.prefs.wideLayout === wl.id ? " active" : ""), type: "button" }, wl.label);
        b.addEventListener("click", () => {
          S.prefs.wideLayout = wl.id;
          applyPrefs();
          wlGroup.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          if (wl.id === "dual" && !(window.ReaderPager && window.ReaderPager.isPaged())) {
            showToast("双栏需配合「左右平移 / 覆盖 / 无动画」翻页模式，并在横屏或宽屏下生效", 2600);
          }
        });
        wlGroup.append(b);
      });

      const avoidCutoutBtn = h("button", { cls: "pill-opt" + (S.prefs.landscapeAvoidCutout ? " active" : ""), type: "button" }, S.prefs.landscapeAvoidCutout ? "已开启" : "已关闭");
      avoidCutoutBtn.addEventListener("click", () => {
        S.prefs.landscapeAvoidCutout = !S.prefs.landscapeAvoidCutout;
        applyPrefs();
        avoidCutoutBtn.classList.toggle("active", S.prefs.landscapeAvoidCutout);
        avoidCutoutBtn.textContent = S.prefs.landscapeAvoidCutout ? "已开启" : "已关闭";
      });

      const phGroup = h("div", { cls: "seg-group" });
      [{ id: "symmetric", val: true, label: "对称页眉与框" }, { id: "classic", val: false, label: "经典无顶栏" }].forEach((opt) => {
        const isOn = (S.prefs.pagerHeaderBar !== false) === opt.val;
        const b = h("button", { cls: "seg-btn" + (isOn ? " active" : ""), type: "button" }, opt.label);
        b.addEventListener("click", () => {
          S.prefs.pagerHeaderBar = opt.val;
          applyPrefs();
          phGroup.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
          b.classList.add("active");
          const pagedNow = Boolean(window.ReaderPager && window.ReaderPager.isPaged());
          showToast(
            opt.val
              ? (pagedNow ? "已开启上下对称页眉与分割线" : "已选对称页眉与分割线（左右翻页模式生效）")
              : (pagedNow ? "已还原经典极简无顶栏排版" : "已选经典无顶栏排版（左右翻页模式生效）"),
            2000
          );
        });
        phGroup.append(b);
      });

      const rows = [
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "字号与字体（14px ~ 36px）"), h("div", { cls: "stepper-pill" }, minusBtn, fsVal, plusBtn), ffGroup),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "行距（1.5 ~ 2.2）"), h("div", { cls: "range-row" }, lhRange, lhVal)),
        h("div", { cls: "set-row" },
          h("div", { cls: "set-row-inline" }, h("div", { cls: "set-label" }, "软件亮度 / 护眼压暗"), eyeBtn),
          h("div", { cls: "range-row" }, brRange, brVal)
        ),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "配色主题（与完整版共享）"), tRow),
      ];
      const rvNow = $("readerView");
      const inNovelMode = S.view === "novel" || Boolean(rvNow && !rvNow.classList.contains("hidden") && rvNow.dataset.legadoOnline === "1");
      if (S.view === "novel") {
        rows.push(h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "翻页模式"), pmGroup));
      }
      if (inNovelMode) {
        rows.push(h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "📑 分页页眉与分割线（可还原旧版）"), phGroup));
      }
      rows.push(h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "📱 屏幕方向（退出阅读器自动恢复）"), orGroup));
      rows.push(h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "↔️ 横屏 / 宽屏排版"), wlGroup));
      rows.push(h("div", { cls: "set-row-inline" }, h("div", { cls: "set-label" }, "📐 横屏避让摄像头挖孔"), avoidCutoutBtn));
      rows.push(h("div", { cls: "set-row-inline" }, h("div", { cls: "set-label" }, "📱 隐藏安卓状态栏（沉浸全屏）"), hideBarBtn));
      rows.push(h("div", { cls: "set-row-inline" }, h("div", { cls: "set-label" }, "🐟 纯文字摸鱼模式（隐藏插画）"), moyuBtn));
      body.append(...rows);
    });
  }

  function openStatusSheet() {
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    openSheet("人物与状态速览", (body) => {
      const st = sess.state || {};
      const grid = h("div", { cls: "stat-grid" });
      [["主角", sess.persona_name || "旅人"], ["时间", st.time || "—"], ["地点", st.location || "—"], ["氛围/心境", st.mood || "—"], ["当前楼层", "F" + (sess.current_floor || 0)], ["分支", sess.active_branch || "main"]].forEach(([k, v]) => {
        grid.append(h("div", { cls: "stat-box" }, h("div", { cls: "stat-k" }, k), h("div", { cls: "stat-v" }, v)));
      });
      body.append(grid);
      if (sess.memory_summary) body.append(h("div", { cls: "entity-item" }, h("div", { cls: "entity-head" }, "📜 剧情记忆摘要"), h("div", { cls: "entity-sub" }, sess.memory_summary)));
      const entities = Array.isArray(sess.entities) ? sess.entities : [];
      if (entities.length) {
        body.append(h("div", { cls: "set-label" }, "已登场人物（" + entities.length + "）"));
        entities.slice(0, 20).forEach((ent) => {
          const rel = ent.relation || ent.role || (ent.affection !== undefined ? "好感 " + ent.affection : "");
          body.append(h("div", { cls: "entity-item" },
            h("div", { cls: "entity-head" }, h("span", null, ent.name || ent.id || "角色"), rel ? h("span", { cls: "book-time" }, String(rel)) : null),
            (ent.summary || ent.description) ? h("div", { cls: "entity-sub" }, ent.summary || ent.description) : null
          ));
        });
      }
    });
  }

  function syncApiBadge() {
    const btn = $("shelfApiBtn");
    if (!btn) return;
    const ready = window.ReaderApiSheet && window.ReaderApiSheet.hasReadyEngine(S.live);
    btn.classList.toggle("accent-pill", !ready);
    btn.textContent = ready ? "⚡ AI" : "⚡ 接 AI";
    const cfg = (S.live && S.live.api_config) || {};
    const prof = (cfg.profiles || []).find((p) => p && p.id === cfg.active_profile);
    btn.title = ready ? ("当前模型：" + (prof && prof.model ? prof.model : "已就绪") + "（点击切换或修改）") : "尚未配置 API Key，点击 10 秒快速接入";
  }

  function openApiSheet() {
    if (!window.ReaderApiSheet || typeof window.ReaderApiSheet.open !== "function") { window.location.href = "/?tab=api"; return; }
    window.ReaderApiSheet.open({
      h, clearEl, openSheet, closeSheet, showToast, apiPost, refreshLiveState, getLive: () => S.live,
      onUpdated: () => { syncApiBadge(); if (S.view === "theater") renderTheaterMessages(false); },
    });
  }

  function openDiscoverTab() {
    const btn = document.querySelector('.shelf-tab[data-legado-tab="discover"]');
    if (btn) {
      btn.click();
    } else {
      showToast("点击顶部「发现找书」即可导入书源并在线搜书");
    }
  }

  function openQuickScenarioSheet() {
    const allSc = Array.isArray(S.live && S.live.scenarios) ? S.live.scenarios : [];
    const seenWorlds = new Set();
    const picked = [];
    allSc.forEach((sc) => {
      if (!sc || !sc.id) return;
      const wk = String(sc.world || sc.id).trim();
      if (!seenWorlds.has(wk)) {
        seenWorlds.add(wk);
        picked.push(sc);
      }
    });
    allSc.forEach((sc) => {
      if (picked.length < 8 && sc && sc.id && !picked.includes(sc)) picked.push(sc);
    });
    openSheet("🎭 挑一部内置剧本直接开玩", (body) => {
      if (!picked.length) {
        body.append(
          h("div", { cls: "entity-sub", style: { padding: "12px 0" } }, "当前还没有内置剧本，可以前往完整版「创意工坊」一键下载更多剧本，或在「发现找书」看小说穿书。"),
          h("a", { cls: "btn-primary", href: "/?tab=workshop", style: { textAlign: "center", display: "block", textDecoration: "none" } }, "🎨 去创意工坊逛逛")
        );
        return;
      }
      body.append(h("div", { cls: "entity-sub", style: { marginBottom: "8px" } }, "免导入小说、默认配好推荐人设与文风，点一下立刻开演："));
      picked.slice(0, 8).forEach((sc) => {
        const actsLen = Array.isArray(sc.acts) ? sc.acts.length : 0;
        const btn = h("button", { cls: "btn-primary", type: "button", style: { flexShrink: "0", padding: "6px 12px", fontSize: "12.5px" } }, "▶ 开玩");
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          btn.textContent = "开局中…";
          try {
            const res = await apiPost("/api/session/start", { scenario_id: sc.id });
            if (res && res.session_id) {
              closeSheet();
              await refreshLiveState();
              await openSession(res.session_id, false);
              showToast("🎭 已开启「" + (sc.name || sc.id) + "」！");
            } else {
              throw new Error((res && res.error) || "开局失败");
            }
          } catch (err) {
            btn.disabled = false;
            btn.textContent = "▶ 开玩";
            showToast("开局失败：" + (err.message || err));
          }
        });
        body.append(
          h("div", { cls: "entity-item", style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px" } },
            h("div", { style: { minWidth: "0", flex: "1" } },
              h("div", { cls: "entity-head", style: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" } }, sc.name || sc.id),
              h("div", { cls: "entity-sub" }, (sc.world || "通用世界观") + (actsLen ? " · 共 " + actsLen + " 幕" : ""))
            ),
            btn
          )
        );
      });
    });
  }

  function openGuideSheet() {
    try { localStorage.setItem(GUIDE_KEY, "1"); } catch (_) {}
    openSheet("✨ 极简阅读与剧场 · 30 秒上手", (body) => {
      body.append(
        h("div", { cls: "guide-steps" },
          h("div", { cls: "guide-step" }, h("strong", null, "⚡ 10 秒原地接入 AI"), "点击书架顶栏「⚡ 接 AI」，可优先选智谱/硅基流动免费试玩模型或 DeepSeek 主力，填入 Key 原地测通。"),
          h("div", { cls: "guide-step" }, h("strong", null, "🔍 在线书源 & 本地看书穿书"), "「发现找书」支持导入 Legado 书源在线追更（也支持本地 .txt/.epub/.docx），任意章节都能一键「穿书开团」当主角。"),
          h("div", { cls: "guide-step" }, h("strong", null, "🎧 离线听书 & 横屏双栏排版"), "看书轻点正文中间呼出目录、横屏双栏翻页、系统原生离线听书（MultiTTS 等）与摸鱼模式；零小说也能直接开内置剧本！"),
          h("div", { cls: "guide-step" }, h("strong", null, "⚙️ 创意工坊与 Galgame 舞台"), "想装社区剧本、玩世界树分叉或 Galgame 视觉小说立绘模式时，点右上角「⚙️ 完整版」无缝切换。")
        ),
        h("div", { cls: "novel-pager-row" },
          h("button", { cls: "btn-primary", type: "button", on: { click: () => { closeSheet(); openApiSheet(); } } }, "⚡ 接入 AI"),
          h("button", { cls: "btn-outline", type: "button", on: { click: () => { closeSheet(); openDiscoverTab(); } } }, "🔍 发现找书"),
          h("button", { cls: "btn-outline", type: "button", on: { click: () => { closeSheet(); openQuickScenarioSheet(); } } }, "🎭 内置剧本")
        ),
        h("button", { cls: "btn-outline", type: "button", on: { click: closeSheet } }, "我知道了，进入书架")
      );
    });
  }

  async function handleAction(target) {
    const action = target.dataset.action;
    if (!action) return;
    if (action === "open-api" || action === "open-engine") { openApiSheet(); return; }
    if (action === "open-guide") { openGuideSheet(); return; }
    if (action === "open-discover") { openDiscoverTab(); return; }
    if (action === "open-quick-scenarios") { openQuickScenarioSheet(); return; }
    if (action === "trigger-import") { $("novelFileInput").click(); return; }
    if (action === "open-session") { await openSession(target.dataset.sessionId, false); return; }
    if (action === "open-novel") { await openNovel(target.dataset.novelId, null, true); return; }
    if (action === "manage-novel") { openManageNovelSheet(target.dataset.novelId); return; }
    if (action === "manage-current-novel") { closeMorePopover(); if (S.novel) openManageNovelSheet(S.novel.novel_id); return; }
    if (action === "goto-chapter") { if (S.novel) await openNovel(S.novel.novel_id, Number(target.dataset.chapterIndex || 1), "first"); return; }
    if (action === "back-shelf") { if (window.ReaderTTS) window.ReaderTTS.stop(true); if (S.abortCtrl) S.abortCtrl.abort(); S.novelReqSeq++; await flushNovelProgressNow(); await Promise.all([refreshLiveState().catch(() => {}), refreshProgressMap().catch(() => {}), refreshMetaMap().catch(() => {})]); renderShelf(); return; }
    if (action === "open-toc") { await openTocSheet(); return; }
    if (action === "open-search") { openSearchSheet(); return; }
    if (action === "toggle-more") { toggleMorePopover(); return; }
    if (action === "toggle-day-night") { toggleDayNightTheme(); return; }
    if (action === "toggle-tts") { setMenuVisible(false); if (window.ReaderTTS) window.ReaderTTS.toggle(); return; }
    if (action === "open-isekai") { closeMorePopover(); openIsekaiSheet(); return; }
    if (action === "open-settings") { openSettingsSheet(); return; }
    if (action === "open-prefetch-config") { await openPrefetchConfigSheet(); return; }
    if (action === "open-status") { closeMorePopover(); openStatusSheet(); return; }
    if (action === "close-sheet") { closeSheet(); return; }
    if (action === "pick-choice") { const inp = $("theaterInput"); inp.value = target.dataset.choiceText || ""; inp.focus(); return; }
    if (action === "send-turn") { const inp = $("theaterInput"); const val = inp.value.trim(); if (!val || S.streaming) return; inp.value = ""; await runStreamTurn(val, false); return; }
    if (action === "stop-stream") { if (S.abortCtrl) S.abortCtrl.abort(); return; }
    if (action === "regen-turn") { await runStreamTurn("", true); return; }
    if (action === "select-swipe") { if (S.streaming) return; try { await apiPost("/api/session/swipe", { index: Number(target.dataset.swipeIndex || 0) }); await refreshLiveState(); renderTheaterMessages(false); } catch (err) { showToast("切换版本失败：" + err.message); } return; }
    if (action === "rewind-turn") { if (S.streaming) return; const fl = Number(target.dataset.floor || 0); if (!window.confirm("确定撤回本轮并回到第 " + fl + " 楼？")) return; try { await apiPost("/api/session/rewind", { floor: fl }); await refreshLiveState(); renderTheaterMessages(true); showToast("已撤回本轮"); } catch (err) { showToast("撤回失败：" + err.message); } }
  }

  function bindEvents() {
    document.addEventListener("click", (e) => {
      if (S.moreOpen && !e.target.closest("#morePopover") && !e.target.closest("#topMoreBtn")) closeMorePopover();
      const tabBtn = e.target.closest("[data-shelf-tab]");
      if (tabBtn) { S.shelfTab = tabBtn.dataset.shelfTab === "novels" ? "novels" : "theaters"; renderShelf(); return; }
      if (e.target === $("sheetBackdrop")) { closeSheet(); return; }
      const actEl = e.target.closest("[data-action]");
      if (actEl) { if (actEl !== $("sheetBackdrop")) handleAction(actEl); return; }
      if (S.view !== "shelf" && e.target.closest("#readerScroll") && !e.target.closest("button,a,input,textarea,select,label")) {
        const sel = window.getSelection ? String(window.getSelection()).trim() : "";
        if (sel) return;
        if (S.menuVisible) { setMenuVisible(false); return; }
        if (S.view === "novel" && window.ReaderPager) {
          const zone = window.ReaderPager.handleTap(e.clientX);
          if (zone === "center") setMenuVisible(true);
        } else {
          const w = Math.max(1, window.innerWidth || 360);
          const rx = e.clientX / w;
          if (rx >= 0.30 && rx <= 0.70) { setMenuVisible(true); if (S.view === "theater") setDockExpanded(false); }
        }
      }
    });
    $("novelFileInput").addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; e.target.value = ""; if (f) handleImportNovelFile(f); });
    $("coverFileInput").addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; e.target.value = ""; if (f) handleUploadCoverFile(f); });
    const inp = $("theaterInput");
    inp.addEventListener("focus", () => { setMenuVisible(false); setDockExpanded(true); });
    inp.addEventListener("compositionstart", () => { S.isComposing = true; });
    inp.addEventListener("compositionend", () => { S.isComposing = false; });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !S.isComposing && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); const val = inp.value.trim(); if (val && !S.streaming) { inp.value = ""; runStreamTurn(val, false); } } });
    window.addEventListener("scroll", () => { const y = window.scrollY; if (S.view !== "shelf" && S.menuVisible && Math.abs(y - S.lastScrollY) > 24) setMenuVisible(false); S.lastScrollY = y; if (S.view === "novel") scheduleSaveNovelProgress(); }, { passive: true });
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        flushNovelProgressNow();
      } else if (document.visibilityState === "visible") {
        syncTheaterAfterForegroundReturn({ fromVisibility: true });
      }
    });
    window.addEventListener("pagehide", flushNovelProgressNow);
    window.addEventListener("agy:task-finished", () => {
      if (S.streaming) return;
      if (window.ReaderOnlineBridge && typeof window.ReaderOnlineBridge.isActive === "function" && window.ReaderOnlineBridge.isActive()) {
        return;
      }
      refreshLiveState().then(() => {
        if (window.ReaderOnlineBridge && typeof window.ReaderOnlineBridge.isActive === "function" && window.ReaderOnlineBridge.isActive()) {
          return;
        }
        if (S.view === "theater") renderTheaterMessages(true);
        else if (S.view === "shelf") renderShelf();
      }).catch(() => {});
    });
    const vv = window.visualViewport;
    if (vv) {
      const isIos = /iPad|iPhone|iPod/.test(navigator.userAgent || "") || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
      const syncKb = () => {
        if (vv.scale && vv.scale > 1.05) {
          document.documentElement.style.setProperty("--kb-offset", "0px");
          return;
        }
        const offsetTop = isIos ? 0 : Math.max(0, vv.offsetTop || 0);
        const kb = Math.max(0, Math.round((window.innerHeight || 0) - (vv.height || 0) - offsetTop));
        document.documentElement.style.setProperty("--kb-offset", (kb > 40 ? kb : 0) + "px");
      };
      vv.addEventListener("resize", syncKb);
      vv.addEventListener("scroll", syncKb);
    }
  }

  async function init() {
    loadPrefs();
    if (window.ReaderPager) {
      window.ReaderPager.init({
        getChapterInfo: () => S.novel ? { bookTitle: S.novel.title || "", chapterTitle: S.novel.chapter_title, chapterIndex: S.novel.index, totalChapters: S.novel.total_chapters } : null,
        isModalOpen: () => !$("sheetBackdrop").classList.contains("hidden") || S.moreOpen,
        closeMenusIfOpen: () => { if (S.menuVisible) setMenuVisible(false); if (S.moreOpen) closeMorePopover(); },
        onPageChange: () => scheduleSaveNovelProgress(),
        onNextChapter: () => {
          if (!S.novel) return;
          if (S.novel.next_index !== null && S.novel.next_index !== undefined) openNovel(S.novel.novel_id, S.novel.next_index, "first");
          else showToast("已经是最后一章啦");
        },
        onPrevChapter: () => {
          if (!S.novel) return;
          if (S.novel.prev_index !== null && S.novel.prev_index !== undefined) openNovel(S.novel.novel_id, S.novel.prev_index, "last");
          else showToast("已经是第一章啦");
        },
      });
    }
    if (window.ReaderTTS) {
      window.ReaderTTS.init({
        showToast,
        openSheet,
        closeSheet,
        getMeta: () => S.view === "novel" && S.novel
          ? {
              bookId: S.novel.novel_id,
              chapterIndex: Number(S.novel.chapter_index || 0),
              bookTitle: getNovelDisplayTitle(S.novel.novel_id, S.novel.title),
              chapterTitle: S.novel.chapter_title,
            }
          : { bookTitle: "AGY-Tavern", chapterTitle: $("readerTitle") ? $("readerTitle").textContent : "互动剧场" },
        onChapterEnd: () => {
          if (S.view === "novel" && S.novel && S.novel.next_index !== null && S.novel.next_index !== undefined) {
            openNovel(S.novel.novel_id, S.novel.next_index, "first", { autoContinueTts: true });
          } else {
            showToast("本章已朗读完毕");
            if (window.ReaderTTS) window.ReaderTTS.stop(false);
          }
        },
        onPrevChapter: () => {
          if (S.view === "novel" && S.novel && S.novel.prev_index !== null && S.novel.prev_index !== undefined) {
            openNovel(S.novel.novel_id, S.novel.prev_index, "first", { autoContinueTts: true });
          }
        },
      });
    }
    bindEvents();
    window.__agyHandleBack = function () {
      const morePop = $("morePopover");
      if (S.moreOpen || (morePop && !morePop.classList.contains("hidden"))) {
        closeMorePopover();
        if (window.ReaderOnlineBridge && window.ReaderOnlineBridge.pagerHooks && typeof window.ReaderOnlineBridge.pagerHooks.closeMenusIfOpen === "function") {
          window.ReaderOnlineBridge.pagerHooks.closeMenusIfOpen();
        }
        return true;
      }
      const sheetBg = $("sheetBackdrop");
      if (sheetBg && !sheetBg.classList.contains("hidden")) {
        closeSheet();
        const panel = $("sheetPanel");
        if (panel) panel.classList.remove("legado-sheet-wide", "toc-half-sheet");
        return true;
      }
      const selBar = $("readerSelBar");
      if (selBar && !selBar.classList.contains("hidden")) {
        selBar.classList.add("hidden");
        try { const sel = window.getSelection && window.getSelection(); if (sel) sel.removeAllRanges(); } catch (_) {}
        return true;
      }
      if (window.ReaderOnlineBridge && typeof window.ReaderOnlineBridge.isActive === "function" && window.ReaderOnlineBridge.isActive()) {
        if (window.__agyOnlineMenuVisible && window.ReaderOnlineBridge.pagerHooks && typeof window.ReaderOnlineBridge.pagerHooks.closeMenusIfOpen === "function") {
          window.ReaderOnlineBridge.pagerHooks.closeMenusIfOpen();
          return true;
        }
        if (typeof window.ReaderOnlineBridge.exit === "function") {
          window.ReaderOnlineBridge.exit();
          return true;
        }
      }
      if (S.view === "novel" || S.view === "theater") {
        if (S.menuVisible) {
          setMenuVisible(false);
          return true;
        }
        handleAction({ dataset: { action: "back-shelf" } });
        return true;
      }
      if (window.ReaderLegado && typeof window.ReaderLegado.isDiscoverActive === "function" && window.ReaderLegado.isDiscoverActive()) {
        if (typeof window.ReaderLegado.leaveDiscoverTab === "function") window.ReaderLegado.leaveDiscoverTab();
        S.shelfTab = "novels";
        renderShelf();
        if (typeof window.ReaderLegado.injectOnlineBooks === "function") window.ReaderLegado.injectOnlineBooks(false);
        return true;
      }
      if (S.shelfTab !== "novels") {
        S.shelfTab = "novels";
        renderShelf();
        if (window.ReaderLegado && typeof window.ReaderLegado.injectOnlineBooks === "function") {
          window.ReaderLegado.injectOnlineBooks(false);
        }
        return true;
      }
      return false;
    };
    try { await Promise.all([refreshLiveState(), refreshProgressMap(), refreshMetaMap()]); renderShelf(); }
    catch (err) { showToast("初始化失败：" + err.message, 4000); renderShelf(); }
    try {
      const qs = new URLSearchParams(window.location.search || "");
      const initNovel = String(qs.get("novel") || "").trim();
      if (initNovel) {
        const prog = S.progressMap && S.progressMap[initNovel];
        const startIdx = prog && Number(prog.chapter_index) > 0 ? Number(prog.chapter_index) : 1;
        await openNovel(initNovel, startIdx, "saved");
        return;
      }
    } catch (_) {}
    try { if (!localStorage.getItem(GUIDE_KEY)) openGuideSheet(); } catch (_) {}
  }

  init();
})();
