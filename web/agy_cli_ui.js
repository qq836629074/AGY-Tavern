/* AGY-Tavern Direct Antigravity CLI Bridge + Zero-Dep LAN Companion & QR UI */
(function () {
  "use strict";

  /* ------------------------------------------------------------------
   * 1. Compact Zero-Dependency QR Code (Byte Mode, ECC Level L, V1-V10)
   * ------------------------------------------------------------------ */
  const QR_CAP_L = [0, 17, 32, 53, 78, 106, 134, 154, 192, 230, 271];
  const QR_TOTAL_CW = [0, 26, 44, 70, 100, 134, 172, 196, 242, 292, 346];
  const QR_EC_PER_BLK = [0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18];
  const QR_BLOCKS_L = [0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4]; // [v] = total blocks (all equal or G1/G2)
  const QR_ALIGN = [
    [], [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34],
    [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50],
  ];
  // Precomputed 15-bit format info for ECC-L (01) + Mask 0..7
  const QR_FORMAT_L = [
    0x77c4, 0x72f3, 0x7daa, 0x789d, 0x662f, 0x6318, 0x6c41, 0x6976,
  ];
  // Version info 18-bit for V7..V10
  const QR_VER_INFO = {
    7: 0x07c94, 8: 0x085bc, 9: 0x09a99, 10: 0x0a4d3,
  };

  const GF_EXP = new Uint8Array(512);
  const GF_LOG = new Uint8Array(256);
  (function initGf() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
  })();

  function gfMul(a, b) {
    if (!a || !b) return 0;
    return GF_EXP[GF_LOG[a] + GF_LOG[b]];
  }

  function rsGenerator(ecCount) {
    let poly = [1];
    for (let i = 0; i < ecCount; i++) {
      const next = new Array(poly.length + 1).fill(0);
      const factor = GF_EXP[i];
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsEncode(data, ecCount) {
    const gen = rsGenerator(ecCount);
    const buf = data.slice();
    for (let i = 0; i < ecCount; i++) buf.push(0);
    for (let i = 0; i < data.length; i++) {
      const coef = buf[i];
      if (coef !== 0) {
        for (let j = 1; j < gen.length; j++) {
          buf[i + j] ^= gfMul(gen[j], coef);
        }
      }
    }
    return buf.slice(data.length);
  }

  function encodeQrMatrix(text) {
    const bytes = Array.from(new TextEncoder().encode(String(text || "")));
    let ver = 1;
    while (ver <= 10 && bytes.length > QR_CAP_L[ver]) ver++;
    if (ver > 10) return null;

    const totalCw = QR_TOTAL_CW[ver];
    const ecPerBlk = QR_EC_PER_BLK[ver];
    const numBlocks = QR_BLOCKS_L[ver];
    const dataCwTotal = totalCw - ecPerBlk * numBlocks;

    // Build bitstream: mode 0100 (byte) + char count (8 bits for V1-V9, 16 bits for V10)
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1);
    };
    pushBits(0x4, 4);
    pushBits(bytes.length, ver >= 10 ? 16 : 8);
    for (const b of bytes) pushBits(b, 8);
    const maxBits = dataCwTotal * 8;
    const term = Math.min(4, maxBits - bits.length);
    for (let i = 0; i < term; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);
    const dataCw = [];
    for (let i = 0; i < bits.length; i += 8) {
      let v = 0;
      for (let j = 0; j < 8; j++) v = (v << 1) | bits[i + j];
      dataCw.push(v);
    }
    const padBytes = [0xec, 0x11];
    let pIdx = 0;
    while (dataCw.length < dataCwTotal) {
      dataCw.push(padBytes[pIdx % 2]);
      pIdx++;
    }

    // Split into blocks (Group 1 short blocks + Group 2 long blocks)
    const shortLen = Math.floor(dataCwTotal / numBlocks);
    const numLong = dataCwTotal % numBlocks;
    const numShort = numBlocks - numLong;
    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;
    for (let b = 0; b < numBlocks; b++) {
      const len = shortLen + (b >= numShort ? 1 : 0);
      const blk = dataCw.slice(offset, offset + len);
      offset += len;
      dataBlocks.push(blk);
      ecBlocks.push(rsEncode(blk, ecPerBlk));
    }

    // Interleave data + EC codewords
    const finalCw = [];
    const maxDataLen = shortLen + (numLong > 0 ? 1 : 0);
    for (let i = 0; i < maxDataLen; i++) {
      for (let b = 0; b < numBlocks; b++) {
        if (i < dataBlocks[b].length) finalCw.push(dataBlocks[b][i]);
      }
    }
    for (let i = 0; i < ecPerBlk; i++) {
      for (let b = 0; b < numBlocks; b++) finalCw.push(ecBlocks[b][i]);
    }

    const size = ver * 4 + 17;
    const mod = Array.from({ length: size }, () => new Int8Array(size)); // 0=white, 1=black
    const isFunc = Array.from({ length: size }, () => new Uint8Array(size));
    const setFunc = (r, c, v) => {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        mod[r][c] = v ? 1 : 0;
        isFunc[r][c] = 1;
      }
    };

    // Finder patterns + separators
    const drawFinder = (r0, c0) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = r0 + dr;
          const c = c0 + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const core = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          setFunc(r, c, inBox && (border || core));
        }
      }
    };
    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    const centers = QR_ALIGN[ver] || [];
    for (const r of centers) {
      for (const c of centers) {
        if (isFunc[r][c]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const d = Math.max(Math.abs(dr), Math.abs(dc));
            setFunc(r + dr, c + dc, d !== 1);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      if (!isFunc[6][i]) setFunc(6, i, i % 2 === 0);
      if (!isFunc[i][6]) setFunc(i, 6, i % 2 === 0);
    }

    // Reserve format info & dark module
    for (let i = 0; i < 9; i++) {
      if (i !== 6) {
        isFunc[8][i] = 1;
        isFunc[i][8] = 1;
      }
    }
    for (let i = size - 8; i < size; i++) {
      isFunc[8][i] = 1;
      isFunc[i][8] = 1;
    }
    setFunc(size - 8, 8, 1); // Dark module

    // Version info for V7+
    if (ver >= 7 && QR_VER_INFO[ver]) {
      const vi = QR_VER_INFO[ver];
      for (let i = 0; i < 18; i++) {
        const bit = (vi >> i) & 1;
        const a = Math.floor(i / 3);
        const b = size - 11 + (i % 3);
        setFunc(a, b, bit);
        setFunc(b, a, bit);
      }
    }

    // Place codewords in zigzag + apply Mask 0 ((r + c) % 2 === 0)
    const allBits = [];
    for (const cw of finalCw) {
      for (let i = 7; i >= 0; i--) allBits.push((cw >> i) & 1);
    }
    let bitIdx = 0;
    let upward = true;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < size; vert++) {
        const r = upward ? size - 1 - vert : vert;
        for (let j = 0; j < 2; j++) {
          const c = right - j;
          if (isFunc[r][c]) continue;
          let bit = bitIdx < allBits.length ? allBits[bitIdx++] : 0;
          if ((r + c) % 2 === 0) bit ^= 1; // Mask 0
          mod[r][c] = bit;
        }
      }
      upward = !upward;
    }

    // Write Format Info (ECC-L + Mask 0)
    const fmt = QR_FORMAT_L[0];
    for (let i = 0; i <= 5; i++) mod[8][i] = (fmt >> (14 - i)) & 1;
    mod[8][7] = (fmt >> 8) & 1;
    mod[8][8] = (fmt >> 7) & 1;
    mod[7][8] = (fmt >> 6) & 1;
    for (let i = 9; i < 15; i++) mod[14 - i][8] = (fmt >> (14 - i)) & 1;
    for (let i = 0; i < 8; i++) mod[8][size - 1 - i] = (fmt >> i) & 1;
    for (let i = 8; i < 15; i++) mod[size - 15 + i][8] = (fmt >> i) & 1;
    mod[size - 8][8] = 1;

    return mod;
  }

  function renderQrSvg(text, px = 196) {
    const m = encodeQrMatrix(text);
    if (!m) {
      return `<div style="padding:18px;font-size:12px;color:var(--text-muted);">链接过长，请直接复制下方网址</div>`;
    }
    const n = m.length;
    const quiet = 3;
    const vb = n + quiet * 2;
    let d = "";
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (m[r][c]) d += `M${c + quiet},${r + quiet}h1v1h-1z`;
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${px}" height="${px}" viewBox="0 0 ${vb} ${vb}" shape-rendering="crispEdges" style="display:block;border-radius:10px;background:#fff;box-shadow:0 4px 18px rgba(0,0,0,0.28);"><rect width="${vb}" height="${vb}" fill="#ffffff"/><path d="${d}" fill="#111420"/></svg>`;
  }

  window._agyQrSvg = renderQrSvg;
})();

