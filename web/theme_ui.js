/* AGY-Tavern Multi-Theme & Custom Wallpaper Engine */

const THEME_STORAGE_KEY = "agy_tavern_theme_v1";
const BG_PREFS_KEY = "agy_tavern_bg_prefs_v2";

const AGY_THEMES = [
  {
    id: "midnight",
    icon: "🌌",
    name: "午夜星海",
    desc: "经典深空星紫 · 夜间沉浸",
    mode: "dark",
    swatches: ["#0c0e17", "#181c30", "#9b87f5"],
  },
  {
    id: "dusk",
    icon: "🌆",
    name: "柔雾暮灰",
    desc: "提亮柔和暗灰 · 不刺眼深色",
    mode: "dark",
    swatches: ["#1e212e", "#2b3042", "#9f8ef7"],
  },
  {
    id: "parchment",
    icon: "📜",
    name: "羊皮暖纸",
    desc: "暖米黄纸质感 · 长文阅读推荐",
    mode: "light",
    swatches: ["#f4efe4", "#fbf8f1", "#7c58c4"],
  },
  {
    id: "daylight",
    icon: "☀️",
    name: "晴空晨白",
    desc: "清爽通透明亮 · 日间办公风",
    mode: "light",
    swatches: ["#f3f5fa", "#ffffff", "#6355e0"],
  },
  {
    id: "matcha",
    icon: "🌿",
    name: "青岚护眼",
    desc: "豆沙淡茶青 · 久看不易眼酸",
    mode: "light",
    swatches: ["#e8f0e7", "#f5faf4", "#2b8a68"],
  },
];

let CUSTOM_BG_STATE = { has_bg: false, url: null, size: 0 };
let CUSTOM_BG_PREFS = _loadBgPrefs();

function _loadBgPrefs() {
  try {
    const raw = localStorage.getItem(BG_PREFS_KEY);
    if (raw) {
      const p = JSON.parse(raw);
      return {
        scrim: Math.max(15, Math.min(88, Number(p.scrim ?? 45))),
        blur: Math.max(0, Math.min(18, Number(p.blur ?? 0))),
      };
    }
  } catch (_) {}
  return { scrim: 45, blur: 0 };
}

function _saveBgPrefs() {
  try {
    localStorage.setItem(BG_PREFS_KEY, JSON.stringify(CUSTOM_BG_PREFS));
  } catch (_) {}
}

function _applyCustomBgDOM() {
  const root = document.documentElement;
  const imgEl = document.getElementById("customBgImg");
  root.style.setProperty("--bg-img-scrim", String((CUSTOM_BG_PREFS.scrim / 100).toFixed(2)));
  root.style.setProperty("--bg-img-blur", `${CUSTOM_BG_PREFS.blur}px`);

  if (CUSTOM_BG_STATE.has_bg && CUSTOM_BG_STATE.url) {
    if (imgEl) {
      imgEl.style.backgroundImage = `url("${CUSTOM_BG_STATE.url}")`;
    }
    root.classList.add("has-custom-bg");
  } else {
    if (imgEl) {
      imgEl.style.backgroundImage = "none";
    }
    root.classList.remove("has-custom-bg");
  }
}

function _refreshThemeSurfaces() {
  const pop = document.getElementById("themePopover");
  if (pop && pop.classList.contains("open")) {
    _renderThemePopover(pop);
  }
  if (typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB === "settings" && typeof renderSettings === "function" && typeof DATA !== "undefined" && DATA) {
    renderSettings();
  }
}

async function loadCustomBackgroundInfo() {
  try {
    const resp = await fetch("/api/bg/info", { cache: "no-store" });
    if (!resp.ok) return;
    const data = await resp.json();
    CUSTOM_BG_STATE = {
      has_bg: Boolean(data.has_bg && data.url),
      url: data.url || null,
      size: Number(data.size || 0),
    };
    _applyCustomBgDOM();
    _refreshThemeSurfaces();
  } catch (_) {}
}

function triggerCustomBgPicker() {
  const inp = document.getElementById("customBgInput");
  if (inp) inp.click();
}

