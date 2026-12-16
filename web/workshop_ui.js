/* AGY-Tavern Decentralized Creative Workshop UI (vanilla JS, zero deps)
 * Browse official + subscribed community registries, one-click safe install / lossless update,
 * manage custom registry URLs, and package local assets into CI-ready PR submission bundles.
 */
(function () {
  "use strict";

  var WS_FAV_KEY = "agy_ws_favs_v1";

  function _loadFavs() {
    try {
      var raw = localStorage.getItem(WS_FAV_KEY);
      var obj = raw ? JSON.parse(raw) : {};
      return (obj && typeof obj === "object") ? obj : {};
    } catch (_) {
      return {};
    }
  }

  function _saveFavs(obj) {
    try {
      localStorage.setItem(WS_FAV_KEY, JSON.stringify(obj || {}));
    } catch (_) {}
  }

  var WS = {
    loaded: false,
    loading: false,
    category: "all",
    query: "",
    sortBy: "featured",
    onlyFav: false,
    favs: _loadFavs(),
    items: [],
    sources: [],
    sourceStatus: [],
    categories: [
      { id: "all", label: "全部作品", icon: "✨" },
      { id: "scenario", label: "导演剧本", icon: "📜" },
      { id: "character", label: "精品角色卡", icon: "🎭" },
      { id: "lorebook", label: "世界书", icon: "📚" },
      { id: "preset", label: "文风预设", icon: "✍️" },
      { id: "theme", label: "外观与快捷包", icon: "🎨" },
    ],
    submitUrl: "https://github.com/qq836629074/AGY-Tavern-Workshop/issues/new?template=submit_pack.yml",
    installing: {},
    submitCoverBase64: "",
    submitCoverName: "",
  };

  var DEFAULT_SUBMIT_URL = "https://github.com/qq836629074/AGY-Tavern-Workshop/issues/new?template=submit_pack.yml";

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function _escJs(s) {
    if (typeof escJs === "function") return escJs(String(s == null ? "" : s));
    return _esc(
      String(s == null ? "" : s)
        .replace(/\\/g, "\\\\")
        .replace(/'/g, "\\'")
        .replace(/"/g, '\\"')
        .replace(/\r/g, "\\r")
        .replace(/\n/g, "\\n")
    );
  }

  function _safeHttpUrl(u, fallback) {
    var s = String(u || "").trim();
    if (/^https?:\/\//i.test(s)) return s;
    return fallback || DEFAULT_SUBMIT_URL;
  }

  function _notify(msg) {
    if (typeof toast === "function") toast(msg);
  }

  function _data() {
    return (typeof DATA !== "undefined" && DATA) ? DATA : (window.DATA || {});
  }

  function _fmtSize(bytes) {
    var n = Number(bytes || 0);
    if (!n) return "";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function _catMeta(catId) {
    return WS.categories.find(function (c) { return c.id === catId; }) || { id: catId, label: catId, icon: "📦" };
  }

  function _ensureModal(id) {
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.className = "modal-backdrop";
      el.addEventListener("click", function (ev) {
        if (ev.target === el) el.classList.remove("open");
      });
    }
    document.body.appendChild(el);
    return el;
  }

  async function loadWorkshopCatalog(forceRefresh) {
    if (WS.loading) return;
    WS.loading = true;
    _renderView();
    try {
      var qs = "/api/workshop/catalog?refresh=" + (forceRefresh ? "1" : "0");
      var res = await fetch(qs);
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || "拉取创意工坊目录失败");
      WS.items = data.items || [];
      WS.sources = data.sources || [];
      WS.sourceStatus = data.source_status || [];
      if (Array.isArray(data.categories) && data.categories.length) WS.categories = data.categories;
      if (data.submit_url) WS.submitUrl = _safeHttpUrl(data.submit_url, DEFAULT_SUBMIT_URL);
      WS.loaded = true;
    } catch (e) {
      _notify("拉取创意工坊失败：" + (e.message || e));
    } finally {
      WS.loading = false;
      _renderView();
    }
  }

  function renderWorkshop() {
    if (!WS.loaded && !WS.loading) {
      loadWorkshopCatalog(false);
    } else {
      _renderView();
    }
  }

  function _filteredItems() {
    var q = String(WS.query || "").trim().toLowerCase();
    var arr = WS.items.filter(function (it) {
      if (WS.onlyFav && !WS.favs[it.key]) return false;
      if (WS.category !== "all" && it.category !== WS.category) return false;
      if (q) {
        var hay = [it.name, it.author, it.description, (it.tags || []).join(" ")].join(" ").toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    });
    var sortBy = WS.sortBy || "featured";
    arr.sort(function (a, b) {
      if (sortBy === "newest") {
        var da = String(a.updated_at || "");
        var db = String(b.updated_at || "");
        if (db !== da) return db.localeCompare(da);
        return String(a.id || "").localeCompare(String(b.id || ""));
      }
      if (sortBy === "smallest") {
        var sa = Number(a.size_bytes || 0);
        var sb = Number(b.size_bytes || 0);
        if (sa !== sb) return sa - sb;
        return String(a.id || "").localeCompare(String(b.id || ""));
      }
      // featured (default): featured first, then newest updated_at desc
      var fa = a.featured ? 0 : 1;
      var fb = b.featured ? 0 : 1;
      if (fa !== fb) return fa - fb;
      var ua = String(a.updated_at || "");
      var ub = String(b.updated_at || "");
      if (ub !== ua) return ub.localeCompare(ua);
      return String(a.id || "").localeCompare(String(b.id || ""));
    });
    return arr;
  }

  function _workshopCoverSrc(rawUrl) {
    var u = String(rawUrl || "").trim();
    if (!u) return "";
    if (/^https?:\/\//i.test(u)) {
      return "/api/workshop/cover?url=" + encodeURIComponent(u);
    }
    return u;
  }

  function _coverPlaceholderInner(cm, title) {
    return (
      '<div class="ws-cover-ph-icon">' + _esc(cm.icon) + '</div>' +
      '<div class="ws-cover-ph-label">' + _esc(cm.label) + '</div>' +
      '<div class="ws-cover-ph-title">' + _esc(title || "") + '</div>'
    );
  }

  function wsCoverFallback(imgEl) {
    if (!imgEl || !imgEl.parentNode) return;
    var box = imgEl.parentNode;
    var catId = box.getAttribute("data-cat") || "scenario";
    var title = box.getAttribute("data-title") || "";
    var cm = _catMeta(catId);
    imgEl.remove();
    box.classList.add("is-placeholder", "ws-ph-" + catId);
    var holder = document.createElement("div");
    holder.className = "ws-cover-ph-body";
    holder.innerHTML = _coverPlaceholderInner(cm, title);
    box.insertBefore(holder, box.firstChild);
  }

  function _countBadgeHtml(counts) {
    if (!counts || typeof counts !== "object") return "";
    var map = {
      scenarios: "📜剧本",
      characters: "🎭角色",
      lorebooks: "📚世界书",
      personas: "👤人设",
      presets: "✍️预设",
      directives: "📌规则",
      avatars: "🖼️头像",
      themes: "🎨皮肤",
    };
    return Object.keys(counts)
      .filter(function (k) { return Number(counts[k] || 0) > 0 && map[k]; })
      .map(function (k) { return '<span class="ws-count-pill">' + map[k] + "×" + counts[k] + "</span>"; })
      .join("");
  }

  function _renderView() {
    var body = document.getElementById("viewBody");
    if (!body) return;
    var activeTab = (typeof ACTIVE_TAB !== "undefined") ? ACTIVE_TAB : "";
    if (activeTab && activeTab !== "workshop") return;

    var catTabsHtml = WS.categories.map(function (c) {
      var cnt = c.id === "all"
        ? WS.items.length
        : WS.items.filter(function (x) { return x.category === c.id; }).length;
      return (
        '<button type="button" class="ws-cat-btn' + (WS.category === c.id ? " active" : "") + '" onclick="wsSelectCategory(\'' + _escJs(c.id) + '\')">' +
        _esc(c.icon) + " " + _esc(c.label) + (cnt ? ' <span class="ws-cat-cnt">' + cnt + "</span>" : "") +
        "</button>"
      );
    }).join("");

    var srcPillsHtml = (WS.sourceStatus || []).map(function (s) {
      var cls = s.disabled ? "ws-src-off" : (s.ok ? "ws-src-ok" : "ws-src-err");
      var txt = s.disabled ? "已停用" : (s.ok ? (s.count + " 项") : "不可达");
      return '<span class="ws-src-pill ' + cls + '" title="' + _esc(s.error || s.used_url || "") + '">' + _esc(s.name) + " · " + txt + "</span>";
    }).join("");

    var list = _filteredItems();
    var cardsHtml = "";
    if (WS.loading && !WS.items.length) {
      cardsHtml = '<div class="ws-empty-box"><span class="mp-spinner"></span> 正在通过多节点加速拉取创意工坊目录…</div>';
    } else if (!list.length) {
      cardsHtml =
        '<div class="ws-empty-box">' +
        '  <div style="font-size:14px;margin-bottom:6px;">当前筛选下暂无作品 🐾</div>' +
        '  <div class="meta-text" style="font-size:12px;">可切换分类、清空搜索词，或点击「🌐 订阅工坊源」添加更多社区频道。</div>' +
        '</div>';
    } else {
      cardsHtml = '<div class="ws-grid">' + list.map(function (it, idx) {
        var cm = _catMeta(it.category);
        var busy = !!WS.installing[it.id];
        var actionBtn = "";
        var keySafe = _escJs(it.key);
        if (busy) {
          actionBtn = '<button class="btn sm primary" type="button" disabled>⏳ 安装中…</button>';
        } else if (it.update_available) {
          actionBtn = '<button class="btn sm primary" type="button" onclick="wsInstallByKey(\'' + keySafe + '\')">⬆️ 更新至 v' + _esc(it.version) + '</button>';
        } else if (it.installed) {
          actionBtn = '<button class="btn sm" type="button" onclick="wsInstallByKey(\'' + keySafe + '\')" title="重新覆盖安装（不会删除你的剧情存档）">✅ 已安装 · 重装</button>';
        } else {
          actionBtn = '<button class="btn sm primary" type="button" onclick="wsInstallByKey(\'' + keySafe + '\')">⬇️ 一键安装</button>';
        }
        var tagsHtml = (it.tags || []).slice(0, 5).map(function (t) {
          return '<span class="ws-tag">#' + _esc(t) + "</span>";
        }).join("");
        var isFav = !!WS.favs[it.key];
        var favBtnHtml =
          '<button type="button" class="ws-fav-btn' + (isFav ? " active" : "") + '" title="' + (isFav ? "取消本地收藏" : "加入本地收藏") + '" onclick="event.stopPropagation();wsToggleFav(\'' + keySafe + '\')">' +
          (isFav ? "★" : "☆") +
          "</button>";
        var coverSrc = _workshopCoverSrc(it.cover_url);
        var coverHtml = coverSrc
          ? '<div class="ws-card-cover" data-cat="' + _esc(it.category) + '" data-title="' + _esc(it.name) + '"><img src="' + _esc(coverSrc) + '" loading="lazy" alt="' + _esc(it.name) + '" onerror="wsCoverFallback(this)" />' + favBtnHtml + '</div>'
          : '<div class="ws-card-cover is-placeholder ws-ph-' + _esc(it.category) + '"><div class="ws-cover-ph-body">' + _coverPlaceholderInner(cm, it.name) + '</div>' + favBtnHtml + '</div>';
        return (
          '<article class="ws-card' + (it.featured ? " is-featured" : "") + '">' +
          coverHtml +
          '  <div class="ws-card-head">' +
          '    <span class="ws-cat-badge">' + _esc(cm.icon) + " " + _esc(cm.label) + '</span>' +
          (it.featured ? '<span class="ws-feat-badge">★ 精选</span>' : "") +
          (it.installed ? '<span class="ws-inst-badge">已装 v' + _esc(it.installed_version || it.version) + '</span>' : "") +
          '    <span class="ws-ver-text">v' + _esc(it.version) + '</span>' +
          '  </div>' +
          '  <h3 class="ws-card-title">' + _esc(it.name) + '</h3>' +
          '  <div class="ws-card-meta">作者：' + _esc(it.author) + (it.size_bytes ? " · " + _fmtSize(it.size_bytes) : "") + (it.updated_at ? " · " + _esc(it.updated_at) : "") + '</div>' +
          '  <p class="ws-card-desc">' + _esc(it.description) + '</p>' +
          '  <div class="ws-counts-row">' + _countBadgeHtml(it.counts) + '</div>' +
          (tagsHtml ? '<div class="ws-tags-row">' + tagsHtml + '</div>' : "") +
          '  <div class="ws-card-actions">' +
          actionBtn +
          '    <button class="btn sm" type="button" onclick="wsOpenDetail(\'' + keySafe + '\')">👁️ 详情</button>' +
          '  </div>' +
          '</article>'
        );
      }).join("") + "</div>";
    }

    var favCount = WS.items.filter(function (x) { return !!WS.favs[x.key]; }).length;
    body.innerHTML =
      '<div class="ws-page">' +
      '  <div class="ws-hero">' +
      '    <div class="ws-hero-text">' +
      '      <h2>🎨 AGY-Tavern 创意工坊</h2>' +
      '      <p>零脚本纯数据社区资源库 · 支持官方精选与自定义工坊源订阅，一键安全安装并自动保护存档进度。</p>' +
      '    </div>' +
      '    <div class="ws-hero-actions">' +
      '      <button class="btn primary" type="button" onclick="wsOpenSubmitModal()">📤 打包投稿作品</button>' +
      '      <button class="btn" type="button" onclick="wsOpenSourcesModal()">🌐 订阅工坊源 (' + WS.sources.length + ')</button>' +
      '      <button class="btn" type="button" onclick="wsRefreshCatalog()" ' + (WS.loading ? "disabled" : "") + '>' + (WS.loading ? "⏳ 刷新中…" : "🔄 刷新列表") + '</button>' +
      '    </div>' +
      '  </div>' +
      '  <div class="ws-toolbar">' +
      '    <div class="ws-cats">' + catTabsHtml +
      '      <button type="button" class="ws-cat-btn ws-fav-filter' + (WS.onlyFav ? " active" : "") + '" onclick="wsToggleFavFilter()">⭐ 收藏' + (favCount ? ' <span class="ws-cat-cnt">' + favCount + '</span>' : '') + '</button>' +
      '    </div>' +
      '    <div class="ws-toolbar-right">' +
      '      <select class="ws-sort-sel" aria-label="排序方式" onchange="wsChangeSort(this.value)">' +
      '        <option value="featured"' + (WS.sortBy === "featured" ? " selected" : "") + '>排序：精选推荐</option>' +
      '        <option value="newest"' + (WS.sortBy === "newest" ? " selected" : "") + '>排序：最新更新</option>' +
      '        <option value="smallest"' + (WS.sortBy === "smallest" ? " selected" : "") + '>排序：轻量优先</option>' +
      '      </select>' +
      '      <div class="ws-search-wrap">' +
      '        <input id="wsSearchInput" type="text" value="' + _esc(WS.query) + '" placeholder="搜作品名、作者、题材标签…" oninput="wsOnSearchInput(this.value)" />' +
      '      </div>' +
      '    </div>' +
      '  </div>' +
      (srcPillsHtml ? '<div class="ws-src-strip">' + srcPillsHtml + '</div>' : "") +
      cardsHtml +
      '</div>';
  }

  function wsSelectCategory(catId) {
    WS.category = catId || "all";
    _renderView();
  }

  function wsChangeSort(val) {
    WS.sortBy = val || "featured";
    _renderView();
  }

  function wsToggleFav(itemKey) {
    if (!itemKey) return;
    if (WS.favs[itemKey]) delete WS.favs[itemKey];
    else WS.favs[itemKey] = true;
    _saveFavs(WS.favs);
    _renderView();
  }

  function wsToggleFavFilter() {
    WS.onlyFav = !WS.onlyFav;
    _renderView();
  }

  function wsOnSearchInput(val) {
    WS.query = String(val || "");
    _renderView();
    var inp = document.getElementById("wsSearchInput");
    if (inp) {
      inp.focus();
      inp.setSelectionRange(inp.value.length, inp.value.length);
    }
  }

  function wsRefreshCatalog() {
    loadWorkshopCatalog(true);
  }

  async function wsInstallByKey(itemKey) {
    var it = WS.items.find(function (x) { return x.key === itemKey; });
    if (!it || WS.installing[it.id]) return;
    WS.installing[it.id] = true;
    _renderView();
    try {
      var res = await fetch("/api/workshop/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pack_id: it.id,
          download_url: it.download_url,
          name: it.name,
          version: it.version,
          registry_id: it.registry_id,
          sha256: it.sha256 || "",
          conflict_policy: "overwrite",
        }),
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || "安装失败");
      it.installed = true;
      it.installed_version = it.version;
      it.update_available = false;
      var rep = data.report || {};
      var totalInstalled = (rep.installed || []).length + (rep.overwritten || []).length;
      _notify("✨ 已安全安装「" + it.name + "」（共写入 " + totalInstalled + " 项资源，原有存档未受影响）");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _notify("安装失败：" + (e.message || e));
    } finally {
      delete WS.installing[it.id];
      _renderView();
    }
  }

  function wsOpenDetail(itemKey) {
    var it = WS.items.find(function (x) { return x.key === itemKey; });
    if (!it) return;
    var cm = _catMeta(it.category);
    var modal = _ensureModal("wsDetailModal");
    var detailCoverSrc = _workshopCoverSrc(it.cover_url);
    var detailCover = detailCoverSrc
      ? '<div class="ws-detail-cover"><img src="' + _esc(detailCoverSrc) + '" alt="' + _esc(it.name) + '" onerror="this.parentNode.style.display=\'none\';" /></div>'
      : "";
    modal.innerHTML =
      '<div class="modal ws-modal">' +
      '  <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;">' +
      '    <div>' +
      '      <span class="ws-cat-badge">' + _esc(cm.icon) + " " + _esc(cm.label) + '</span> ' +
      '      <span class="ws-ver-text">v' + _esc(it.version) + '</span>' +
      '      <h2 style="font-size:18px;margin:6px 0 2px;">' + _esc(it.name) + '</h2>' +
      '      <div class="meta-text" style="font-size:12px;">作者：' + _esc(it.author) + ' · 来源：' + _esc(it.registry_name || it.registry_id) + (it.size_bytes ? " · " + _fmtSize(it.size_bytes) : "") + '</div>' +
      '    </div>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'wsDetailModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      detailCover +
      '  <p style="font-size:13.5px;line-height:1.65;margin:10px 0;">' + _esc(it.description) + '</p>' +
      '  <div class="ws-counts-row" style="margin-bottom:8px;">' + _countBadgeHtml(it.counts) + '</div>' +
      (it.changelog ? '<div class="ws-changelog"><strong>更新日志：</strong>' + _esc(it.changelog) + '</div>' : "") +
      '  <div class="meta-text" style="font-size:11px;word-break:break-all;margin:8px 0;">安全校验：纯数据 .agypack.zip（零可执行脚本）' + (it.sha256 ? " · SHA256: " + _esc(it.sha256.slice(0, 16)) + "…" : "") + '</div>' +
      '  <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">' +
      '    <button class="btn" type="button" onclick="document.getElementById(\'wsDetailModal\').classList.remove(\'open\')">关闭</button>' +
      '    <button class="btn primary" type="button" onclick="document.getElementById(\'wsDetailModal\').classList.remove(\'open\');wsInstallByKey(\'' + _escJs(it.key) + '\')">' + (it.update_available ? "⬆️ 立即更新" : (it.installed ? "🔄 重新安装" : "⬇️ 一键安装")) + '</button>' +
      '  </div>' +
      '</div>';
    modal.classList.add("open");
  }

  function wsOpenSourcesModal() {
    var modal = _ensureModal("wsSourcesModal");
    var rows = (WS.sources || []).map(function (s, idx) {
      return (
        '<div class="ws-src-item">' +
        '  <label style="display:flex;align-items:center;gap:8px;flex:1;min-width:0;">' +
        '    <input type="checkbox" ' + (s.enabled ? "checked" : "") + ' onchange="wsToggleSource(' + idx + ', this.checked)" />' +
        '    <div style="min-width:0;">' +
        '      <div style="font-weight:600;font-size:13px;">' + _esc(s.name) + (s.builtin ? ' <span class="tag accent" style="font-size:10px;">官方</span>' : ' <span class="tag gold" style="font-size:10px;">社区源</span>') + '</div>' +
        '      <div class="meta-text" style="font-size:11px;word-break:break-all;">' + _esc(s.url) + '</div>' +
        '    </div>' +
        '  </label>' +
        (!s.builtin ? '<button class="btn sm danger" type="button" onclick="wsDeleteSource(' + idx + ')">删</button>' : "") +
        '</div>'
      );
    }).join("");

    modal.innerHTML =
      '<div class="modal ws-modal">' +
      '  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">' +
      '    <h2 style="font-size:16px;margin:0;">🌐 创意工坊源订阅管理</h2>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'wsSourcesModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div class="meta-text" style="font-size:12px;margin-bottom:10px;">支持订阅任意社区或群友托管的兼容 <code>index.json</code> 地址（支持 GitHub Raw 自动国内镜像加速）。</div>' +
      '  <div class="ws-src-list">' + rows + '</div>' +
      '  <div class="ws-add-src-box">' +
      '    <div style="font-size:12.5px;font-weight:600;margin-bottom:6px;">➕ 添加新的社区工坊源</div>' +
      '    <div class="form-row"><label>工坊名称</label><input id="wsNewSrcName" type="text" placeholder="例如：XX同好群自建工坊" /></div>' +
      '    <div class="form-row"><label>索引清单 URL（index.json）</label><input id="wsNewSrcUrl" type="text" placeholder="https://raw.githubusercontent.com/user/repo/main/index.json" /></div>' +
      '    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:8px;">' +
      '      <button class="btn primary" type="button" onclick="wsAddCustomSource()">➕ 添加并刷新</button>' +
      '    </div>' +
      '  </div>' +
      '</div>';
    modal.classList.add("open");
  }

  async function _saveSourcesAndReload(nextList) {
    try {
      var res = await fetch("/api/workshop/sources/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sources: nextList }),
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || "保存失败");
      WS.sources = data.sources || nextList;
      _notify("✅ 已更新工坊订阅源");
      wsOpenSourcesModal();
      loadWorkshopCatalog(true);
    } catch (e) {
      _notify("保存工坊源失败：" + (e.message || e));
    }
  }

  function wsToggleSource(idx, checked) {
    var next = WS.sources.map(function (s, i) {
      return i === idx ? Object.assign({}, s, { enabled: !!checked }) : s;
    });
    _saveSourcesAndReload(next);
  }

  function wsDeleteSource(idx) {
    var next = WS.sources.filter(function (_, i) { return i !== idx; });
    _saveSourcesAndReload(next);
  }

  function wsAddCustomSource() {
    var name = ((document.getElementById("wsNewSrcName") || {}).value || "").trim();
    var url = ((document.getElementById("wsNewSrcUrl") || {}).value || "").trim();
    if (!name || !/^https?:\/\//i.test(url)) {
      _notify("请填写工坊名称和以 http:// 或 https:// 开头的 index.json 地址");
      return;
    }
    var next = WS.sources.concat([{
      id: "community_" + Date.now().toString(36),
      name: name,
      url: url,
      enabled: true,
      builtin: false,
      note: "社区自定义工坊源",
    }]);
    _saveSourcesAndReload(next);
  }

  function wsOnCoverFileChange(inputEl) {
    var file = inputEl && inputEl.files && inputEl.files[0];
    if (!file) {
      wsClearCoverFile();
      return;
    }
    if (file.size > 3 * 1024 * 1024) {
      _notify("封面图片不能超过 3 MB，请压缩后再选择");
      inputEl.value = "";
      return;
    }
    var reader = new FileReader();
    reader.onload = function () {
      WS.submitCoverBase64 = String(reader.result || "");
      WS.submitCoverName = file.name || "cover";
      var prev = document.getElementById("wsSubCoverPreview");
      if (prev) {
        prev.innerHTML =
          '<img src="' + _esc(WS.submitCoverBase64) + '" alt="封面预览" />' +
          '<button type="button" class="btn sm" onclick="wsClearCoverFile()">✕ 清除封面</button>';
        prev.style.display = "flex";
      }
    };
    reader.readAsDataURL(file);
  }

  function wsClearCoverFile() {
    WS.submitCoverBase64 = "";
    WS.submitCoverName = "";
    var inp = document.getElementById("wsSubCoverFile");
    if (inp) inp.value = "";
    var prev = document.getElementById("wsSubCoverPreview");
    if (prev) {
      prev.innerHTML = "";
      prev.style.display = "none";
    }
  }

  function wsOpenSubmitModal() {
    var d = _data();
    var scenarios = d.scenarios || [];
    var chars = d.characters || [];
    var lores = d.lorebooks || [];
    var personas = d.personas || [];
    var presets = d.presets || [];
    var directives = d.directives || [];
    WS.submitCoverBase64 = "";
    WS.submitCoverName = "";

    function _checkGroup(title, list, clsName) {
      if (!list.length) return "";
      var items = list.map(function (x) {
        return '<label class="ws-pick-item"><input type="checkbox" class="' + clsName + '" value="' + _esc(x.id) + '" /> <span>' + _esc(x.name || x.id) + '</span></label>';
      }).join("");
      return '<div class="ws-pick-group"><div class="ws-pick-title">' + title + '</div><div class="ws-pick-list">' + items + '</div></div>';
    }

    function _directiveCheckGroup(list) {
      if (!list.length) return "";
      var items = list.map(function (x) {
        var scopeLabel = x.scope === "world" ? ("世界:" + (x.target || "")) : "全局";
        var catTag = x.category ? ("[" + x.category + "] ") : "";
        return (
          '<label class="ws-pick-item" title="' + _esc((x.content || "").slice(0, 120)) + '">' +
          '  <input type="checkbox" class="wsSubDir" value="' + _esc(x.id) + '" />' +
          '  <span>' + _esc(catTag + (x.title || x.id)) + ' <em class="ws-dir-scope">(' + _esc(scopeLabel) + ')</em></span>' +
          '</label>'
        );
      }).join("");
      return (
        '<div class="ws-pick-group">' +
        '  <div class="ws-pick-title">📌 选择要附带的规则库条目（按需单选，默认全不勾选，避免误打无关规则）</div>' +
        '  <div class="ws-pick-list">' + items + '</div>' +
        '</div>'
      );
    }

    var modal = _ensureModal("wsSubmitModal");
    modal.innerHTML =
      '<div class="modal ws-modal">' +
      '  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">' +
      '    <h2 style="font-size:16px;margin:0;">📤 打包作品投稿到创意工坊</h2>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'wsSubmitModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div class="meta-text" style="font-size:12px;margin-bottom:10px;">勾选本地资产一键打包，下载后直接把 <code>.zip</code> 拖进 GitHub 投稿页即可（<strong>无需 Fork、无需懂 Git</strong>，审核贴标签后机器人自动全网上架）。</div>' +
      '  <div class="ws-submit-grid">' +
      '    <div class="form-row"><label>作品英文 ID（小写字母/数字/_）</label><input id="wsSubId" type="text" placeholder="如: rain_night_detective" /></div>' +
      '    <div class="form-row"><label>作品展示名称</label><input id="wsSubName" type="text" placeholder="如: 雨夜侦探录" /></div>' +
      '    <div class="form-row"><label>作品分类</label><select id="wsSubCat">' +
      '      <option value="scenario">📜 导演剧本</option>' +
      '      <option value="character">🎭 精品角色卡</option>' +
      '      <option value="lorebook">📚 世界书 / 设定集</option>' +
      '      <option value="preset">✍️ 文风预设与规则</option>' +
      '      <option value="theme">🎨 外观与快捷包</option>' +
      '    </select></div>' +
      '    <div class="form-row"><label>作者署名</label><input id="wsSubAuthor" type="text" placeholder="你的昵称" /></div>' +
      '    <div class="form-row"><label>版本号</label><input id="wsSubVer" type="text" value="1.0.0" /></div>' +
      '    <div class="form-row"><label>标签（逗号分隔）</label><input id="wsSubTags" type="text" placeholder="悬疑, 治愈, 多分支" /></div>' +
      '  </div>' +
      '  <div class="form-row"><label>作品简介</label><textarea id="wsSubDesc" rows="2" placeholder="一句话介绍你的作品亮点与玩法…"></textarea></div>' +
      '  <div class="ws-cover-upload-box">' +
      '    <div class="ws-cover-upload-row">' +
      '      <label class="btn sm" style="cursor:pointer;margin:0;">🖼️ 选择封面图（可选 · PNG/JPG/WebP ≤ 3MB）<input id="wsSubCoverFile" type="file" accept="image/png,image/jpeg,image/webp" style="display:none;" onchange="wsOnCoverFileChange(this)" /></label>' +
      '      <label class="ws-pick-item" style="margin:0;"><input id="wsSubAutoCover" type="checkbox" checked /> <span>未上传时自动用首个已选角色头像作封面</span></label>' +
      '    </div>' +
      '    <div id="wsSubCoverPreview" class="ws-cover-preview" style="display:none;"></div>' +
      '  </div>' +
      '  <div class="ws-pick-scroll">' +
      _checkGroup("📜 选择剧本（自动打包关联主角、世界书与专属人设）", scenarios, "wsSubSc") +
      _checkGroup("🎭 选择角色卡（自动附带头像）", chars, "wsSubCh") +
      _checkGroup("📚 选择世界书", lores, "wsSubLb") +
      _checkGroup("👤 选择玩家人设（Personas）", personas, "wsSubPe") +
      _checkGroup("✍️ 选择文风预设", presets, "wsSubPr") +
      _directiveCheckGroup(directives) +
      '  </div>' +
      '  <div id="wsSubDoneBanner" class="ws-done-banner" style="display:none;"></div>' +
      '  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
      '    <a class="btn sm" href="' + _esc(_safeHttpUrl(WS.submitUrl, DEFAULT_SUBMIT_URL)) + '" target="_blank" rel="noopener">🚀 打开 GitHub 免 Fork 拖拽投稿页 ↗</a>' +
      '    <div style="display:flex;gap:8px;">' +
      '      <button class="btn" type="button" onclick="document.getElementById(\'wsSubmitModal\').classList.remove(\'open\')">关闭</button>' +
      '      <button id="wsSubExportBtn" class="btn primary" type="button" onclick="wsExportSubmissionPack()">📦 生成投稿压缩包</button>' +
      '    </div>' +
      '  </div>' +
      '</div>';
    modal.classList.add("open");
  }

  async function wsExportSubmissionPack() {
    var btn = document.getElementById("wsSubExportBtn");
    function _checkedVals(cls) {
      return Array.prototype.slice.call(document.querySelectorAll("." + cls + ":checked")).map(function (el) { return el.value; });
    }
    var payload = {
      pack_id: ((document.getElementById("wsSubId") || {}).value || "").trim(),
      name: ((document.getElementById("wsSubName") || {}).value || "").trim(),
      category: ((document.getElementById("wsSubCat") || {}).value || "scenario").trim(),
      author: ((document.getElementById("wsSubAuthor") || {}).value || "").trim(),
      version: ((document.getElementById("wsSubVer") || {}).value || "1.0.0").trim(),
      tags: ((document.getElementById("wsSubTags") || {}).value || "").trim(),
      description: ((document.getElementById("wsSubDesc") || {}).value || "").trim(),
      scenario_ids: _checkedVals("wsSubSc"),
      character_ids: _checkedVals("wsSubCh"),
      lorebook_ids: _checkedVals("wsSubLb"),
      persona_ids: _checkedVals("wsSubPe"),
      preset_ids: _checkedVals("wsSubPr"),
      directive_ids: _checkedVals("wsSubDir"),
      cover_base64: WS.submitCoverBase64 || "",
      auto_cover_from_avatar: !!((document.getElementById("wsSubAutoCover") || {}).checked),
    };
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 打包中…"; }
    try {
      var res = await fetch("/api/workshop/export_submission", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || "打包失败");
      var fname = data.filename || "workshop_submit.zip";
      var submitUrl = _safeHttpUrl(data.submit_url || WS.submitUrl, DEFAULT_SUBMIT_URL);
      if (window.AgyAndroid && typeof window.AgyAndroid.saveBase64File === "function") {
        var ok = window.AgyAndroid.saveBase64File(fname, "application/zip", data.zip_base64 || "");
        if (!ok) throw new Error("原生保存失败");
        _notify("📱 投稿包已存入系统「下载/AGY-Tavern」目录：" + fname);
      } else {
        var binStr = atob(data.zip_base64 || "");
        var bytes = new Uint8Array(binStr.length);
        for (var i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
        var blob = new Blob([bytes], { type: "application/zip" });
        var a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
        _notify("🎉 投稿包已下载：" + fname + "（直接拖进 GitHub 投稿页即可免 Fork 上架！）");
      }
      var doneBox = document.getElementById("wsSubDoneBanner");
      if (doneBox) {
        doneBox.innerHTML =
          '<div><strong>✅ 已生成投稿包：</strong><code>' + _esc(fname) + '</code>' + (data.has_cover ? "（含封面图）" : "") + '</div>' +
          '<div style="margin-top:4px;">下一步：点右侧按钮打开 GitHub 投稿页，把刚才下载的 <code>.zip</code> 直接拖进输入框提交即可！</div>' +
          '<div style="margin-top:6px;"><a class="btn sm primary" href="' + _esc(submitUrl) + '" target="_blank" rel="noopener">🚀 立即打开 GitHub 拖拽上传 ↗</a></div>';
        doneBox.style.display = "block";
      }
    } catch (e) {
      _notify("打包失败：" + (e.message || e));
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "📦 生成投稿压缩包"; }
    }
  }

  function _actHasChapterHint(act) {
    if (!act || typeof act !== "object") return false;
    if (Array.isArray(act.source_chapters) && act.source_chapters.length > 0) return true;
    if (Array.isArray(act.chapter_range) && act.chapter_range.length >= 2) return true;
    if (typeof act.chapter_range === "string" && act.chapter_range.trim()) return true;
    if (/ch0*\d+/i.test(String(act.id || ""))) return true;
    if (/第\s*[0-9零〇一二两三四五六七八九十百千]+\s*(?:[\-—～~到至]\s*[0-9零〇一二两三四五六七八九十百千]+)?\s*[章回话节]/.test(String(act.title || ""))) return true;
    return false;
  }

  function wsOpenBindNovelModal(scenarioId) {
    var d = _data();
    var sc = (d.scenarios || []).find(function (x) { return x.id === scenarioId; });
    if (!sc) return;
    var novels = d.novels || [];
    var curId = String(sc.source_novel_id || sc.source_novel || "").trim();
    var recTitle = (sc.book_binding && sc.book_binding.recommended_book_title) || sc.name || "原著";
    var acts = Array.isArray(sc.acts) ? sc.acts : [];
    var mappedCnt = acts.filter(_actHasChapterHint).length;
    var mappingHintHtml = "";
    if (acts.length > 0) {
      if (mappedCnt === acts.length) {
        mappingHintHtml = '<div style="font-size:11.5px;color:var(--badge-green-fg);background:var(--badge-green-bg);border:1px solid var(--badge-green-bd);border-radius:8px;padding:6px 9px;margin:8px 0;">✅ 章节识别体检通过：已检测到全部 <strong>' + acts.length + '</strong> 幕的原著章节映射，挂载后可直接精准直读与锚定！</div>';
      } else {
        mappingHintHtml = '<div style="font-size:11.5px;color:var(--badge-gold-fg);background:var(--badge-gold-bg);border:1px solid var(--badge-gold-bd);border-radius:8px;padding:6px 9px;margin:8px 0;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">' +
          '<span>⚠️ 检测到 <strong>' + (acts.length - mappedCnt) + ' / ' + acts.length + '</strong> 幕未标注原著章节号；硬挂后未标注的幕将无法精准定位原著章节。</span>' +
          '<button class="btn sm" type="button" onclick="document.getElementById(\'wsBindNovelModal\').classList.remove(\'open\');if(window.ScenarioEditorUI)ScenarioEditorUI.edit(\'' + _escJs(sc.id) + '\')">✏️ 去标注每幕章节</button>' +
          '</div>';
      }
    }
    var opts = '<option value="">（不挂载原著 · 仅使用蒸馏骨架游玩）</option>' +
      novels.map(function (n) {
        return '<option value="' + _esc(n.id) + '"' + (n.id === curId ? " selected" : "") + '>' +
          _esc(n.title || n.id) + (n.chapter_count ? "（" + n.chapter_count + " 章）" : "") +
          "</option>";
      }).join("");

    var modal = _ensureModal("wsBindNovelModal");
    modal.innerHTML =
      '<div class="modal ws-modal">' +
      '  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">' +
      '    <h2 style="font-size:16px;margin:0;">📚 挂载本地原著（BYOB 原著直读）</h2>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'wsBindNovelModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div class="meta-text" style="font-size:12px;line-height:1.6;margin-bottom:10px;">' +
      '    剧本：<strong>' + _esc(sc.name) + '</strong><br/>' +
      '    推荐搭配本地原著：<strong>《' + _esc(recTitle) + '》</strong>。原著文件仅保留在你本机，绝不上传云端；挂载后即可在游玩时按幕直读原著文风与细节。' +
      '  </div>' +
      '  <div class="form-row"><label>选择本机「📚 小说工坊」已导入的原著</label><select id="wsBindNovelSel">' + opts + '</select></div>' +
      mappingHintHtml +
      (!novels.length
        ? '<div class="meta-text" style="font-size:12px;color:var(--badge-gold-fg);margin:6px 0;">当前本地小说库还没有导入小说，请先点左下角按钮去「📚 小说工坊」拖入你自己的 .txt / .epub 原著后再回来绑定~</div>'
        : "") +
      '  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;">' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'wsBindNovelModal\').classList.remove(\'open\');if(typeof switchTab===\'function\')switchTab(\'novels\')">📥 去小说工坊导入本地原著</button>' +
      '    <div style="display:flex;gap:8px;">' +
      '      <button class="btn" type="button" onclick="document.getElementById(\'wsBindNovelModal\').classList.remove(\'open\')">取消</button>' +
      '      <button class="btn primary" type="button" onclick="wsSaveBindNovel(\'' + _escJs(sc.id) + '\')">✅ 保存挂载</button>' +
      '    </div>' +
      '  </div>' +
      '</div>';
    modal.classList.add("open");
  }

  async function wsSaveBindNovel(scenarioId) {
    var sel = document.getElementById("wsBindNovelSel");
    var nid = sel ? String(sel.value || "").trim() : "";
    try {
      var res = await fetch("/api/scenario/bind_novel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenario_id: scenarioId, novel_id: nid }),
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.error || "绑定失败");
      var extraTip = "";
      if (nid && typeof data.total_acts_count === "number" && data.total_acts_count > 0 && data.mapped_acts_count < data.total_acts_count) {
        extraTip = "（提示：" + (data.total_acts_count - data.mapped_acts_count) + " 幕未标章节号，可在 ✏️ 编辑剧本 中补填起止章）";
      }
      _notify(nid ? ("📚 已成功挂载本地原著《" + (data.bound_title || nid) + "》" + extraTip) : "已解除原著挂载，将按纯蒸馏骨架运行");
      var modal = document.getElementById("wsBindNovelModal");
      if (modal) modal.classList.remove("open");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _notify("保存挂载失败：" + (e.message || e));
    }
  }

  window.wsOpenBindNovelModal = wsOpenBindNovelModal;
  window.wsSaveBindNovel = wsSaveBindNovel;
  window.renderWorkshop = renderWorkshop;
  window.wsSelectCategory = wsSelectCategory;
  window.wsChangeSort = wsChangeSort;
  window.wsToggleFav = wsToggleFav;
  window.wsToggleFavFilter = wsToggleFavFilter;
  window.wsCoverFallback = wsCoverFallback;
  window.wsOnCoverFileChange = wsOnCoverFileChange;
  window.wsClearCoverFile = wsClearCoverFile;
  window.wsOnSearchInput = wsOnSearchInput;
  window.wsRefreshCatalog = wsRefreshCatalog;
  window.wsInstallByKey = wsInstallByKey;
  window.wsOpenDetail = wsOpenDetail;
  window.wsOpenSourcesModal = wsOpenSourcesModal;
  window.wsToggleSource = wsToggleSource;
  window.wsDeleteSource = wsDeleteSource;
  window.wsAddCustomSource = wsAddCustomSource;
  window.wsOpenSubmitModal = wsOpenSubmitModal;
  window.wsExportSubmissionPack = wsExportSubmissionPack;
})();
