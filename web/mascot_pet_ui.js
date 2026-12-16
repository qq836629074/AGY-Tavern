/* AGY-Tavern Chibi Desktop Pet & Copilot Mascot (dsh-whale-widget inspired, zero deps)
 * Pure transparent cutout Q-chibi, comic thought bubble, never disappears on click,
 * rapid-poke squish + dual-expression swap + WebAudio cute SFX + full local customization.
 */
(function () {
  "use strict";

  var CFG_KEY = "agy_mascot_pet_cfg_v2";
  var IDB_NAME = "agy_mascot_assets_v1";
  var IDB_STORE = "assets";

  var DEFAULT_POKE_LINES = [
    "摸摸猫猫~ ✨",
    "呜哇！别戳肥嘟嘟脸蛋啦 >_<",
    "呼噜呼噜……再摸两下也行~",
    "呆毛要被戳歪啦！！",
    "喵呜~ 双击我就能呼出 AI 管家哦",
    "哼唧，再狂点本喵要炸毛哈气啦！💢",
    "今天的剧情也交给本喵罩着吧~ ✨"
  ];

  var DEFAULT_CFG = {
    charId: "builtin_gemini",
    sizeLevel: 10,          // 5..18 -> 50%..180% of 112px
    soundEnabled: true,
    soundPreset: "boji",    // boji | bell | meow | custom
    soundVolume: 0.65,
    customSoundId: "",
    bubbleEnabled: true,
    pokeBubble: true,
    bubbleMode: "poke",     // poke | dashboard
    bubbleSec: 2.8,
    pokeOrder: "seq",       // seq | random
    pokeLines: DEFAULT_POKE_LINES.slice(),
    avoidScrollbar: false,
    scrollbarPx: 17,
    snapEdge: true,
    flipped: false,
    hideMenuBtn: false,
    showOnMobile: false,
    hideOnDesktop: false,
    pos: null               // { left, top } or null (bottom-right)
  };

  var BUILTIN_CHAR = {
    id: "builtin_gemini",
    name: "Gemini 娘（肥嘟嘟版）",
    idleUrl: "/gemini_copilot.png?v=2",
    pokeUrl: "/gemini_copilot_poke.png?v=2",
    builtin: true
  };

  var S = {
    cfg: loadCfg(),
    customChars: [],   // [{ id, name, idleUrl, pokeUrl }]
    customSounds: [],  // [{ id, name, dataUrl }]
    visible: false,
    busy: false,
    drawerOpen: false,
    settingsOpen: false,
    settingsSub: "main", // main | sound | bubble | assets | import
    combo: 0,
    comboTimer: null,
    pokeTimer: null,
    bounceTimer: null,
    bubbleTimer: null,
    lineIdx: 0,
    audioCtx: null,
    customAudio: null,
    customAudioSrc: "",
    bound: false
  };

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function loadCfg() {
    try {
      var raw = localStorage.getItem(CFG_KEY);
      if (!raw) return Object.assign({}, DEFAULT_CFG, { pokeLines: DEFAULT_POKE_LINES.slice() });
      var parsed = JSON.parse(raw);
      var merged = Object.assign({}, DEFAULT_CFG, parsed || {});
      if (!Array.isArray(merged.pokeLines) || !merged.pokeLines.length) {
        merged.pokeLines = DEFAULT_POKE_LINES.slice();
      }
      if (merged.pos && (!Number.isFinite(Number(merged.pos.left)) || !Number.isFinite(Number(merged.pos.top)))) {
        merged.pos = null;
      }
      return merged;
    } catch (_) {
      return Object.assign({}, DEFAULT_CFG, { pokeLines: DEFAULT_POKE_LINES.slice() });
    }
  }

  function saveCfg() {
    try { localStorage.setItem(CFG_KEY, JSON.stringify(S.cfg)); } catch (_) {}
  }

  /* ---- IndexedDB persistence for user-imported character images & audio ---- */
  function _openIdb() {
    return new Promise(function (resolve, reject) {
      if (!window.indexedDB) return reject(new Error("no idb"));
      var req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = function () {
        var db = req.result;
        if (!db.objectStoreNames.contains(IDB_STORE)) {
          db.createObjectStore(IDB_STORE, { keyPath: "id" });
        }
      };
      req.onsuccess = function () { resolve(req.result); };
      req.onerror = function () { reject(req.error); };
    });
  }

  async function _idbGetAll() {
    try {
      var db = await _openIdb();
      return await new Promise(function (resolve) {
        var tx = db.transaction(IDB_STORE, "readonly");
        var req = tx.objectStore(IDB_STORE).getAll();
        req.onsuccess = function () { resolve(Array.isArray(req.result) ? req.result : []); };
        req.onerror = function () { resolve([]); };
      });
    } catch (_) { return []; }
  }

  async function _idbPut(rec) {
    var db = await _openIdb();
    return await new Promise(function (resolve, reject) {
      var tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(rec);
      tx.oncomplete = function () { resolve(true); };
      tx.onerror = function () { reject(tx.error); };
    });
  }

  async function _idbDelete(id) {
    try {
      var db = await _openIdb();
      await new Promise(function (resolve) {
        var tx = db.transaction(IDB_STORE, "readwrite");
        tx.objectStore(IDB_STORE).delete(id);
        tx.oncomplete = function () { resolve(true); };
        tx.onerror = function () { resolve(false); };
      });
    } catch (_) {}
  }

  async function _loadCustomAssets() {
    var all = await _idbGetAll();
    S.customChars = all.filter(function (x) { return x && x.kind === "char"; });
    S.customSounds = all.filter(function (x) { return x && x.kind === "sound"; });
    _applyAppearance();
    if (S.settingsOpen) _renderSettings();
  }

  function _getActiveChar() {
    var hit = S.customChars.find(function (c) { return c.id === S.cfg.charId; });
    return hit || BUILTIN_CHAR;
  }

  /* ---- Cute WebAudio SFX Synthesizer + Custom Audio Playback ---- */
  function _playCuteSfx(comboCount) {
    if (!S.cfg.soundEnabled) return;
    var vol = Math.max(0.05, Math.min(1, Number(S.cfg.soundVolume || 0.65)));
    if (S.cfg.soundPreset === "custom" && S.cfg.customSoundId) {
      var snd = S.customSounds.find(function (x) { return x.id === S.cfg.customSoundId; });
      if (snd && snd.dataUrl) {
        try {
          if (!S.customAudio) S.customAudio = new Audio();
          if (S.customAudioSrc !== snd.dataUrl) {
            S.customAudio.src = snd.dataUrl;
            S.customAudioSrc = snd.dataUrl;
          }
          S.customAudio.pause();
          try { S.customAudio.currentTime = 0; } catch (_) {}
          S.customAudio.volume = vol;
          S.customAudio.play().catch(function () {});
          return;
        } catch (_) {}
      }
    }
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!S.audioCtx) S.audioCtx = new AC();
      var ctx = S.audioCtx;
      if (ctx.state === "suspended") ctx.resume();
      var now = ctx.currentTime;
      var pitchBoost = Math.min(1.45, 1 + (Math.min(comboCount, 12) - 1) * 0.035);
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);

      if (S.cfg.soundPreset === "bell") {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(880 * pitchBoost, now);
        osc.frequency.exponentialRampToValueAtTime(1320 * pitchBoost, now + 0.08);
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime(vol * 0.24, now + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
        osc.start(now);
        osc.stop(now + 0.24);
      } else if (S.cfg.soundPreset === "meow") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(640 * pitchBoost, now);
        osc.frequency.exponentialRampToValueAtTime(980 * pitchBoost, now + 0.06);
        osc.frequency.exponentialRampToValueAtTime(520 * pitchBoost, now + 0.17);
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime(vol * 0.26, now + 0.018);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.19);
        osc.start(now);
        osc.stop(now + 0.2);
      } else {
        // Default "boji" soft mochi squish pop!
        osc.type = "sine";
        osc.frequency.setValueAtTime(340 * pitchBoost, now);
        osc.frequency.exponentialRampToValueAtTime(760 * pitchBoost, now + 0.065);
        osc.frequency.exponentialRampToValueAtTime(510 * pitchBoost, now + 0.12);
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime(vol * 0.28, now + 0.01);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
        osc.start(now);
        osc.stop(now + 0.15);
      }
    } catch (_) {}
  }

  /* ---- Comic Thought Bubble & Real-time Tavern Dashboard ---- */
  function _buildDashboardHtml() {
    var d = (typeof DATA !== "undefined" && DATA) ? DATA : (window.DATA || {});
    var sess = d.active_session || null;
    var agyOn = typeof isCopilotAgyDirect === "function" && isCopilotAgyDirect();
    var modeLabel = agyOn ? "🌌 反重力直连" : "⚡ API 剧场";
    var usage = sess && sess.last_usage;
    var mainVal = "摸摸猫猫~";
    var subTxt = sess ? ("第 " + (sess.current_floor || 0) + " 楼 · 双击唤出管家") : "双击呼出 AI 管家";
    if (usage && Number(usage.prompt_tokens) > 0) {
      var rate = Math.round((Number(usage.cached_tokens || 0) / Number(usage.prompt_tokens)) * 100);
      mainVal = "缓存 " + rate + "%";
      var savedK = (Number(usage.cached_tokens || 0) / 1000).toFixed(1);
      subTxt = "本轮省流 " + savedK + "k · 第 " + (sess.current_floor || 0) + " 楼";
    } else if (sess) {
      mainVal = "第 " + (sess.current_floor || 0) + " 楼";
      subTxt = _esc(sess.character_name || "待机中") + " · 双击开管家";
    }
    return '<span class="mt-sub">' + _esc(modeLabel) + '</span>' +
      '<span class="mt-big">' + _esc(mainVal) + '</span>' +
      '<span class="mt-sub">' + subTxt + '</span>';
  }

  function showBubble(contentHtmlOrText, durationMs, isHtml) {
    if (!S.cfg.bubbleEnabled && !S.busy) return;
    var box = document.getElementById("mascotBubble");
    var body = document.getElementById("mascotBubbleBody");
    if (!box || !body) return;
    if (isHtml) body.innerHTML = contentHtmlOrText;
    else body.textContent = String(contentHtmlOrText || "");
    box.classList.add("open");
    clearTimeout(S.bubbleTimer);
    if (durationMs > 0) {
      S.bubbleTimer = setTimeout(function () {
        if (!S.busy) box.classList.remove("open");
      }, durationMs);
    }
  }

  function _pickPokeText(combo) {
    if (combo >= 12) return "哈气！！本喵要咬你手指啦！(╬ Ò ‸ Ó)💢";
    if (combo >= 8) return "呜呜呜脸蛋要被戳成麻薯饼啦 >_< ×" + combo;
    if (combo === 5) return "嘿嘿…连戳 5 下，这么喜欢本喵嘛~ 💕";
    var lines = (S.cfg.pokeLines || []).filter(function (x) { return String(x || "").trim(); });
    if (!lines.length) lines = DEFAULT_POKE_LINES;
    if (S.cfg.pokeOrder === "random") {
      return lines[Math.floor(Math.random() * lines.length)];
    }
    var txt = lines[S.lineIdx % lines.length];
    S.lineIdx++;
    return txt;
  }

  function _setImgFrame(poked) {
    var img = document.getElementById("mascotImg");
    if (!img) return;
    var ch = _getActiveChar();
    var target = (poked && ch.pokeUrl) ? ch.pokeUrl : ch.idleUrl;
    if (img.getAttribute("data-src-cur") !== target) {
      img.setAttribute("data-src-cur", target);
      img.src = target;
    }
  }

  function _triggerPokeReaction() {
    var root = document.getElementById("copilotFab");
    if (!root) return;
    S.combo++;
    clearTimeout(S.comboTimer);
    S.comboTimer = setTimeout(function () { S.combo = 0; }, 1600);

    _playCuteSfx(S.combo);
    _setImgFrame(true);
    root.classList.remove("bounce");
    root.classList.add("poked");
    clearTimeout(S.pokeTimer);
    clearTimeout(S.bounceTimer);
    S.pokeTimer = setTimeout(function () {
      root.classList.remove("poked");
      root.classList.add("bounce");
      S.bounceTimer = setTimeout(function () {
        root.classList.remove("bounce");
        _setImgFrame(false);
      }, 360);
    }, 140);

    if (S.cfg.bubbleEnabled && S.cfg.pokeBubble) {
      var ms = Math.max(1000, Math.round(Number(S.cfg.bubbleSec || 2.8) * 1000));
      if (S.cfg.bubbleMode === "dashboard" && S.combo === 1) {
        showBubble(_buildDashboardHtml(), ms + 900, true);
      } else {
        showBubble(_pickPokeText(S.combo), ms, false);
      }
    }
  }

  /* ---- Positioning, Edge Snap, Scrollbar Avoidance & Appearance ---- */
  function _getRightMargin() {
    var base = S.cfg.avoidScrollbar ? Math.max(0, Math.min(48, Number(S.cfg.scrollbarPx || 17))) : 0;
    return base + 8;
  }

  function _updateBubbleOrientation(root) {
    if (!root) return;
    var rect = root.getBoundingClientRect();
    root.classList.toggle("bubble-right", rect.left < window.innerWidth * 0.32);
    root.classList.toggle("bubble-below", rect.top < 110);
  }

  function _isMobileViewport() {
    return window.innerWidth <= 768;
  }

  function _getBottomDodgeReserve(fabLeft, px) {
    var dock = document.getElementById("actionDock");
    if (!dock) return 0;
    var cs = window.getComputedStyle ? window.getComputedStyle(dock) : null;
    if (cs && cs.display === "none") return 0;
    var rect = dock.getBoundingClientRect();
    if (!rect || rect.height < 12 || rect.width < 12) return 0;
    // Only dodge when mascot's default horizontal footprint actually overlaps #actionDock
    if (fabLeft < rect.right + 8 && (fabLeft + px) > rect.left - 8) {
      return Math.ceil(rect.height) + 10;
    }
    return 0;
  }

  function _syncToggleEntryBtns() {
    var mob = _isMobileViewport();
    var shown = S.visible && (mob ? Boolean(S.cfg.showOnMobile) : !Boolean(S.cfg.hideOnDesktop));
    var sbBtn = document.getElementById("mascotToggleSidebarBtn");
    if (sbBtn) {
      sbBtn.style.display = S.visible ? "flex" : "none";
      sbBtn.textContent = shown ? "🐱 隐藏萌宠" : "🐱 召唤萌宠";
    }
    var cpBtn = document.getElementById("copilotMascotToggleBtn");
    if (cpBtn) {
      cpBtn.classList.toggle("primary", shown);
      cpBtn.title = shown ? "隐藏浮动萌宠" : "召唤浮动萌宠";
    }
  }

  function _applyAppearance() {
    var root = document.getElementById("copilotFab");
    if (!root) return;
    var mob = _isMobileViewport();
    var lv = Math.max(5, Math.min(18, Number(S.cfg.sizeLevel || 10)));
    var px = Math.round(lv * 11.2);
    if (mob) px = Math.min(px, 84);
    root.style.setProperty("--mascot-size", px + "px");
    root.classList.toggle("flipped", Boolean(S.cfg.flipped));
    root.classList.toggle("menu-hidden", Boolean(S.cfg.hideMenuBtn));
    root.classList.toggle("mobile-allowed", Boolean(S.cfg.showOnMobile));
    var shouldShow = S.visible && (mob ? Boolean(S.cfg.showOnMobile) : !Boolean(S.cfg.hideOnDesktop));
    root.style.display = shouldShow ? "inline-flex" : "none";
    _syncToggleEntryBtns();
    _setImgFrame(root.classList.contains("poked"));

    var drawerW = S.drawerOpen ? Math.min(430, Math.round(window.innerWidth * 0.94)) : 0;
    var canDodgeDrawer = S.drawerOpen && (window.innerWidth - drawerW - px >= 16);
    var rightReserve = canDodgeDrawer ? Math.max(_getRightMargin(), drawerW + 16) : _getRightMargin();
    var vh = (window.visualViewport && window.visualViewport.height) ? Math.round(window.visualViewport.height) : window.innerHeight;

    if (S.cfg.pos && Number.isFinite(Number(S.cfg.pos.left)) && Number.isFinite(Number(S.cfg.pos.top))) {
      // Respect user's manual drag freely all the way down to the bottom edge
      var maxL = Math.max(4, window.innerWidth - px - rightReserve);
      var maxT = Math.max(4, vh - px);
      var left = Math.min(maxL, Math.max(4, Number(S.cfg.pos.left)));
      var top = Math.min(maxT, Math.max(4, Number(S.cfg.pos.top)));
      root.style.left = left + "px";
      root.style.top = top + "px";
      root.style.right = "auto";
      root.style.bottom = "auto";
    } else {
      var rightPx = Math.min(Math.max(8, rightReserve), Math.max(8, window.innerWidth - px - 6));
      var fabLeft = window.innerWidth - rightPx - px;
      var bottomReserve = _getBottomDodgeReserve(fabLeft, px);
      root.style.left = "auto";
      root.style.top = "auto";
      root.style.right = rightPx + "px";
      root.style.bottom = Math.min(bottomReserve, Math.max(0, vh - px - 12)) + "px";
    }
    _updateBubbleOrientation(root);
    if (S.settingsOpen) _positionSettingsPanel();
  }

  function _bindInteractions() {
    if (S.bound) return;
    var root = document.getElementById("copilotFab");
    var stage = document.getElementById("mascotStage");
    if (!root || !stage) return;
    S.bound = true;

    var dragging = false;
    var moved = false;
    var sx = 0, sy = 0, ol = 0, ot = 0;

    stage.addEventListener("pointerdown", function (e) {
      if (e.button !== 0 || e.target.closest(".mascot-menu-rail")) return;
      var rect = root.getBoundingClientRect();
      dragging = true;
      moved = false;
      sx = e.clientX;
      sy = e.clientY;
      ol = rect.left;
      ot = rect.top;
      try { stage.setPointerCapture(e.pointerId); } catch (_) {}
    });

    stage.addEventListener("pointermove", function (e) {
      if (!dragging) return;
      var dx = e.clientX - sx;
      var dy = e.clientY - sy;
      if (!moved && Math.hypot(dx, dy) > 6) {
        moved = true;
        root.classList.add("dragging");
      }
      if (!moved) return;
      var maxL = Math.max(4, window.innerWidth - root.offsetWidth - _getRightMargin());
      var maxT = Math.max(4, window.innerHeight - root.offsetHeight);
      var nl = Math.min(maxL, Math.max(4, ol + dx));
      var nt = Math.min(maxT, Math.max(4, ot + dy));
      root.style.left = nl + "px";
      root.style.top = nt + "px";
      root.style.right = "auto";
      root.style.bottom = "auto";
      _updateBubbleOrientation(root);
    });

    function _endDrag(e) {
      if (!dragging) return;
      dragging = false;
      try { stage.releasePointerCapture(e.pointerId); } catch (_) {}
      if (moved) {
        root.classList.remove("dragging");
        var rect = root.getBoundingClientRect();
        var nl = rect.left;
        var nt = rect.top;
        var maxL = Math.max(4, window.innerWidth - root.offsetWidth - _getRightMargin());
        var maxT = Math.max(4, window.innerHeight - root.offsetHeight);
        if (S.cfg.snapEdge) {
          if (maxT - nt < 48) nt = maxT;
          if (nl < 42) nl = 6;
          else if (maxL - nl < 42) nl = maxL;
        }
        S.cfg.pos = { left: Math.round(nl), top: Math.round(nt) };
        saveCfg();
        _applyAppearance();
      } else if (!e.target.closest(".mascot-menu-rail")) {
        _triggerPokeReaction();
      }
    }
    stage.addEventListener("pointerup", _endDrag);
    stage.addEventListener("pointercancel", function () { dragging = false; root.classList.remove("dragging"); });

    stage.addEventListener("dblclick", function (e) {
      if (e.target.closest(".mascot-menu-rail")) return;
      if (typeof toggleCopilotDrawer === "function") toggleCopilotDrawer();
    });

    stage.addEventListener("contextmenu", function (e) {
      e.preventDefault();
      toggleSettings();
    });

    var popEl = document.getElementById("mascotSettingsPanel");
    if (popEl) {
      popEl.addEventListener("pointerdown", function (e) { e.stopPropagation(); });
      popEl.addEventListener("click", function (e) { e.stopPropagation(); });
    }

    document.addEventListener("pointerdown", function (e) {
      if (!S.settingsOpen) return;
      var pop = document.getElementById("mascotSettingsPanel");
      if (pop && !pop.contains(e.target) && !e.target.closest("#mascotMenuBtn")) {
        toggleSettings(false);
      }
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && S.settingsOpen) toggleSettings(false);
    });

    window.addEventListener("resize", _applyAppearance);
    if (window.visualViewport) {
      window.visualViewport.addEventListener("resize", _applyAppearance);
    }
  }

  /* ---- Compact Customizable Settings Popover (dsh-whale-widget style) ---- */
  function _positionSettingsPanel() {
    var pop = document.getElementById("mascotSettingsPanel");
    var root = document.getElementById("copilotFab");
    if (!pop || !root) return;
    var r = root.getBoundingClientRect();
    var popW = Math.min(306, Math.max(220, window.innerWidth - 16));
    var maxLeft = Math.max(8, window.innerWidth - popW - 8);
    var left = Math.max(8, Math.min(maxLeft, r.right - popW));
    var bottom = Math.max(8, window.innerHeight - r.top + 10);
    if (bottom > window.innerHeight - 280) {
      var maxTop = Math.max(8, window.innerHeight - 360);
      pop.style.top = Math.max(8, Math.min(maxTop, r.bottom + 8)) + "px";
      pop.style.bottom = "auto";
    } else {
      pop.style.bottom = Math.max(8, Math.min(window.innerHeight - 80, bottom)) + "px";
      pop.style.top = "auto";
    }
    pop.style.left = left + "px";
    pop.style.right = "auto";
  }

  function _renderSettings() {
    var pop = document.getElementById("mascotSettingsPanel");
    if (!pop) return;
    var allChars = [BUILTIN_CHAR].concat(S.customChars);
    var charOpts = allChars.map(function (c) {
      return '<option value="' + _esc(c.id) + '"' + (c.id === S.cfg.charId ? " selected" : "") + '>' + _esc(c.name) + '</option>';
    }).join("");

    var subHtml = "";
    if (S.settingsSub === "import") {
      subHtml =
        '<div class="ms-subbox">' +
        '  <div class="ms-row"><span class="ms-lbl">✨ 导入自定义角色</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.setSub(\'main\')">返回</button></div>' +
        '  <div class="ms-row"><span class="ms-lbl">名称</span><input id="msImpName" class="ms-select" placeholder="如：小鲸鱼 / 拉普兰德" /></div>' +
        '  <div class="ms-row"><span class="ms-lbl">待机图*</span><input id="msImpIdle" type="file" accept="image/png,image/webp,image/gif,image/jpeg" style="font-size:11px;max-width:190px;" /></div>' +
        '  <div class="ms-row"><span class="ms-lbl">按压图</span><input id="msImpPoke" type="file" accept="image/png,image/webp,image/gif,image/jpeg" style="font-size:11px;max-width:190px;" /></div>' +
        '  <div style="font-size:11px;color:#626b9c;margin-bottom:6px;">支持透明 PNG/WebP/GIF；按压图留空则只播放软糖 Q 弹动画。</div>' +
        '  <button type="button" class="ms-btn wide" onclick="window.MascotPetUI.submitImportChar()">✅ 保存并切换角色</button>' +
        '</div>';
    } else if (S.settingsSub === "sound") {
      var sndOpts = S.customSounds.map(function (x) {
        return '<option value="' + _esc(x.id) + '"' + (x.id === S.cfg.customSoundId ? " selected" : "") + '>' + _esc(x.name) + '</option>';
      }).join("");
      subHtml =
        '<div class="ms-subbox">' +
        '  <div class="ms-row"><span class="ms-lbl">🔊 音效与台词设置</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.setSub(\'main\')">收起</button></div>' +
        '  <div class="ms-row"><label class="ms-lbl"><input type="checkbox" ' + (S.cfg.soundEnabled ? "checked" : "") + ' onchange="window.MascotPetUI.patch({soundEnabled:this.checked})" /> 启用点击音效</label>' +
        '    <select class="ms-select" style="max-width:130px;" onchange="window.MascotPetUI.patch({soundPreset:this.value});window.MascotPetUI.testSfx()">' +
        '      <option value="boji"' + (S.cfg.soundPreset === "boji" ? " selected" : "") + '>软糖啵叽</option>' +
        '      <option value="meow"' + (S.cfg.soundPreset === "meow" ? " selected" : "") + '>软萌喵啾</option>' +
        '      <option value="bell"' + (S.cfg.soundPreset === "bell" ? " selected" : "") + '>清脆小铃</option>' +
        '      <option value="custom"' + (S.cfg.soundPreset === "custom" ? " selected" : "") + '>自定义音频</option>' +
        '    </select></div>' +
        (S.cfg.soundPreset === "custom"
          ? '<div class="ms-row"><select class="ms-select" onchange="window.MascotPetUI.patch({customSoundId:this.value})"><option value="">选择已导入音频</option>' + sndOpts + '</select>' +
            '<label class="ms-btn" style="cursor:pointer;">上传<input type="file" accept="audio/*" style="display:none;" onchange="window.MascotPetUI.importSoundFile(this)" /></label></div>'
          : '') +
        '  <div class="ms-row"><span class="ms-lbl">音量</span><input class="ms-range" type="range" min="10" max="100" value="' + Math.round((S.cfg.soundVolume || 0.65) * 100) + '" oninput="window.MascotPetUI.patch({soundVolume:Number(this.value)/100},true)" /><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.testSfx()">▶ 试听</button></div>' +
        '  <div class="ms-row"><span class="ms-lbl">轮播</span><select class="ms-select" onchange="window.MascotPetUI.patch({pokeOrder:this.value})"><option value="seq"' + (S.cfg.pokeOrder === "seq" ? " selected" : "") + '>按顺序循环</option><option value="random"' + (S.cfg.pokeOrder === "random" ? " selected" : "") + '>随机抽取</option></select></div>' +
        '  <div style="margin-bottom:4px;font-weight:700;font-size:11.5px;">狂点冒泡台词（每行一句）：</div>' +
        '  <textarea id="msLinesArea" class="ms-textarea" rows="4">' + _esc((S.cfg.pokeLines || []).join("\n")) + '</textarea>' +
        '  <div style="display:flex;gap:6px;margin-top:6px;"><button type="button" class="ms-btn" style="flex:1;" onclick="window.MascotPetUI.saveLines()">保存台词</button><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.resetLines()">恢复默认</button></div>' +
        '</div>';
    } else if (S.settingsSub === "bubble") {
      subHtml =
        '<div class="ms-subbox">' +
        '  <div class="ms-row"><span class="ms-lbl">💬 按压泡泡设置</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.setSub(\'main\')">收起</button></div>' +
        '  <div class="ms-row"><label class="ms-lbl"><input type="checkbox" ' + (S.cfg.pokeBubble ? "checked" : "") + ' onchange="window.MascotPetUI.patch({pokeBubble:this.checked})" /> 狂点时冒思考泡泡</label></div>' +
        '  <div class="ms-row"><span class="ms-lbl">首击模式</span><select class="ms-select" onchange="window.MascotPetUI.patch({bubbleMode:this.value})">' +
        '    <option value="poke"' + (S.cfg.bubbleMode === "poke" ? " selected" : "") + '>俏皮互动台词</option>' +
        '    <option value="dashboard"' + (S.cfg.bubbleMode === "dashboard" ? " selected" : "") + '>📊 缓存省流看板</option>' +
        '  </select></div>' +
        '  <div class="ms-row"><span class="ms-lbl">停留秒数</span><div class="ms-ctrl"><input class="ms-num" type="number" min="1" max="10" step="0.5" value="' + Number(S.cfg.bubbleSec || 2.8) + '" onchange="window.MascotPetUI.patch({bubbleSec:Math.max(1,Math.min(10,Number(this.value)||2.8))})" /><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.previewBubble()">💬 试冒一下</button></div></div>' +
        '</div>';
    } else if (S.settingsSub === "assets") {
      var listHtml = S.customChars.map(function (c) {
        return '<div class="ms-row"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">🖼️ ' + _esc(c.name) + '</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.deleteAsset(\'' + _esc(c.id) + '\')">删除</button></div>';
      }).join("") + S.customSounds.map(function (x) {
        return '<div class="ms-row"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">🔊 ' + _esc(x.name) + '</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.deleteAsset(\'' + _esc(x.id) + '\')">删除</button></div>';
      }).join("");
      subHtml =
        '<div class="ms-subbox">' +
        '  <div class="ms-row"><span class="ms-lbl">🗂️ 本地自定义资源</span><button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.setSub(\'main\')">收起</button></div>' +
        (listHtml || '<div style="font-size:11.5px;color:#6d76a6;">暂未导入自定义角色或音效，可点上方「导入」自由添加~</div>') +
        '</div>';
    }

    pop.innerHTML =
      '<div class="ms-row">' +
      '  <span class="ms-lbl">角色</span>' +
      '  <div class="ms-ctrl">' +
      '    <select class="ms-select" onchange="window.MascotPetUI.patch({charId:this.value})">' + charOpts + '</select>' +
      '    <button type="button" class="ms-btn" onclick="window.MascotPetUI.setSub(window.MascotPetUI.getSub()===\'import\'?\'main\':\'import\')">导入</button>' +
      '  </div>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <span class="ms-lbl">大小</span>' +
      '  <div class="ms-ctrl">' +
      '    <input id="msSizeRange" class="ms-range" type="range" min="5" max="18" value="' + Number(S.cfg.sizeLevel || 10) + '" oninput="window.MascotPetUI.setSize(this.value)" />' +
      '    <input id="msSizeNum" class="ms-num" type="number" min="5" max="18" value="' + Number(S.cfg.sizeLevel || 10) + '" onchange="window.MascotPetUI.setSize(this.value)" />' +
      '  </div>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <span class="ms-lbl">音效与提示</span>' +
      '  <button type="button" class="ms-btn" style="flex:1;" onclick="window.MascotPetUI.setSub(window.MascotPetUI.getSub()===\'sound\'?\'main\':\'sound\')">音效/提示泡泡设置</button>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <span class="ms-lbl">气泡全局开关</span>' +
      '  <div class="ms-ctrl">' +
      '    <input type="checkbox" ' + (S.cfg.bubbleEnabled ? "checked" : "") + ' onchange="window.MascotPetUI.patch({bubbleEnabled:this.checked})" />' +
      '    <button type="button" class="ms-btn" style="flex:1;" onclick="window.MascotPetUI.setSub(window.MascotPetUI.getSub()===\'bubble\'?\'main\':\'bubble\')">按压泡泡设置</button>' +
      '  </div>' +
      '</div>' +
      subHtml +
      '<div class="ms-hr"></div>' +
      '<div class="ms-row">' +
      '  <label class="ms-lbl"><input type="checkbox" ' + (S.cfg.avoidScrollbar ? "checked" : "") + ' onchange="window.MascotPetUI.patch({avoidScrollbar:this.checked})" /> 避让滚动条</label>' +
      '  <div class="ms-ctrl"><span style="font-size:11.5px;">宽度</span><input class="ms-num" type="number" min="0" max="48" value="' + Number(S.cfg.scrollbarPx || 17) + '" onchange="window.MascotPetUI.patch({scrollbarPx:Number(this.value)||0})" /><span>px</span></div>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <span class="ms-lbl">吸附与翻转</span>' +
      '  <div class="ms-ctrl">' +
      '    <label style="font-size:11.5px;display:inline-flex;align-items:center;gap:3px;"><input type="checkbox" ' + (S.cfg.snapEdge ? "checked" : "") + ' onchange="window.MascotPetUI.patch({snapEdge:this.checked})" />吸附</label>' +
      '    <button type="button" class="ms-btn" onclick="window.MascotPetUI.patch({flipped:!window.MascotPetUI.getCfg().flipped})">↔ 翻转</button>' +
      '    <button type="button" class="ms-btn ghost" onclick="window.MascotPetUI.resetPos()">归位</button>' +
      '  </div>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <label class="ms-lbl"><input type="checkbox" ' + (S.cfg.hideMenuBtn ? "checked" : "") + ' onchange="window.MascotPetUI.patch({hideMenuBtn:this.checked})" /> 隐藏菜单按钮</label>' +
      '  <label class="ms-lbl" style="font-weight:600;font-size:11.5px;"><input type="checkbox" ' + (S.cfg.showOnMobile ? "checked" : "") + ' onchange="window.MascotPetUI.patch({showOnMobile:this.checked})" /> 手机显示</label>' +
      '</div>' +
      '<div class="ms-row">' +
      '  <span class="ms-lbl">资源管理</span>' +
      '  <button type="button" class="ms-btn ghost" style="flex:1;" onclick="window.MascotPetUI.setSub(window.MascotPetUI.getSub()===\'assets\'?\'main\':\'assets\')">管理（' + (S.customChars.length + S.customSounds.length) + '）</button>' +
      '</div>' +
      '<button type="button" class="ms-btn wide" onclick="window.MascotPetUI.toggleSettings(false);if(typeof toggleCopilotDrawer===\'function\')toggleCopilotDrawer(true);">- = ✨ 呼出酒馆 AI 管家 = -</button>' +
      '<div class="ms-foot">单击摸摸冒泡 · 双击开管家 · 右键调设置</div>';
  }

  function _fileToDataUrl(file) {
    return new Promise(function (resolve, reject) {
      var r = new FileReader();
      r.onload = function () { resolve(String(r.result || "")); };
      r.onerror = function () { reject(new Error("读取失败")); };
      r.readAsDataURL(file);
    });
  }

  function toggleSettings(force) {
    _bindInteractions();
    S.settingsOpen = (typeof force === "boolean") ? force : !S.settingsOpen;
    var pop = document.getElementById("mascotSettingsPanel");
    if (!pop) return;
    if (!S.settingsOpen) {
      pop.style.display = "none";
      S.settingsSub = "main";
      return;
    }
    _renderSettings();
    pop.style.display = "block";
    _positionSettingsPanel();
  }

  window.MascotPetUI = {
    sync: function (visible) {
      S.visible = Boolean(visible);
      _bindInteractions();
      if (!S.visible && S.settingsOpen) toggleSettings(false);
      _applyAppearance();
    },
    relayout: function () {
      _applyAppearance();
    },
    toggleVisibleOnCurrentDevice: function () {
      var mob = _isMobileViewport();
      var nowShown = false;
      if (mob) {
        S.cfg.showOnMobile = !Boolean(S.cfg.showOnMobile);
        nowShown = Boolean(S.cfg.showOnMobile);
        if (nowShown) S.cfg.pos = null;
      } else {
        S.cfg.hideOnDesktop = !Boolean(S.cfg.hideOnDesktop);
        nowShown = !Boolean(S.cfg.hideOnDesktop);
      }
      saveCfg();
      if (!nowShown && S.settingsOpen) toggleSettings(false);
      _applyAppearance();
      if (nowShown) {
        if (mob && S.drawerOpen && typeof toggleCopilotDrawer === "function") {
          toggleCopilotDrawer(false);
        }
        showBubble("喵呜~ 本喵出来陪主人啦 ✨", 2600, false);
      } else if (typeof toast === "function") {
        toast("🐱 已隐藏浮动萌宠，随时可在侧栏或 AI 管家顶栏再次召唤~");
      }
    },
    onDrawerChange: function (isOpen) {
      // Never hide the mascot when opening the AI Copilot drawer; dodge cleanly on wide viewports
      S.drawerOpen = Boolean(isOpen);
      _applyAppearance();
    },
    setBusy: function (busy) {
      S.busy = Boolean(busy);
      var root = document.getElementById("copilotFab");
      if (root) root.classList.toggle("busy", S.busy);
      if (S.busy) {
        showBubble("⚡ 本喵正在操作酒馆…", 0, false);
      } else {
        clearTimeout(S.bubbleTimer);
        var box = document.getElementById("mascotBubble");
        if (box) box.classList.remove("open");
      }
    },
    say: function (text, durationMs) {
      showBubble(text, typeof durationMs === "number" ? durationMs : 3000, false);
    },
    cheer: function (text) {
      _playCuteSfx(2);
      showBubble(text || "✨ 搞定啦~", 3200, false);
    },
    toggleSettings: toggleSettings,
    getCfg: function () { return S.cfg; },
    getSub: function () { return S.settingsSub; },
    setSub: function (sub) { S.settingsSub = sub || "main"; _renderSettings(); _positionSettingsPanel(); },
    patch: function (obj, silentRender) {
      var prev = Object.assign({}, S.cfg);
      Object.assign(S.cfg, obj || {});
      if (("avoidScrollbar" in (obj || {}) || "scrollbarPx" in (obj || {})) && S.cfg.pos) {
        var lv = Math.max(5, Math.min(18, Number(S.cfg.sizeLevel || 10)));
        var px = Math.round(lv * 11.2);
        var distRight = window.innerWidth - (S.cfg.pos.left + px);
        if (distRight < 72) {
          S.cfg.pos.left = Math.max(6, window.innerWidth - px - _getRightMargin());
        }
      }
      saveCfg();
      _applyAppearance();
      if ("bubbleEnabled" in (obj || {}) && !S.cfg.bubbleEnabled) {
        var box = document.getElementById("mascotBubble");
        if (box) box.classList.remove("open");
      }
      if ("hideMenuBtn" in (obj || {}) && S.cfg.hideMenuBtn && !prev.hideMenuBtn) {
        if (typeof toast === "function") toast("已隐藏侧边按钮，右键小猫可随时打开设置~");
      }
      if ("flipped" in (obj || {}) && S.cfg.flipped !== prev.flipped) {
        var root = document.getElementById("copilotFab");
        if (root) {
          clearTimeout(S.bounceTimer);
          root.classList.remove("bounce");
          void root.offsetWidth;
          root.classList.add("bounce");
          S.bounceTimer = setTimeout(function () { root.classList.remove("bounce"); }, 380);
        }
      }
      if (!silentRender && S.settingsOpen) {
        _renderSettings();
        _positionSettingsPanel();
      }
    },
    setSize: function (val) {
      var n = Math.max(5, Math.min(18, Math.round(Number(val) || 10)));
      S.cfg.sizeLevel = n;
      saveCfg();
      _applyAppearance();
      var rng = document.getElementById("msSizeRange");
      if (rng && Number(rng.value) !== n) rng.value = String(n);
      var inp = document.getElementById("msSizeNum");
      if (inp && Number(inp.value) !== n) inp.value = String(n);
      if (S.settingsOpen) _positionSettingsPanel();
    },
    resetPos: function () {
      S.cfg.pos = null;
      saveCfg();
      _applyAppearance();
      _positionSettingsPanel();
      if (typeof toast === "function") toast("✨ 小猫已归位到右下角~");
    },
    testSfx: function () { _playCuteSfx(1); },
    previewBubble: function () {
      var ms = Math.max(1000, Math.round(Number(S.cfg.bubbleSec || 2.8) * 1000));
      var wasOff = !S.cfg.bubbleEnabled;
      if (wasOff) S.cfg.bubbleEnabled = true;
      if (S.cfg.bubbleMode === "dashboard") showBubble(_buildDashboardHtml(), ms, true);
      else showBubble(_pickPokeText(1), ms, false);
      if (wasOff) { S.cfg.bubbleEnabled = false; if (typeof toast === "function") toast("提示：气泡全局开关当前是关闭的，请勾选启用哦~"); }
    },
    saveLines: function () {
      var el = document.getElementById("msLinesArea");
      if (!el) return;
      var lines = el.value.split(/\r?\n/).map(function (x) { return x.trim(); }).filter(Boolean);
      S.cfg.pokeLines = lines.length ? lines : DEFAULT_POKE_LINES.slice();
      saveCfg();
      if (typeof toast === "function") toast("✨ 已保存 " + S.cfg.pokeLines.length + " 条桌宠台词！");
    },
    resetLines: function () {
      S.cfg.pokeLines = DEFAULT_POKE_LINES.slice();
      saveCfg();
      _renderSettings();
    },
    submitImportChar: async function () {
      var nameEl = document.getElementById("msImpName");
      var idleEl = document.getElementById("msImpIdle");
      var pokeEl = document.getElementById("msImpPoke");
      var idleFile = idleEl && idleEl.files && idleEl.files[0];
      var isImgFile = function (f) {
        if (!f) return false;
        var t = String(f.type || "").toLowerCase();
        if (t && /^image\/(png|jpeg|jpg|webp|gif|svg\+xml)$/.test(t)) return true;
        return /\.(png|jpe?g|webp|gif|svg)$/i.test(String(f.name || ""));
      };
      if (!idleFile) { if (typeof toast === "function") toast("请先选择待机图片（支持透明 PNG/WebP/GIF）"); return; }
      if (!isImgFile(idleFile)) { if (typeof toast === "function") toast("仅支持 PNG / JPG / WebP / GIF 图片格式"); return; }
      if (idleFile.size > 5 * 1024 * 1024) { if (typeof toast === "function") toast("图片不能超过 5MB"); return; }
      try {
        var idleUrl = await _fileToDataUrl(idleFile);
        if (!/^data:image\//i.test(idleUrl)) throw new Error("无效的图片数据格式");
        var pokeFile = pokeEl && pokeEl.files && pokeEl.files[0];
        var pokeUrl = "";
        if (pokeFile) {
          if (!isImgFile(pokeFile)) { if (typeof toast === "function") toast("戳戳图仅支持 PNG / JPG / WebP / GIF 格式"); return; }
          if (pokeFile.size <= 5 * 1024 * 1024) {
            var tmpPoke = await _fileToDataUrl(pokeFile);
            if (/^data:image\//i.test(tmpPoke)) pokeUrl = tmpPoke;
          }
        }
        var id = "char_" + Date.now();
        var name = (nameEl && nameEl.value.trim()) || idleFile.name.replace(/\.[^.]+$/, "") || "自定义角色";
        await _idbPut({ id: id, kind: "char", name: name, idleUrl: idleUrl, pokeUrl: pokeUrl });
        S.cfg.charId = id;
        saveCfg();
        S.settingsSub = "main";
        await _loadCustomAssets();
        if (typeof toast === "function") toast("🎉 已导入并切换桌宠角色：" + name);
      } catch (e) {
        if (typeof toast === "function") toast("导入失败：" + (e.message || e));
      }
    },
    importSoundFile: async function (inp) {
      var f = inp && inp.files && inp.files[0];
      if (!f) return;
      var t = String(f.type || "").toLowerCase();
      var okAudio = (t && t.indexOf("audio/") === 0) || /\.(mp3|wav|ogg|m4a|flac|aac|webm)$/i.test(String(f.name || ""));
      if (!okAudio) { if (typeof toast === "function") toast("仅支持 MP3 / WAV / OGG / M4A 等音频文件"); return; }
      if (f.size > 3 * 1024 * 1024) { if (typeof toast === "function") toast("音频不能超过 3MB"); return; }
      try {
        var dataUrl = await _fileToDataUrl(f);
        if (!/^data:audio\//i.test(dataUrl)) throw new Error("无效的音频数据格式");
        var id = "snd_" + Date.now();
        await _idbPut({ id: id, kind: "sound", name: f.name, dataUrl: dataUrl });
        S.cfg.soundPreset = "custom";
        S.cfg.customSoundId = id;
        saveCfg();
        await _loadCustomAssets();
        _playCuteSfx(1);
        if (typeof toast === "function") toast("🔊 已导入音效：" + f.name);
      } catch (e) {
        if (typeof toast === "function") toast("导入音频失败：" + (e.message || e));
      }
    },
    deleteAsset: async function (id) {
      await _idbDelete(id);
      if (S.cfg.charId === id) S.cfg.charId = BUILTIN_CHAR.id;
      if (S.cfg.customSoundId === id) { S.cfg.customSoundId = ""; S.cfg.soundPreset = "boji"; }
      saveCfg();
      await _loadCustomAssets();
      if (typeof toast === "function") toast("🗑️ 已删除该自定义资源");
    }
  };

  _loadCustomAssets();
})();