/* ---- Interactive Background Wallpaper Cropper ---- */
const _BG_CROP = {
  file: null,
  objUrl: null,
  img: null,
  ratioKey: "screen",
  aspect: 16 / 9,
  zoom: 1,
  offsetX: 0,
  offsetY: 0,
  dragging: false,
  lastX: 0,
  lastY: 0,
  boundEvents: false,
};

function _resolveCropAspect(ratioKey) {
  if (ratioKey === "16:9") return 16 / 9;
  if (ratioKey === "21:9") return 21 / 9;
  if (ratioKey === "4:3") return 4 / 3;
  const w = Math.max(320, window.innerWidth || 1440);
  const h = Math.max(240, window.innerHeight || 900);
  return Math.max(0.65, Math.min(2.6, w / h));
}

function _getCropCanvasDrawMetrics(canvas) {
  const img = _BG_CROP.img;
  if (!img || !canvas) return null;
  const cw = canvas.width;
  const ch = canvas.height;
  const baseScale = Math.max(cw / img.naturalWidth, ch / img.naturalHeight);
  const scale = baseScale * _BG_CROP.zoom;
  const drawW = img.naturalWidth * scale;
  const drawH = img.naturalHeight * scale;
  const maxX = Math.max(0, (drawW - cw) / 2);
  const maxY = Math.max(0, (drawH - ch) / 2);
  _BG_CROP.offsetX = Math.max(-maxX, Math.min(maxX, _BG_CROP.offsetX));
  _BG_CROP.offsetY = Math.max(-maxY, Math.min(maxY, _BG_CROP.offsetY));
  return { cw, ch, scale, drawW, drawH };
}

function _resizeBgCropCanvas() {
  const canvas = document.getElementById("bgCropCanvas");
  if (!canvas) return;
  const aspect = _resolveCropAspect(_BG_CROP.ratioKey);
  _BG_CROP.aspect = aspect;
  const maxW = Math.min(680, Math.max(300, window.innerWidth - 92));
  const maxH = Math.min(420, Math.max(210, Math.round(window.innerHeight * 0.48)));
  let cssW = maxW;
  let cssH = Math.round(cssW / aspect);
  if (cssH > maxH) {
    cssH = maxH;
    cssW = Math.round(cssH * aspect);
  }
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.style.width = `${cssW}px`;
  canvas.style.height = `${cssH}px`;
  canvas.width = Math.max(160, Math.round(cssW * dpr));
  canvas.height = Math.max(120, Math.round(cssH * dpr));
}

function _drawBgCropPreview() {
  const canvas = document.getElementById("bgCropCanvas");
  if (!canvas || !_BG_CROP.img) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const m = _getCropCanvasDrawMetrics(canvas);
  if (!m) return;

  ctx.clearRect(0, 0, m.cw, m.ch);
  const dx = (m.cw - m.drawW) / 2 + _BG_CROP.offsetX;
  const dy = (m.ch - m.drawH) / 2 + _BG_CROP.offsetY;
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(_BG_CROP.img, dx, dy, m.drawW, m.drawH);

  // Subtle rule-of-thirds composition grid
  ctx.save();
  ctx.strokeStyle = "rgba(255, 255, 255, 0.32)";
  ctx.lineWidth = Math.max(1, Math.round(m.cw / 700));
  for (let i = 1; i <= 2; i++) {
    const gx = Math.round((m.cw * i) / 3) + 0.5;
    const gy = Math.round((m.ch * i) / 3) + 0.5;
    ctx.beginPath();
    ctx.moveTo(gx, 0);
    ctx.lineTo(gx, m.ch);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, gy);
    ctx.lineTo(m.cw, gy);
    ctx.stroke();
  }
  ctx.restore();

  const zoomVal = document.getElementById("bgCropZoomVal");
  const zoomRange = document.getElementById("bgCropZoomRange");
  if (zoomVal) zoomVal.textContent = `${_BG_CROP.zoom.toFixed(2)}x`;
  if (zoomRange && Number(zoomRange.value) !== _BG_CROP.zoom) {
    zoomRange.value = String(_BG_CROP.zoom);
  }
  const dimEl = document.getElementById("bgCropDimInfo");
  if (dimEl && _BG_CROP.img) {
    const srcW = Math.round(m.cw / m.scale);
    const srcH = Math.round(m.ch / m.scale);
    dimEl.textContent = `裁切区域 ≈ ${srcW}×${srcH}`;
  }
}

