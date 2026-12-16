/* AGY-Tavern MadeInMagius / PixEz Detailed Tag Search & Co-occurrence Workbench
 * Vanilla JS, zero third-party dependencies. Plugs into `mediaPickerModal` via `window.__MP_INTERNAL`.
 */
(function () {
  "use strict";

  var M = {
    activeTab: "multi", // "multi" | "magius"
    busy: false,
    source: "pixiv",
    order: "popular_d",
    mode: "safe",
    sMode: "s_tag",
    workType: "illust",
    aiFilter: "exclude",
    minBookmarks: 0,
    page: 1,
    nextPage: 2,
    hasMore: false,
    includeTags: [],
    excludeTags: [],
    rawCandidates: [],
    coTags: [],
    quickPresets: [],
    tagCategory: "all",
    tagFilterText: "",
    localStrict: true,
    acTimer: null,
    acItems: [],
    engine: "",
    lastComposed: "",
    mappedNote: "",
    nsfwUnlocked: false,
    nsfwPassphrase: "",
  };

  try {
    var _savedPass = sessionStorage.getItem("agy_magius_pass_v1") || "";
    if (_savedPass) {
      M.nsfwUnlocked = true;
      M.nsfwPassphrase = _savedPass;
    }
  } catch (_) {}

  var SUB_SOURCES = [
    { id: "pixiv", label: "Pixiv" },
    { id: "danbooru", label: "Danbooru (直连)" },
    { id: "sankaku", label: "Sankaku (直连)" },
    { id: "safebooru", label: "Safebooru (直连)" },
    { id: "yandere", label: "Yande.re (直连)" },
    { id: "konachan", label: "Konachan (直连)" },
  ];

  var CAT_LIST = [
    { id: "all", label: "全部" },
    { id: "character", label: "角色" },
    { id: "series_ip", label: "作品/IP" },
    { id: "attribute_xp", label: "外观/属性" },
    { id: "bookmark_milestone", label: "收藏梯队" },
    { id: "ai_meta", label: "AI" },
    { id: "meta_general", label: "其他" },
  ];

  function _I() {
    return window.__MP_INTERNAL || {};
  }
  function _esc(s) {
    var fn = _I()._esc;
    if (fn) return fn(s);
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function _notify(msg) {
    if (_I()._notify) _I()._notify(msg);
  }
  function _hasTag(arr, tag) {
    var low = String(tag || "").trim().toLowerCase();
    return arr.some(function (x) { return x.toLowerCase() === low; });
  }
  function _removeTag(arr, tag) {
    var low = String(tag || "").trim().toLowerCase();
    return arr.filter(function (x) { return x.toLowerCase() !== low; });
  }

  function _renderSourceOptionsHtml() {
    return SUB_SOURCES
      .filter(function (s) { return M.nsfwUnlocked || s.id !== "rule34"; })
      .map(function (s) {
        return '<option value="' + s.id + '"' + (M.source === s.id ? " selected" : "") + ">" + s.label + "</option>";
      }).join("");
  }

  function _renderModeOptionsHtml() {
    if (!M.nsfwUnlocked) {
      return '<option value="safe" selected>全年龄 (已锁定)</option>';
    }
    return (
      '<option value="safe"' + (M.mode === "safe" ? " selected" : "") + '>全年龄</option>' +
      '<option value="all"' + (M.mode === "all" ? " selected" : "") + '>全部年龄</option>' +
      '<option value="r18"' + (M.mode === "r18" ? " selected" : "") + '>仅 R-18</option>'
    );
  }

  function renderMagiusShellHtml(initQuery, kind) {
    if (!M.nsfwUnlocked) {
      M.mode = "safe";
      if (M.source === "rule34") M.source = "pixiv";
    }
    var subOpts = _renderSourceOptionsHtml();
    var modeOpts = _renderModeOptionsHtml();
    var isScene = kind === "scene";
    if (isScene && M.workType === "illust") M.workType = "all";
    return (
      '<div id="mgWorkbench" class="mg-workbench" style="display:none;">' +
      '  <div class="mg-search-bar">' +
      '    <div class="mg-ac-wrap">' +
      '      <input id="mgQueryInput" type="text" value="' + _esc(initQuery || "") + '" placeholder="输入角色名 / 作品 / 标签（支持中/日/英文自动联想）…" autocomplete="off" oninput="mgOnQueryInput(this.value)" onkeydown="mgOnQueryKeydown(event)" />' +
      '      <div id="mgAcDropdown" class="mg-ac-dropdown" style="display:none;"></div>' +
      '    </div>' +
      '    <button id="mgSearchBtn" class="btn primary" type="button" onclick="mgRunSearch(1, false)">🔍 搜图并抽标签</button>' +
      '    <button id="mgNextBtn" class="btn" type="button" onclick="mgLoadMore()" title="追加拉取下一页作品并汇总共现标签">＋ 下一页</button>' +
      '  </div>' +
      '  <div class="mg-filter-bar">' +
      '    <label class="mg-chip-sel"><span>站点</span><select id="mgSourceSel" onchange="mgOnFilterChange()">' + subOpts + '</select></label>' +
      '    <label class="mg-chip-sel"><span>顺序</span><select id="mgOrderSel" onchange="mgOnFilterChange()">' +
      '      <option value="popular_d"' + (M.order === "popular_d" ? " selected" : "") + '>人气优先</option>' +
      '      <option value="date_d"' + (M.order === "date_d" ? " selected" : "") + '>最新→最早</option>' +
      '      <option value="date"' + (M.order === "date" ? " selected" : "") + '>最早→最新</option>' +
      '    </select></label>' +
      '    <label class="mg-chip-sel"><span>分级</span><select id="mgModeSel" onchange="mgOnFilterChange()">' + modeOpts + '</select></label>' +
      '    <button id="mgLockBtn" class="btn sm" type="button" onclick="mgToggleNsfwLock()" title="' + (M.nsfwUnlocked ? "当前已通过暗号解锁高级分级，点击立即重新锁定为全年龄" : "默认锁定全年龄；输入暗号可解锁更多分级选项") + '">' + (M.nsfwUnlocked ? "🔓 已解锁" : "🔒 暗号") + '</button>' +
      '    <label class="mg-chip-sel" id="mgSModeWrap"><span>匹配</span><select id="mgSModeSel" onchange="mgOnFilterChange()">' +
      '      <option value="s_tag"' + (M.sMode === "s_tag" ? " selected" : "") + '>部分一致</option>' +
      '      <option value="s_tag_full"' + (M.sMode === "s_tag_full" ? " selected" : "") + '>完全一致</option>' +
      '      <option value="s_tc"' + (M.sMode === "s_tc" ? " selected" : "") + '>标签+标题</option>' +
      '    </select></label>' +
      '    <label class="mg-chip-sel" id="mgTypeWrap"><span>类型</span><select id="mgTypeSel" onchange="mgOnFilterChange()">' +
      '      <option value="illust"' + (M.workType === "illust" ? " selected" : "") + '>仅插画</option>' +
      '      <option value="illust_and_ugoira"' + (M.workType === "illust_and_ugoira" ? " selected" : "") + '>插画+动图</option>' +
      '      <option value="all"' + (M.workType === "all" ? " selected" : "") + '>全部作品</option>' +
      '      <option value="manga"' + (M.workType === "manga" ? " selected" : "") + '>仅漫画</option>' +
      '    </select></label>' +
      '    <label class="mg-chip-sel"><span>AI</span><select id="mgAiSel" onchange="mgOnFilterChange()">' +
      '      <option value="exclude"' + (M.aiFilter === "exclude" ? " selected" : "") + '>排除 AI 图</option>' +
      '      <option value="all"' + (M.aiFilter === "all" ? " selected" : "") + '>不限</option>' +
      '      <option value="only"' + (M.aiFilter === "only" ? " selected" : "") + '>仅 AI 图</option>' +
      '    </select></label>' +
      '    <label class="mg-chip-sel"><span>收藏≥</span><select id="mgBmkSel" onchange="mgOnFilterChange()">' +
      '      <option value="0"' + (M.minBookmarks === 0 ? " selected" : "") + '>不限</option>' +
      '      <option value="100"' + (M.minBookmarks === 100 ? " selected" : "") + '>100+</option>' +
      '      <option value="500"' + (M.minBookmarks === 500 ? " selected" : "") + '>500+</option>' +
      '      <option value="1000"' + (M.minBookmarks === 1000 ? " selected" : "") + '>1000+</option>' +
      '      <option value="5000"' + (M.minBookmarks === 5000 ? " selected" : "") + '>5000+</option>' +
      '    </select></label>' +
      '  </div>' +
      '  <div class="mg-selected-bar">' +
      '    <div id="mgSelectedChips" class="mg-selected-chips"></div>' +
      '    <div class="mg-selected-ops">' +
      '      <input id="mgCustomTagInput" type="text" placeholder="手输标签，回车加入（前缀 - 为排除）" onkeydown="mgOnCustomTagKey(event)" />' +
      '      <button class="btn sm primary" type="button" onclick="mgRunSearch(1, false)" title="带着当前勾选的所有包含/排除标签重新全站搜图">🚀 带标签全站重搜</button>' +
      '      <button class="btn sm" type="button" onclick="mgClearAllTags()">🧹 清空标签</button>' +
      '    </div>' +
      '  </div>' +
      '  <div class="mg-tag-pool-box">' +
      '    <div class="mg-tag-pool-head">' +
      '      <div id="mgCatTabs" class="mg-cat-tabs"></div>' +
      '      <div class="mg-pool-tools">' +
      '        <input id="mgTagFilterInput" type="text" placeholder="筛选共现标签…" oninput="mgOnTagFilterInput(this.value)" />' +
      '        <label class="mg-local-chk" title="勾选标签时立即在当前结果里交集/排除过滤，无需等待网络请求"><input id="mgLocalStrictChk" type="checkbox" checked onchange="mgToggleLocalStrict(this.checked)" /> 即时筛选</label>' +
      '      </div>' +
      '    </div>' +
      '    <div id="mgTagPool" class="mg-tag-pool"></div>' +
      '    <div id="mgQuickPresets" class="mg-quick-presets"></div>' +
      '  </div>' +
      '  <div id="mgStatusStrip" class="mp-status-strip"></div>' +
      '  <div id="mgGrid" class="mp-grid mg-grid"></div>' +
      '</div>'
    );
  }

  function mgSwitchTab(tab) {
    M.activeTab = tab === "magius" ? "magius" : "multi";
    var multiWrap = document.getElementById("mpMultiPanel");
    var mgWrap = document.getElementById("mgWorkbench");
    var bMulti = document.getElementById("mpTabMulti");
    var bMagius = document.getElementById("mpTabMagius");
    if (multiWrap) multiWrap.style.display = M.activeTab === "multi" ? "" : "none";
    if (mgWrap) mgWrap.style.display = M.activeTab === "magius" ? "" : "none";
    if (bMulti) bMulti.classList.toggle("active", M.activeTab === "multi");
    if (bMagius) bMagius.classList.toggle("active", M.activeTab === "magius");

    var I = _I();
    if (M.activeTab === "magius") {
      _syncPixivOnlyControls();
      // Sync current main search box value into Magius input if Magius hasn't searched yet
      var mainQ = (document.getElementById("mpQueryInput") || {}).value || "";
      var mgQ = document.getElementById("mgQueryInput");
      if (mgQ && !mgQ.value.trim() && mainQ.trim()) mgQ.value = mainQ.trim();
      _renderSelectedBar();
      _renderCatTabs();
      if (!M.rawCandidates.length && mgQ && mgQ.value.trim()) {
        mgRunSearch(1, false);
      } else {
        _syncGridAndCandidates();
        if (!M.quickPresets.length) _loadMetaPresets();
      }
    } else if (I.MP && Array.isArray(M._savedMultiCandidates)) {
      I.MP.pickerCandidates = M._savedMultiCandidates;
    }
  }

  function _syncPixivOnlyControls() {
    var isPx = M.source === "pixiv";
    var sm = document.getElementById("mgSModeWrap");
    var tp = document.getElementById("mgTypeWrap");
    if (sm) sm.style.display = isPx ? "" : "none";
    if (tp) tp.style.display = isPx ? "" : "none";
  }

  async function _loadMetaPresets() {
    var I = _I();
    try {
      var kind = (I.MP && I.MP.pickerCtx && I.MP.pickerCtx.kind) || "sprite";
      var res = await I._getJson("/api/media/magius_meta?kind=" + encodeURIComponent(kind));
      if (res && Array.isArray(res.quick_presets)) {
        M.quickPresets = res.quick_presets;
        _renderQuickPresets();
      }
    } catch (_) {}
  }

  function mgOnFilterChange() {
    var s = document.getElementById("mgSourceSel");
    var o = document.getElementById("mgOrderSel");
    var md = document.getElementById("mgModeSel");
    var sm = document.getElementById("mgSModeSel");
    var tp = document.getElementById("mgTypeSel");
    var ai = document.getElementById("mgAiSel");
    var bmk = document.getElementById("mgBmkSel");
    if (s) M.source = s.value;
    if (o) M.order = o.value;
    if (md) M.mode = md.value;
    if (sm) M.sMode = sm.value;
    if (tp) M.workType = tp.value;
    if (ai) M.aiFilter = ai.value;
    if (bmk) M.minBookmarks = Number(bmk.value || 0);
    _syncPixivOnlyControls();
    mgRunSearch(1, false);
  }

  function mgOnQueryInput(val) {
    if (M.acTimer) clearTimeout(M.acTimer);
    var q = String(val || "").trim();
    var dd = document.getElementById("mgAcDropdown");
    if (!q || q.length < 1) {
      if (dd) dd.style.display = "none";
      return;
    }
    M.acTimer = setTimeout(async function () {
      var I = _I();
      try {
        var res = await I._getJson(
          "/api/media/magius_autocomplete?q=" + encodeURIComponent(q) + "&source=" + encodeURIComponent(M.source)
        );
        M.acItems = (res && res.candidates) || [];
        if (!dd) return;
        if (!M.acItems.length) {
          dd.style.display = "none";
          return;
        }
        dd.innerHTML = M.acItems.slice(0, 10).map(function (it, idx) {
          var trans = it.translation ? '<span class="mg-ac-trans">' + _esc(it.translation) + "</span>" : "";
          var cnt = it.count ? '<span class="mg-ac-cnt">' + _esc(it.count) + "</span>" : "";
          return (
            '<div class="mg-ac-item">' +
            '  <button class="mg-ac-main" type="button" onclick="mgPickAutocomplete(' + idx + ', false)">' +
            '    <strong>' + _esc(it.tag) + '</strong>' + trans + cnt +
            '  </button>' +
            '  <button class="btn sm mg-ac-add" type="button" title="加入必含标签栏" onclick="mgPickAutocomplete(' + idx + ', true)">＋标签</button>' +
            '</div>'
          );
        }).join("");
        dd.style.display = "block";
      } catch (_) {
        if (dd) dd.style.display = "none";
      }
    }, 280);
  }

  function mgOnQueryKeydown(ev) {
    if (ev.key === "Escape") {
      var dd = document.getElementById("mgAcDropdown");
      if (dd) dd.style.display = "none";
    } else if (ev.key === "Enter") {
      if (ev.isComposing || ev.keyCode === 229) return;
      ev.preventDefault();
      var dd2 = document.getElementById("mgAcDropdown");
      if (dd2) dd2.style.display = "none";
      mgRunSearch(1, false);
    }
  }

  function mgPickAutocomplete(idx, asChip) {
    var it = M.acItems[idx];
    var dd = document.getElementById("mgAcDropdown");
    if (dd) dd.style.display = "none";
    if (!it || !it.tag) return;
    if (asChip) {
      mgToggleTagState(it.tag, "include");
      return;
    }
    var inp = document.getElementById("mgQueryInput");
    if (inp) inp.value = it.tag;
    mgRunSearch(1, false);
  }

  function mgOnCustomTagKey(ev) {
    if (ev.key !== "Enter" || ev.isComposing || ev.keyCode === 229) return;
    ev.preventDefault();
    var inp = ev.target;
    var raw = String((inp && inp.value) || "").trim();
    if (!raw) return;
    inp.value = "";
    var parts = raw.split(/[,，\n]+/);
    parts.forEach(function (p) {
      var t = p.trim();
      if (!t) return;
      if (t.startsWith("-") && t.length > 1) {
        mgToggleTagState(t.slice(1).trim(), "exclude", true);
      } else {
        mgToggleTagState(t, "include", true);
      }
    });
    _afterTagsChanged();
  }

  function mgToggleTagState(tag, targetState, silent) {
    var t = String(tag || "").trim();
    if (!t) return;
    var inInc = _hasTag(M.includeTags, t);
    var inExc = _hasTag(M.excludeTags, t);
    if (targetState === "include") {
      M.excludeTags = _removeTag(M.excludeTags, t);
      if (inInc) M.includeTags = _removeTag(M.includeTags, t);
      else M.includeTags.push(t);
    } else if (targetState === "exclude") {
      M.includeTags = _removeTag(M.includeTags, t);
      if (inExc) M.excludeTags = _removeTag(M.excludeTags, t);
      else M.excludeTags.push(t);
    } else if (targetState === "clear") {
      M.includeTags = _removeTag(M.includeTags, t);
      M.excludeTags = _removeTag(M.excludeTags, t);
    }
    if (!silent) _afterTagsChanged();
  }

  function mgClearAllTags() {
    M.includeTags = [];
    M.excludeTags = [];
    _afterTagsChanged();
  }

  function mgSelectCategory(catId) {
    M.tagCategory = catId || "all";
    _renderCatTabs();
    _renderTagPool();
  }

  function mgOnTagFilterInput(val) {
    M.tagFilterText = String(val || "").trim().toLowerCase();
    _renderTagPool();
  }

  function mgToggleLocalStrict(checked) {
    M.localStrict = !!checked;
    _syncGridAndCandidates();
  }

  function _afterTagsChanged() {
    _renderSelectedBar();
    _renderTagPool();
    _renderQuickPresets();
    _syncGridAndCandidates();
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

  function _renderSelectedBar() {
    var box = document.getElementById("mgSelectedChips");
    if (!box) return;
    var html = [];
    M.includeTags.forEach(function (t) {
      html.push(
        '<span class="mg-sel-pill is-inc">✅ ' + _esc(t) +
        ' <button type="button" onclick="mgToggleTagState(\'' + _escJs(t) + '\', \'clear\')" title="取消">×</button></span>'
      );
    });
    M.excludeTags.forEach(function (t) {
      html.push(
        '<span class="mg-sel-pill is-exc">🚫 -' + _esc(t) +
        ' <button type="button" onclick="mgToggleTagState(\'' + _escJs(t) + '\', \'clear\')" title="取消">×</button></span>'
      );
    });
    if (!html.length) {
      box.innerHTML = '<span class="meta-text" style="font-size:11.5px;">✨ 点击下方任意共现标签或快捷标签即可自由勾选（左键 ✅ 包含 / 点右侧 − 🚫 排除）</span>';
    } else {
      box.innerHTML = html.join("");
    }
  }

  function _renderCatTabs() {
    var box = document.getElementById("mgCatTabs");
    if (!box) return;
    box.innerHTML = CAT_LIST.map(function (c) {
      var cnt = c.id === "all"
        ? M.coTags.length
        : M.coTags.filter(function (x) { return x.category === c.id; }).length;
      return (
        '<button type="button" class="mg-cat-btn' + (M.tagCategory === c.id ? " active" : "") + '" onclick="mgSelectCategory(\'' + c.id + '\')">' +
        _esc(c.label) + (cnt ? " <span>" + cnt + "</span>" : "") +
        "</button>"
      );
    }).join("");
  }

  function _renderTagPool() {
    var box = document.getElementById("mgTagPool");
    if (!box) return;
    var list = M.coTags.filter(function (t) {
      if (M.tagCategory !== "all" && t.category !== M.tagCategory) return false;
      if (M.tagFilterText && t.tag.toLowerCase().indexOf(M.tagFilterText) === -1) return false;
      return true;
    });
    if (!list.length) {
      box.innerHTML = M.coTags.length
        ? '<span class="meta-text" style="font-size:11.5px;">该分类/筛选词下暂无共现标签</span>'
        : '<span class="meta-text" style="font-size:11.5px;">点击「🔍 搜图并抽标签」后，这里会自动统计当前作品群的高频共现标签供自由勾选</span>';
      return;
    }
    box.innerHTML = list.slice(0, 60).map(function (t) {
      var isInc = _hasTag(M.includeTags, t.tag);
      var isExc = _hasTag(M.excludeTags, t.tag);
      var cls = "mg-tag-chip cat-" + (t.category || "meta_general") + (isInc ? " is-inc" : "") + (isExc ? " is-exc" : "");
      var safeTag = _escJs(t.tag);
      return (
        '<span class="' + cls + '">' +
        '  <button type="button" class="mg-tag-main" onclick="mgToggleTagState(\'' + safeTag + '\', \'include\')" title="点击勾选/取消包含此标签">' +
        (isInc ? "✓ " : "") + _esc(t.tag) + ' <em>' + t.count + '</em>' +
        '  </button>' +
        '  <button type="button" class="mg-tag-exc" onclick="mgToggleTagState(\'' + safeTag + '\', \'exclude\')" title="排除此标签">−</button>' +
        '</span>'
      );
    }).join("");
  }

  function _renderQuickPresets() {
    var box = document.getElementById("mgQuickPresets");
    if (!box) return;
    if (!M.quickPresets.length) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML =
      '<span class="meta-text" style="font-size:11px;margin-right:4px;">常用快捷标签：</span>' +
      M.quickPresets.map(function (p) {
        var isInc = _hasTag(M.includeTags, p.tag);
        var safeTag = _escJs(p.tag);
        return (
          '<button type="button" class="mg-quick-chip' + (isInc ? " is-inc" : "") + '" onclick="mgToggleTagState(\'' + safeTag + '\', \'include\')" title="' + _esc(p.tag) + '">' +
          (isInc ? "✓ " : "+ ") + _esc(p.label || p.tag) + " (" + _esc(p.tag) + ")" +
          "</button>"
        );
      }).join("");
  }

  function _getVisibleCandidates() {
    var list = M.rawCandidates || [];
    if (!M.localStrict || (!M.includeTags.length && !M.excludeTags.length)) return list;
    var incLow = M.includeTags.map(function (x) { return x.toLowerCase(); });
    var excLow = M.excludeTags.map(function (x) { return x.toLowerCase(); });
    return list.filter(function (c) {
      var hay = ((c.tags || []).join(" ") + " " + (c.title || "")).toLowerCase();
      var okInc = incLow.every(function (k) { return hay.indexOf(k) !== -1; });
      if (!okInc) return false;
      var hitExc = excLow.some(function (k) { return hay.indexOf(k) !== -1; });
      return !hitExc;
    });
  }

  function _syncGridAndCandidates() {
    var I = _I();
    var visible = _getVisibleCandidates();
    if (I.MP && M.activeTab === "magius") {
      I.MP.pickerCandidates = visible;
    }
    _renderStatus(visible.length);
    _renderGrid(visible);
  }

  function _renderStatus(visCount) {
    var st = document.getElementById("mgStatusStrip");
    if (!st) return;
    var total = M.rawCandidates.length;
    var filterHint = (visCount !== total)
      ? ' · 本地即时筛选命中 <strong>' + visCount + '</strong> / ' + total + ' 张（想扩充更多请点「🚀 带标签全站重搜」）'
      : ' · 共采样 <strong>' + total + '</strong> 张，提炼 <strong>' + M.coTags.length + '</strong> 个共现标签';
    var mapHint = M.mappedNote
      ? ' <span class="mp-src-pill mp-src-ok" title="已自动将中文词映射为目标图站高命中主标签">🌐 ' + _esc(M.mappedNote) + "</span>"
      : "";
    st.innerHTML =
      '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:12px;">' +
      '<span class="mp-src-pill mp-src-ok">' + _esc(M.source.toUpperCase()) + (M.engine ? " · " + _esc(M.engine) : "") + '</span>' +
      mapHint +
      '<span>查询：<code>' + _esc(M.lastComposed || "未搜索") + '</code>' + filterHint + '</span>' +
      '</div>';
  }

  function _buildCardImgAttrs(thumbRaw, fallbackRaw) {
    var raw = String(thumbRaw || "").trim();
    var fb = String(fallbackRaw || "").trim();
    var proxyUrl = "/api/media/proxy?url=" + encodeURIComponent(raw) + (fb ? "&fallback=" + encodeURIComponent(fb) : "");
    // Direct browser fetch (HTTP/2 multiplexed, no-referrer) avoids saturating the local Python proxy
    // when rendering 55~72 cards at once, with automatic proxy+mirror fallback on error!
    var canDirect = /^https:\/\/(i\.pixiv\.re|cdn\.donmai\.us|assets\.yande\.re|files\.yande\.re|konachan\.net|konachan\.com|safebooru\.org|s\.sankakucomplex\.com)\//i.test(raw);
    if (canDirect) {
      return 'src="' + _esc(raw) + '" referrerpolicy="no-referrer" data-proxy="' + _esc(proxyUrl) + '" data-stage="direct" onerror="mgOnImgError(this)"';
    }
    return 'src="' + _esc(proxyUrl) + '" data-proxy="' + _esc(proxyUrl) + '" data-stage="proxy" onerror="mgOnImgError(this)"';
  }

  function mgOnImgError(imgEl) {
    if (!imgEl) return;
    var stage = imgEl.getAttribute("data-stage") || "";
    var proxyUrl = imgEl.getAttribute("data-proxy") || "";
    if (stage === "direct" && proxyUrl) {
      imgEl.setAttribute("data-stage", "proxy");
      imgEl.src = proxyUrl;
      return;
    }
    imgEl.onerror = null;
    imgEl.style.display = "none";
    var wrap = imgEl.parentNode;
    if (wrap && !wrap.querySelector(".mg-retry-box")) {
      var box = document.createElement("div");
      box.className = "mg-retry-box meta-text";
      box.innerHTML = '<span>图片节点暂慢</span><button type="button" class="btn sm" style="margin-top:4px;" onclick="mgRetryImg(this)">🔄 重试</button>';
      wrap.appendChild(box);
    }
  }

  function mgRetryImg(btnEl) {
    var box = btnEl && btnEl.parentNode;
    var wrap = box && box.parentNode;
    var img = wrap && wrap.querySelector("img");
    if (!img) return;
    var proxyUrl = img.getAttribute("data-proxy") || img.src;
    if (box) box.remove();
    img.style.display = "";
    img.setAttribute("data-stage", "proxy");
    img.onerror = function () { mgOnImgError(img); };
    img.src = proxyUrl + (proxyUrl.indexOf("?") >= 0 ? "&" : "?") + "_r=" + Date.now();
  }

  function _renderGrid(visible) {
    var grid = document.getElementById("mgGrid");
    if (!grid) return;
    if (!visible.length) {
      grid.innerHTML =
        '<div class="mp-loading-box">当前条件下暂无命中作品 😿<br/>可点击「🚀 带标签全站重搜」向原站重新检索组合标签，或取消部分勾选标签。</div>';
      return;
    }
    var I = _I();
    var isScene = I.MP && I.MP.pickerCtx && I.MP.pickerCtx.kind === "scene";
    grid.innerHTML = visible.map(function (c, idx) {
      var thumbRaw = c.thumb_url || c.url;
      var imgAttrs = _buildCardImgAttrs(thumbRaw, c.fallback_url || c.url);
      var bmk = Number(c.bookmark_count || 0);
      var bmkBadge = bmk > 0 ? '<span class="mg-bmk-badge">♥ ' + bmk.toLocaleString() + '</span>' : "";
      var aiBadge = c.is_ai ? '<span class="mg-ai-badge">AI</span>' : "";
      var pCount = Number(c.page_count || 1);
      var hasMulti = pCount > 1 && Array.isArray(c.pages) && c.pages.length > 1;
      var pageBadge = hasMulti
        ? '<button type="button" class="mg-pages-badge" onclick="mgOpenPagesModal(' + idx + ')" title="该作品共 ' + pCount + ' 页，点击展开查看全部页">📑 ' + pCount + 'P</button>'
        : "";
      var cardTags = (c.tags || []).slice(0, 5).map(function (tg) {
        var inc = _hasTag(M.includeTags, tg);
        var safeT = _escJs(tg);
        return '<button type="button" class="mg-card-tag' + (inc ? " is-inc" : "") + '" onclick="mgToggleTagState(\'' + safeT + '\', \'include\')" title="勾选/取消此标签">#' + _esc(tg) + "</button>";
      }).join("");
      var authorLine = c.author ? '<div class="mg-card-author" title="' + _esc(c.title || "") + '">' + _esc(c.title || "") + " · " + _esc(c.author) + "</div>" : "";
      return (
        '<div class="mp-item mg-item' + (isScene ? " mp-item-scene" : "") + '">' +
        '  <div class="mp-thumb-wrap">' +
        '    <img ' + imgAttrs + ' loading="lazy" alt="' + _esc(c.title || "") + '" />' +
        '    <span class="mp-item-src">' + _esc(c.source_name || M.source) + '</span>' +
        pageBadge + bmkBadge + aiBadge +
        '  </div>' +
        authorLine +
        (cardTags ? '<div class="mg-card-tags">' + cardTags + '</div>' : "") +
        '  <div class="mp-item-actions">' +
        '    <button class="btn sm primary" type="button" onclick="applyMediaCandidateDirect(' + idx + ', this)">✓ 选用</button>' +
        '    <button class="btn sm" type="button" onclick="openCropForCandidate(' + idx + ')">✂️ 裁剪</button>' +
        (hasMulti ? '    <button class="btn sm" type="button" onclick="mgOpenPagesModal(' + idx + ')" title="展开该作品全部 ' + pCount + ' 页">📑 全' + pCount + '页</button>' : "") +
        '  </div>' +
        '</div>'
      );
    }).join("");
  }

  function mgOpenPagesModal(candIdx) {
    var I = _I();
    var c = I.MP && I.MP.pickerCandidates && I.MP.pickerCandidates[candIdx];
    if (!c || !Array.isArray(c.pages) || !c.pages.length) return;
    M._activePagesCand = c;
    var modal = I._ensureModalEl("mgPagesModal", "mp-modal");
    var cards = c.pages.map(function (pg, pIdx) {
      var imgAttrs = _buildCardImgAttrs(pg.thumb_url || pg.url, pg.fallback_url || pg.url);
      return (
        '<div class="mp-item mg-item">' +
        '  <div class="mp-thumb-wrap">' +
        '    <img ' + imgAttrs + ' loading="lazy" alt="P' + pg.page + '" />' +
        '    <span class="mp-item-src">第 ' + pg.page + ' / ' + c.page_count + ' 页</span>' +
        '  </div>' +
        '  <div class="mp-item-actions">' +
        '    <button class="btn sm primary" type="button" onclick="mgPickSubPage(' + pIdx + ', false, this)">✓ 直接选用</button>' +
        '    <button class="btn sm" type="button" onclick="mgPickSubPage(' + pIdx + ', true, this)">✂️ 裁剪</button>' +
        '  </div>' +
        '</div>'
      );
    }).join("");
    modal.innerHTML =
      '<div class="av-modal-card mp-card">' +
      '  <div class="av-modal-head">' +
      '    <div>' +
      '      <h3>📑 多页作品全览 · ' + _esc(c.title || c.id) + '（共 ' + c.page_count + ' 页）</h3>' +
      '      <div class="meta-text" style="font-size:12px;">作者：' + _esc(c.author || "未知") + ' · 点击任意一页即可直接采用或裁剪去背</div>' +
      '    </div>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'mgPagesModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div class="mp-grid mg-grid" style="max-height:68vh;">' + cards + '</div>' +
      '</div>';
    modal.classList.add("open");
  }

  async function mgPickSubPage(pageIdx, openCrop, btnEl) {
    var I = _I();
    var c = M._activePagesCand;
    if (!c || !Array.isArray(c.pages) || !c.pages[pageIdx] || !I.MP) return;
    var pg = c.pages[pageIdx];
    var tempCand = Object.assign({}, c, {
      url: pg.url,
      thumb_url: pg.thumb_url || pg.url,
      fallback_url: pg.fallback_url || "",
      title: (c.title || c.id) + " (P" + pg.page + ")",
    });
    // Temporarily append to pickerCandidates so existing direct-apply & cropper flows work identically
    var list = I.MP.pickerCandidates || [];
    var newIdx = list.length;
    list.push(tempCand);
    I.MP.pickerCandidates = list;
    var pModal = document.getElementById("mgPagesModal");
    if (openCrop) {
      if (pModal) pModal.classList.remove("open");
      if (typeof window.openCropForCandidate === "function") window.openCropForCandidate(newIdx);
    } else if (typeof window.applyMediaCandidateDirect === "function") {
      await window.applyMediaCandidateDirect(newIdx, btnEl);
      if (pModal) pModal.classList.remove("open");
    }
  }

  async function mgRunSearch(pageNum, appendMode) {
    if (M.busy) return;
    var qEl = document.getElementById("mgQueryInput");
    var q = (qEl ? qEl.value : "").trim();
    if (!q && !M.includeTags.length) {
      _notify("请先输入角色名/关键词，或勾选至少一个标签");
      return;
    }
    var I = _I();
    var kind = (I.MP && I.MP.pickerCtx && I.MP.pickerCtx.kind) || "sprite";
    M.busy = true;
    var btn = document.getElementById("mgSearchBtn");
    var nextBtn = document.getElementById("mgNextBtn");
    var st = document.getElementById("mgStatusStrip");
    var grid = document.getElementById("mgGrid");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 采样中…"; }
    if (nextBtn) nextBtn.disabled = true;
    if (st) st.innerHTML = '<span class="mp-spinner"></span> 正在连接 ' + _esc(M.source.toUpperCase()) + ' 采样作品并分析共现标签…';
    if (!appendMode && grid) grid.innerHTML = '<div class="mp-loading-box"><span class="mp-spinner"></span> 正在拉取插画与标签共现数据…</div>';

    try {
      var res = await I._postJson("/api/media/magius_search", {
        query: q,
        kind: kind,
        source: M.source,
        include_tags: M.includeTags,
        exclude_tags: M.excludeTags,
        order: M.order,
        mode: M.mode,
        s_mode: M.sMode,
        work_type: M.workType,
        ai_filter: M.aiFilter,
        min_bookmarks: M.minBookmarks,
        page: pageNum || 1,
        chunk_pages: 3,
        limit: 72,
        auto_map_jp: true,
        nsfw_passphrase: M.nsfwUnlocked ? M.nsfwPassphrase : "",
      });
      var incoming = res.candidates || [];
      if (appendMode) {
        var seen = {};
        M.rawCandidates.forEach(function (x) { seen[x.url] = true; });
        incoming.forEach(function (x) {
          if (x && x.url && !seen[x.url]) {
            seen[x.url] = true;
            M.rawCandidates.push(x);
          }
        });
      } else {
        M.rawCandidates = incoming;
      }
      M.coTags = res.cooccurrence_tags || M.coTags;
      if (Array.isArray(res.quick_presets) && res.quick_presets.length) {
        M.quickPresets = res.quick_presets;
      }
      M.page = res.page || pageNum || 1;
      M.nextPage = res.next_page || (M.page + 1);
      M.hasMore = !!res.has_more;
      M.engine = res.engine || "";
      M.lastComposed = res.composed_query || q;
      M.mappedNote = res.mapped_note || "";

      _renderSelectedBar();
      _renderCatTabs();
      _renderTagPool();
      _renderQuickPresets();
      _syncGridAndCandidates();
    } catch (e) {
      if (st) st.innerHTML = '<span style="color:var(--red);">搜索失败：' + _esc(e.message || e) + '</span>';
      if (!appendMode && grid) {
        grid.innerHTML = '<div class="mp-loading-box">连接 Magius / ' + _esc(M.source) + ' 失败，可切换站点或回到「🌐 综合多源搜图」兜底。</div>';
      }
    } finally {
      M.busy = false;
      if (btn) { btn.disabled = false; btn.textContent = "🔍 搜图并抽标签"; }
      if (nextBtn) nextBtn.disabled = false;
    }
  }

  function mgLoadMore() {
    mgRunSearch(M.nextPage || (M.page + 1), true);
  }

  function mgResetForNewModal(initQuery, kind) {
    M.activeTab = "multi";
    M.rawCandidates = [];
    M.coTags = [];
    M.includeTags = [];
    M.excludeTags = [];
    M.tagCategory = "all";
    M.tagFilterText = "";
    M.page = 1;
    M.nextPage = 2;
    M.lastComposed = initQuery || "";
    M.workType = kind === "scene" ? "all" : "illust";
    M._savedMultiCandidates = null;
  }

  function mgSyncSavedMulti(cands) {
    M._savedMultiCandidates = Array.isArray(cands) ? cands : [];
  }

  document.addEventListener("click", function (ev) {
    var dd = document.getElementById("mgAcDropdown");
    if (!dd || dd.style.display === "none") return;
    var wrap = dd.closest(".mg-ac-wrap");
    if (wrap && !wrap.contains(ev.target)) {
      dd.style.display = "none";
    }
  });

  function _syncLockControls() {
    var srcSel = document.getElementById("mgSourceSel");
    var modeSel = document.getElementById("mgModeSel");
    var lockBtn = document.getElementById("mgLockBtn");
    if (!M.nsfwUnlocked) {
      M.mode = "safe";
      if (M.source === "rule34") M.source = "pixiv";
    }
    if (srcSel) srcSel.innerHTML = _renderSourceOptionsHtml();
    if (modeSel) modeSel.innerHTML = _renderModeOptionsHtml();
    if (lockBtn) {
      lockBtn.textContent = M.nsfwUnlocked ? "🔓 已解锁" : "🔒 暗号";
      lockBtn.title = M.nsfwUnlocked
        ? "当前已通过暗号解锁高级分级，点击立即重新锁定为全年龄"
        : "默认锁定全年龄；输入暗号可解锁更多分级选项";
    }
    _syncPixivOnlyControls();
  }

  async function mgToggleNsfwLock() {
    if (M.nsfwUnlocked) {
      M.nsfwUnlocked = false;
      M.nsfwPassphrase = "";
      M.mode = "safe";
      if (M.source === "rule34") M.source = "pixiv";
      try { sessionStorage.removeItem("agy_magius_pass_v1"); } catch (_) {}
      _syncLockControls();
      _notify("🔒 已重新锁定为全年龄安全模式");
      if (M.rawCandidates.length) mgRunSearch(1, false);
      return;
    }
    var pass = window.prompt("请输入解锁暗号（仅当前会话有效，随时可点击重新上锁）：", "");
    if (pass === null) return;
    pass = String(pass).trim();
    if (!pass) return;
    try {
      var res = await fetch("/api/media/magius_unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ passphrase: pass }),
      });
      var data = await res.json();
      if (!res.ok || !data.unlocked) {
        _notify("🔒 " + (data.error || "暗号不正确，保持全年龄安全模式"));
        return;
      }
      M.nsfwUnlocked = true;
      M.nsfwPassphrase = pass;
      try { sessionStorage.setItem("agy_magius_pass_v1", pass); } catch (_) {}
      _syncLockControls();
      _notify("🔓 暗号验证通过，已解锁全部分级与站点选项");
    } catch (e) {
      _notify("验证失败：" + (e.message || e));
    }
  }

  window.mgOnImgError = mgOnImgError;
  window.mgRetryImg = mgRetryImg;
  window.mgOpenPagesModal = mgOpenPagesModal;
  window.mgPickSubPage = mgPickSubPage;
  window.mgToggleNsfwLock = mgToggleNsfwLock;
  window.mgRenderShellHtml = renderMagiusShellHtml;
  window.mgSwitchTab = mgSwitchTab;
  window.mgOnFilterChange = mgOnFilterChange;
  window.mgOnQueryInput = mgOnQueryInput;
  window.mgOnQueryKeydown = mgOnQueryKeydown;
  window.mgPickAutocomplete = mgPickAutocomplete;
  window.mgOnCustomTagKey = mgOnCustomTagKey;
  window.mgToggleTagState = mgToggleTagState;
  window.mgClearAllTags = mgClearAllTags;
  window.mgSelectCategory = mgSelectCategory;
  window.mgOnTagFilterInput = mgOnTagFilterInput;
  window.mgToggleLocalStrict = mgToggleLocalStrict;
  window.mgRunSearch = mgRunSearch;
  window.mgLoadMore = mgLoadMore;
  window.mgResetForNewModal = mgResetForNewModal;
  window.mgSyncSavedMulti = mgSyncSavedMulti;
})();
