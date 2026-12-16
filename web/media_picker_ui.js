/* AGY-Tavern Multi-Source Media Candidate Picker, Interactive Cropper,
 * Image Source Health Tester & Optional Voice Pack Manager (vanilla JS, 0 deps).
 */
(function () {
  "use strict";

  var MP = {
    pickerCtx: null,
    pickerCandidates: [],
    pickerBusy: false,
    cropCtx: null,
    cropImg: null,
    cropZoom: 1,
    cropOffX: 0,
    cropOffY: 0,
    cropDragging: false,
    cropDragStartX: 0,
    cropDragStartY: 0,
    cropAspect: 1,
    cropRemoveBg: false,
    cropBgTol: 24,
    cropBgColor: null,
    cropTool: "pan",
    cropBrushSize: 18,
    cropWorkCanvas: null,
    cropProcessedCanvas: null,
    cropMaskCanvas: null,
    cropWorkDirty: true,
    cropLastPaintPt: null,
    cropPainting: false,
    cropAvatarBg: "none",
    cropImgAlpha: false,
    cropImgPalette: null,
    pickerPreferPng: false,
    sourcesList: [],
    sourceProbeMap: {},
    voiceManifest: null,
  };

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _notify(msg) {
    if (typeof toast === "function") toast(msg);
  }

  async function _postJson(url, payload) {
    if (typeof api === "function") return await api(url, payload);
    var res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    var data = await res.json();
    if (!res.ok) throw new Error(data.error || "请求失败");
    return data;
  }

  async function _getJson(url) {
    var res = await fetch(url);
    var data = await res.json();
    if (!res.ok) throw new Error(data.error || "请求失败");
    return data;
  }

  function _ensureModalEl(id, extraCls) {
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.className = "av-modal " + (extraCls || "");
      el.addEventListener("click", function (ev) {
        if (ev.target === el) el.classList.remove("open");
      });
    }
    // Always move to end of <body> so nested modals (e.g. Cropper over Candidate Picker) stack on top
    document.body.appendChild(el);
    return el;
  }

  // ==================== 1. Multi-Source Candidate Picker ====================
  function openMediaPickerModal(ctx) {
    ctx = ctx || {};
    MP.pickerCtx = {
      kind: ctx.kind || "sprite", // sprite | avatar | scene
      target_key: ctx.target_key || "",
      target_type: ctx.target_type || "",
      target_id: ctx.target_id || "",
      session_id: ctx.session_id || "",
      name: ctx.name || "",
      description: ctx.description || "",
      personality: ctx.personality || "",
      role: ctx.role || "",
      location: ctx.location || "",
      time: ctx.time || "",
      slot: ctx.slot || "normal",
      current_url: ctx.current_url || "",
      onApplied: typeof ctx.onApplied === "function" ? ctx.onApplied : null,
    };
    var kindLabel = MP.pickerCtx.kind === "scene" ? "场景背景" : (MP.pickerCtx.kind === "avatar" ? "角色头像" : "角色立绘");
    var titleName = MP.pickerCtx.kind === "scene" ? (MP.pickerCtx.location || "当前场景") : (MP.pickerCtx.name || "角色");
    var initQ = MP.pickerCtx.kind === "scene" ? MP.pickerCtx.location : MP.pickerCtx.name;
    MP.pickerCtx.search_mode = "auto";
    MP.pickerPage = 0;

    var modeRowHtml = MP.pickerCtx.kind === "scene" ? "" : (
      '  <div class="mp-mode-row" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px;">' +
      '    <span class="meta-text" style="font-size:11px;">搜图策略：</span>' +
      '    <button id="mpModeAuto" class="btn sm active" type="button" onclick="mpSwitchSearchMode(\'auto\')">✨ 智能识别</button>' +
      '    <button id="mpModeVisual" class="btn sm" type="button" title="不搜角色名，按外貌/发色/服装特征检索，原创角色必用" onclick="mpSwitchSearchMode(\'visual\')">🎭 按外貌特征（原创）</button>' +
      '    <button id="mpModeRandom" class="btn sm" type="button" title="不限名字，自由刷一批无关二次元路人美少女/美少年任你挑选" onclick="mpSwitchSearchMode(\'random\')">🎲 路人美少女/美少年</button>' +
      '    <button id="mpModeName" class="btn sm" type="button" title="直接按角色名查 PRTS/B站Wiki/必应/百度，知名二游/动漫角色用" onclick="mpSwitchSearchMode(\'name\')">🏷️ 按角色名（知名二游）</button>' +
      (MP.pickerCtx.kind === "sprite"
        ? '    <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px;margin-left:auto;cursor:pointer;" title="将 PNG / 官方透明立绘候选排在最前面"><input type="checkbox" ' + (MP.pickerPreferPng ? "checked " : "") + 'onchange="mpTogglePreferPng(this.checked)" /> ✨ 透明底 PNG 优先</label>'
        : "") +
      '  </div>'
    );

    var el = _ensureModalEl("mediaPickerModal", "mp-modal");
    if (typeof window.mgResetForNewModal === "function") {
      window.mgResetForNewModal(initQ, MP.pickerCtx.kind);
    }
    var magiusTabHtml = (typeof window.mgRenderShellHtml === "function")
      ? window.mgRenderShellHtml(initQ, MP.pickerCtx.kind)
      : "";
    el.innerHTML =
      '<div class="av-modal-card mp-card">' +
      '  <div class="av-modal-head">' +
      '    <div>' +
      '      <h3>🔎 多图源候选挑选 · ' + _esc(kindLabel) + '（' + _esc(titleName) + '）</h3>' +
      '      <div class="meta-text" style="font-size:12px;">聚合 PRTS / Pixiv(Magius) / 必应 / 百度 / B站Wiki / Bangumi / Wallhaven / Safebooru 等多源</div>' +
      '    </div>' +
      '    <div style="display:flex;gap:6px;align-items:center;">' +
      '      <button class="btn sm" type="button" onclick="openImageSourcesModal()">🌐 图源测速与添加</button>' +
      '      <button class="btn sm" type="button" onclick="document.getElementById(\'mediaPickerModal\').classList.remove(\'open\')">✕</button>' +
      '    </div>' +
      '  </div>' +
      '  <div class="mp-workbench-tabs">' +
      '    <button id="mpTabMulti" class="mp-wb-tab active" type="button" onclick="if(window.mgSwitchTab)mgSwitchTab(\'multi\')">🌐 综合多源搜图</button>' +
      '    <button id="mpTabMagius" class="mp-wb-tab" type="button" onclick="if(window.mgSwitchTab)mgSwitchTab(\'magius\')">🏷️ Pixiv / Magius 标签工坊</button>' +
      '  </div>' +
      '  <div id="mpMultiPanel">' +
      '    <div class="mp-search-row">' +
      '      <input id="mpQueryInput" type="text" value="' + _esc(initQ) + '" placeholder="输入角色名、中文外貌（如 银发 蓝瞳 黑风衣 少年）或英文 Tag…" onkeydown="if(event.key===\'Enter\'){event.preventDefault();MP.pickerPage=0;runMediaCandidateSearch(false);}" />' +
      '      <button id="mpSearchBtn" class="btn primary" type="button" onclick="mpSearchFirstPage()">🔍 搜候选图</button>' +
      '      <button id="mpNextBatchBtn" class="btn" type="button" title="翻下一页，刷出一批全新不重复的候选图" onclick="mpNextCandidateBatch()">🔄 换一批</button>' +
      '      <button id="mpLlmSearchBtn" class="btn" type="button" title="若已配置 API 直连，让大模型把角色/场景描述译成精准英文 Tag 再搜" onclick="runMediaCandidateSearch(true)">✨ AI 精准 Tag 搜</button>' +
      (MP.pickerCtx.current_url
        ? '      <button class="btn" type="button" onclick="openCropForCurrentMedia()">✂️ 裁剪当前图</button>'
        : "") +
      '    </div>' +
      modeRowHtml +
      '    <div id="mpStatusStrip" class="mp-status-strip"></div>' +
      '    <div id="mpGrid" class="mp-grid"></div>' +
      '  </div>' +
      magiusTabHtml +
      '</div>';
    el.classList.add("open");
    runMediaCandidateSearch(false, "auto");
  }

  function _syncModeButtons(mode) {
    var m = mode || (MP.pickerCtx && MP.pickerCtx.search_mode) || "auto";
    ["Auto", "Visual", "Random", "Name"].forEach(function (k) {
      var b = document.getElementById("mpMode" + k);
      if (b) b.classList.toggle("active", k.toLowerCase() === m);
    });
  }

  function mpSearchFirstPage() {
    MP.pickerPage = 0;
    runMediaCandidateSearch(false);
  }

  function mpNextCandidateBatch() {
    MP.pickerPage = (MP.pickerPage || 0) + 1;
    runMediaCandidateSearch(false);
  }

  function mpTogglePreferPng(checked) {
    MP.pickerPreferPng = !!checked;
    if (MP.pickerCandidates && MP.pickerCandidates.length) {
      _sortCandidatesIfNeeded();
      _renderCandidateGrid();
    }
  }

  function _sortCandidatesIfNeeded() {
    if (!MP.pickerPreferPng || !Array.isArray(MP.pickerCandidates)) return;
    function _pngScore(c) {
      var u = String((c && c.url) || "").toLowerCase();
      var src = String((c && (c.source_id || c.source)) || "").toLowerCase();
      var s = 0;
      if (/\.png(?:\?|$)/.test(u)) s += 3;
      if (/transparent|cutout|立绘|sprite/.test(u)) s += 2;
      if (/prts|bwiki|biligame|safebooru/.test(src)) s += 2;
      return s;
    }
    MP.pickerCandidates.sort(function (a, b) { return _pngScore(b) - _pngScore(a); });
  }

  function mpSwitchSearchMode(mode) {
    if (!MP.pickerCtx) return;
    MP.pickerCtx.search_mode = mode;
    MP.pickerPage = mode === "random" ? Math.floor(Math.random() * 12) : 0;
    _syncModeButtons(mode);
    var qEl = document.getElementById("mpQueryInput");
    if (qEl) {
      if (mode === "name") qEl.value = MP.pickerCtx.name || "";
      else if (mode === "visual" && MP.pickerCtx.oc_visual_query) qEl.value = MP.pickerCtx.oc_visual_query;
      else if (mode === "random") qEl.value = "";
    }
    runMediaCandidateSearch(false, mode);
  }

  async function runMediaCandidateSearch(useLlmTags, forcedMode) {
    if (!MP.pickerCtx || MP.pickerBusy) return;
    MP.pickerBusy = true;
    var qEl = document.getElementById("mpQueryInput");
    var q = qEl ? qEl.value.trim() : "";
    var activeMode = forcedMode || MP.pickerCtx.search_mode || "auto";
    var curPage = Math.max(0, Number(MP.pickerPage || 0));
    var btn = document.getElementById("mpSearchBtn");
    var nextBtn = document.getElementById("mpNextBatchBtn");
    var llmBtn = document.getElementById("mpLlmSearchBtn");
    var statusEl = document.getElementById("mpStatusStrip");
    var gridEl = document.getElementById("mpGrid");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 搜索中…"; }
    if (nextBtn) nextBtn.disabled = true;
    if (llmBtn) llmBtn.disabled = true;
    if (statusEl) {
      statusEl.innerHTML =
        '<span class="mp-spinner"></span> 正在并发检索已启用的图源网站（第 ' + (curPage + 1) + ' 批' +
        (useLlmTags ? " · 含 AI 精准 Tag 提炼" : "") +
        "），请稍候…";
    }
    if (gridEl) {
      gridEl.innerHTML = '<div class="mp-loading-box"><span class="mp-spinner"></span> 正在聚合多站候选图…</div>';
    }
    try {
      var res = await _postJson("/api/media/search_candidates", {
        kind: MP.pickerCtx.kind,
        query: q,
        name: MP.pickerCtx.name,
        description: MP.pickerCtx.description,
        personality: MP.pickerCtx.personality,
        role: MP.pickerCtx.role,
        location: MP.pickerCtx.location,
        time: MP.pickerCtx.time,
        limit: 28,
        page: curPage,
        use_llm_tags: !!useLlmTags,
        search_mode: activeMode,
      });
      MP.pickerCandidates = res.candidates || [];
      _sortCandidatesIfNeeded();
      if (typeof window.mgSyncSavedMulti === "function") window.mgSyncSavedMulti(MP.pickerCandidates);
      if (res.oc_visual_query) MP.pickerCtx.oc_visual_query = res.oc_visual_query;
      if (res.search_mode_used === "visual" && res.effective_query && qEl && (!q || q === MP.pickerCtx.name)) {
        qEl.value = res.effective_query;
      }
      _syncModeButtons(
        res.search_mode_used === "random"
          ? "random"
          : (res.search_mode_used === "visual" ? "visual" : (activeMode === "name" ? "name" : "auto"))
      );

      var srcBadges = (res.sources || []).map(function (s) {
        var cls = s.count > 0 ? "mp-src-ok" : (s.error ? "mp-src-err" : "mp-src-zero");
        return '<span class="mp-src-pill ' + cls + '" title="' + _esc(s.error || ("命中 " + s.count + " 张")) + '">' + _esc(s.name) + " (" + s.count + ")</span>";
      }).join("");
      var modeNote = "";
      if (res.search_mode_used === "random") {
        modeNote = '<span class="mp-src-pill mp-src-ok">🎲 路人自由选池：' + _esc(res.effective_query || "") + '</span>';
      } else if (res.search_mode_used === "visual") {
        modeNote = '<span class="mp-src-pill mp-src-ok">🎭 原创外貌检索：' + _esc(res.effective_query || "") + '</span>';
      }
      var tagHint = (res.effective_tags && res.effective_tags.length)
        ? '<span class="meta-text" style="font-size:11px;">英文标签：' + _esc(res.effective_tags.join(", ")) + "</span>"
        : "";
      if (statusEl) {
        statusEl.innerHTML =
          '<div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">' +
          '<strong>共找到 ' + MP.pickerCandidates.length + ' 张候选</strong>' +
          modeNote +
          tagHint +
          '</div><div class="mp-src-pills">' + srcBadges + "</div>";
      }
      _renderCandidateGrid();
    } catch (e) {
      if (statusEl) statusEl.innerHTML = '<span style="color:var(--red);">搜索失败：' + _esc(e.message || e) + "</span>";
      if (gridEl) gridEl.innerHTML = '<div class="mp-loading-box">未能拉取候选图，可点击右上角「🌐 图源测速与添加」检查各站连通性，或更换关键词重试。</div>';
    } finally {
      MP.pickerBusy = false;
      if (btn) { btn.disabled = false; btn.textContent = "🔍 搜候选图"; }
      if (nextBtn) nextBtn.disabled = false;
      if (llmBtn) llmBtn.disabled = false;
    }
  }

  function _renderCandidateGrid() {
    var gridEl = document.getElementById("mpGrid");
    if (!gridEl) return;
    if (!MP.pickerCandidates.length) {
      gridEl.innerHTML =
        '<div class="mp-loading-box">没有搜到匹配图片 😿<br/>建议：尝试缩短中文角色名、直接输入英文外貌 Tag（如 <code>white_hair, cat_ears</code>），或打开「🌐 图源测速与添加」查看站点状态。</div>';
      return;
    }
    var isScene = MP.pickerCtx && MP.pickerCtx.kind === "scene";
    gridEl.innerHTML = MP.pickerCandidates.map(function (c, idx) {
      var dim = (c.width && c.height) ? (c.width + "×" + c.height) : "";
      var thumbRaw = c.thumb_url || c.url;
      var thumbSrc = /^https?:\/\//i.test(thumbRaw) ? ("/api/media/proxy?url=" + encodeURIComponent(thumbRaw)) : thumbRaw;
      return (
        '<div class="mp-item' + (isScene ? " mp-item-scene" : "") + '">' +
        '  <div class="mp-thumb-wrap">' +
        '    <img src="' + _esc(thumbSrc) + '" loading="lazy" alt="' + _esc(c.title || "") + '" onerror="this.style.display=\'none\';this.parentNode.insertAdjacentHTML(\'beforeend\',\'<div class=meta-text style=font-size:11px;padding:12px;text-align:center;>源站图片暂时超时</div>\');this.onerror=null;" />' +
        '    <span class="mp-item-src">' + _esc(c.source_name || c.source_id || "图源") + '</span>' +
        (dim ? '<span class="mp-item-dim">' + _esc(dim) + '</span>' : "") +
        '  </div>' +
        '  <div class="mp-item-actions">' +
        '    <button class="btn sm primary" type="button" onclick="applyMediaCandidateDirect(' + idx + ', this)">✓ 直接选用</button>' +
        '    <button class="btn sm" type="button" onclick="openCropForCandidate(' + idx + ')">✂️ 裁剪选用</button>' +
        '  </div>' +
        '</div>'
      );
    }).join("");
  }

  async function applyMediaCandidateDirect(idx, btnEl) {
    var cand = MP.pickerCandidates[idx];
    if (!cand || !MP.pickerCtx) return;
    if (btnEl) { btnEl.disabled = true; btnEl.textContent = "⏳ 应用中…"; }
    try {
      var payload = {
        kind: MP.pickerCtx.kind,
        target_key: MP.pickerCtx.target_key,
        target_type: MP.pickerCtx.target_type,
        target_id: MP.pickerCtx.target_id,
        session_id: MP.pickerCtx.session_id,
        location: MP.pickerCtx.location,
        slot: MP.pickerCtx.slot,
        image_url: cand.url,
        fallback_url: cand.fallback_url || cand.thumb_url || "",
      };
      var autoBgMatched = false;
      // When picking a transparent/cutout image as an avatar, automatically synthesize a harmonious backdrop!
      if (MP.pickerCtx.kind === "avatar" && typeof window.__mpComposeAutoBgAvatarIfTransparent === "function") {
        try {
          var composed = await window.__mpComposeAutoBgAvatarIfTransparent(cand.url, cand.thumb_url || "");
          if (composed) {
            payload.image_b64 = composed;
            autoBgMatched = true;
          }
        } catch (_bgErr) {}
      }
      var res = await _postJson("/api/media/apply", payload);
      if (autoBgMatched) {
        _notify("✨ 检测到无背景透明图，已自动匹配协调头像背景！（如需微调可点✂️裁剪）");
      } else {
        _notify("✨ 已应用所选" + (MP.pickerCtx.kind === "scene" ? "场景背景" : (MP.pickerCtx.kind === "avatar" ? "头像" : "立绘")) + "！");
      }
      var modal = document.getElementById("mediaPickerModal");
      if (modal) modal.classList.remove("open");
      if (MP.pickerCtx.onApplied) MP.pickerCtx.onApplied(res);
      else if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _notify("应用失败：" + (e.message || e));
      if (btnEl) { btnEl.disabled = false; btnEl.textContent = "✓ 直接选用"; }
    }
  }

  window.__MP_INTERNAL = {
    MP: MP,
    _esc: _esc,
    _notify: _notify,
    _postJson: _postJson,
    _getJson: _getJson,
    _ensureModalEl: _ensureModalEl,
  };
  window.openMediaPickerModal = openMediaPickerModal;
  window.runMediaCandidateSearch = runMediaCandidateSearch;
  window.mpSearchFirstPage = mpSearchFirstPage;
  window.mpNextCandidateBatch = mpNextCandidateBatch;
  window.mpSwitchSearchMode = mpSwitchSearchMode;
  window.mpTogglePreferPng = mpTogglePreferPng;
  window.applyMediaCandidateDirect = applyMediaCandidateDirect;
})();