/* ------------------------------------------------------------------
 * 2. Direct Antigravity CLI Controls & Mobile Companion LAN Modal
 * ------------------------------------------------------------------ */
(function () {
  "use strict";

  const AGY_EFFORT_OPTIONS = [
    ["", "🧠 思考:跟随模型"],
    ["none", "🧠 思考:关闭 (none)"],
    ["low", "🧠 思考:轻度 (low)"],
    ["medium", "🧠 思考:均衡 (medium)"],
    ["high", "🧠 思考:深度 (high)"],
    ["xhigh", "🧠 思考:超深 (xhigh)"],
    ["max", "🧠 思考:极限 (max)"],
  ];

  let _agyModelsCache = [];
  let _agyModelsFetching = false;
  let _companionState = null;
  let _companionSelectedIdx = 0;
  let _companionQuickPairQr = true;

  function _getData() {
    return (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  }

  function _esc(s) {
    if (typeof esc === "function") return esc(s);
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _toast(msg) {
    if (typeof toast === "function") toast(msg);
  }

  function getAgyCliInfo() {
    const d = _getData();
    return (d && d.agy_cli) ? d.agy_cli : null;
  }

  function isAgyDirectActive() {
    const d = _getData();
    if (!d) return false;
    const apiOn = Boolean(d.api_config && d.api_config.engine_mode === "api");
    if (apiOn) return false;
    return Boolean(d.agy_cli && d.agy_cli.effective_direct);
  }

  function isDirectPlayMode() {
    const d = _getData();
    if (!d) return false;
    if (d.api_config && d.api_config.engine_mode === "api") return true;
    return isAgyDirectActive();
  }

  async function ensureAgyModelsLoaded(force = false) {
    const info = getAgyCliInfo();
    if (!info || !info.ready) return _agyModelsCache;
    if (!force && Array.isArray(info.models) && info.models.length) {
      _agyModelsCache = info.models;
      return _agyModelsCache;
    }
    if (!force && _agyModelsCache.length) return _agyModelsCache;
    if (_agyModelsFetching) return _agyModelsCache;
    _agyModelsFetching = true;
    try {
      const res = await api(`/api/agy_cli/models${force ? "?refresh=1" : ""}`);
      if (res && Array.isArray(res.models) && res.models.length) {
        _agyModelsCache = res.models;
        if (typeof renderActionDock === "function") renderActionDock();
      }
    } catch (e) {
      if (force) _toast("拉取反重力模型列表失败：" + (e?.message || e));
    } finally {
      _agyModelsFetching = false;
    }
    return _agyModelsCache;
  }

  async function setAgyDirectMode(enabled) {
    if (typeof API_STREAMING !== "undefined" && API_STREAMING) {
      return _toast("请先等待当前生成完成或点击停止生成");
    }
    try {
      await api("/api/agy_cli/settings", { direct_mode: Boolean(enabled) });
      _toast(enabled
        ? "⚡ 已开启反重力直连模式：直接在网页/手机端发消息与流式演出！"
        : "📋 已切回反重力手动复制模式（保持与桌面端手动同步）");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("切换失败：" + (e?.message || e));
    }
  }

  async function setAgyCliModel(modelId) {
    try {
      await api("/api/agy_cli/settings", { model: String(modelId || ""), effort: "" });
      const found = _agyModelsCache.find(m => m.id === modelId);
      _toast(`🌌 反重力模型已切换为：${found ? found.name : (modelId || "账号默认模型")}`);
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("切换模型失败：" + (e?.message || e));
    }
  }

  async function setAgyCliEffort(effort) {
    try {
      await api("/api/agy_cli/settings", { effort: String(effort || "") });
      const lbl = (AGY_EFFORT_OPTIONS.find(x => x[0] === effort) || ["", effort])[1];
      _toast(`已切换思考深度：${lbl}`);
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("切换思考深度失败：" + (e?.message || e));
    }
  }

  async function resetAgyCliThread() {
    const d = _getData();
    const sess = d && d.active_session;
    if (!sess) return;
    try {
      await api("/api/agy_cli/thread/reset", { session_id: sess.id, branch: sess.active_branch || "main" });
      _toast("🔄 已重置当前分支的反重力直连线程（下一轮将按当前最新存档无损重建）");
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("重置线程失败：" + (e?.message || e));
    }
  }

  async function compactAgyCliThread() {
    const d = _getData();
    const sess = d && d.active_session;
    if (!sess) return;
    _toast("🧹 正在压缩当前反重力直连线程上下文，请稍候…");
    try {
      const res = await api("/api/agy_cli/thread/compact", { session_id: sess.id, branch: sess.active_branch || "main" });
      _toast("✨ " + (res?.message || "已完成线程压缩"));
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("压缩线程失败：" + (e?.message || e));
    }
  }

  function _buildModelOptionsHtml(models, curModel) {
    const list = Array.isArray(models) && models.length ? models : _agyModelsCache;
    let html = `<option value="" ${!curModel ? "selected" : ""}>🌌 账号默认模型</option>`;
    if (!list.length) {
      if (curModel) {
        html += `<option value="${_esc(curModel)}" selected>🌌 ${_esc(curModel)}</option>`;
      }
      return html;
    }
    const groups = new Map();
    for (const m of list) {
      const g = m.group || "其他模型";
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(m);
    }
    let curFound = !curModel;
    for (const [g, items] of groups.entries()) {
      html += `<optgroup label="${_esc(g)}">`;
      for (const m of items) {
        const sel = m.id === curModel ? "selected" : "";
        if (sel) curFound = true;
        html += `<option value="${_esc(m.id)}" ${sel}>${_esc(m.name || m.id)}</option>`;
      }
      html += `</optgroup>`;
    }
    if (curModel && !curFound) {
      html += `<option value="${_esc(curModel)}" selected>${_esc(curModel)}</option>`;
    }
    return html;
  }

  function renderAgyDirectDock(dock, sess) {
    const info = getAgyCliInfo() || {};
    if (info.ready && !_agyModelsCache.length) {
      if (Array.isArray(info.models) && info.models.length) {
        _agyModelsCache = info.models;
      } else {
        ensureAgyModelsLoaded(false);
      }
    }
    const streaming = Boolean(typeof API_STREAMING !== "undefined" && API_STREAMING);
    const curInp = document.getElementById("apiChatInput");
    const sameSess = curInp && curInp.getAttribute("data-draft-sid") === String(sess.id || "");
    let prevDraft = sameSess
      ? (curInp.value || "")
      : (!streaming && window._agyDraft ? window._agyDraft.load(sess.id) : "");
    if (!prevDraft && typeof API_FAILED_DRAFT !== "undefined" && API_FAILED_DRAFT) {
      prevDraft = API_FAILED_DRAFT;
      API_FAILED_DRAFT = "";
    }

    const curModel = String(info.model || "");
    const modelOpts = _buildModelOptionsHtml(info.models, curModel);

    const th = info.active_thread;
    const threadBadge = th && th.synced
      ? `<span class="tag green" title="已绑定独立 agy CLI 会话（${_esc(th.conv_id || "")}），下轮直走高缓存增量续接">🧵 直连 · ${Number(th.turns || 1)}轮</span>`
      : `<span class="tag accent" title="下一轮将自动以当前存档完整世界线（F${Number(sess.current_floor || 0)}）新建干净 CLI 线程，绝不影响桌面端其他对话">✨ 承接 F${Number(sess.current_floor || 0)}</span>`;

    const qrBarHtml = window.StNativeUI && typeof window.StNativeUI.renderQuickRepliesBarHtml === "function"
      ? window.StNativeUI.renderQuickRepliesBarHtml(streaming)
      : "";
    const guidedBarHtml = window.StNativeUI && typeof window.StNativeUI.renderGuidedBarHtml === "function"
      ? window.StNativeUI.renderGuidedBarHtml(streaming)
      : "";
    const guidedActive = window.StNativeUI && typeof window.StNativeUI.hasGuidedText === "function" && window.StNativeUI.hasGuidedText();

    const lenMode = (typeof API_LENGTH_MODE !== "undefined" && API_LENGTH_MODE) ? API_LENGTH_MODE : "";
    const lenLabel = lenMode === "short" ? "简短" : lenMode === "detailed" ? "详写" : "标准";

    dock.innerHTML = `
      <div class="api-composer agy-direct-composer">
        ${qrBarHtml}
        ${guidedBarHtml}
        <div class="api-composer-box">
          <button type="button" class="btn sm dock-collapse-btn" data-dock-toggle="1" title="收起 / 展开快捷胶囊、模型与工具栏" onclick="window.LayoutUI && window.LayoutUI.toggleDock()">▾</button>
          <textarea id="apiChatInput" data-draft-sid="${_esc(sess.id || "")}" rows="2" ${streaming ? "disabled" : ""} placeholder="🌌 反重力直连中：输入台词、动作或剧情推进（Enter 直接发送，Shift+Enter 换行）..." oninput="if(window._agyDraft)window._agyDraft.save(this.getAttribute('data-draft-sid'),this.value)" onkeydown="handleApiInputKey(event)">${_esc(prevDraft)}</textarea>
          ${streaming
            ? `<button class="btn danger" style="height:44px;padding:0 16px;flex-shrink:0;" onclick="stopApiStream()">⏹ 停止生成</button>`
            : `<button class="btn primary" style="height:44px;padding:0 18px;flex-shrink:0;" onclick="sendApiMessage()">🌌 直发</button>`}
        </div>
        <div class="api-composer-bar agy-direct-bar">
          <div class="api-bar-left agy-bar-left">
            <span class="tag green" title="${_esc(info.account || "官方 agy CLI 已登录")}">🌌 反重力直连</span>
            ${threadBadge}
            ${sess.dice_enabled ? `<span class="tag accent">🎲 掷骰:开</span>` : ""}
          </div>
          <div class="api-bar-right agy-bar-right">
            <button class="btn sm${guidedActive ? " primary" : ""}" ${streaming ? "disabled" : ""} title="本轮临时导演指令（用完即焚）" onclick="if(window.StNativeUI) window.StNativeUI.toggleGuidedBar()">🎯 临时指令</button>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="切换本轮篇幅（当前：${lenLabel}）" onclick="window.AgyCliUI.cycleLengthMode()">📏 ${lenLabel}</button>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="查看账号当前剩余额度（Gemini / Claude & GPT）" onclick="window.AgyCliUI.openUsageModal()">📊 额度</button>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="压缩当前直连线程上下文省额度" onclick="window.AgyCliUI.compactThread()">🧹 压缩</button>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="清空当前线程绑定，下一轮按当前存档重新起新线程" onclick="window.AgyCliUI.resetThread()">🔄 重开</button>
            <select class="api-model-sel agy-model-sel" ${streaming ? "disabled" : ""} title="自由切换反重力模型与思考档位（Low / Medium / High / XHigh）" onchange="window.AgyCliUI.setModel(this.value)">${modelOpts}</select>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="重新拉取最新可用模型列表" onclick="window.AgyCliUI.refreshModels()">↻</button>
            <button class="btn sm" ${streaming ? "disabled" : ""} title="切回传统手动复制指令模式" onclick="window.AgyCliUI.setDirectMode(false)">📋 手动</button>
          </div>
        </div>
      </div>
    `;
  }

  function cycleLengthMode() {
    if (typeof setApiLengthMode !== "function") return;
    const cur = (typeof API_LENGTH_MODE !== "undefined" && API_LENGTH_MODE) ? API_LENGTH_MODE : "";
    const next = cur === "" ? "detailed" : (cur === "detailed" ? "short" : "");
    setApiLengthMode(next);
  }

  /* ---- Usage Modal ---- */
  function _ensureModal(id, title, subtitle) {
    let el = document.getElementById(id);
    if (el) return el;
    el = document.createElement("div");
    el.id = id;
    el.className = "av-modal";
    el.onclick = (e) => { if (e.target === el) el.classList.remove("open"); };
    el.innerHTML = `
      <div class="av-modal-card" style="max-width:560px;">
        <div class="av-modal-head">
          <div>
            <h3>${title}</h3>
            <div class="meta-text" style="font-size:12px;">${subtitle}</div>
          </div>
          <button class="btn" type="button" onclick="document.getElementById('${id}').classList.remove('open')">✕</button>
        </div>
        <div id="${id}Body" style="max-height:66vh;overflow:auto;"></div>
      </div>
    `;
    document.body.appendChild(el);
    return el;
  }

  function _fmtResetTime(iso) {
    if (!iso) return "—";
    try {
      const dt = new Date(iso);
      if (isNaN(dt.getTime())) return iso;
      const diffMs = dt.getTime() - Date.now();
      const pad = n => String(n).padStart(2, "0");
      const localStr = `${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
      if (diffMs <= 0) return `${localStr} (即将重置)`;
      const mins = Math.round(diffMs / 60000);
      const h = Math.floor(mins / 60);
      const m = mins % 60;
      const rel = h >= 24 ? `${Math.floor(h / 24)}天${h % 24}h后` : (h > 0 ? `${h}h${m}m后` : `${m}分钟后`);
      return `${localStr}（约 ${rel}）`;
    } catch {
      return iso;
    }
  }

  async function openUsageModal() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    const modal = _ensureModal("agyUsageModal", "📊 反重力账号实时额度", "来自官方 agy usage · 与当前登录的 Google 账号同步");
    const body = document.getElementById("agyUsageModalBody");
    body.innerHTML = `<div style="padding:20px;text-align:center;color:var(--text-muted);">⏳ 正在查询官方额度…</div>`;
    modal.classList.add("open");
    try {
      const res = await api("/api/agy_cli/usage");
      const items = Array.isArray(res?.items) ? res.items : [];
      if (!items.length) {
        body.innerHTML = `<pre style="white-space:pre-wrap;font-size:12px;padding:10px;background:var(--bg-card);border-radius:10px;">${_esc(res?.raw || "未获取到额度明细")}</pre>`;
        return;
      }
      body.innerHTML = `
        <div style="display:flex;flex-direction:column;gap:10px;">
          ${items.map(it => {
            const pct = it.remaining_pct != null ? Math.max(0, Math.min(100, Number(it.remaining_pct))) : 0;
            const barColor = pct >= 50 ? "#5ad29d" : (pct >= 20 ? "#eab96d" : "#ff6b7a");
            return `
              <div style="padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--bg-card);">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
                  <div>
                    <strong style="font-size:13px;">${_esc(it.group)}</strong>
                    <span style="font-size:11.5px;color:var(--text-muted);margin-left:6px;">${_esc(it.metric)}</span>
                  </div>
                  <strong style="font-size:14px;color:${barColor};">${_esc(it.remaining_text)}</strong>
                </div>
                <div style="height:8px;border-radius:99px;background:rgba(255,255,255,0.08);overflow:hidden;">
                  <div style="height:100%;width:${pct}%;background:${barColor};border-radius:99px;transition:width .3s;"></div>
                </div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:5px;">重置时间：${_esc(_fmtResetTime(it.reset_at))}</div>
              </div>
            `;
          }).join("")}
          <div style="display:flex;justify-content:space-between;align-items:center;font-size:11.5px;color:var(--text-muted);margin-top:2px;">
            <span>更新于 ${_esc(res.fetched_at || "")}</span>
            <button class="btn sm" type="button" onclick="window.AgyCliUI.openUsageModal()">🔄 刷新额度</button>
          </div>
        </div>
      `;
    } catch (e) {
      body.innerHTML = `<div style="padding:14px;color:var(--red);font-size:13px;">查询失败：${_esc(e?.message || e)}</div>`;
    }
  }

  /* ---- Mobile Companion LAN Pairing & Android Remote Host Modal ---- */
  function _isAndroidApp() {
    return Boolean(window.AgyAndroid && typeof window.AgyAndroid.setRemoteHostUrl === "function");
  }

  async function openCompanionModal() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    const modal = _ensureModal(
      "companionLanModal",
      "📱 手机伴侣联机（局域网 / Tailscale）",
      "把电脑端反重力直连与全部存档无线投屏到手机游玩 · 默认关闭，带 6 位 PIN 保护"
    );
    const body = document.getElementById("companionLanModalBody");
    body.innerHTML = `<div style="padding:18px;text-align:center;color:var(--text-muted);">⏳ 正在读取联机状态…</div>`;
    modal.classList.add("open");
    await refreshCompanionModal();
  }

  async function refreshCompanionModal() {
    const body = document.getElementById("companionLanModalBody");
    if (!body) return;
    try {
      const res = await api("/api/companion/status");
      _companionState = res?.companion || {};
      _renderCompanionModalBody(body, _companionState);
    } catch (e) {
      body.innerHTML = `<div style="padding:14px;color:var(--red);">读取状态失败：${_esc(e?.message || e)}</div>`;
    }
  }

  function _renderCompanionModalBody(body, st) {
    const isAndroid = _isAndroidApp();
    let androidHtml = "";
    if (isAndroid) {
      let curRemote = "";
      try { curRemote = String(window.AgyAndroid.getRemoteHostUrl() || ""); } catch {}
      androidHtml = `
        <div style="padding:12px;border-radius:12px;border:1px solid rgba(155,135,245,0.45);background:rgba(155,135,245,0.08);margin-bottom:12px;">
          <div style="font-weight:700;font-size:13.5px;margin-bottom:6px;">📲 安卓 App 远程连电脑（直连家里 PC 反重力）</div>
          <div style="font-size:12px;color:var(--text-muted);line-height:1.55;margin-bottom:8px;">
            当前运行在：<strong>${curRemote ? `远程电脑 (${_esc(curRemote)})` : "手机本地独立引擎 (127.0.0.1)"}</strong><br/>
            填入电脑端「手机伴侣联机」显示的局域网或 Tailscale 地址（例如 <code>http://192.168.1.8:8766</code>），即可在 App 内享受原生横屏沉浸与电脑端反重力！
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <input id="androidRemoteUrlInput" type="url" style="flex:1;min-width:190px;" placeholder="http://192.168.x.x:8766" value="${_esc(curRemote)}" />
            <button class="btn sm primary" type="button" onclick="window.AgyCliUI.applyAndroidRemoteHost()">🚀 连接电脑</button>
            ${curRemote ? `<button class="btn sm" type="button" onclick="window.AgyCliUI.switchAndroidLocal()">📱 切回本机</button>` : ""}
          </div>
        </div>
      `;
    }

    const isLocal = Boolean(st.is_local_client);
    const enabled = Boolean(st.enabled);

    if (!isLocal) {
      body.innerHTML = `
        ${androidHtml}
        <div style="padding:12px;border-radius:12px;border:1px solid rgba(90,210,157,0.4);background:rgba(90,210,157,0.08);">
          <div style="font-weight:700;font-size:13.5px;margin-bottom:4px;">🟢 已作为伴侣设备连入电脑端 AGY-Tavern</div>
          <div style="font-size:12px;color:var(--text-muted);line-height:1.6;">
            当前正在远程操控电脑端酒馆（端口 ${_esc(st.port || "")}），所有剧情进度与存档实时保存在电脑端。<br/>
            为保护宿主机安全，开启/关闭局域网监听与重置 PIN 仅限电脑本机操作。
          </div>
          <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn sm danger" type="button" onclick="window.AgyCliUI.logoutCompanion()">🔒 退出当前设备授权</button>
          </div>
        </div>
      `;
      return;
    }

    const urls = Array.isArray(st.urls) ? st.urls : [];
    if (_companionSelectedIdx >= urls.length) _companionSelectedIdx = 0;
    const chosen = urls[_companionSelectedIdx] || { url: st.primary_url || "", pair_url: st.primary_pair_url || "", label: "" };
    const qrTarget = _companionQuickPairQr ? (chosen.pair_url || chosen.url) : chosen.url;
    const qrSvg = (enabled && qrTarget && typeof window._agyQrSvg === "function") ? window._agyQrSvg(qrTarget, 192) : "";

    body.innerHTML = `
      ${androidHtml}
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;padding:12px;border-radius:12px;border:1px solid ${enabled ? "rgba(90,210,157,0.48)" : "var(--border)"};background:${enabled ? "rgba(90,210,157,0.08)" : "var(--bg-card)"};margin-bottom:12px;">
        <div>
          <div style="font-weight:700;font-size:14px;">${enabled ? `🟢 手机伴侣服务运行中（端口 ${st.port}）` : "⚪ 手机伴侣服务已关闭（仅本机 127.0.0.1 可访）"}</div>
          <div style="font-size:12px;color:var(--text-muted);margin-top:3px;">
            ${enabled
              ? "手机连同一 Wi-Fi（或 Tailscale 异地组网）扫码即可游玩电脑端反重力直连与全部存档；电脑本机依旧免密。"
              : "开启后会在独立伴侣端口监听 0.0.0.0，电脑端当前页面不会断开，关闭即立刻释放端口。"}
          </div>
        </div>
        ${st.bound_by_main
          ? `<span class="tag green">--lan 启动</span>`
          : (enabled
              ? `<button class="btn sm danger" type="button" onclick="window.AgyCliUI.toggleCompanion(false)">⏹ 关闭联机</button>`
              : `<button class="btn sm primary" type="button" onclick="window.AgyCliUI.toggleCompanion(true)">🚀 一键开启</button>`)}
      </div>

      ${enabled ? `
        <div style="display:grid;grid-template-columns:204px 1fr;gap:14px;align-items:start;" class="companion-qr-grid">
          <div style="display:flex;flex-direction:column;align-items:center;gap:8px;">
            ${qrSvg}
            <label style="display:flex;align-items:center;gap:5px;font-size:11.5px;color:var(--text-muted);cursor:pointer;">
              <input type="checkbox" ${_companionQuickPairQr ? "checked" : ""} onchange="window.AgyCliUI.setQuickPairQr(this.checked)" />
              扫码免输 PIN 一键直进（5分钟有效）
            </label>
          </div>
          <div style="display:flex;flex-direction:column;gap:10px;min-width:0;">
            <div>
              <div style="font-size:12px;color:var(--text-muted);margin-bottom:4px;">选择网卡 / 异地组网地址：</div>
              <select style="width:100%;padding:6px 8px;font-size:12.5px;" onchange="window.AgyCliUI.selectCompanionUrl(this.value)">
                ${urls.map((u, idx) => `<option value="${idx}" ${idx === _companionSelectedIdx ? "selected" : ""}>${_esc(u.label)} · ${_esc(u.url)}</option>`).join("")}
              </select>
            </div>
            <div style="padding:10px 12px;border-radius:10px;background:var(--bg-card);border:1px solid var(--border);">
              <div style="font-size:11.5px;color:var(--text-muted);">6 位安全口令（手输网址时使用）：</div>
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:4px;">
                <code style="font-size:22px;letter-spacing:5px;font-weight:800;color:var(--accent);">${_esc(st.pin || "------")}</code>
                <button class="btn sm" type="button" onclick="window.AgyCliUI.rotateCompanionPin()">🔄 换 PIN</button>
              </div>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="btn sm primary" type="button" onclick="window.AgyCliUI.copyCompanionUrl(false)">📋 复制网址</button>
              <button class="btn sm" type="button" onclick="window.AgyCliUI.copyCompanionUrl(true)">🔗 复制免输 PIN 链接</button>
            </div>
            <div style="font-size:11.5px;color:var(--text-muted);line-height:1.55;">
              💡 若手机打不开：① 确认与电脑在同一 Wi-Fi；② Windows 弹窗请点「允许专用网络访问」；③ 若开着代理/加速器请把局域网网段加入直连。
            </div>
            <label style="display:flex;align-items:flex-start;gap:7px;padding:8px 10px;border-radius:10px;background:var(--bg-card);border:1px solid var(--border);font-size:11.5px;color:var(--text-muted);cursor:pointer;line-height:1.5;">
              <input type="checkbox" ${Boolean((_getData() && _getData().agy_cli && _getData().agy_cli.allow_lan_cli)) ? "checked" : ""} onchange="window.AgyCliUI.setAllowLanCli(this.checked)" style="margin-top:2px;" />
              <span><strong style="color:var(--text);">允许局域网手机调用本机反重力 CLI</strong>（仅建议在自家安全 Wi-Fi / 个人 Tailscale 组网下开启；默认关闭以保护宿主机）</span>
            </label>
          </div>
        </div>
      ` : ""}
    `;
  }

  async function toggleCompanion(enabled) {
    try {
      const res = await api("/api/companion/toggle", { enabled: Boolean(enabled) });
      _companionState = res?.companion || {};
      _toast(enabled ? `📱 手机伴侣已开启（端口 ${_companionState.port}）` : "⚪ 已关闭手机伴侣局域网服务");
      const body = document.getElementById("companionLanModalBody");
      if (body) _renderCompanionModalBody(body, _companionState);
      syncCompanionSidebarBadge(_companionState);
      if (typeof refresh === "function") await refresh(true);
    } catch (e) {
      _toast("切换手机伴侣失败：" + (e?.message || e));
    }
  }

  async function rotateCompanionPin() {
    try {
      const res = await api("/api/companion/rotate_pin", {});
      _companionState = res?.companion || {};
      _toast("🔄 已刷新 6 位安全 PIN，旧设备需重新验证");
      const body = document.getElementById("companionLanModalBody");
      if (body) _renderCompanionModalBody(body, _companionState);
    } catch (e) {
      _toast("刷新 PIN 失败：" + (e?.message || e));
    }
  }

  function selectCompanionUrl(idx) {
    _companionSelectedIdx = Number(idx) || 0;
    const body = document.getElementById("companionLanModalBody");
    if (body && _companionState) _renderCompanionModalBody(body, _companionState);
  }

  function setQuickPairQr(val) {
    _companionQuickPairQr = Boolean(val);
    const body = document.getElementById("companionLanModalBody");
    if (body && _companionState) _renderCompanionModalBody(body, _companionState);
  }

  async function copyCompanionUrl(withPair) {
    const urls = Array.isArray(_companionState?.urls) ? _companionState.urls : [];
    const chosen = urls[_companionSelectedIdx] || {};
    const txt = withPair ? (chosen.pair_url || chosen.url) : chosen.url;
    if (!txt) return;
    if (typeof _copyText === "function") await _copyText(txt);
    else if (navigator.clipboard) await navigator.clipboard.writeText(txt);
    _toast(withPair ? "🔗 已复制扫码免输 PIN 链接！" : "📋 已复制手机访问网址！");
  }

  async function setAllowLanCli(enabled) {
    try {
      const res = await api("/api/agy_cli/settings", { allow_lan_cli: Boolean(enabled) });
      if (res && res.agy_cli && _getData()) {
        _getData().agy_cli = res.agy_cli;
      }
      _toast(enabled ? "✅ 已允许局域网手机端调用本机反重力 CLI" : "🔒 已关闭局域网手机端调用本机反重力 CLI");
    } catch (e) {
      _toast("保存局域网 CLI 权限失败：" + (e?.message || e));
      const body = document.getElementById("companionLanModalBody");
      if (body && _companionState) _renderCompanionModalBody(body, _companionState);
    }
  }

  async function logoutCompanion() {
    try {
      await api("/api/lan/logout", {});
      location.reload();
    } catch {
      location.reload();
    }
  }

  function applyAndroidRemoteHost() {
    if (!_isAndroidApp()) return;
    const raw = (document.getElementById("androidRemoteUrlInput")?.value || "").trim();
    if (!raw || !/^https?:\/\/.+/i.test(raw)) {
      return _toast("请输入以 http:// 开头的电脑端局域网或 Tailscale 地址");
    }
    const ok = window.AgyAndroid.setRemoteHostUrl(raw);
    if (!ok) _toast("地址不合法，仅允许局域网私有 IP 或 Tailscale (100.x) 地址");
  }

  function switchAndroidLocal() {
    if (!_isAndroidApp()) return;
    window.AgyAndroid.switchToLocalMode();
  }

  function syncCompanionSidebarBadge(st) {
    const btn = document.getElementById("companionEntryBtn");
    if (!btn) return;
    const comp = st || (_getData() && _getData().companion) || {};
    const on = Boolean(comp.enabled);
    if (_isAndroidApp()) {
      let curRemote = "";
      try { curRemote = String(window.AgyAndroid.getRemoteHostUrl() || ""); } catch {}
      btn.innerHTML = curRemote ? `📱 远程电脑 <span class="tag green" style="margin-left:auto;font-size:10px;">已连PC</span>` : `📱 手机伴侣 / 连电脑`;
      return;
    }
    btn.innerHTML = on
      ? `📱 手机伴侣联机 <span class="tag green" style="margin-left:auto;font-size:10px;">● ${comp.port || "开"}</span>`
      : `📱 手机伴侣联机`;
  }

  window.isAgyDirectActive = isAgyDirectActive;
  window.isDirectPlayMode = isDirectPlayMode;
  window.renderAgyDirectDock = renderAgyDirectDock;
  window.AgyCliUI = {
    isActive: isAgyDirectActive,
    isDirectPlayMode,
    renderDock: renderAgyDirectDock,
    setDirectMode: setAgyDirectMode,
    setModel: setAgyCliModel,
    setEffort: setAgyCliEffort,
    refreshModels: () => ensureAgyModelsLoaded(true),
    resetThread: resetAgyCliThread,
    compactThread: compactAgyCliThread,
    cycleLengthMode,
    openUsageModal,
    openCompanionModal,
    toggleCompanion,
    rotateCompanionPin,
    selectCompanionUrl,
    setQuickPairQr,
    copyCompanionUrl,
    setAllowLanCli,
    logoutCompanion,
    applyAndroidRemoteHost,
    switchAndroidLocal,
    syncCompanionSidebarBadge,
  };
})();