function _bindBgCropCanvasEvents() {
  if (_BG_CROP.boundEvents) return;
  const canvas = document.getElementById("bgCropCanvas");
  if (!canvas) return;
  _BG_CROP.boundEvents = true;

  canvas.addEventListener("pointerdown", (ev) => {
    if (!_BG_CROP.img) return;
    _BG_CROP.dragging = true;
    _BG_CROP.lastX = ev.clientX;
    _BG_CROP.lastY = ev.clientY;
    if (canvas.setPointerCapture) {
      try { canvas.setPointerCapture(ev.pointerId); } catch (_) {}
    }
  });

  canvas.addEventListener("pointermove", (ev) => {
    if (!_BG_CROP.dragging || !_BG_CROP.img) return;
    const rect = canvas.getBoundingClientRect();
    const dprX = rect.width > 0 ? canvas.width / rect.width : 1;
    const dprY = rect.height > 0 ? canvas.height / rect.height : 1;
    _BG_CROP.offsetX += (ev.clientX - _BG_CROP.lastX) * dprX;
    _BG_CROP.offsetY += (ev.clientY - _BG_CROP.lastY) * dprY;
    _BG_CROP.lastX = ev.clientX;
    _BG_CROP.lastY = ev.clientY;
    _drawBgCropPreview();
  });

  const endDrag = () => { _BG_CROP.dragging = false; };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);

  canvas.addEventListener("wheel", (ev) => {
    if (!_BG_CROP.img) return;
    ev.preventDefault();
    const delta = ev.deltaY < 0 ? 0.12 : -0.12;
    setBgCropZoom(_BG_CROP.zoom + delta);
  }, { passive: false });
}

function setBgCropRatio(ratioKey) {
  _BG_CROP.ratioKey = ratioKey || "screen";
  _BG_CROP.offsetX = 0;
  _BG_CROP.offsetY = 0;
  document.querySelectorAll("#bgCropRatios .btn[data-ratio]").forEach(btn => {
    btn.classList.toggle("active", btn.getAttribute("data-ratio") === _BG_CROP.ratioKey);
  });
  _resizeBgCropCanvas();
  _drawBgCropPreview();
}

function setBgCropZoom(val) {
  const num = Number(val);
  if (Number.isNaN(num)) return;
  _BG_CROP.zoom = Math.max(1, Math.min(3.5, Math.round(num * 100) / 100));
  _drawBgCropPreview();
}

function resetBgCropTransform() {
  _BG_CROP.zoom = 1;
  _BG_CROP.offsetX = 0;
  _BG_CROP.offsetY = 0;
  _drawBgCropPreview();
}

function closeBgCropModal() {
  if (_BG_CROP.objUrl) {
    URL.revokeObjectURL(_BG_CROP.objUrl);
    _BG_CROP.objUrl = null;
  }
  _BG_CROP.file = null;
  _BG_CROP.img = null;
  _BG_CROP.dragging = false;
  if (typeof closeModal === "function") {
    closeModal("bgCropModal");
  } else {
    document.getElementById("bgCropModal")?.classList.remove("open");
  }
}

function openCustomBgCropper(file) {
  if (!file) return;
  if (file.size > 25 * 1024 * 1024) {
    if (typeof toast === "function") toast("背景图片请不超过 25 MB");
    return;
  }
  closeThemeMenu();
  if (_BG_CROP.objUrl) URL.revokeObjectURL(_BG_CROP.objUrl);

  const objUrl = URL.createObjectURL(file);
  const img = new Image();
  img.onload = () => {
    _BG_CROP.file = file;
    _BG_CROP.objUrl = objUrl;
    _BG_CROP.img = img;
    _BG_CROP.ratioKey = "screen";
    _BG_CROP.zoom = 1;
    _BG_CROP.offsetX = 0;
    _BG_CROP.offsetY = 0;

    const gifHint = document.getElementById("bgCropGifHint");
    if (gifHint) {
      const isGif = file.type === "image/gif" || file.name.toLowerCase().endsWith(".gif");
      gifHint.style.display = isGif ? "block" : "none";
    }
    _bindBgCropCanvasEvents();
    if (typeof openModal === "function") {
      openModal("bgCropModal");
    } else {
      document.getElementById("bgCropModal")?.classList.add("open");
    }
    setBgCropRatio("screen");
  };
  img.onerror = () => {
    URL.revokeObjectURL(objUrl);
    if (typeof toast === "function") toast("无法读取该图片，请确认是有效的 PNG / JPG / WebP / GIF 文件");
  };
  img.src = objUrl;
}