// ==================== 2. Interactive Face & Framing Cropper ====================
(function () {
  "use strict";
  var I = window.__MP_INTERNAL;
  if (!I) return;
  var MP = I.MP;
  var _esc = I._esc;

  function _cropViewportSize(kind, aspect) {
    if (kind === "avatar" || aspect === 1) return { cw: 320, ch: 320, outW: 512, outH: 512 };
    if (kind === "scene" || aspect > 1.3) return { cw: 480, ch: 270, outW: 1280, outH: 720 };
    if (aspect === 0.66) return { cw: 264, ch: 396, outW: 640, outH: 960 };
    return { cw: 300, ch: 400, outW: 720, outH: 960 };
  }

  function _rgbToHsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    var max = Math.max(r, g, b), min = Math.min(r, g, b);
    var h = 0, s = 0, l = (max + min) / 2;
    if (max !== min) {
      var d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6;
      else if (max === g) h = ((b - r) / d + 2) / 6;
      else h = ((r - g) / d + 4) / 6;
    }
    return { h: Math.round(h * 360), s: Math.round(s * 100), l: Math.round(l * 100) };
  }

  function _analyzeImageTransparencyAndPalette(img) {
    try {
      var probe = document.createElement("canvas");
      probe.width = 64;
      probe.height = 64;
      var pctx = probe.getContext("2d", { willReadFrequently: true });
      pctx.clearRect(0, 0, 64, 64);
      pctx.drawImage(img, 0, 0, 64, 64);
      var data = pctx.getImageData(0, 0, 64, 64).data;
      var total = 64 * 64;
      var transparentCount = 0;
      var rSum = 0, gSum = 0, bSum = 0, opaqueCount = 0;
      for (var i = 0; i < data.length; i += 4) {
        var a = data[i + 3];
        if (a < 210) {
          transparentCount++;
        } else {
          rSum += data[i];
          gSum += data[i + 1];
          bSum += data[i + 2];
          opaqueCount++;
        }
      }
      var ratio = transparentCount / total;
      var avgR = opaqueCount ? Math.round(rSum / opaqueCount) : 110;
      var avgG = opaqueCount ? Math.round(gSum / opaqueCount) : 120;
      var avgB = opaqueCount ? Math.round(bSum / opaqueCount) : 170;
      var hsl = _rgbToHsl(avgR, avgG, avgB);
      return { hasAlpha: ratio >= 0.04, alphaRatio: ratio, hsl: hsl };
    } catch (_) {
      return { hasAlpha: false, alphaRatio: 0, hsl: { h: 225, s: 35, l: 45 } };
    }
  }

  MP.scenicPool = [];
  MP.scenicIdx = 0;
  MP.scenicPage = 0;
  MP.cropBgImg = null;
  MP.cropBgBlur = 3;

  var _SCENIC_BG_QUERIES = [
    "二次元 唯美 蓝天 风景 壁纸",
    "二次元 夕阳 樱花 场景 壁纸",
    "二次元 星空 夜景 都市 风景",
    "二次元 室内 窗边 阳光 场景",
    "二次元 奇幻 城堡 极光 风景",
  ];

  function _getCurrentStageSceneUrl() {
    try {
      var bgEl = document.querySelector(".vn-bg-img");
      if (bgEl && bgEl.src && !/^data:/i.test(bgEl.src)) return bgEl.src;
      var sess = window.S && window.S.active_session;
      if (sess && sess.scene_bg && sess.scene_bg.url) return sess.scene_bg.url;
    } catch (_) {}
    return "";
  }

  function _loadImageSafe(rawUrl, timeoutMs) {
    return new Promise(function (resolve) {
      if (!rawUrl) { resolve(null); return; }
      var src = /^https?:\/\//i.test(rawUrl)
        ? ("/api/media/proxy?url=" + encodeURIComponent(rawUrl))
        : rawUrl;
      var img = new Image();
      img.crossOrigin = "anonymous";
      var done = false;
      var tm = setTimeout(function () { if (!done) { done = true; resolve(null); } }, timeoutMs || 4000);
      img.onload = function () { if (!done) { done = true; clearTimeout(tm); resolve(img); } };
      img.onerror = function () { if (!done) { done = true; clearTimeout(tm); resolve(null); } };
      img.src = src;
    });
  }

  async function _fetchNextScenicBgImage(forceFetchNew) {
    if (!forceFetchNew && !MP.scenicPool.length) {
      var stageUrl = _getCurrentStageSceneUrl();
      if (stageUrl) {
        var stageImg = await _loadImageSafe(stageUrl, 2500);
        if (stageImg) return stageImg;
      }
    }
    if (MP.scenicIdx >= MP.scenicPool.length) {
      var q = _SCENIC_BG_QUERIES[MP.scenicPage % _SCENIC_BG_QUERIES.length];
      try {
        var res = await I._postJson("/api/media/search_candidates", {
          kind: "scene",
          query: q,
          location: q,
          limit: 12,
          page: Math.floor(MP.scenicPage / _SCENIC_BG_QUERIES.length),
        });
        var cands = (res && res.candidates) || [];
        for (var i = 0; i < cands.length; i++) {
          var u = cands[i].thumb_url || cands[i].url;
          if (u && MP.scenicPool.indexOf(u) === -1) MP.scenicPool.push(u);
        }
        MP.scenicPage += 1;
      } catch (_) {}
    }
    for (var tries = 0; tries < 4 && MP.scenicIdx < MP.scenicPool.length; tries++) {
      var nextUrl = MP.scenicPool[MP.scenicIdx++];
      var loaded = await _loadImageSafe(nextUrl, 3200);
      if (loaded) return loaded;
    }
    return null;
  }

  function _drawScenicBackdropImage(ctx, w, h, bgImg, blurPx) {
    var bw = bgImg.naturalWidth || bgImg.width;
    var bh = bgImg.naturalHeight || bgImg.height;
    if (!bw || !bh) return;
    var pad = blurPx > 0 ? 1.08 : 1.0;
    var sc = Math.max(w / bw, h / bh) * pad;
    var dw = bw * sc;
    var dh = bh * sc;
    var dx = (w - dw) / 2;
    var dy = (h - dh) / 2;
    ctx.save();
    if (blurPx > 0 && "filter" in ctx) {
      ctx.filter = "blur(" + blurPx + "px) saturate(1.08)";
    }
    ctx.drawImage(bgImg, dx, dy, dw, dh);
    ctx.restore();

    // Subtle soft atmospheric backlight + gentle vignette so character silhouette pops cleanly
    var rim = ctx.createRadialGradient(w * 0.5, h * 0.38, w * 0.06, w * 0.5, h * 0.45, w * 0.68);
    rim.addColorStop(0, "rgba(255,255,255,0.16)");
    rim.addColorStop(0.65, "rgba(255,255,255,0.0)");
    rim.addColorStop(1, "rgba(10,12,24,0.28)");
    ctx.fillStyle = rim;
    ctx.fillRect(0, 0, w, h);
  }

  function _paintAvatarBackdrop(ctx, w, h, preset, palette, bgImgOverride) {
    if (!preset || preset === "none") return;
    var imgToUse = bgImgOverride || MP.cropBgImg;
    if ((preset === "scenic" || preset === "stage" || preset === "upload") && imgToUse) {
      var blurVal = Number(MP.cropBgBlur != null ? MP.cropBgBlur : 3);
      var scaledBlur = Math.round(blurVal * (w / 320));
      _drawScenicBackdropImage(ctx, w, h, imgToUse, scaledBlur);
      return;
    }
    var c1, c2, c3, glow;
    if (preset === "sakura") {
      c1 = "#ffd2e6"; c2 = "#d68fb8"; c3 = "#5c3d6b"; glow = "rgba(255,244,225,0.52)";
    } else if (preset === "sky") {
      c1 = "#79c2ff"; c2 = "#5a8fd6"; c3 = "#2e487a"; glow = "rgba(255,248,218,0.48)";
    } else {
      // Refined starlight aurora fallback (used for "starlight" or offline "scenic" fallback)
      var hsl = (palette && palette.hsl) || { h: 230, s: 40, l: 45 };
      var h1 = (preset === "starlight") ? 235 : ((hsl.h + 200) % 360);
      c1 = "hsl(" + h1 + ",42%,26%)";
      c2 = "hsl(" + ((h1 + 28) % 360) + ",48%,18%)";
      c3 = "hsl(" + ((h1 + 52) % 360) + ",36%,11%)";
      glow = "hsla(" + ((h1 + 15) % 360) + ",78%,76%,0.32)";
    }
    var lin = ctx.createLinearGradient(0, 0, w * 0.4, h);
    lin.addColorStop(0, c1);
    lin.addColorStop(0.55, c2);
    lin.addColorStop(1, c3);
    ctx.fillStyle = lin;
    ctx.fillRect(0, 0, w, h);

    var rad = ctx.createRadialGradient(w * 0.5, h * 0.35, w * 0.04, w * 0.5, h * 0.42, w * 0.68);
    rad.addColorStop(0, glow);
    rad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = rad;
    ctx.fillRect(0, 0, w, h);
  }

  async function __mpComposeAutoBgAvatarIfTransparent(rawUrl, fbUrl) {
    var img = await _loadImageSafe(rawUrl, 4500);
    if (!img && fbUrl && fbUrl !== rawUrl) img = await _loadImageSafe(fbUrl, 4000);
    if (!img) return null;
    var info = _analyzeImageTransparencyAndPalette(img);
    if (!info.hasAlpha) return null;
    try {
      // Prefer real anime scenic photo (current stage scene or freshly fetched anime scenery) with depth-of-field blur!
      var bgImg = await _fetchNextScenicBgImage(false);
      var out = document.createElement("canvas");
      out.width = 512;
      out.height = 512;
      var octx = out.getContext("2d");
      _paintAvatarBackdrop(octx, 512, 512, bgImg ? "scenic" : "starlight", info, bgImg);
      var iw = img.naturalWidth || img.width;
      var ih = img.naturalHeight || img.height;
      var scale = Math.max(512 / iw, 512 / ih);
      var dw = iw * scale;
      var dh = ih * scale;
      var dx = (512 - dw) / 2;
      var dy = (512 - dh) / 2 + Math.max(0, (dh - 512) * 0.44);
      octx.drawImage(img, dx, dy, dw, dh);
      return out.toDataURL("image/png", 0.92);
    } catch (_) {
      return null;
    }
  }
  window.__mpComposeAutoBgAvatarIfTransparent = __mpComposeAutoBgAvatarIfTransparent;

  function _detectSpriteBackdrop(img) {
    try {
      var pw = 64, ph = 64;
      var probe = document.createElement("canvas");
      probe.width = pw;
      probe.height = ph;
      var pctx = probe.getContext("2d", { willReadFrequently: true });
      pctx.clearRect(0, 0, pw, ph);
      pctx.drawImage(img, 0, 0, pw, ph);
      var d = pctx.getImageData(0, 0, pw, ph).data;
      function at(x, y) {
        var i = (y * pw + x) * 4;
        return [d[i], d[i + 1], d[i + 2], d[i + 3]];
      }
      var pts = [
        at(1, 1), at(pw - 2, 1), at(1, ph - 2), at(pw - 2, ph - 2),
        at(Math.floor(pw / 2), 1), at(1, Math.floor(ph / 2)), at(pw - 2, Math.floor(ph / 2)),
        at(Math.floor(pw * 0.2), 1), at(Math.floor(pw * 0.8), 1),
      ];
      var alphaPts = 0;
      for (var i = 0; i < pts.length; i++) {
        if (pts[i][3] < 24) alphaPts++;
      }
      if (alphaPts >= 2) {
        return { hasAlpha: true, isSolid: false };
      }
      // Check if perimeter border pixels share a uniform solid/white color
      var bestMatches = 0;
      var bestSeed = pts[0];
      for (var a = 0; a < 4; a++) {
        var s = pts[a];
        var cnt = 0;
        for (var b = 0; b < pts.length; b++) {
          var dist = Math.hypot(pts[b][0] - s[0], pts[b][1] - s[1], pts[b][2] - s[2]);
          if (dist <= 22) cnt++;
        }
        if (cnt > bestMatches) {
          bestMatches = cnt;
          bestSeed = s;
        }
      }
      if (bestMatches >= 6) {
        var rSum = 0, gSum = 0, bSum = 0, nSum = 0;
        for (var k = 0; k < pts.length; k++) {
          if (Math.hypot(pts[k][0] - bestSeed[0], pts[k][1] - bestSeed[1], pts[k][2] - bestSeed[2]) <= 22) {
            rSum += pts[k][0]; gSum += pts[k][1]; bSum += pts[k][2]; nSum++;
          }
        }
        var bgR = Math.round(rSum / Math.max(1, nSum));
        var bgG = Math.round(gSum / Math.max(1, nSum));
        var bgB = Math.round(bSum / Math.max(1, nSum));
        var isWhite = (bgR >= 232 && bgG >= 232 && bgB >= 232);
        return {
          hasAlpha: false,
          isSolid: true,
          isWhite: isWhite,
          bgColor: [bgR, bgG, bgB],
          suggestedTol: isWhite ? 28 : 22,
        };
      }
      return { hasAlpha: false, isSolid: false };
    } catch (_) {
      return { hasAlpha: false, isSolid: false };
    }
  }

  function _initCropWorkBuffers(img) {
    var iw = img.naturalWidth || img.width || 1;
    var ih = img.naturalHeight || img.height || 1;
    var maxSide = 1024;
    var s = Math.min(1, maxSide / Math.max(iw, ih));
    var ww = Math.max(2, Math.round(iw * s));
    var wh = Math.max(2, Math.round(ih * s));

    var work = document.createElement("canvas");
    work.width = ww;
    work.height = wh;
    work.getContext("2d", { willReadFrequently: true }).drawImage(img, 0, 0, ww, wh);
    MP.cropWorkCanvas = work;

    var proc = document.createElement("canvas");
    proc.width = ww;
    proc.height = wh;
    MP.cropProcessedCanvas = proc;

    var mask = document.createElement("canvas");
    mask.width = ww;
    mask.height = wh;
    MP.cropMaskCanvas = mask;
    MP.cropWorkDirty = true;
  }

  function _getCropDrawGeom(cw, ch) {
    var img = MP.cropImg;
    if (!img) return null;
    var iw = img.naturalWidth || img.width || 1;
    var ih = img.naturalHeight || img.height || 1;
    var baseScale = Math.max(cw / iw, ch / ih);
    var scale = baseScale * MP.cropZoom;
    var dw = iw * scale;
    var dh = ih * scale;
    var dx = (cw - dw) / 2 + MP.cropOffX;
    var dy = (ch - dh) / 2 + MP.cropOffY;
    return { iw: iw, ih: ih, scale: scale, dw: dw, dh: dh, dx: dx, dy: dy };
  }

  function _getActiveCropSourceCanvasOrImg() {
    if (!MP.cropImg) return null;
    if (!(MP.cropRemoveBg && MP.cropCtx && MP.cropCtx.kind === "sprite")) {
      return MP.cropImg;
    }
    if (!MP.cropWorkCanvas || !MP.cropProcessedCanvas) {
      _initCropWorkBuffers(MP.cropImg);
    }
    if (MP.cropWorkDirty) {
      var pctx = MP.cropProcessedCanvas.getContext("2d", { willReadFrequently: true });
      pctx.clearRect(0, 0, MP.cropProcessedCanvas.width, MP.cropProcessedCanvas.height);
      pctx.drawImage(MP.cropWorkCanvas, 0, 0);
      _applyEdgeBgKeyout(MP.cropProcessedCanvas, {
        tol: MP.cropBgTol,
        bgColor: MP.cropBgColor,
        maskCanvas: MP.cropMaskCanvas,
      });
      MP.cropWorkDirty = false;
    }
    return MP.cropProcessedCanvas;
  }

  function _drawCropCanvas() {
    var cvs = document.getElementById("mpCropCanvas");
    if (!cvs || !MP.cropImg) return;
    var ctx = cvs.getContext("2d");
    var cw = cvs.width, ch = cvs.height;
    ctx.clearRect(0, 0, cw, ch);
    // Checkerboard background for alpha transparency preview
    var cell = 12;
    for (var y = 0; y < ch; y += cell) {
      for (var x = 0; x < cw; x += cell) {
        ctx.fillStyle = ((x / cell + y / cell) % 2 === 0) ? "#232638" : "#1b1d2b";
        ctx.fillRect(x, y, cell, cell);
      }
    }
    if (MP.cropCtx && MP.cropCtx.kind === "avatar" && MP.cropAvatarBg && MP.cropAvatarBg !== "none") {
      _paintAvatarBackdrop(ctx, cw, ch, MP.cropAvatarBg, MP.cropImgPalette);
    }
    var g = _getCropDrawGeom(cw, ch);
    if (!g) return;
    var src = _getActiveCropSourceCanvasOrImg();
    if (src) {
      ctx.drawImage(src, g.dx, g.dy, g.dw, g.dh);
    }

    // Subtle rule-of-thirds / face-alignment guide overlay
    ctx.save();
    ctx.strokeStyle = "rgba(255,255,255,0.28)";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(cw / 3, 0); ctx.lineTo(cw / 3, ch);
    ctx.moveTo((cw * 2) / 3, 0); ctx.lineTo((cw * 2) / 3, ch);
    ctx.moveTo(0, ch / 3); ctx.lineTo(cw, ch / 3);
    ctx.moveTo(0, (ch * 2) / 3); ctx.lineTo(cw, (ch * 2) / 3);
    ctx.stroke();
    ctx.restore();
  }

  function _clearCropMask() {
    if (MP.cropMaskCanvas) {
      MP.cropMaskCanvas.getContext("2d").clearRect(0, 0, MP.cropMaskCanvas.width, MP.cropMaskCanvas.height);
    }
    MP.cropWorkDirty = true;
  }

  function _applyEdgeBgKeyout(canvas, opts) {
    opts = opts || {};
    var ctx = canvas.getContext("2d", { willReadFrequently: true });
    var w = canvas.width, h = canvas.height;
    var idata = ctx.getImageData(0, 0, w, h);
    var d = idata.data;
    var origAlpha = new Uint8Array(w * h);
    for (var k = 0; k < w * h; k++) origAlpha[k] = d[k * 4 + 3];

    var hardT = Math.max(6, Math.min(64, Number(opts.tol != null ? opts.tol : 24)));
    var softT = hardT + 16;
    function pIdx(x, y) { return (y * w + x) * 4; }
    var bgR, bgG, bgB;
    if (Array.isArray(opts.bgColor) && opts.bgColor.length === 3) {
      bgR = opts.bgColor[0]; bgG = opts.bgColor[1]; bgB = opts.bgColor[2];
    } else {
      var cs = [pIdx(1, 1), pIdx(w - 2, 1)];
      bgR = (d[cs[0]] + d[cs[1]]) * 0.5;
      bgG = (d[cs[0] + 1] + d[cs[1] + 1]) * 0.5;
      bgB = (d[cs[0] + 2] + d[cs[1] + 2]) * 0.5;
    }

    var visited = new Uint8Array(w * h);
    var queue = new Int32Array(w * h);
    var head = 0, tail = 0;
    function seed(x, y) {
      var idx = y * w + x;
      if (visited[idx]) return;
      var p = idx * 4;
      if (d[p + 3] < 8) {
        visited[idx] = 1;
        queue[tail++] = idx;
        return;
      }
      if (Math.hypot(d[p] - bgR, d[p + 1] - bgG, d[p + 2] - bgB) <= softT) {
        visited[idx] = 1;
        queue[tail++] = idx;
      }
    }
    for (var sx = 0; sx < w; sx++) { seed(sx, 0); seed(sx, h - 1); }
    for (var sy = 0; sy < h; sy++) { seed(0, sy); seed(w - 1, sy); }
    while (head < tail) {
      var cur = queue[head++];
      var p4 = cur * 4;
      var dist = Math.hypot(d[p4] - bgR, d[p4 + 1] - bgG, d[p4 + 2] - bgB);
      if (dist <= hardT || d[p4 + 3] < 8) {
        d[p4 + 3] = 0;
        var cx = cur % w, cy = (cur - cx) / w;
        if (cx > 0) seed(cx - 1, cy);
        if (cx + 1 < w) seed(cx + 1, cy);
        if (cy > 0) seed(cx, cy - 1);
        if (cy + 1 < h) seed(cx, cy + 1);
      } else {
        var frac = (dist - hardT) / Math.max(1, softT - hardT);
        d[p4 + 3] = Math.round(d[p4 + 3] * Math.max(0, Math.min(1, frac)));
      }
    }

    // Apply user's manual keep (G) / erase (R) touch-up brush mask so character parts are NEVER lost!
    if (opts.maskCanvas) {
      var tmpM = document.createElement("canvas");
      tmpM.width = w;
      tmpM.height = h;
      tmpM.getContext("2d").drawImage(opts.maskCanvas, 0, 0, w, h);
      var md = tmpM.getContext("2d").getImageData(0, 0, w, h).data;
      for (var mi = 0; mi < w * h; mi++) {
        var mp = mi * 4;
        if (md[mp + 3] < 32) continue;
        if (md[mp + 1] > 140) d[mp + 3] = origAlpha[mi]; // keep character
        else if (md[mp] > 140) d[mp + 3] = 0;            // erase leftover bg
      }
    }
    ctx.putImageData(idata, 0, 0);
  }

  function openImageCropperModal(opts) {
    opts = opts || {};
    var kind = opts.kind || (MP.pickerCtx && MP.pickerCtx.kind) || "sprite";
    MP.cropCtx = {
      kind: kind,
      target_key: opts.target_key || (MP.pickerCtx && MP.pickerCtx.target_key) || "",
      target_type: opts.target_type || (MP.pickerCtx && MP.pickerCtx.target_type) || "",
      target_id: opts.target_id || (MP.pickerCtx && MP.pickerCtx.target_id) || "",
      session_id: opts.session_id || (MP.pickerCtx && MP.pickerCtx.session_id) || "",
      location: opts.location || (MP.pickerCtx && MP.pickerCtx.location) || "",
      slot: opts.slot || (MP.pickerCtx && MP.pickerCtx.slot) || "normal",
      image_url: opts.image_url || "",
      onApplied: opts.onApplied || (MP.pickerCtx && MP.pickerCtx.onApplied) || null,
    };
    MP.cropAspect = kind === "avatar" ? 1 : (kind === "scene" ? 1.77 : 0.75);
    MP.cropZoom = 1;
    MP.cropOffX = 0;
    MP.cropOffY = 0;
    MP.cropRemoveBg = false;
    MP.cropBgTol = 24;
    MP.cropBgColor = null;
    MP.cropTool = "pan";
    MP.cropBrushSize = 18;
    MP.cropWorkCanvas = null;
    MP.cropProcessedCanvas = null;
    MP.cropMaskCanvas = null;
    MP.cropWorkDirty = true;
    MP.cropLastPaintPt = null;
    MP.cropPainting = false;
    MP.cropAvatarBg = "none";
    MP.cropImgAlpha = false;
    MP.cropImgPalette = null;
    MP.cropImg = null;

    var vp = _cropViewportSize(kind, MP.cropAspect);
    var spriteKeyoutRow = kind === "sprite"
      ? (
        '  <div id="mpKeyoutToolbar" class="mp-crop-controls mp-keyout-bar" style="display:none;margin-top:6px;flex-wrap:wrap;gap:6px;">' +
        '    <label style="display:inline-flex;align-items:center;gap:5px;font-size:11.5px;">' +
        '      <span>容差</span>' +
        '      <input id="mpBgTolRange" type="range" min="6" max="60" step="1" value="24" style="width:90px;" oninput="mpSetCropBgTol(this.value)" />' +
        '      <span id="mpBgTolVal" style="min-width:22px;">24</span>' +
        '    </label>' +
        '    <button id="mpToolPan" class="btn sm active" type="button" onclick="mpSetCropTool(\'pan\')" title="拖拽移动图片位置">🖐️ 拖拽</button>' +
        '    <button id="mpToolEyedrop" class="btn sm" type="button" onclick="mpSetCropTool(\'eyedrop\')" title="点击画布上的背景像素取样去背色">💧 吸管</button>' +
        '    <button id="mpToolKeep" class="btn sm" type="button" onclick="mpSetCropTool(\'keep\')" title="把被误抠的人物衣服/头发涂回来">🖌️ 涂回角色</button>' +
        '    <button id="mpToolErase" class="btn sm" type="button" onclick="mpSetCropTool(\'erase\')" title="手动擦除残留的边角背景">🧽 擦杂边</button>' +
        '    <label style="display:inline-flex;align-items:center;gap:4px;font-size:11px;">' +
        '      <span>笔刷</span>' +
        '      <input type="range" min="6" max="48" step="2" value="18" style="width:62px;" oninput="mpSetCropBrushSize(this.value)" />' +
        '    </label>' +
        '    <button class="btn sm" type="button" onclick="mpResetCropMask()" title="清空手动涂抹和取色">↺ 重置去背</button>' +
        '  </div>'
      )
      : "";
    var avatarBgRow = kind === "avatar"
      ? (
        '  <div class="mp-crop-controls" style="margin-top:6px;flex-wrap:wrap;gap:6px;">' +
        '    <span style="font-size:12px;white-space:nowrap;">🖼️ 头像背景：</span>' +
        '    <select id="mpCropBgPreset" style="font-size:12px;padding:4px 8px;" onchange="mpSetAvatarBackdrop(this.value)">' +
        '      <option value="none">🏁 保持原图/透明</option>' +
        '      <option value="scenic">🏞️ 二次元风景虚化（推荐）</option>' +
        '      <option value="stage">🎭 当前剧场场景</option>' +
        '      <option value="starlight">🌌 星夜极光</option>' +
        '      <option value="sakura">🌸 樱粉夕阳</option>' +
        '      <option value="sky">☀️ 晴空晨光</option>' +
        '    </select>' +
        '    <button id="mpNextScenicBgBtn" class="btn sm" type="button" onclick="mpCycleScenicAvatarBg()">🖼️ 换一张风景背景</button>' +
        '    <button class="btn sm" type="button" onclick="document.getElementById(\'mpUploadAvatarBgInput\').click()">📁 传本地背景</button>' +
        '    <input id="mpUploadAvatarBgInput" type="file" accept="image/*" style="display:none" onchange="mpUploadLocalAvatarBg(this.files[0]);this.value=\'\';" />' +
        '    <label style="display:inline-flex;align-items:center;gap:4px;font-size:11.5px;cursor:pointer;">' +
        '      <input type="checkbox" checked onchange="mpToggleAvatarBgBlur(this.checked)" /> 景深虚化' +
        '    </label>' +
        '    <span id="mpAlphaBadge" class="meta-text" style="font-size:11px;"></span>' +
        '  </div>'
      )
      : "";
    var el = I._ensureModalEl("mediaCropperModal", "mp-modal");
    el.innerHTML =
      '<div class="av-modal-card mp-crop-card">' +
      '  <div class="av-modal-head">' +
      '    <div>' +
      '      <h3>✂️ 交互式构图与裁剪（鼠标拖拽对准人脸 · 滚轮缩放）</h3>' +
      '      <div class="meta-text" style="font-size:12px;">把角色面部对齐到上方三分线附近，保存后立即替换本地图片</div>' +
      '    </div>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'mediaCropperModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div class="mp-crop-stage">' +
      '    <canvas id="mpCropCanvas" width="' + vp.cw + '" height="' + vp.ch + '" class="mp-crop-canvas"></canvas>' +
      '    <div id="mpCropLoading" class="mp-crop-loading"><span class="mp-spinner"></span> 正在加载原图到画布…</div>' +
      '  </div>' +
      '  <div class="mp-crop-controls">' +
      '    <label style="display:flex;align-items:center;gap:8px;flex:1;min-width:180px;">' +
      '      <span style="font-size:12px;white-space:nowrap;">🔍 缩放</span>' +
      '      <input id="mpCropZoom" type="range" min="0.5" max="3.5" step="0.02" value="1" style="flex:1;" oninput="mpSetCropZoom(this.value)" />' +
      '      <span id="mpCropZoomVal" style="font-size:11px;min-width:38px;">100%</span>' +
      '    </label>' +
      (kind === "sprite"
        ? '<label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;" title="纯白/纯色底立绘将自动开启去背预览，可实时调容差并用画笔涂回误抠部位"><input id="mpRemoveBgCheck" type="checkbox" onchange="mpToggleCropRemoveBg(this.checked)" /> 去纯色底（实时预览）</label><span id="mpSpriteBgBadge" class="meta-text" style="font-size:11px;"></span>'
        : "") +
      '    <button class="btn sm" type="button" onclick="mpResetCropView()">↺ 居中复位</button>' +
      '    <button class="btn sm" type="button" onclick="mpAlignCropTop()">👤 顶部对准人脸</button>' +
      '  </div>' +
      spriteKeyoutRow +
      avatarBgRow +
      '  <div class="av-modal-footer">' +
      '    <button class="btn" type="button" onclick="document.getElementById(\'mediaCropperModal\').classList.remove(\'open\')">取消</button>' +
      '    <button id="mpCropSaveBtn" class="btn primary" type="button" onclick="mpSaveCroppedImage()">💾 保存裁剪结果</button>' +
      '  </div>' +
      '</div>';
    el.classList.add("open");

    var cvs = document.getElementById("mpCropCanvas");
    if (cvs) {
      cvs.style.cursor = "grab";
      cvs.onmousedown = function (ev) {
        if (!MP.cropImg) return;
        if (MP.cropRemoveBg && MP.cropTool === "eyedrop") {
          _pickCropBgColorAtEvent(ev);
          return;
        }
        if (MP.cropRemoveBg && (MP.cropTool === "keep" || MP.cropTool === "erase")) {
          MP.cropPainting = true;
          MP.cropLastPaintPt = null;
          _paintCropMaskAtEvent(ev, true);
          return;
        }
        var pt0 = _canvasPointFromEvent(ev);
        MP.cropDragging = true;
        MP.cropDragStartX = (pt0 ? pt0.x : ev.clientX) - MP.cropOffX;
        MP.cropDragStartY = (pt0 ? pt0.y : ev.clientY) - MP.cropOffY;
      };
      cvs.onwheel = function (ev) {
        ev.preventDefault();
        var delta = ev.deltaY < 0 ? 0.08 : -0.08;
        mpSetCropZoom(Math.max(0.5, Math.min(3.5, MP.cropZoom + delta)));
      };
    }
    if (!MP._cropWinListenersBound) {
      MP._cropWinListenersBound = true;
      window.addEventListener("mousemove", _onCropMouseMove);
      window.addEventListener("mouseup", _onCropMouseUp);
    }

    var rawUrl = MP.cropCtx.image_url;
    var fbUrl = opts.fallback_url || "";
    var loadUrl = /^https?:\/\//i.test(rawUrl) ? ("/api/media/proxy?url=" + encodeURIComponent(rawUrl)) : rawUrl;
    var triedFallback = false;
    var img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = function () {
      MP.cropImg = img;
      if (kind === "sprite") {
        _initCropWorkBuffers(img);
        var spInfo = _detectSpriteBackdrop(img);
        var spBadge = document.getElementById("mpSpriteBgBadge");
        var spChk = document.getElementById("mpRemoveBgCheck");
        if (spInfo.hasAlpha) {
          if (spBadge) spBadge.innerHTML = '<span style="color:var(--green);">✨ 原图透明底</span>';
        } else if (spInfo.isSolid) {
          MP.cropBgColor = spInfo.bgColor;
          MP.cropBgTol = spInfo.suggestedTol || 26;
          var tolR = document.getElementById("mpBgTolRange");
          var tolV = document.getElementById("mpBgTolVal");
          if (tolR) tolR.value = String(MP.cropBgTol);
          if (tolV) tolV.textContent = String(MP.cropBgTol);
          if (spChk) spChk.checked = true;
          if (spBadge) {
            spBadge.innerHTML = '<span style="color:var(--green);">✨ ' + (spInfo.isWhite ? "纯白底" : "纯色底") + "已自动去背预览</span>";
          }
          mpToggleCropRemoveBg(true);
        } else {
          if (spBadge) spBadge.textContent = "复杂背景（保留原画）";
        }
      }
      var ld = document.getElementById("mpCropLoading");
      if (ld) ld.style.display = "none";
      if (kind === "avatar") {
        var info = _analyzeImageTransparencyAndPalette(img);
        MP.cropImgAlpha = info.hasAlpha;
        MP.cropImgPalette = info;
        var sel = document.getElementById("mpCropBgPreset");
        var badge = document.getElementById("mpAlphaBadge");
        if (info.hasAlpha) {
          MP.cropAvatarBg = "scenic";
          if (sel) sel.value = "scenic";
          if (badge) badge.innerHTML = '<span style="color:var(--green);">✨ 透明图已自动匹配二次元虚化风景背景</span>';
          _fetchNextScenicBgImage(false).then(function (bgImg) {
            if (bgImg && MP.cropAvatarBg === "scenic") {
              MP.cropBgImg = bgImg;
              _drawCropCanvas();
            }
          });
        } else {
          MP.cropAvatarBg = "none";
          if (sel) sel.value = "none";
          if (badge) badge.textContent = "原图自带背景";
        }
      }
      // Default to slightly top-aligned framing for portraits/sprites so face is immediately visible!
      if (kind !== "scene") mpAlignCropTop();
      else _drawCropCanvas();
    };
    img.onerror = function () {
      if (!triedFallback && fbUrl && fbUrl !== rawUrl) {
        triedFallback = true;
        img.src = /^https?:\/\//i.test(fbUrl) ? ("/api/media/proxy?url=" + encodeURIComponent(fbUrl)) : fbUrl;
        return;
      }
      var ld = document.getElementById("mpCropLoading");
      if (ld) ld.innerHTML = '<span style="color:var(--red);">原图加载失败，请换一张候选图。</span>';
    };
    img.src = loadUrl;
  }

  function _canvasPointFromEvent(ev) {
    var cvs = document.getElementById("mpCropCanvas");
    if (!cvs) return null;
    var rect = cvs.getBoundingClientRect();
    var sx = cvs.width / Math.max(1, rect.width);
    var sy = cvs.height / Math.max(1, rect.height);
    return { x: (ev.clientX - rect.left) * sx, y: (ev.clientY - rect.top) * sy, cvs: cvs };
  }

  function _canvasToWorkPoint(pt) {
    if (!pt || !MP.cropImg) return null;
    if (!MP.cropWorkCanvas) _initCropWorkBuffers(MP.cropImg);
    var g = _getCropDrawGeom(pt.cvs.width, pt.cvs.height);
    if (!g || !g.dw || !g.dh) return null;
    var ww = MP.cropWorkCanvas.width;
    var wh = MP.cropWorkCanvas.height;
    var wx = ((pt.x - g.dx) / g.dw) * ww;
    var wy = ((pt.y - g.dy) / g.dh) * wh;
    var wRadius = Math.max(2, (MP.cropBrushSize * 0.5) * (ww / g.dw));
    return { wx: wx, wy: wy, wRadius: wRadius, ww: ww, wh: wh };
  }

  function _pickCropBgColorAtEvent(ev) {
    var pt = _canvasPointFromEvent(ev);
    var wp = _canvasToWorkPoint(pt);
    if (!wp || !MP.cropWorkCanvas) return;
    var px = Math.max(0, Math.min(wp.ww - 1, Math.round(wp.wx)));
    var py = Math.max(0, Math.min(wp.wh - 1, Math.round(wp.wy)));
    var p = MP.cropWorkCanvas.getContext("2d", { willReadFrequently: true }).getImageData(px, py, 1, 1).data;
    MP.cropBgColor = [p[0], p[1], p[2]];
    MP.cropWorkDirty = true;
    _drawCropCanvas();
    I._notify("💧 已取样背景色 rgb(" + p[0] + "," + p[1] + "," + p[2] + ")");
  }

  function _paintCropMaskAtEvent(ev, isStart) {
    var pt = _canvasPointFromEvent(ev);
    var wp = _canvasToWorkPoint(pt);
    if (!wp || !MP.cropMaskCanvas) return;
    var mctx = MP.cropMaskCanvas.getContext("2d");
    var color = MP.cropTool === "keep" ? "rgba(0, 255, 0, 1)" : "rgba(255, 0, 0, 1)";
    mctx.save();
    mctx.fillStyle = color;
    mctx.strokeStyle = color;
    mctx.lineCap = "round";
    mctx.lineJoin = "round";
    mctx.lineWidth = wp.wRadius * 2;
    if (!isStart && MP.cropLastPaintPt) {
      mctx.beginPath();
      mctx.moveTo(MP.cropLastPaintPt.wx, MP.cropLastPaintPt.wy);
      mctx.lineTo(wp.wx, wp.wy);
      mctx.stroke();
    } else {
      mctx.beginPath();
      mctx.arc(wp.wx, wp.wy, wp.wRadius, 0, Math.PI * 2);
      mctx.fill();
    }
    mctx.restore();
    MP.cropLastPaintPt = { wx: wp.wx, wy: wp.wy };
    MP.cropWorkDirty = true;
    _drawCropCanvas();
  }

  function _onCropMouseMove(ev) {
    if (MP.cropPainting) {
      _paintCropMaskAtEvent(ev, false);
      return;
    }
    if (!MP.cropDragging) return;
    var pt = _canvasPointFromEvent(ev);
    MP.cropOffX = (pt ? pt.x : ev.clientX) - MP.cropDragStartX;
    MP.cropOffY = (pt ? pt.y : ev.clientY) - MP.cropDragStartY;
    _drawCropCanvas();
  }

  function _onCropMouseUp() {
    MP.cropDragging = false;
    MP.cropPainting = false;
    MP.cropLastPaintPt = null;
  }

  function mpSetCropZoom(val) {
    MP.cropZoom = Math.max(0.5, Math.min(3.5, parseFloat(val) || 1));
    var slider = document.getElementById("mpCropZoom");
    if (slider) slider.value = String(MP.cropZoom);
    var lbl = document.getElementById("mpCropZoomVal");
    if (lbl) lbl.textContent = Math.round(MP.cropZoom * 100) + "%";
    _drawCropCanvas();
  }

  function mpResetCropView() {
    MP.cropZoom = 1;
    MP.cropOffX = 0;
    MP.cropOffY = 0;
    mpSetCropZoom(1);
  }

  function mpAlignCropTop() {
    var cvs = document.getElementById("mpCropCanvas");
    if (!cvs || !MP.cropImg) { _drawCropCanvas(); return; }
    var iw = MP.cropImg.naturalWidth || MP.cropImg.width;
    var ih = MP.cropImg.naturalHeight || MP.cropImg.height;
    var baseScale = Math.max(cvs.width / iw, cvs.height / ih);
    var dh = ih * baseScale * MP.cropZoom;
    MP.cropOffX = 0;
    MP.cropOffY = Math.max(0, (dh - cvs.height) * 0.44);
    _drawCropCanvas();
  }

  function mpToggleCropRemoveBg(checked) {
    MP.cropRemoveBg = !!checked;
    var bar = document.getElementById("mpKeyoutToolbar");
    if (bar) bar.style.display = MP.cropRemoveBg ? "flex" : "none";
    if (MP.cropRemoveBg) MP.cropWorkDirty = true;
    else mpSetCropTool("pan");
    _drawCropCanvas();
  }

  function mpSetCropBgTol(val) {
    MP.cropBgTol = Math.max(6, Math.min(60, parseInt(val, 10) || 24));
    var lbl = document.getElementById("mpBgTolVal");
    if (lbl) lbl.textContent = String(MP.cropBgTol);
    MP.cropWorkDirty = true;
    _drawCropCanvas();
  }

  function mpSetCropTool(tool) {
    MP.cropTool = tool || "pan";
    [["pan", "mpToolPan"], ["eyedrop", "mpToolEyedrop"], ["keep", "mpToolKeep"], ["erase", "mpToolErase"]].forEach(function (pair) {
      var b = document.getElementById(pair[1]);
      if (b) b.classList.toggle("active", MP.cropTool === pair[0]);
    });
    var cvs = document.getElementById("mpCropCanvas");
    if (cvs) cvs.style.cursor = MP.cropTool === "pan" ? "grab" : "crosshair";
  }

  function mpSetCropBrushSize(val) {
    MP.cropBrushSize = Math.max(6, Math.min(48, parseInt(val, 10) || 18));
  }

  function mpResetCropMask() {
    MP.cropBgColor = null;
    MP.cropBgTol = 24;
    var r = document.getElementById("mpBgTolRange");
    if (r) r.value = "24";
    var l = document.getElementById("mpBgTolVal");
    if (l) l.textContent = "24";
    _clearCropMask();
    _drawCropCanvas();
    I._notify("↺ 已重置去背取色与画笔修补");
  }

  async function mpSetAvatarBackdrop(preset) {
    MP.cropAvatarBg = preset || "none";
    if (MP.cropAvatarBg === "stage") {
      var stageUrl = _getCurrentStageSceneUrl();
      if (stageUrl) {
        var simg = await _loadImageSafe(stageUrl, 3000);
        if (simg) MP.cropBgImg = simg;
        else I._notify("当前剧场暂无场景图片，将改用风景背景");
      } else {
        I._notify("当前剧场暂无场景图片，已为你拉取二次元风景");
        var fb = await _fetchNextScenicBgImage(true);
        if (fb) MP.cropBgImg = fb;
      }
    } else if (MP.cropAvatarBg === "scenic" && !MP.cropBgImg) {
      var bg = await _fetchNextScenicBgImage(false);
      if (bg) MP.cropBgImg = bg;
    }
    _drawCropCanvas();
  }

  async function mpCycleScenicAvatarBg() {
    var btn = document.getElementById("mpNextScenicBgBtn");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 换背景…"; }
    try {
      MP.cropAvatarBg = "scenic";
      var sel = document.getElementById("mpCropBgPreset");
      if (sel) sel.value = "scenic";
      var bgImg = await _fetchNextScenicBgImage(true);
      if (bgImg) {
        MP.cropBgImg = bgImg;
        _drawCropCanvas();
      } else {
        I._notify("暂时未拉取到新风景图，已保留柔光背景");
      }
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🖼️ 换一张风景背景"; }
    }
  }

  function mpUploadLocalAvatarBg(file) {
    if (!file) return;
    var rd = new FileReader();
    rd.onload = function () {
      var img = new Image();
      img.onload = function () {
        MP.cropBgImg = img;
        MP.cropAvatarBg = "upload";
        var sel = document.getElementById("mpCropBgPreset");
        if (sel) sel.value = "scenic";
        _drawCropCanvas();
        I._notify("🖼️ 已载入本地背景图！");
      };
      img.src = String(rd.result || "");
    };
    rd.readAsDataURL(file);
  }

  function mpToggleAvatarBgBlur(checked) {
    MP.cropBgBlur = checked ? 3 : 0;
    _drawCropCanvas();
  }

  async function mpSaveCroppedImage() {
    if (!MP.cropImg || !MP.cropCtx) return;
    var btn = document.getElementById("mpCropSaveBtn");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 保存中…"; }
    try {
      var vp = _cropViewportSize(MP.cropCtx.kind, MP.cropAspect);
      var out = document.createElement("canvas");
      out.width = vp.outW;
      out.height = vp.outH;
      var octx = out.getContext("2d");
      if (MP.cropCtx.kind === "avatar" && MP.cropAvatarBg && MP.cropAvatarBg !== "none") {
        _paintAvatarBackdrop(octx, vp.outW, vp.outH, MP.cropAvatarBg, MP.cropImgPalette);
      }
      var g = _getCropDrawGeom(vp.cw, vp.ch);
      var ratioX = vp.outW / vp.cw;
      var ratioY = vp.outH / vp.ch;
      var src = _getActiveCropSourceCanvasOrImg();
      if (src && g) {
        octx.drawImage(src, g.dx * ratioX, g.dy * ratioY, g.dw * ratioX, g.dh * ratioY);
      }
      var mime = MP.cropCtx.kind === "scene" ? "image/jpeg" : "image/png";
      var dataUrl = out.toDataURL(mime, 0.92);

      var res = await I._postJson("/api/media/apply", {
        kind: MP.cropCtx.kind,
        target_key: MP.cropCtx.target_key,
        target_type: MP.cropCtx.target_type,
        target_id: MP.cropCtx.target_id,
        session_id: MP.cropCtx.session_id,
        location: MP.cropCtx.location,
        slot: MP.cropCtx.slot,
        image_b64: dataUrl,
      });
      if (MP.cropCtx.kind === "sprite" && window.__VN_INTERNAL && window.__VN_INTERNAL.VN) {
        window.__VN_INTERNAL.VN.cutoutCache = {};
      }
      I._notify("✂️ 裁剪已保存并生效！");
      var cm = document.getElementById("mediaCropperModal");
      if (cm) cm.classList.remove("open");
      var pm = document.getElementById("mediaPickerModal");
      if (pm) pm.classList.remove("open");
      if (MP.cropCtx.onApplied) await MP.cropCtx.onApplied(res);
      else if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      I._notify("裁剪保存失败：" + (e.message || e));
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "💾 保存裁剪结果"; }
    }
  }

  function openCropForCandidate(idx) {
    var cand = MP.pickerCandidates[idx];
    if (!cand) return;
    openImageCropperModal({ image_url: cand.url, fallback_url: cand.thumb_url || "" });
  }

  function openCropForCurrentMedia() {
    if (!MP.pickerCtx || !MP.pickerCtx.current_url) return;
    openImageCropperModal({ image_url: MP.pickerCtx.current_url });
  }

  window.openImageCropperModal = openImageCropperModal;
  window.openCropForCandidate = openCropForCandidate;
  window.openCropForCurrentMedia = openCropForCurrentMedia;
  window.mpSetCropZoom = mpSetCropZoom;
  window.mpResetCropView = mpResetCropView;
  window.mpAlignCropTop = mpAlignCropTop;
  window.mpToggleCropRemoveBg = mpToggleCropRemoveBg;
  window.mpSetCropBgTol = mpSetCropBgTol;
  window.mpSetCropTool = mpSetCropTool;
  window.mpSetCropBrushSize = mpSetCropBrushSize;
  window.mpResetCropMask = mpResetCropMask;
  window.mpSetAvatarBackdrop = mpSetAvatarBackdrop;
  window.mpCycleScenicAvatarBg = mpCycleScenicAvatarBg;
  window.mpUploadLocalAvatarBg = mpUploadLocalAvatarBg;
  window.mpToggleAvatarBgBlur = mpToggleAvatarBgBlur;
  window.mpSaveCroppedImage = mpSaveCroppedImage;
})();


// ==================== 3. Image Source Manager & Connectivity Tester ====================
(function () {
  "use strict";
  var I = window.__MP_INTERNAL;
  if (!I) return;
  var MP = I.MP;
  var _esc = I._esc;

  async function openImageSourcesModal() {
    var el = I._ensureModalEl("imageSourcesModal", "mp-modal");
    el.innerHTML =
      '<div class="av-modal-card mp-card">' +
      '  <div class="av-modal-head">' +
      '    <div>' +
      '      <h3>🌐 图源网站管理与连通性测速</h3>' +
      '      <div class="meta-text" style="font-size:12px;">支持开关内置图源、添加自定义图源网站，并实时检测各站是否生效或超时</div>' +
      '    </div>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'imageSourcesModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px;">' +
      '    <button id="mpTestAllBtn" class="btn primary" type="button" onclick="mpTestAllImageSources()">🩺 一键检测全部图源</button>' +
      '    <span id="mpProbeSummary" class="meta-text" style="font-size:12px;">点击检测可查看各网站实时延迟与连通状态</span>' +
      '  </div>' +
      '  <div id="mpSourcesList" class="mp-sources-list"><div class="mp-loading-box"><span class="mp-spinner"></span> 加载图源列表…</div></div>' +
      '  <details class="mp-add-source-box">' +
      '    <summary>＋ 添加自定义图源网站</summary>' +
      '    <div class="mp-add-source-grid">' +
      '      <input id="mpNewSrcName" type="text" placeholder="网站名称（如：某 Wiki / 图站）" />' +
      '      <select id="mpNewSrcType">' +
      '        <option value="magius_pixez">MadeInMagius / Pixiv 多站网关</option>' +
      '        <option value="mediawiki">MediaWiki (api.php)</option>' +
      '        <option value="moebooru">Moebooru (post.json)</option>' +
      '        <option value="gelbooru">Gelbooru / Safebooru API</option>' +
      '        <option value="wallhaven">Wallhaven 兼容 API</option>' +
      '        <option value="custom_json">自定义 JSON/网页接口（支持 {query}）</option>' +
      '      </select>' +
      '      <input id="mpNewSrcUrl" type="text" style="grid-column:span 2;" placeholder="接口地址，如 https://example.com/api.php 或 https://site/search?q={query}" />' +
      '      <div style="display:flex;gap:10px;align-items:center;font-size:12px;">' +
      '        <label><input id="mpNewRoleSprite" type="checkbox" checked /> 立绘</label>' +
      '        <label><input id="mpNewRoleAvatar" type="checkbox" checked /> 头像</label>' +
      '        <label><input id="mpNewRoleScene" type="checkbox" /> 场景</label>' +
      '      </div>' +
      '      <button class="btn primary" type="button" onclick="mpAddCustomImageSource()">＋ 添加并测速</button>' +
      '    </div>' +
      '  </details>' +
      '</div>';
    el.classList.add("open");
    await _reloadImageSources();
  }

  async function _reloadImageSources() {
    try {
      var res = await I._getJson("/api/image_sources");
      MP.sourcesList = res.sources || [];
      _renderSourcesList();
    } catch (e) {
      var box = document.getElementById("mpSourcesList");
      if (box) box.innerHTML = '<div style="color:var(--red);">加载失败：' + _esc(e.message || e) + "</div>";
    }
  }

  function _renderSourcesList() {
    var box = document.getElementById("mpSourcesList");
    if (!box) return;
    var roleLabels = { sprite: "立绘", avatar: "头像", scene: "场景" };
    box.innerHTML = MP.sourcesList.map(function (s, idx) {
      var pr = MP.sourceProbeMap[s.id];
      var badge = '<span class="tag">未检测</span>';
      if (pr && pr.pending) badge = '<span class="tag accent">⏳ 测速中…</span>';
      else if (pr && pr.ok) badge = '<span class="tag green">🟢 ' + _esc(pr.message || (pr.latency_ms + "ms")) + "</span>";
      else if (pr && !pr.ok) badge = '<span class="tag" style="color:var(--red);border-color:rgba(248,113,113,0.45);">🔴 ' + _esc(pr.message || "超时/失败") + "</span>";
      var rolesHtml = (s.roles || []).map(function (r) {
        return '<span class="tag" style="font-size:10px;">' + _esc(roleLabels[r] || r) + "</span>";
      }).join("");
      return (
        '<div class="mp-source-row">' +
        '  <label class="mp-src-toggle"><input type="checkbox" ' + (s.enabled ? "checked" : "") + ' onchange="mpToggleSourceEnabled(' + idx + ', this.checked)" /></label>' +
        '  <div class="mp-src-info">' +
        '    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
        '      <strong>' + _esc(s.name) + '</strong>' + rolesHtml +
        (!s.builtin ? '<span class="tag gold" style="font-size:10px;">自定义</span>' : "") +
        '    </div>' +
        '    <div class="meta-text" style="font-size:11px;word-break:break-all;">' + _esc(s.base_url) + (s.note ? " · " + _esc(s.note) : "") + '</div>' +
        '  </div>' +
        '  <div class="mp-src-actions">' +
        badge +
        '    <button class="btn sm" type="button" onclick="mpTestSingleSource(\'' + _esc(s.id) + '\')">测速</button>' +
        (!s.builtin ? '<button class="btn sm danger" type="button" onclick="mpRemoveCustomSource(' + idx + ')">删</button>' : "") +
        '  </div>' +
        '</div>'
      );
    }).join("");
  }

  async function mpToggleSourceEnabled(idx, checked) {
    if (!MP.sourcesList[idx]) return;
    MP.sourcesList[idx].enabled = !!checked;
    try {
      var res = await I._postJson("/api/image_sources/save", { sources: MP.sourcesList });
      MP.sourcesList = res.sources || MP.sourcesList;
      I._notify((checked ? "✅ 已启用图源：" : "⏸ 已停用图源：") + MP.sourcesList[idx].name);
    } catch (e) {
      I._notify("保存图源设置失败：" + (e.message || e));
    }
  }

  async function mpTestAllImageSources() {
    var btn = document.getElementById("mpTestAllBtn");
    var sum = document.getElementById("mpProbeSummary");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 并发检测中…"; }
    MP.sourcesList.forEach(function (s) { MP.sourceProbeMap[s.id] = { pending: true }; });
    _renderSourcesList();
    try {
      var res = await I._postJson("/api/image_sources/test", { timeout: 5.0 });
      var list = res.results || [];
      var okCnt = 0;
      list.forEach(function (r) {
        MP.sourceProbeMap[r.id] = r;
        if (r.ok) okCnt += 1;
      });
      _renderSourcesList();
      if (sum) sum.textContent = "检测完成：" + okCnt + " / " + list.length + " 个图源当前畅通";
    } catch (e) {
      if (sum) sum.textContent = "检测失败：" + (e.message || e);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🩺 一键检测全部图源"; }
    }
  }

  async function mpTestSingleSource(sid) {
    MP.sourceProbeMap[sid] = { pending: true };
    _renderSourcesList();
    try {
      var res = await I._postJson("/api/image_sources/test", { source_ids: [sid], timeout: 5.0 });
      var r = (res.results || [])[0];
      if (r) MP.sourceProbeMap[sid] = r;
    } catch (e) {
      MP.sourceProbeMap[sid] = { id: sid, ok: false, message: e.message || "测速失败" };
    }
    _renderSourcesList();
  }

  async function mpAddCustomImageSource() {
    var name = (document.getElementById("mpNewSrcName") || {}).value || "";
    var type = (document.getElementById("mpNewSrcType") || {}).value || "custom_json";
    var baseUrl = (document.getElementById("mpNewSrcUrl") || {}).value || "";
    if (!name.trim() || !/^https?:\/\//i.test(baseUrl.trim())) {
      I._notify("请填写网站名称和以 http:// 或 https:// 开头的接口地址");
      return;
    }
    var roles = [];
    if ((document.getElementById("mpNewRoleSprite") || {}).checked) roles.push("sprite");
    if ((document.getElementById("mpNewRoleAvatar") || {}).checked) roles.push("avatar");
    if ((document.getElementById("mpNewRoleScene") || {}).checked) roles.push("scene");
    if (!roles.length) roles.push("sprite");

    var newId = "custom_" + Date.now().toString(36);
    var nextList = MP.sourcesList.concat([{
      id: newId,
      name: name.trim(),
      type: type,
      base_url: baseUrl.trim(),
      test_url: baseUrl.trim().replace("{query}", "solo"),
      roles: roles,
      enabled: true,
      priority: 45,
      builtin: false,
    }]);
    try {
      var res = await I._postJson("/api/image_sources/save", { sources: nextList });
      MP.sourcesList = res.sources || nextList;
      document.getElementById("mpNewSrcName").value = "";
      document.getElementById("mpNewSrcUrl").value = "";
      _renderSourcesList();
      I._notify("✨ 已添加自定义图源，正在自动检测连通性…");
      await mpTestSingleSource(newId);
    } catch (e) {
      I._notify("添加失败：" + (e.message || e));
    }
  }

  async function mpRemoveCustomSource(idx) {
    var s = MP.sourcesList[idx];
    if (!s || s.builtin) return;
    var next = MP.sourcesList.filter(function (_, i) { return i !== idx; });
    try {
      var res = await I._postJson("/api/image_sources/save", { sources: next });
      MP.sourcesList = res.sources || next;
      _renderSourcesList();
      I._notify("🗑️ 已移除自定义图源：" + s.name);
    } catch (e) {
      I._notify("删除失败：" + (e.message || e));
    }
  }

  // ==================== 4. Online Dual Voice Libraries (BA Female + Arknights Male) & BYO Manager ====================
  MP.vpFilterGender = "all";

  function _collectSessionCharEntries() {
    var list = [];
    var seen = {};
    try {
      var sess = (typeof DATA !== "undefined" && DATA && DATA.active_session) || (window.S && window.S.active_session);
      if (sess) {
        if (sess.character_name && !sess.is_world_card) {
          var cn = String(sess.character_name).trim();
          if (cn) {
            seen[cn] = true;
            list.push({ name: cn, shortName: cn, role: "", gender: "", appearance: "", summary: "" });
          }
        }
        var ents = sess.entities || [];
        for (var i = 0; i < ents.length; i++) {
          var e = ents[i];
          if (!e || !e.name) continue;
          var en = String(e.name).trim();
          if (!en || seen[en]) continue;
          seen[en] = true;
          list.push({
            name: en,
            shortName: en,
            role: e.role || "",
            gender: e.gender || "",
            appearance: e.appearance || "",
            summary: e.summary || "",
            description: e.summary || e.appearance || "",
            personality: e.attitude || "",
          });
        }
      }
    } catch (_) {}
    return list;
  }

  function _collectSessionCharNames() {
    return _collectSessionCharEntries().map(function (x) { return x.name; });
  }

  async function openVoicePackModal(focusCharName) {
    MP.vpFocusChar = String(focusCharName || "").trim();
    var el = I._ensureModalEl("voicePackModal", "mp-modal");
    el.innerHTML =
      '<div class="av-modal-card mp-card" style="max-width:700px;">' +
      '  <div class="av-modal-head">' +
      '    <div>' +
      '      <h3>🎧 剧场语音库（女声 BA + 方舟 · 男声 方舟 PRTS）</h3>' +
      '      <div class="meta-text" style="font-size:12px;">方案 C：开源直链按需播放 + 自动本地缓存；支持不满意一键随机换声、切换男/女声与离线包下载</div>' +
      '    </div>' +
      '    <button class="btn sm" type="button" onclick="document.getElementById(\'voicePackModal\').classList.remove(\'open\')">✕</button>' +
      '  </div>' +
      '  <div id="vpModalBody"><div class="mp-loading-box"><span class="mp-spinner"></span> 正在加载语音库状态…</div></div>' +
      '</div>';
    el.classList.add("open");
    await _reloadVoicePackModal();
  }

  function _renderActorOptionsHtml(m, genderFilter) {
    var meta = Array.isArray(m.online_actor_meta) ? m.online_actor_meta : [];
    var filtered = meta.filter(function (x) {
      if (genderFilter === "female_ba") return x.gender === "female" && x.source === "ba";
      if (genderFilter === "female_ak") return x.gender === "female" && x.source === "ak";
      if (genderFilter === "female") return x.gender === "female";
      if (genderFilter === "male") return x.gender === "male";
      return true;
    });
    return filtered.map(function (x) {
      var tag = x.gender === "male" ? "👨方舟男" : (x.source === "ak" ? "👩方舟女" : "👩BA女");
      return '<option value="' + _esc(x.key) + '">[' + tag + '] ' + _esc(x.name) + ' · ' + _esc(x.style || "") + '</option>';
    }).join("");
  }

  async function _reloadVoicePackModal() {
    var body = document.getElementById("vpModalBody");
    if (!body) return;
    try {
      var m = await I._getJson("/api/voice_pack/status");
      MP.voiceManifest = m;
      if (typeof window.vnSyncVoicePackManifest === "function") window.vnSyncVoicePackManifest(m);
      var actorKeys = Object.keys(m.actors || {});
      var maxSec = Number(m.clip_max_sec != null ? m.clip_max_sec : 2.0);
      var cs = m.cache_stats || {};
      var bindings = m.actor_bindings || {};
      var bindKeys = Object.keys(bindings);
      var metaMap = {};
      (m.online_actor_meta || []).forEach(function (x) { metaMap[x.key] = x; });
      var sessEntries = _collectSessionCharEntries();
      var sessNames = sessEntries.map(function (x) { return x.name; });
      var defaultBindChar = MP.vpFocusChar || sessNames[0] || "";

      var castVoiceRowsHtml = "";
      if (sessEntries.length && typeof window.vnResolveSpeakerVoiceInfo === "function") {
        castVoiceRowsHtml =
          '<div style="margin-top:10px;border-top:1px solid rgba(255,255,255,0.08);padding-top:8px;">' +
          '  <div style="font-size:12px;font-weight:600;margin-bottom:6px;">🎬 当前剧场角色声线一览（不满意可直接点「🎲 换声」或「⇄ 换性别」）</div>' +
          '  <div class="vp-cast-list">' +
          sessEntries.slice(0, 40).map(function (ent) {
            var info = window.vnResolveSpeakerVoiceInfo(ent, ent.name) || {};
            var safeN = ent.name.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
            var gBadge = info.gender === "male" ? "♂男" : "♀女";
            var flipTxt = info.gender === "male" ? "⇄♀" : "⇄♂";
            var srcIcon = info.gender === "male" ? "🗡️" : (info.source === "ak" ? "⚔️" : "🌸");
            var actorLbl = info.actorName ? (srcIcon + " " + info.actorName) : "自动分配";
            var lockTag = info.isBound ? '<span class="tag accent" style="font-size:10px;padding:0 5px;">已固定</span>' : '<span class="tag" style="font-size:10px;padding:0 5px;">自动</span>';
            return (
              '<div class="vp-cast-row">' +
              '  <div class="vp-cast-name" title="' + _esc(ent.role || ent.name) + '"><strong>' + _esc(ent.name) + '</strong> <span class="meta-text" style="font-size:11px;">' + gBadge + '</span></div>' +
              '  <div class="vp-cast-actor">' + _esc(actorLbl) + ' ' + lockTag + '</div>' +
              '  <div class="vp-cast-ops">' +
              (info.actorKey ? '<button class="btn sm" type="button" title="试听当前声优" onclick="vpPreviewOnlineKey(\'' + _esc(info.actorKey) + '\')">▶️</button>' : "") +
              '    <button class="btn sm" type="button" title="随机换一位同性别声优" onclick="vpRerollCharRow(\'' + safeN + '\', false)">🎲 换声</button>' +
              '    <button class="btn sm" type="button" title="切换男/女声库并随机匹配" onclick="vpRerollCharRow(\'' + safeN + '\', true)">' + flipTxt + '</button>' +
              (info.isBound ? '<button class="btn sm" type="button" title="恢复自动匹配" onclick="vpBindCharacterVoice(\'' + safeN + '\',\'\')">✕</button>' : "") +
              '  </div>' +
              '</div>'
            );
          }).join("") +
          '  </div>' +
          '</div>';
      }

      var quickBaF = (m.online_actor_meta || []).filter(function (x) { return x.gender === "female" && x.source === "ba"; }).slice(0, 5);
      var quickAkF = (m.online_actor_meta || []).filter(function (x) { return x.gender === "female" && x.source === "ak"; }).slice(0, 5);
      var quickMale = (m.online_actor_meta || []).filter(function (x) { return x.gender === "male"; }).slice(0, 5);

      var bindingsHtml = bindKeys.length
        ? '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">' +
          bindKeys.map(function (cn) {
            var ak = bindings[cn];
            var am = metaMap[ak];
            var label = am ? (am.name + (am.gender === "male" ? " 👨" : " 👩")) : ak;
            var safeCn = cn.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
            return '<span class="tag" style="display:inline-flex;align-items:center;gap:5px;">' +
              _esc(cn) + ' → <b>' + _esc(label) + '</b>' +
              '<button type="button" style="background:none;border:none;color:inherit;cursor:pointer;padding:0 2px;" onclick="vpBindCharacterVoice(\'' + safeCn + '\',\'\')" title="解除绑定">✕</button>' +
              '</span>';
          }).join("") + '</div>'
        : '<div class="meta-text" style="font-size:11px;margin-top:6px;">尚未手动绑定（未绑定角色会自动按性别与性格分配固定声优：女→BA，男→方舟）</div>';

      var mountedListHtml = (m.local_dirs && m.local_dirs.length)
        ? '<div style="display:flex;flex-direction:column;gap:6px;margin-top:8px;">' +
          m.local_dirs.map(function (d) {
            var safePath = String(d.path || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
            return '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 8px;border-radius:8px;background:rgba(255,255,255,0.04);font-size:12px;">' +
              '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + _esc(d.path) + '">' +
              (d.exists ? "✅ " : "⚠️ 不存在：") + '<code>' + _esc(d.path) + '</code> (' + (d.clips || 0) + '条)</div>' +
              '<button class="btn sm" type="button" onclick="vpUnmountLocalDir(\'' + safePath + '\')">移除</button></div>';
          }).join("") + '</div>'
        : "";

      body.innerHTML =
        '<div class="panel-box" style="margin-bottom:10px;">' +
        '  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">' +
        '    <strong>' + (m.has_any_voice ? '<span style="color:var(--green);">✅ 剧场角色语音已就绪</span>' : '<span style="color:var(--gold);">🔔 未启用语音库（使用翻页音效）</span>') + '</strong>' +
        '    <span class="meta-text" style="font-size:11.5px;">已自动缓存 ' + (cs.total_cached_files || 0) + ' 条 (' + (cs.total_cached_mb || 0) + ' MB)</span>' +
        '  </div>' +
        '  <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">' +
        '    <div style="padding:8px 10px;border-radius:10px;background:rgba(255,155,205,0.08);border:1px solid rgba(255,155,205,0.25);">' +
        '      <label style="display:flex;align-items:center;gap:6px;font-weight:600;font-size:12px;cursor:pointer;">' +
        '        <input type="checkbox"' + (m.online_ba_enabled ? " checked" : "") + ' onchange="vpToggleOnlineLib(\'ba\', this.checked)" /> 🌸 BA 女声' +
        '      </label>' +
        '      <div class="meta-text" style="font-size:11px;margin:4px 0 6px;"><b>' + (m.ba_count || 12) + '</b> 位' + (m.ba_full_synced ? '（全库）' : '（可同步 283）') + '</div>' +
        '      <button id="vpSyncBaBtn" class="btn sm" type="button" onclick="vpSyncBaFullIndex()">🔄 同步 283 人</button>' +
        '    </div>' +
        '    <div style="padding:8px 10px;border-radius:10px;background:rgba(205,155,255,0.08);border:1px solid rgba(205,155,255,0.25);">' +
        '      <label style="display:flex;align-items:center;gap:6px;font-weight:600;font-size:12px;cursor:pointer;">' +
        '        <input type="checkbox"' + (m.online_ak_female_enabled ? " checked" : "") + ' onchange="vpToggleOnlineLib(\'ak_female\', this.checked)" /> ⚔️ 方舟女声' +
        '      </label>' +
        '      <div class="meta-text" style="font-size:11px;margin:4px 0 6px;">内置 <b>' + (m.ak_female_count || 54) + '</b> 位女干员</div>' +
        '      <div class="meta-text" style="font-size:10.5px;">支持日配/中配切换</div>' +
        '    </div>' +
        '    <div style="padding:8px 10px;border-radius:10px;background:rgba(120,175,255,0.08);border:1px solid rgba(120,175,255,0.25);">' +
        '      <label style="display:flex;align-items:center;gap:6px;font-weight:600;font-size:12px;cursor:pointer;">' +
        '        <input type="checkbox"' + (m.online_ak_male_enabled ? " checked" : "") + ' onchange="vpToggleOnlineLib(\'ak\', this.checked)" /> 🗡️ 方舟男声' +
        '      </label>' +
        '      <div class="meta-text" style="font-size:11px;margin:4px 0 6px;">内置 <b>' + (m.ak_male_count || 39) + '</b> 位男干员</div>' +
        '      <div style="display:flex;gap:4px;">' +
        '        <button class="btn sm' + (m.ak_lang !== "cn" ? " primary" : "") + '" type="button" onclick="vpSetAkLang(\'jp\')">方舟日配</button>' +
        '        <button class="btn sm' + (m.ak_lang === "cn" ? " primary" : "") + '" type="button" onclick="vpSetAkLang(\'cn\')">方舟中配</button>' +
        '      </div>' +
        '    </div>' +
        '  </div>' +
        '  <div style="margin-top:10px;padding:8px 10px;border-radius:10px;background:rgba(255,255,255,0.035);border:1px solid rgba(255,255,255,0.08);">' +
        '    <div style="font-weight:600;font-size:12px;margin-bottom:6px;">⬇️ 离线语音包预下载（支持断点续传 · 自动跳过已缓存）</div>' +
        '    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">' +
        '      <select id="vpDlTierSel" style="font-size:12px;padding:4px 8px;">' +
        '        <option value="curated">⚡ 轻量精选（32 位 · ~3 MB）</option>' +
        '        <option value="standard" selected>📦 标准高配（90 位 · ~9 MB）</option>' +
        '        <option value="full">🚀 完整全量（全部角色 · 自动同步 BA 283 + 方舟 93）</option>' +
        '      </select>' +
        '      <select id="vpDlScopeSel" style="font-size:12px;padding:4px 8px;">' +
        '        <option value="all">全部库（BA + 方舟男女）</option>' +
        '        <option value="ak_all">仅明日方舟（54 女 + 39 男）</option>' +
        '        <option value="ba">仅 BA 碧蓝档案</option>' +
        '        <option value="ak_female">仅方舟女干员</option>' +
        '        <option value="ak_male">仅方舟男干员</option>' +
        '      </select>' +
        '      <button id="vpStartDlBtn" class="btn sm primary" type="button" onclick="vpStartOfflineDownload()">⬇️ 开始下载</button>' +
        '      <button id="vpCancelDlBtn" class="btn sm danger" type="button" style="display:none;" onclick="vpCancelOfflineDownload()">⏹️ 停止</button>' +
        '    </div>' +
        '    <div id="vpDlProgressBox" style="display:none;margin-top:8px;">' +
        '      <div style="height:6px;border-radius:999px;background:rgba(255,255,255,0.1);overflow:hidden;"><div id="vpDlBar" style="height:100%;width:0%;background:var(--accent);transition:width 0.25s;"></div></div>' +
        '      <div id="vpDlText" class="meta-text" style="font-size:11px;margin-top:4px;"></div>' +
        '    </div>' +
        '  </div>' +
        '  <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:8px;">' +
        '    <span class="meta-text" style="font-size:12px;">⏱️ 单句淡出：</span>' +
        '    <select id="vpMaxSecSel" style="font-size:12px;padding:4px 8px;" onchange="vpSaveClipMaxSec(this.value)">' +
        '      <option value="1.2"' + (maxSec > 0 && maxSec <= 1.3 ? " selected" : "") + '>1.2秒 极短语气</option>' +
        '      <option value="2"' + (maxSec > 1.3 && maxSec <= 2.5 ? " selected" : "") + '>2.0秒 淡出（推荐）</option>' +
        '      <option value="3.5"' + (maxSec > 2.5 && maxSec <= 4.5 ? " selected" : "") + '>3.5秒 短台词</option>' +
        '      <option value="0"' + (maxSec === 0 ? " selected" : "") + '>完整不截断</option>' +
        '    </select>' +
        '    <span class="meta-text" style="font-size:11px;">同剧场角色自动不重复分配声优</span>' +
        ((cs.total_cached_files || 0) > 0 ? '<button class="btn sm" type="button" onclick="vpClearOnlineCache()">🧹 清缓存</button>' : "") +
        '  </div>' +
        '</div>' +
        '<div class="panel-box" style="margin-bottom:10px;">' +
        '  <div style="font-weight:600;font-size:13px;margin-bottom:6px;">🎭 角色声优绑定 & 在线试听</div>' +
        '  <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">' +
        '    <input id="vpBindCharInput" list="vpSessCharsList" type="text" style="width:126px;" placeholder="输入或选择角色名" value="' + _esc(defaultBindChar) + '" />' +
        '    <datalist id="vpSessCharsList">' + sessNames.map(function (n) { return '<option value="' + _esc(n) + '"></option>'; }).join("") + '</datalist>' +
        '    <select id="vpGenderFilterSel" style="width:102px;" onchange="vpFilterActorList(this.value)">' +
        '      <option value="all"' + (MP.vpFilterGender === "all" ? " selected" : "") + '>全部声优</option>' +
        '      <option value="female"' + (MP.vpFilterGender === "female" ? " selected" : "") + '>👩 全部女声</option>' +
        '      <option value="female_ba"' + (MP.vpFilterGender === "female_ba" ? " selected" : "") + '>🌸 BA 女声</option>' +
        '      <option value="female_ak"' + (MP.vpFilterGender === "female_ak" ? " selected" : "") + '>⚔️ 方舟女声</option>' +
        '      <option value="male"' + (MP.vpFilterGender === "male" ? " selected" : "") + '>👨 方舟男声</option>' +
        '    </select>' +
        '    <select id="vpActorSelect" style="flex:1;min-width:150px;">' + _renderActorOptionsHtml(m, MP.vpFilterGender) + '</select>' +
        '    <button class="btn sm" type="button" onclick="vpPreviewSelectedOnline()">▶️ 试听</button>' +
        '    <button class="btn sm" type="button" title="不满意当前声音？随机抽一位并绑定试听" onclick="vpRandomizeFormVoice()">🎲 随机换</button>' +
        '    <button class="btn sm primary" type="button" onclick="vpBindFromForm()">🔗 绑定</button>' +
        '  </div>' +
        '  <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin-bottom:4px;">' +
        '    <span class="meta-text" style="font-size:11px;">🌸 BA女：</span>' +
        quickBaF.map(function (x) { return '<button class="btn sm" type="button" onclick="vpPreviewOnlineKey(\'' + _esc(x.key) + '\')">' + _esc(x.name) + '</button>'; }).join("") +
        '    <span class="meta-text" style="font-size:11px;margin-left:4px;">⚔️ 方舟女：</span>' +
        quickAkF.map(function (x) { return '<button class="btn sm" type="button" onclick="vpPreviewOnlineKey(\'' + _esc(x.key) + '\')">' + _esc(x.name) + '</button>'; }).join("") +
        '  </div>' +
        '  <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">' +
        '    <span class="meta-text" style="font-size:11px;">🗡️ 方舟男：</span>' +
        quickMale.map(function (x) { return '<button class="btn sm" type="button" onclick="vpPreviewOnlineKey(\'' + _esc(x.key) + '\')">' + _esc(x.name) + '</button>'; }).join("") +
        '  </div>' +
        bindingsHtml +
        castVoiceRowsHtml +
        '</div>' +
        '<details class="panel-box">' +
        '  <summary style="cursor:pointer;font-weight:600;font-size:12.5px;">⚙️ 高级：自备本地语音包（本机文件夹挂载 / ZIP 导入 / 单条上传 · 已挂载 ' + (m.clip_count || 0) + ' 条）</summary>' +
        '  <div style="margin-top:10px;">' +
        '    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;">' +
        '      <input id="vpDirInput" type="text" style="flex:1;min-width:220px;" placeholder="粘贴本机语音目录，如 D:\\VoicePacks\\BlueArchive" />' +
        '      <button id="vpMountBtn" class="btn sm primary" type="button" onclick="vpMountLocalDir()">🔗 挂载文件夹</button>' +
        (m.installed ? '<button class="btn sm danger" type="button" onclick="vpUninstallPack()">🗑️ 清空本地包</button>' : "") +
        '    </div>' +
        mountedListHtml +
        '    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:10px 0 8px;">' +
        '      <button class="btn sm" type="button" onclick="document.getElementById(\'vpZipInput\').click()">📦 导入本地 .zip (≤50MB)</button>' +
        '      <input id="vpZipInput" type="file" accept=".zip" style="display:none" onchange="vpImportLocalZip(this.files[0]);this.value=\'\';" />' +
        (actorKeys.length ? '<span class="meta-text" style="font-size:11px;">本地已识别 ' + actorKeys.length + ' 位角色</span>' : "") +
        '    </div>' +
        '    <div style="display:grid;grid-template-columns:1fr 1fr 1fr auto;gap:6px;">' +
        '      <select id="vpScopeSel"><option value="actors">按指定角色名</option><option value="archetypes">按通用声线</option></select>' +
        '      <input id="vpBucketInput" type="text" value="" placeholder="角色名（如 日奈）" />' +
        '      <select id="vpMoodSel"><option value="normal">常态</option><option value="happy">开心</option><option value="shy">害羞</option><option value="angry">生气</option><option value="sad">低落</option><option value="surprised">惊讶</option><option value="smug">得意</option><option value="serious">凝神</option></select>' +
        '      <button class="btn sm" type="button" onclick="document.getElementById(\'vpClipInput\').click()">📁 上传单条</button>' +
        '      <input id="vpClipInput" type="file" accept=".mp3,.ogg,.wav,.m4a,.webm,audio/*" style="display:none" onchange="vpUploadClip(this.files[0]);this.value=\'\';" />' +
        '    </div>' +
        '  </div>' +
        '</details>';
      I._getJson("/api/voice_pack/online/download_status").then(function (st) {
        if (st && st.running) { _renderDlJobProgress(st); _startDlStatusPoll(); }
      }).catch(function () {});
    } catch (e) {
      body.innerHTML = '<div style="color:var(--red);">读取失败：' + _esc(e.message || e) + "</div>";
    }
  }

  async function vpMountLocalDir() {
    var btn = document.getElementById("vpMountBtn");
    var inp = document.getElementById("vpDirInput");
    var dirPath = inp ? inp.value.trim() : "";
    if (!dirPath) { I._notify("请先粘贴本机语音包文件夹路径"); return; }
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 扫描中…"; }
    try {
      var res = await I._postJson("/api/voice_pack/mount", { folder_path: dirPath });
      I._notify("🎧 挂载成功！共索引 " + (res.clip_count || 0) + " 条音频（识别 " + Object.keys(res.actors || {}).length + " 位角色）");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify(e.message || "挂载失败");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🔗 挂载文件夹"; }
    }
  }

  async function vpUnmountLocalDir(dirPath) {
    try {
      await I._postJson("/api/voice_pack/unmount", { folder_path: dirPath });
      I._notify("已移除该目录挂载（未删除你的原始音频文件）");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("移除失败：" + (e.message || e));
    }
  }

  async function vpSaveClipMaxSec(val) {
    try {
      var sec = parseFloat(val);
      if (isNaN(sec)) sec = 2.0;
      await I._postJson("/api/voice_pack/config", { clip_max_sec: sec });
      if (MP.voiceManifest) MP.voiceManifest.clip_max_sec = sec;
      if (typeof window.vnSyncVoicePackManifest === "function" && MP.voiceManifest) {
        window.vnSyncVoicePackManifest(MP.voiceManifest);
      }
      I._notify(sec === 0 ? "⏱️ 已切换为完整播放语音" : ("⏱️ 已设为 " + sec + " 秒平滑淡出截断"));
    } catch (e) {
      I._notify("保存失败：" + (e.message || e));
    }
  }

  async function vpImportLocalZip(file) {
    if (!file) return;
    I._notify("⏳ 正在导入本地语音包…");
    var b64 = await new Promise(function (resolve, reject) {
      var rd = new FileReader();
      rd.onload = function () { resolve(String(rd.result || "").split(",")[1] || ""); };
      rd.onerror = reject;
      rd.readAsDataURL(file);
    });
    try {
      var res = await I._postJson("/api/voice_pack/install", { zip_base64: b64, filename: file.name });
      I._notify("🎧 已导入语音包，共 " + (res.clip_count || 0) + " 条语音！");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("导入失败：" + (e.message || e));
    }
  }

  async function vpUploadClip(file) {
    if (!file) return;
    var scope = (document.getElementById("vpScopeSel") || {}).value || "actors";
    var bucket = (document.getElementById("vpBucketInput") || {}).value || (scope === "actors" ? "custom" : "gentle_f");
    var mood = (document.getElementById("vpMoodSel") || {}).value || "normal";
    var b64 = await new Promise(function (resolve, reject) {
      var rd = new FileReader();
      rd.onload = function () { resolve(String(rd.result || "").split(",")[1] || ""); };
      rd.onerror = reject;
      rd.readAsDataURL(file);
    });
    try {
      await I._postJson("/api/voice_pack/upload", { scope: scope, bucket: bucket.trim(), mood: mood, filename: file.name, audio_base64: b64 });
      I._notify("🎵 已添加语音片段：" + file.name);
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("上传失败：" + (e.message || e));
    }
  }

  async function vpUninstallPack() {
    if (!confirm("确定清空导入语音并解除全部挂载目录吗？（不会删除你电脑上的原始文件夹）")) return;
    try {
      await I._postJson("/api/voice_pack/uninstall", {});
      I._notify("🔔 已清空语音包配置，当前使用清脆翻页音效（方案 B）");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("操作失败：" + (e.message || e));
    }
  }

  function _playPreviewClipFromBucket(bucket, label) {
    if (!bucket) { I._notify("暂无可试听音频"); return; }
    var moods = Object.keys(bucket);
    var mood = moods[Math.floor(Math.random() * moods.length)];
    var list = bucket[mood] || [];
    if (!list.length) return;
    var url = list[Math.floor(Math.random() * list.length)];
    try {
      var a = new Audio(url);
      a.volume = 0.85;
      a.play().catch(function () {});
      var maxSec = Number((MP.voiceManifest && MP.voiceManifest.clip_max_sec != null) ? MP.voiceManifest.clip_max_sec : 2.0);
      if (maxSec > 0.3) {
        setTimeout(function () { try { a.pause(); } catch (_) {} }, Math.round(maxSec * 1000));
      }
      I._notify("🔊 试听 " + label + " · " + mood);
    } catch (_e) {}
  }

  function vpPreviewActor(actorKey) {
    var m = MP.voiceManifest;
    var bucket = m && m.actors && m.actors[actorKey];
    _playPreviewClipFromBucket(bucket, actorKey);
  }

  function vpPreviewArchetype(arch) {
    var m = MP.voiceManifest;
    var bucket = m && m.archetypes && m.archetypes[arch];
    _playPreviewClipFromBucket(bucket, arch);
  }

  function vpPreviewOnlineKey(actorKey) {
    var m = MP.voiceManifest;
    var bucket = m && m.online_actors && m.online_actors[actorKey];
    var meta = (m && m.online_actor_meta || []).find(function (x) { return x.key === actorKey; });
    _playPreviewClipFromBucket(bucket, meta ? meta.name : actorKey);
  }

  function vpPreviewSelectedOnline() {
    var sel = document.getElementById("vpActorSelect");
    if (!sel || !sel.value) { I._notify("请先选择一位声优"); return; }
    vpPreviewOnlineKey(sel.value);
  }

  function vpFilterActorList(genderVal) {
    MP.vpFilterGender = genderVal || "all";
    var sel = document.getElementById("vpActorSelect");
    if (sel && MP.voiceManifest) {
      sel.innerHTML = _renderActorOptionsHtml(MP.voiceManifest, MP.vpFilterGender);
    }
  }

  async function vpToggleOnlineLib(which, enabled) {
    try {
      var patch = which === "ak"
        ? { online_ak_male_enabled: !!enabled }
        : (which === "ak_female" ? { online_ak_female_enabled: !!enabled } : { online_ba_enabled: !!enabled });
      var label = which === "ak" ? "🗡️ 方舟男声库" : (which === "ak_female" ? "⚔️ 方舟女声库" : "🌸 BA 女声库");
      var m = await I._postJson("/api/voice_pack/config", patch);
      if (typeof window.vnSyncVoicePackManifest === "function") window.vnSyncVoicePackManifest(m);
      I._notify(label + (enabled ? "已开启" : "已关闭"));
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("切换失败：" + (e.message || e));
    }
  }

  async function vpSetAkLang(lang) {
    try {
      var m = await I._postJson("/api/voice_pack/config", { ak_lang: lang });
      if (typeof window.vnSyncVoicePackManifest === "function") window.vnSyncVoicePackManifest(m);
      I._notify(lang === "cn" ? "🗡️ 男声库已切换为：明日方舟中配 (CN)" : "🗡️ 男声库已切换为：明日方舟日配 (JP)");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("切换语言失败：" + (e.message || e));
    }
  }

  async function vpSyncBaFullIndex() {
    var btn = document.getElementById("vpSyncBaBtn");
    if (btn) { btn.disabled = true; btn.textContent = "⏳ 正在拉取 SchaleDB…"; }
    try {
      var res = await I._postJson("/api/voice_pack/online/sync_ba", {});
      var cnt = (res.sync_result && res.sync_result.count) || res.ba_count || 0;
      I._notify("🌸 已同步 BA 全系列 " + cnt + " 位学生语音索引！");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("同步失败：" + (e.message || e));
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🔄 同步 BA 完整 283 位学生"; }
    }
  }

  MP._dlPollTimer = null;

  function _renderDlJobProgress(st) {
    var box = document.getElementById("vpDlProgressBox");
    var bar = document.getElementById("vpDlBar");
    var txt = document.getElementById("vpDlText");
    var startBtn = document.getElementById("vpStartDlBtn");
    var cancelBtn = document.getElementById("vpCancelDlBtn");
    if (!box || !bar || !txt) return;
    if (st.running || st.phase === "done" || st.phase === "cancelled" || st.phase === "error") {
      box.style.display = "block";
    }
    var tot = Number(st.total || 0);
    var done = Number(st.done || 0);
    var pct = tot > 0 ? Math.min(100, Math.round((done * 100) / tot)) : (st.running ? 8 : 0);
    bar.style.width = pct + "%";
    if (st.phase === "preparing") {
      txt.textContent = "⏳ 正在准备清单（如选全量将先同步 BA 283 人索引）…";
    } else if (st.running) {
      txt.textContent = "⏳ 下载中：" + done + " / " + tot + " (" + pct + "%) · 新下 " + (st.downloaded || 0) + " · 已缓存跳过 " + (st.skipped || 0) + (st.failed ? (" · 失败 " + st.failed) : "");
    } else if (st.phase === "done") {
      var cs = st.cache_stats || {};
      txt.textContent = "✅ 下载完成！本次新下 " + (st.downloaded || 0) + " 条，跳过已有 " + (st.skipped || 0) + " 条（总缓存 " + (cs.total_cached_files || 0) + " 条 · " + (cs.total_cached_mb || 0) + " MB）";
    } else if (st.phase === "cancelled") {
      txt.textContent = "⏹️ 已暂停下载（已缓存 " + (st.downloaded || 0) + " 条，下次可断点续传）";
    } else if (st.phase === "error") {
      txt.textContent = "⚠️ 下载出错：" + (st.error || "网络异常");
    }
    if (startBtn) startBtn.disabled = !!st.running;
    if (cancelBtn) cancelBtn.style.display = st.running ? "inline-flex" : "none";
  }

  function _startDlStatusPoll() {
    if (MP._dlPollTimer) clearInterval(MP._dlPollTimer);
    MP._dlPollTimer = setInterval(async function () {
      try {
        var st = await I._getJson("/api/voice_pack/online/download_status");
        _renderDlJobProgress(st);
        if (!st.running) {
          clearInterval(MP._dlPollTimer);
          MP._dlPollTimer = null;
          if (st.phase === "done") {
            I._notify("⬇️ 离线语音包下载完成！共缓存 " + ((st.cache_stats && st.cache_stats.total_cached_files) || 0) + " 条");
            await _reloadVoicePackModal();
          }
        }
      } catch (_) {}
    }, 800);
  }

  async function vpStartOfflineDownload() {
    var tier = (document.getElementById("vpDlTierSel") || {}).value || "standard";
    var scope = (document.getElementById("vpDlScopeSel") || {}).value || "all";
    var lang = (MP.voiceManifest && MP.voiceManifest.ak_lang) || "jp";
    try {
      var st = await I._postJson("/api/voice_pack/online/download_start", { tier: tier, scope: scope, ak_lang: lang });
      _renderDlJobProgress(st);
      _startDlStatusPoll();
    } catch (e) {
      I._notify("启动下载失败：" + (e.message || e));
    }
  }

  async function vpCancelOfflineDownload() {
    try {
      var st = await I._postJson("/api/voice_pack/online/download_cancel", {});
      _renderDlJobProgress(st);
      I._notify("⏹️ 正在停止下载（已下完的语音会自动保留）");
    } catch (e) {
      I._notify("停止失败：" + (e.message || e));
    }
  }

  async function vpDownloadCuratedPack() {
    return vpStartOfflineDownload();
  }

  async function vpClearOnlineCache() {
    if (!confirm("确定清空本地自动缓存的在线语音 MP3 吗？（不影响绑定配置，下次播放会自动重新缓存）")) return;
    try {
      await I._postJson("/api/voice_pack/online/clear_cache", {});
      I._notify("🧹 已清空在线语音缓存");
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("清空失败：" + (e.message || e));
    }
  }

  async function vpBindCharacterVoice(charName, actorKey) {
    var cn = String(charName || "").trim();
    if (!cn) { I._notify("请先输入或选择要绑定的角色名"); return; }
    try {
      var m = await I._postJson("/api/voice_pack/bind", { character_name: cn, actor_key: actorKey || "" });
      if (typeof window.vnSyncVoicePackManifest === "function") window.vnSyncVoicePackManifest(m);
      I._notify(actorKey ? ("🔗 已为「" + cn + "」绑定专属声优！") : ("已解除「" + cn + "」的声优绑定"));
      await _reloadVoicePackModal();
    } catch (e) {
      I._notify("绑定失败：" + (e.message || e));
    }
  }

  function vpBindFromForm() {
    var inp = document.getElementById("vpBindCharInput");
    var sel = document.getElementById("vpActorSelect");
    vpBindCharacterVoice(inp ? inp.value : "", sel ? sel.value : "");
  }

  async function vpRerollCharRow(charName, flipGender) {
    if (typeof window.vnRerollSpeakerVoice !== "function") return;
    MP.vpFocusChar = String(charName || "").trim();
    await window.vnRerollSpeakerVoice(charName, !!flipGender);
    await _reloadVoicePackModal();
  }

  async function vpRandomizeFormVoice() {
    var inp = document.getElementById("vpBindCharInput");
    var cn = inp ? inp.value.trim() : "";
    if (!cn) { I._notify("请先输入或选择角色名"); return; }
    var gf = MP.vpFilterGender || "all";
    var forceGender = gf === "male" ? "male" : ((gf === "female" || gf === "female_ba" || gf === "female_ak") ? "female" : "");
    if (typeof window.vnRerollSpeakerVoice === "function") {
      MP.vpFocusChar = cn;
      await window.vnRerollSpeakerVoice(cn, false, forceGender || undefined);
      await _reloadVoicePackModal();
    }
  }

  window.openImageSourcesModal = openImageSourcesModal;
  window.mpToggleSourceEnabled = mpToggleSourceEnabled;
  window.mpTestAllImageSources = mpTestAllImageSources;
  window.mpTestSingleSource = mpTestSingleSource;
  window.mpAddCustomImageSource = mpAddCustomImageSource;
  window.mpRemoveCustomSource = mpRemoveCustomSource;
  window.openVoicePackModal = openVoicePackModal;
  window.vpMountLocalDir = vpMountLocalDir;
  window.vpUnmountLocalDir = vpUnmountLocalDir;
  window.vpSaveClipMaxSec = vpSaveClipMaxSec;
  window.vpImportLocalZip = vpImportLocalZip;
  window.vpUploadClip = vpUploadClip;
  window.vpUninstallPack = vpUninstallPack;
  window.vpPreviewActor = vpPreviewActor;
  window.vpPreviewArchetype = vpPreviewArchetype;
  window.vpPreviewOnlineKey = vpPreviewOnlineKey;
  window.vpPreviewSelectedOnline = vpPreviewSelectedOnline;
  window.vpFilterActorList = vpFilterActorList;
  window.vpToggleOnlineLib = vpToggleOnlineLib;
  window.vpSetAkLang = vpSetAkLang;
  window.vpSyncBaFullIndex = vpSyncBaFullIndex;
  window.vpDownloadCuratedPack = vpDownloadCuratedPack;
  window.vpStartOfflineDownload = vpStartOfflineDownload;
  window.vpCancelOfflineDownload = vpCancelOfflineDownload;
  window.vpClearOnlineCache = vpClearOnlineCache;
  window.vpBindCharacterVoice = vpBindCharacterVoice;
  window.vpBindFromForm = vpBindFromForm;
  window.vpRerollCharRow = vpRerollCharRow;
  window.vpRandomizeFormVoice = vpRandomizeFormVoice;
})();