async function useOriginalBgWithoutCrop() {
  const file = _BG_CROP.file;
  if (!file) return;
  closeBgCropModal();
  await uploadCustomBackground(file);
}

async function confirmBgCropAndUpload() {
  const canvas = document.getElementById("bgCropCanvas");
  const img = _BG_CROP.img;
  if (!canvas || !img) return;
  const m = _getCropCanvasDrawMetrics(canvas);
  if (!m) return;

  const btn = document.getElementById("bgCropConfirmBtn");
  if (btn) btn.disabled = true;

  try {
    const dx = (m.cw - m.drawW) / 2 + _BG_CROP.offsetX;
    const dy = (m.ch - m.drawH) / 2 + _BG_CROP.offsetY;
    const sx = Math.max(0, -dx / m.scale);
    const sy = Math.max(0, -dy / m.scale);
    const sw = Math.min(img.naturalWidth - sx, m.cw / m.scale);
    const sh = Math.min(img.naturalHeight - sy, m.ch / m.scale);

    // Export crisp high-res crop (capped at 2560px long edge and never upscaled beyond source)
    const maxEdge = 2560;
    const ratio = Math.min(1, maxEdge / Math.max(sw, sh));
    const outW = Math.max(320, Math.round(sw * ratio));
    const outH = Math.max(200, Math.round(sh * ratio));

    const outCanvas = document.createElement("canvas");
    outCanvas.width = outW;
    outCanvas.height = outH;
    const octx = outCanvas.getContext("2d");
    octx.imageSmoothingEnabled = true;
    octx.imageSmoothingQuality = "high";
    octx.drawImage(img, sx, sy, sw, sh, 0, 0, outW, outH);

    const blob = await new Promise((resolve) => {
      outCanvas.toBlob((b) => {
        if (b && b.type === "image/webp") resolve(b);
        else outCanvas.toBlob((p) => resolve(p), "image/png");
      }, "image/webp", 0.92);
    });
    if (!blob) throw new Error("生成裁剪图片失败");

    closeBgCropModal();
    await uploadCustomBackground(blob);
  } catch (e) {
    if (typeof toast === "function") toast("裁剪背景失败：" + e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function uploadCustomBackground(file) {
  if (!file) return;
  if (file.size > 25 * 1024 * 1024) {
    if (typeof toast === "function") toast("背景图片请不超过 25 MB");
    return;
  }
  try {
    if (file.size >= 4 * 1024 * 1024 && typeof toast === "function") {
      toast(`⏳ 正在上传背景图（${(file.size / (1024 * 1024)).toFixed(1)} MB）…`);
    }
    const resp = await fetch("/api/bg/upload", {
      method: "POST",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: file,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    CUSTOM_BG_STATE = {
      has_bg: true,
      url: data.url,
      size: Number(data.size || file.size),
    };
    _applyCustomBgDOM();
    _refreshThemeSurfaces();
    if (typeof toast === "function") {
      toast("🖼️ 自定义背景壁纸已生效！可随时调节柔化遮罩与模糊度");
    }
  } catch (e) {
    if (typeof toast === "function") toast("上传背景失败：" + e.message);
  }
}

async function clearCustomBackground() {
  try {
    const resp = await fetch("/api/bg/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    CUSTOM_BG_STATE = { has_bg: false, url: null, size: 0 };
    _applyCustomBgDOM();
    _refreshThemeSurfaces();
    if (typeof toast === "function") toast("✨ 已清除自定义背景，恢复纯净主题");
  } catch (e) {
    if (typeof toast === "function") toast("清除背景失败：" + e.message);
  }
}

function updateBgPref(key, value) {
  const num = Number(value);
  if (Number.isNaN(num)) return;
  if (key === "scrim") {
    CUSTOM_BG_PREFS.scrim = Math.max(15, Math.min(88, Math.round(num)));
  } else if (key === "blur") {
    CUSTOM_BG_PREFS.blur = Math.max(0, Math.min(18, Math.round(num)));
  }
  _saveBgPrefs();
  _applyCustomBgDOM();
  document.querySelectorAll(`[data-bg-val="${key}"]`).forEach(el => {
    el.textContent = key === "scrim" ? `${CUSTOM_BG_PREFS.scrim}%` : `${CUSTOM_BG_PREFS.blur}px`;
  });
  document.querySelectorAll(`[data-bg-range="${key}"]`).forEach(el => {
    if (String(el.value) !== String(CUSTOM_BG_PREFS[key])) el.value = String(CUSTOM_BG_PREFS[key]);
  });
}

function _findThemeMeta(id) {
  return AGY_THEMES.find(t => t.id === id) || AGY_THEMES[0];
}

function getActiveThemeId() {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved && AGY_THEMES.some(t => t.id === saved)) return saved;
  } catch (_) {}
  const attr = document.documentElement.dataset.theme;
  if (attr && AGY_THEMES.some(t => t.id === attr)) return attr;
  return "midnight";
}

function _syncThemeButtonUI(themeId) {
  const meta = _findThemeMeta(themeId);
  const btn = document.getElementById("themeToggleBtn");
  if (btn) {
    btn.textContent = meta.icon;
    btn.title = `切换界面主题与背景（当前：${meta.name}）`;
    btn.setAttribute("aria-label", `切换界面主题，当前${meta.name}`);
  }
  const pop = document.getElementById("themePopover");
  if (pop && pop.classList.contains("open")) {
    _renderThemePopover(pop);
  }
}

function applyTheme(themeId, { silent = false } = {}) {
  const meta = _findThemeMeta(themeId);
  if (meta.id === "midnight") {
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = meta.id;
  }
  try {
    localStorage.setItem(THEME_STORAGE_KEY, meta.id);
  } catch (_) {}
  try {
    const bgHex = (meta.swatches && meta.swatches[0]) || "#0c0e17";
    const isLight = meta.mode === "light";
    const tcMeta = document.getElementById("themeColorMeta");
    if (tcMeta) tcMeta.setAttribute("content", bgHex);
    if (window.AgyAndroid && typeof window.AgyAndroid.setSystemBarStyle === "function") {
      window.AgyAndroid.setSystemBarStyle(bgHex, isLight);
    }
    if (window.AgyAndroid && typeof window.AgyAndroid.setImmersiveStatusBar === "function") {
      window.AgyAndroid.setImmersiveStatusBar(false);
    }
  } catch (_) {}
  _syncThemeButtonUI(meta.id);

  if (typeof ACTIVE_TAB !== "undefined") {
    if (ACTIVE_TAB === "worldtree" && typeof renderWorldTree === "function" && typeof DATA !== "undefined" && DATA) {
      renderWorldTree();
    } else if (ACTIVE_TAB === "settings" && typeof renderSettings === "function" && typeof DATA !== "undefined" && DATA) {
      renderSettings();
    }
  }
  if (!silent && typeof toast === "function") {
    toast(`${meta.icon} 已切换主题：${meta.name}`);
  }
}

function _renderAmbianceQuickPills(wide = false) {
  const cur = (typeof getAmbianceMode === "function") ? getAmbianceMode() : "auto";
  const opts = [
    { id: "snow", label: "❄️ 飘雪" },
    { id: "sakura", label: "🌸 落樱" },
    { id: "rain", label: "🌧️ 细雨" },
    { id: "stardust", label: "⭐ 星尘" },
    { id: "auto", label: "✨ 自动" },
    { id: "off", label: "🚫 关闭" },
  ];
  return `
    <div class="amb-pill-grid ${wide ? "wide" : ""}">
      ${opts.map(o => `<button type="button" class="amb-pill ${cur === o.id ? "active" : ""}" onclick="if(typeof setAmbianceMode==='function')setAmbianceMode('${o.id}')">${o.label}</button>`).join("")}
    </div>
  `;
}

function _renderThemePopover(pop) {
  const activeId = getActiveThemeId();
  const hasBg = Boolean(CUSTOM_BG_STATE.has_bg && CUSTOM_BG_STATE.url);
  pop.innerHTML = `
    <div class="theme-pop-head">
      <span>🎨 界面主题切换</span>
      <small>自动记住偏好</small>
    </div>
    <div class="theme-pop-list">
      ${AGY_THEMES.map(t => {
        const active = t.id === activeId;
        return `
          <button type="button" class="theme-opt ${active ? "active" : ""}" onclick="selectThemeFromMenu('${t.id}')">
            <span class="theme-swatches" aria-hidden="true">
              <i style="background:${t.swatches[0]}"></i>
              <i style="background:${t.swatches[1]}"></i>
              <i style="background:${t.swatches[2]}"></i>
            </span>
            <span class="theme-opt-text">
              <strong>${t.icon} ${t.name}</strong>
              <small>${t.desc}</small>
            </span>
            <span class="theme-opt-check">${active ? "✓" : ""}</span>
          </button>
        `;
      }).join("")}
    </div>
    <div class="theme-pop-amb">
      <div class="theme-pop-bg-head">
        <span>❄️ 屏幕氛围粒子</span>
        <span style="font-size:10.5px;color:var(--text-muted);font-weight:400;">深浅主题自适应</span>
      </div>
      ${_renderAmbianceQuickPills(false)}
    </div>
    <div class="theme-pop-bg">
      <div class="theme-pop-bg-head">
        <span>🖼️ 自定义背景图</span>
        ${hasBg ? '<span class="tag green">已启用</span>' : '<span style="font-size:10.5px;color:var(--text-muted);font-weight:400;">PNG/JPG/WebP/GIF</span>'}
      </div>
      <div class="theme-pop-bg-actions">
        <button type="button" class="btn sm primary" onclick="triggerCustomBgPicker()">${hasBg ? "更换图片" : "📤 上传背景图"}</button>
        ${hasBg ? '<button type="button" class="btn sm danger" onclick="clearCustomBackground()">清除</button>' : ""}
      </div>
      ${hasBg ? `
        <div class="bg-slider-row">
          <div class="bg-slider-top"><span>柔化遮罩（保文字清晰）</span><strong data-bg-val="scrim">${CUSTOM_BG_PREFS.scrim}%</strong></div>
          <input type="range" min="15" max="88" step="1" value="${CUSTOM_BG_PREFS.scrim}" data-bg-range="scrim" oninput="updateBgPref('scrim', this.value)" />
        </div>
        <div class="bg-slider-row">
          <div class="bg-slider-top"><span>背景模糊度</span><strong data-bg-val="blur">${CUSTOM_BG_PREFS.blur}px</strong></div>
          <input type="range" min="0" max="18" step="1" value="${CUSTOM_BG_PREFS.blur}" data-bg-range="blur" oninput="updateBgPref('blur', this.value)" />
        </div>
      ` : ""}
    </div>
  `;
}

function closeThemeMenu() {
  const pop = document.getElementById("themePopover");
  if (pop) pop.classList.remove("open");
}

function selectThemeFromMenu(themeId) {
  applyTheme(themeId);
  closeThemeMenu();
}

function toggleThemeMenu(ev) {
  if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
  const pop = document.getElementById("themePopover");
  const btn = document.getElementById("themeToggleBtn");
  if (!pop || !btn) return;
  const willOpen = !pop.classList.contains("open");
  if (!willOpen) {
    pop.classList.remove("open");
    return;
  }
  _renderThemePopover(pop);
  const rect = btn.getBoundingClientRect();
  const popW = 256;
  const estH = CUSTOM_BG_STATE.has_bg ? 560 : 470;
  const left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.left));
  const top = Math.min(window.innerHeight - estH - 12, rect.bottom + 8);
  pop.style.left = `${left}px`;
  pop.style.top = `${Math.max(12, top)}px`;
  pop.style.maxHeight = "calc(100vh - 24px)";
  pop.style.overflowY = "auto";
  pop.classList.add("open");
}

function renderThemeSettingsCard() {
  const activeId = getActiveThemeId();
  const hasBg = Boolean(CUSTOM_BG_STATE.has_bg && CUSTOM_BG_STATE.url);
  const thumbStyle = hasBg ? `background-image:url('${CUSTOM_BG_STATE.url}');` : "";
  return `
    <div>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
        <h3 style="font-size:14px;">🎨 界面外观、护眼主题与自定义壁纸</h3>
        <span style="font-size:11.5px;color:var(--text-muted);">也可随时点左上角主题图标快速切换</span>
      </div>
      <div class="theme-settings-grid">
        ${AGY_THEMES.map(t => {
          const active = t.id === activeId;
          return `
            <button type="button" class="theme-card-btn ${active ? "active" : ""}" onclick="applyTheme('${t.id}')">
              <div class="theme-card-preview" style="background:${t.swatches[0]};border-color:${t.swatches[2]}55;">
                <span class="tcp-bar" style="background:${t.swatches[1]};"></span>
                <span class="tcp-dot" style="background:${t.swatches[2]};"></span>
              </div>
              <div class="theme-card-info">
                <div class="theme-card-title">${t.icon} ${t.name} ${active ? '<span class="tag green">当前使用</span>' : ""}</div>
                <div class="theme-card-desc">${t.desc}</div>
              </div>
            </button>
          `;
        }).join("")}
      </div>

      <div class="bg-settings-box">
        <div class="bg-settings-thumb" style="${thumbStyle}" title="点击上传或更换背景壁纸" onclick="triggerCustomBgPicker()">
          ${hasBg ? "" : "🖼️ 点击选图"}
        </div>
        <div class="bg-settings-controls">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <div>
              <strong style="font-size:13px;">🖼️ 自定义背景壁纸</strong>
              <span style="font-size:11.5px;color:var(--text-muted);margin-left:6px;">支持 PNG / JPG / WebP / 动态 GIF（最高 25 MB，保存在本机 data/backgrounds/，更新软件不丢失）</span>
            </div>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn sm primary" onclick="triggerCustomBgPicker()">${hasBg ? "📤 更换壁纸" : "📤 上传背景图"}</button>
              ${hasBg ? '<button type="button" class="btn sm danger" onclick="clearCustomBackground()">🗑️ 恢复默认</button>' : ""}
            </div>
          </div>
          <div class="bg-settings-sliders">
            <div class="bg-slider-row">
              <div class="bg-slider-top"><span>柔化遮罩浓度（自动融入当前主题色）</span><strong data-bg-val="scrim">${CUSTOM_BG_PREFS.scrim}%</strong></div>
              <input type="range" min="15" max="88" step="1" value="${CUSTOM_BG_PREFS.scrim}" data-bg-range="scrim" oninput="updateBgPref('scrim', this.value)" />
            </div>
            <div class="bg-slider-row">
              <div class="bg-slider-top"><span>背景模糊度（Blur）</span><strong data-bg-val="blur">${CUSTOM_BG_PREFS.blur}px</strong></div>
              <input type="range" min="0" max="18" step="1" value="${CUSTOM_BG_PREFS.blur}" data-bg-range="blur" oninput="updateBgPref('blur', this.value)" />
            </div>
          </div>
          <div style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);display:flex;flex-direction:column;gap:6px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <strong style="font-size:12.5px;">❄️ 屏幕氛围粒子特效</strong>
              <span style="font-size:11px;color:var(--text-muted);">深色 / 明亮主题自动切换高对比配色，手动选择后全界面飘落</span>
            </div>
            ${_renderAmbianceQuickPills(true)}
          </div>
        </div>
      </div>
    </div>
  `;
}

document.addEventListener("click", (ev) => {
  const pop = document.getElementById("themePopover");
  const btn = document.getElementById("themeToggleBtn");
  if (!pop || !pop.classList.contains("open")) return;
  if (pop.contains(ev.target) || (btn && btn.contains(ev.target))) return;
  closeThemeMenu();
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeThemeMenu();
    if (document.getElementById("bgCropModal")?.classList.contains("open")) {
      closeBgCropModal();
    }
  }
});

document.addEventListener("DOMContentLoaded", () => {
  applyTheme(getActiveThemeId(), { silent: true });
  _applyCustomBgDOM();
  loadCustomBackgroundInfo();
});
