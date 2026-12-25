(function () {
  "use strict";

  const TTS_PREFS_KEY = "agy_reader_tts_v1";
  const TAVERN_TTS_KEY = "agy_tavern_tts_v1";
  const RATES = [0.8, 1.0, 1.25, 1.5, 2.0];
  const TIMERS = [0, 15, 30, 60];
  const ENGINES = ["auto", "edge", "system", "ext"];
  const DEFAULT_EDGE_VOICE = "zh-CN-XiaoxiaoNeural";
  const SILENT_WAV_DATA_URI =
    "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

  const DEFAULT_EDGE_VOICES = [
    { name: "zh-CN-XiaoxiaoNeural", label: "晓晓 · 温柔女声", locale: "zh-CN", gender: "Female", style: "自然温柔（推荐）" },
    { name: "zh-CN-YunxiNeural", label: "云希 · 阳光男声", locale: "zh-CN", gender: "Male", style: "清朗叙事" },
    { name: "zh-CN-XiaoyiNeural", label: "晓伊 · 灵动女声", locale: "zh-CN", gender: "Female", style: "活泼甜美" },
    { name: "zh-CN-YunyangNeural", label: "云扬 · 播音男声", locale: "zh-CN", gender: "Male", style: "专业新闻/旁白" },
    { name: "zh-CN-YunjianNeural", label: "云健 · 沉稳旁白", locale: "zh-CN", gender: "Male", style: "低沉有力" },
    { name: "zh-CN-XiaohanNeural", label: "晓涵 · 沉稳女声", locale: "zh-CN", gender: "Female", style: "知性细腻" },
    { name: "zh-CN-XiaoxuanNeural", label: "晓萱 · 知性女声", locale: "zh-CN", gender: "Female", style: "柔和舒缓" },
    { name: "zh-CN-liaoning-XiaobeiNeural", label: "晓北 · 东北女声", locale: "zh-CN", gender: "Female", style: "东北方言" },
    { name: "zh-CN-shaanxi-XiaoniNeural", label: "晓妮 · 陕西女声", locale: "zh-CN", gender: "Female", style: "关中方言" },
    { name: "zh-TW-HsiaoChenNeural", label: "晓臻 · 台湾女声", locale: "zh-TW", gender: "Female", style: "国语温柔" },
    { name: "zh-TW-YunJheNeural", label: "云哲 · 台湾男声", locale: "zh-TW", gender: "Male", style: "国语自然" },
    { name: "zh-HK-HiuGaaiNeural", label: "晓佳 · 粤语女声", locale: "zh-HK", gender: "Female", style: "粤语自然" },
    { name: "zh-HK-WanLungNeural", label: "云龙 · 粤语男声", locale: "zh-HK", gender: "Male", style: "粤语沉稳" },
  ];

  const VOICE_LABELS = [
    [/xiaoxiao/i, "晓晓 · 温柔女声"],
    [/xiaoyi/i, "晓伊 · 灵动女声"],
    [/xiaohan/i, "晓涵 · 沉稳女声"],
    [/xiaoshuang/i, "晓双 · 可爱童声"],
    [/xiaobei/i, "晓北 · 东北女声"],
    [/xiaoni/i, "晓妮 · 陕西女声"],
    [/xiaoxuan/i, "晓萱 · 知性女声"],
    [/xiaoyan/i, "晓颜 · 柔和女声"],
    [/xiaochen/i, "晓辰 · 自然女声"],
    [/xiaomeng/i, "晓梦 · 甜美女声"],
    [/yunxi/i, "云希 · 阳光男声"],
    [/yunjian/i, "云健 · 沉稳旁白"],
    [/yunyang/i, "云扬 · 播音男声"],
    [/yunxia/i, "云夏 · 少年男声"],
    [/hsiaochen/i, "晓臻 · 台湾女声"],
    [/hsiaoyu/i, "晓雨 · 台湾女声"],
    [/yunjhe/i, "云哲 · 台湾男声"],
    [/hiugaai/i, "晓佳 · 粤语女声"],
    [/hiumaan/i, "晓曼 · 粤语女声"],
    [/wanlung/i, "云龙 · 粤语男声"],
    [/tingting/i, "婷婷 · 苹果中文"],
    [/meijia/i, "美佳 · 台湾中文"],
    [/sinji/i, "善怡 · 粤语"],
    [/google\s*普通话|google.*zh/i, "Google 普通话"],
    [/yaoyao/i, "瑶瑶 · 本地女声"],
    [/huihui/i, "慧慧 · 本地女声"],
    [/kangkang/i, "康康 · 本地男声"],
  ];

  // Module-level strong references prevent Android/Chromium GC from dropping active Utterance callbacks
  const UTTERANCE_POOL = [];
  let currentUtterance = null;

  const T = {
    open: false,
    playing: false,
    paused: false,
    engine: "auto",
    edgeVoice: DEFAULT_EDGE_VOICE,
    edgeVoices: DEFAULT_EDGE_VOICES.slice(),
    edgeVoicesLoaded: false,
    edgeVoicesPromise: null,
    voiceURI: "",
    rate: 1.0,
    sleepMins: 0,
    sleepEndAt: 0,
    sleepInterval: null,
    segments: [],
    idx: 0,
    token: 0,
    sessionToken: 0,
    consecutiveErrors: 0,
    activeEl: null,
    audio: null,
    audioUnlocked: false,
    activeBlobUrl: "",
    activeAbortCtrl: null,
    previewAbortCtrl: null,
    speechTimer: null,
    cancelingSpeech: false,
    prefetch: new Map(),
    edgeFallbackNotified: false,
    extFallbackNotified: false,
    lastError: "",
    nativeVoiceName: "",
    nativeUttId: "",
    nativeToken: 0,
    prefetchPollTimer: null,
    prefetchBusy: false,
    hooks: null,
  };

  const $ = (id) => document.getElementById(id);

  function readPersistent(key) {
    if (window.__agyReaderPrefs && typeof window.__agyReaderPrefs.readItem === "function") {
      return window.__agyReaderPrefs.readItem(key);
    }
    try {
      const b = window.AgyAndroid;
      if (b && typeof b.getSharedPref === "function") {
        const nv = String(b.getSharedPref(key) || "");
        if (nv) {
          try { localStorage.setItem(key, nv); } catch (_) {}
          return nv;
        }
      }
    } catch (_) {}
    try { return localStorage.getItem(key); } catch (_) { return null; }
  }

  function writePersistent(key, val) {
    if (window.__agyReaderPrefs && typeof window.__agyReaderPrefs.writeItem === "function") {
      window.__agyReaderPrefs.writeItem(key, val);
      return;
    }
    const s = String(val == null ? "" : val);
    try { localStorage.setItem(key, s); } catch (_) {}
    try {
      const b = window.AgyAndroid;
      if (b && typeof b.setSharedPref === "function") b.setSharedPref(key, s);
    } catch (_) {}
  }

  function hasAndroidTtsBridge() {
    try {
      const b = window.AgyAndroid;
      return Boolean(b && typeof b.speakNativeTts === "function");
    } catch (_) {
      return false;
    }
  }

  /** "ready" | "initializing" | "failed" | "none" */
  function getAndroidNativeTtsStatus() {
    if (!hasAndroidTtsBridge()) return "none";
    try {
      const b = window.AgyAndroid;
      if (typeof b.getNativeTtsStatus === "function") return String(b.getNativeTtsStatus() || "initializing");
      return isAndroidNativeTts() ? "ready" : "initializing";
    } catch (_) {
      return "failed";
    }
  }

  function retryAndroidNativeTts() {
    try {
      const b = window.AgyAndroid;
      if (b && typeof b.retryNativeTts === "function") b.retryNativeTts();
      else if (b && typeof b.isNativeTtsAvailable === "function") b.isNativeTtsAvailable();
    } catch (_) {}
  }

  function isAndroidNativeTts() {
    try {
      const b = window.AgyAndroid;
      return Boolean(b && typeof b.isNativeTtsAvailable === "function" && b.isNativeTtsAvailable());
    } catch (_) {
      return false;
    }
  }

  function getAndroidNativeTtsInfo() {
    try {
      const b = window.AgyAndroid;
      if (!b || typeof b.getNativeTtsVoices !== "function") return { ok: false, ready: false, engine: "", voices: [] };
      const parsed = JSON.parse(String(b.getNativeTtsVoices() || "{}"));
      return {
        ok: Boolean(parsed && parsed.ok),
        ready: Boolean(parsed && parsed.ready),
        engine: String((parsed && parsed.engine) || ""),
        voices: Array.isArray(parsed && parsed.voices) ? parsed.voices : [],
      };
    } catch (_) {
      return { ok: false, ready: false, engine: "", voices: [] };
    }
  }

  function formatAndroidVoiceLabel(v) {
    if (!v || !v.name) return "系统默认离线声";
    const name = String(v.name);
    const hit = VOICE_LABELS.find(([re]) => re.test(name));
    if (hit) return hit[1];
    const compact = name.replace(/^(cmn|zh)[-_](cn|hans|hant|tw|hk)[-_]/i, "").replace(/[-_](local|network)$/i, "");
    return compact || name;
  }

  function showMsg(msg, ms) {
    if (T.hooks && typeof T.hooks.showToast === "function") {
      T.hooks.showToast(msg, ms);
    }
  }

  function loadPrefs() {
    try {
      const p = JSON.parse(readPersistent(TTS_PREFS_KEY) || "null");
      if (p && typeof p === "object") {
        if (ENGINES.includes(p.engine)) T.engine = p.engine;
        if (RATES.includes(Number(p.rate))) T.rate = Number(p.rate);
        if (typeof p.voiceURI === "string") T.voiceURI = p.voiceURI;
        if (typeof p.edgeVoice === "string" && p.edgeVoice.trim()) T.edgeVoice = p.edgeVoice.trim();
        if (typeof p.nativeVoiceName === "string") T.nativeVoiceName = p.nativeVoiceName;
      }
    } catch (_) {}
    if (!T.voiceURI) {
      try {
        const tp = JSON.parse(readPersistent(TAVERN_TTS_KEY) || "null");
        if (tp && typeof tp.voiceURI === "string" && tp.voiceURI) T.voiceURI = tp.voiceURI;
      } catch (_) {}
    }
  }

  function savePrefs() {
    writePersistent(
      TTS_PREFS_KEY,
      JSON.stringify({
        engine: T.engine,
        edgeVoice: T.edgeVoice,
        rate: T.rate,
        voiceURI: T.voiceURI,
        nativeVoiceName: T.nativeVoiceName,
      })
    );
  }

  function getAudioEl() {
    if (T.audio) {
      if (document.body && !T.audio.isConnected) {
        try { document.body.appendChild(T.audio); } catch (_) {}
      }
      return T.audio;
    }
    const el = document.createElement("audio");
    el.id = "readerTtsAudio";
    el.setAttribute("playsinline", "");
    el.setAttribute("webkit-playsinline", "");
    el.playsInline = true;
    el.preload = "auto";
    el.style.display = "none";
    if (document.body) {
      try { document.body.appendChild(el); } catch (_) {}
    }
    T.audio = el;
    return el;
  }

  function unlockAudioElement() {
    const el = getAudioEl();
    if (!el || T.audioUnlocked) return;
    if (!el.paused && T.activeBlobUrl) {
      T.audioUnlocked = true;
      return;
    }
    try {
      el.dataset.unlocking = "1";
      el.muted = true;
      el.src = SILENT_WAV_DATA_URI;
      const p = el.play();
      if (p && typeof p.then === "function") {
        p.then(() => {
          T.audioUnlocked = true;
          if (el.dataset.unlocking === "1") {
            el.dataset.unlocking = "0";
            try { el.pause(); } catch (_) {}
            el.muted = false;
          }
        }).catch(() => {
          el.dataset.unlocking = "0";
          el.muted = false;
        });
      } else {
        T.audioUnlocked = true;
        el.dataset.unlocking = "0";
        el.muted = false;
      }
    } catch (_) {
      el.dataset.unlocking = "0";
      el.muted = false;
    }
  }

  function releaseActiveBlobUrl() {
    if (T.activeBlobUrl) {
      try { URL.revokeObjectURL(T.activeBlobUrl); } catch (_) {}
      T.activeBlobUrl = "";
    }
  }

  function clearSpeechRefs() {
    currentUtterance = null;
    while (UTTERANCE_POOL.length) {
      const u = UTTERANCE_POOL.pop();
      if (u) {
        u.onend = null;
        u.onerror = null;
      }
    }
  }

  function cancelSpeechIfActive() {
    if (T.speechTimer) {
      clearTimeout(T.speechTimer);
      T.speechTimer = null;
    }
    T.nativeUttId = "";
    try {
      const b = window.AgyAndroid;
      if (b && typeof b.stopNativeTts === "function") b.stopNativeTts();
    } catch (_) {}
    if (!window.speechSynthesis) return false;
    const active = Boolean(window.speechSynthesis.speaking || window.speechSynthesis.pending);
    if (!active) {
      clearSpeechRefs();
      return false;
    }
    T.cancelingSpeech = true;
    clearSpeechRefs();
    try { window.speechSynthesis.cancel(); } catch (_) {}
    setTimeout(() => { T.cancelingSpeech = false; }, 120);
    return true;
  }

  function splitSentences(text, maxLen) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    if (clean.length <= maxLen) return [clean];
    const parts = clean.split(/([。！？；!?;…]+)/);
    const out = [];
    let buf = "";
    for (let i = 0; i < parts.length; i++) {
      const piece = parts[i];
      if (!piece) continue;
      if ((buf + piece).length <= maxLen) {
        buf += piece;
      } else {
        if (buf.trim()) out.push(buf.trim());
        if (piece.length > maxLen) {
          for (let j = 0; j < piece.length; j += maxLen) {
            const sub = piece.slice(j, j + maxLen).trim();
            if (sub) out.push(sub);
          }
          buf = "";
        } else {
          buf = piece;
        }
      }
    }
    if (buf.trim()) out.push(buf.trim());
    return out;
  }

  const SPEAKABLE_RE = /[A-Za-z0-9\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/;

  function buildSegments() {
    const art = $("readerArticle");
    if (!art) return [];
    const nodes = Array.from(art.querySelectorAll(".chapter-heading, .novel-para, .turn-ai-body p"));
    const segs = [];
    nodes.forEach((el) => {
      const text = (el.textContent || "").trim();
      if (!text || !SPEAKABLE_RE.test(text)) return;
      const chunks = splitSentences(text, 150);
      chunks.forEach((chunk) => {
        if (SPEAKABLE_RE.test(chunk)) segs.push({ el, text: chunk });
      });
    });
    return segs;
  }

  function clearHighlight() {
    if (T.activeEl) {
      T.activeEl.classList.remove("tts-active");
      T.activeEl = null;
    }
  }

  function highlightSegment(seg) {
    clearHighlight();
    if (!seg || !seg.el) return;
    T.activeEl = seg.el;
    seg.el.classList.add("tts-active");
    if (window.ReaderPager && window.ReaderPager.isPaged()) {
      window.ReaderPager.revealElement(seg.el);
    } else {
      try {
        seg.el.scrollIntoView({ behavior: "smooth", block: "center" });
      } catch (_) {
        seg.el.scrollIntoView();
      }
    }
  }

  function clearPrefetch() {
    T.sessionToken += 1;
    T.prefetch.forEach((entry) => {
      if (entry && entry.ctrl) {
        try { entry.ctrl.abort(); } catch (_) {}
      }
      if (entry && entry.blobUrl) {
        try { URL.revokeObjectURL(entry.blobUrl); } catch (_) {}
      }
    });
    T.prefetch.clear();
  }

  function prunePrefetchWindow(minIdx, maxIdx) {
    T.prefetch.forEach((entry, k) => {
      if (k < minIdx || k > maxIdx) {
        if (entry && entry.ctrl) {
          try { entry.ctrl.abort(); } catch (_) {}
        }
        if (entry && entry.blobUrl) {
          try { URL.revokeObjectURL(entry.blobUrl); } catch (_) {}
        }
        T.prefetch.delete(k);
      }
    });
  }

  function abortInflightAudio() {
    if (T.activeAbortCtrl) {
      try { T.activeAbortCtrl.abort(); } catch (_) {}
      T.activeAbortCtrl = null;
    }
    if (T.previewAbortCtrl) {
      try { T.previewAbortCtrl.abort(); } catch (_) {}
      T.previewAbortCtrl = null;
    }
  }

  function stopAudioOnly(opts) {
    const options = opts || {};
    abortInflightAudio();
    if (T.audio) {
      try {
        T.audio.dataset.unlocking = "0";
        T.audio.onended = null;
        T.audio.onerror = null;
        T.audio.pause();
        T.audio.muted = false;
        if (!options.keepAudioSrc) {
          T.audio.removeAttribute("src");
          T.audio.load();
        }
      } catch (_) {}
    }
    if (!options.keepAudioSrc) {
      releaseActiveBlobUrl();
    }
    if (options.skipSpeechCancel) return false;
    return cancelSpeechIfActive();
  }

  function voiceRank(v) {
    const name = String((v && v.name) || "");
    const lang = String((v && v.lang) || "");
    const isZh = /zh|cmn|chinese|中文|普通话/i.test(lang + " " + name);
    if (!isZh) return 90;
    const isNatural = /natural|neural|online/i.test(name);
    if (/xiaoxiao|xiaoyi|xiaoshuang|xiaohan|yunxi|yunjian|yunyang|tingting|meijia|google\s*普通话/i.test(name)) {
      return isNatural ? 1 : 2;
    }
    if (isNatural || /google/i.test(name)) return 3;
    if (/huihui|yaoyao|hsiaochen|female|女/i.test(name)) return 4;
    if (/kangkang/i.test(name)) return 8;
    return 5;
  }

  function friendlyVoiceName(v) {
    if (!v) return "自动优选";
    const name = String(v.name || "");
    const hit = VOICE_LABELS.find(([re]) => re.test(name));
    if (hit) return hit[1];
    return name.replace(/^Microsoft\s+/i, "").replace(/\s*-\s*Chinese.*$/i, "").trim() || name;
  }

  function shortVoiceName(v) {
    if (!v) return "自动";
    const full = friendlyVoiceName(v);
    const left = full.split("·")[0].trim();
    return left.length > 6 ? left.slice(0, 6) : left;
  }

  function findEdgeVoiceObj(voiceName) {
    const target = String(voiceName || T.edgeVoice || DEFAULT_EDGE_VOICE);
    return (
      T.edgeVoices.find((v) => v.name === target || v.short_name === target) ||
      T.edgeVoices[0] ||
      DEFAULT_EDGE_VOICES[0]
    );
  }

  function shortEdgeVoiceName(voiceName) {
    const v = findEdgeVoiceObj(voiceName);
    const label = String((v && (v.label || v.name)) || "晓晓");
    const left = label.split("·")[0].trim();
    return left.length > 6 ? left.slice(0, 6) : left;
  }

  function voiceTagText(v) {
    const name = String((v && v.name) || "");
    if (/natural|neural/i.test(name)) return "✨ 自然";
    if (/online/i.test(name) || (v && v.localService === false)) return "☁️ 在线";
    return "本地";
  }

  function getSortedVoices() {
    if (!window.speechSynthesis || typeof window.speechSynthesis.getVoices !== "function") return [];
    const voices = (window.speechSynthesis.getVoices() || []).slice();
    return voices.sort((a, b) => voiceRank(a) - voiceRank(b) || String(a.name).localeCompare(String(b.name)));
  }

  function pickChineseVoice() {
    const voices = getSortedVoices();
    if (!voices.length) return null;
    if (T.voiceURI) {
      const exact = voices.find((v) => v.voiceURI === T.voiceURI);
      if (exact) return exact;
    }
    const zh = voices.filter((v) => /zh|cmn|chinese|中文|普通话/i.test(String(v.lang || "") + " " + String(v.name || "")));
    if (!zh.length) return voices[0] || null;
    return (
      zh.find((v) => /Xiaoxiao|Xiaoyi|Xiaoshuang|Xiaohan|Yunxi|Yunjian|Tingting|Meijia|Google\s*普通话/i.test(v.name || "")) ||
      zh.find((v) => /Natural|Neural|Online|Google/i.test(v.name || "")) ||
      zh.find((v) => /Huihui|Yaoyao|HsiaoChen|Female|女/i.test(v.name || "")) ||
      zh.find((v) => !/Kangkang/i.test(v.name || "")) ||
      zh[0]
    );
  }

  function loadEdgeVoices() {
    if (T.edgeVoicesLoaded) return Promise.resolve(T.edgeVoices);
    if (T.edgeVoicesPromise) return T.edgeVoicesPromise;
    T.edgeVoicesPromise = fetch("/api/tts/edge/voices", { credentials: "same-origin" })
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        const list = Array.isArray(data)
          ? data
          : (data && Array.isArray(data.voices) ? data.voices : (data && Array.isArray(data.items) ? data.items : null));
        if (list && list.length) {
          T.edgeVoices = list.map((item) => ({
            name: String(item.name || item.short_name || item.id || DEFAULT_EDGE_VOICE),
            short_name: String(item.short_name || item.name || item.id || DEFAULT_EDGE_VOICE),
            label: String(item.label || item.friendly_name || item.name || ""),
            locale: String(item.locale || "zh-CN"),
            gender: String(item.gender || ""),
            style: String(item.style || item.locale || "神经网络人声"),
          }));
          T.edgeVoicesLoaded = true;
        }
        return T.edgeVoices;
      })
      .catch(() => T.edgeVoices)
      .finally(() => { T.edgeVoicesPromise = null; });
    return T.edgeVoicesPromise;
  }

  function isSystemSpeechSupported() {
    if (isAndroidNativeTts()) return true;
    return Boolean(window.speechSynthesis && typeof window.SpeechSynthesisUtterance === "function");
  }

  function handleReaderNativeTtsEvent(payload) {
    if (!payload || typeof payload !== "object") return;
    const ev = String(payload.event || "");
    const id = String(payload.id || "");
    if (ev === "ready" || ev === "init_failed") {
      const sheetBody = document.querySelector('[data-tts-voice-sheet="1"]');
      if (sheetBody && sheetBody.isConnected && T.engine === "system") {
        try { renderVoiceSheetBody(sheetBody); } catch (_) {}
      }
      if (ev === "init_failed") T.lastError = String(payload.error || "");
      return;
    }
    if (!id || id !== T.nativeUttId) return;
    const tok = T.nativeToken;
    if (ev === "done") {
      T.nativeUttId = "";
      onSegmentFinished(tok);
    } else if (ev === "error") {
      T.nativeUttId = "";
      if (tok !== T.token || !T.playing) return;
      stopWithError(String(payload.error || "手机原生离线朗读异常"), 4800);
    }
  }
  // Multiplex native TTS callbacks so reader + tavern floor TTS can coexist on one page.
  (function installNativeTtsMux() {
    const listeners = (window.__agyNativeTtsListeners = window.__agyNativeTtsListeners || []);
    const prev = window.__agyNativeTtsEvent;
    if (typeof prev === "function" && !prev.__agyMux && listeners.indexOf(prev) < 0) listeners.push(prev);
    if (listeners.indexOf(handleReaderNativeTtsEvent) < 0) listeners.push(handleReaderNativeTtsEvent);
    if (!prev || !prev.__agyMux) {
      const mux = function (payload) {
        (window.__agyNativeTtsListeners || []).slice().forEach((fn) => {
          try { fn(payload); } catch (_) {}
        });
      };
      mux.__agyMux = true;
      window.__agyNativeTtsEvent = mux;
    }
  })();

  function getActiveBookContextForPrefetch() {
    if (window.ReaderOnlineBridge && typeof window.ReaderOnlineBridge.getReadingContext === "function") {
      const ctx = window.ReaderOnlineBridge.getReadingContext();
      if (ctx && ctx.book_id) {
        return { book_id: String(ctx.book_id), chapter_index: Number(ctx.chapter_index || 0) };
      }
    }
    if (T.hooks && typeof T.hooks.getMeta === "function") {
      const m = T.hooks.getMeta() || {};
      if (m.bookId) return { book_id: String(m.bookId), chapter_index: Number(m.chapterIndex || 0) };
    }
    return null;
  }

  async function triggerChapterAudioPrefetch(count, statusEl) {
    const ctx = getActiveBookContextForPrefetch();
    if (!ctx || !ctx.book_id) {
      showMsg("请先打开任意小说章节再预缓存语音", 2600);
      return;
    }
    if (T.prefetchBusy) {
      showMsg("语音预缓存任务正在后台运行中…", 2000);
      return;
    }
    T.prefetchBusy = true;
    if (statusEl) statusEl.textContent = "正在启动语音离线预缓存…";
    try {
      const resp = await fetch("/api/reader/tts/prefetch_chapters", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          book_id: ctx.book_id,
          chapter_index: ctx.chapter_index,
          count: Math.max(1, Math.min(3, Number(count || 1))),
          voice: T.edgeVoice || DEFAULT_EDGE_VOICE,
          rate: T.rate || 1.0,
          engine: "edge",
        }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.ok === false) {
        throw new Error((data && data.error) || ("HTTP " + resp.status));
      }
      showMsg("📥 已启动后台语音预缓存（共 " + (data.total_segments || 0) + " 段）", 2600);
      if (T.prefetchPollTimer) clearInterval(T.prefetchPollTimer);
      const poll = async () => {
        try {
          const stResp = await fetch("/api/reader/tts/prefetch_status?book_id=" + encodeURIComponent(ctx.book_id), { credentials: "same-origin" });
          const st = await stResp.json().catch(() => ({}));
          const doneSeg = Number(st.cached_segments || 0);
          const totalSeg = Math.max(1, Number(st.total_segments || 0));
          const pct = Math.min(100, Math.round((doneSeg / totalSeg) * 100));
          if (statusEl) {
            statusEl.textContent = st.done
              ? ("✅ 离线语音缓存完成：" + doneSeg + "/" + totalSeg + " 段（播放零延迟）")
              : ("⏳ 正在后台缓存语音：" + doneSeg + "/" + totalSeg + " 段 (" + pct + "%)");
          }
          if (st.done || !st.running) {
            clearInterval(T.prefetchPollTimer);
            T.prefetchPollTimer = null;
            T.prefetchBusy = false;
            if (st.error) showMsg("⚠️ 语音预缓存部分失败：" + st.error, 3600);
            else if (st.done) showMsg("✅ 本批章节语音已离线缓存完毕，畅听零延迟！", 2600);
          }
        } catch (_) {
          clearInterval(T.prefetchPollTimer);
          T.prefetchPollTimer = null;
          T.prefetchBusy = false;
        }
      };
      poll();
      T.prefetchPollTimer = setInterval(poll, 1400);
    } catch (err) {
      T.prefetchBusy = false;
      const msg = (err && err.message) || "启动失败";
      if (statusEl) statusEl.textContent = "⚠️ 预缓存失败：" + msg;
      showMsg("语音预缓存失败：" + msg, 3200);
    }
  }

  function formatAudioPlayError(err) {
    if (!err) return "音频播放失败";
    const name = String(err.name || "");
    const msg = String(err.message || err || "");
    if (name === "NotAllowedError" || /notallowederror|user didn't interact|autoplay|gesture/i.test(msg)) {
      return "浏览器拦截了音频自动播放，请再次点击播放按钮";
    }
    if (name === "NotSupportedError") return "当前浏览器不支持该音频格式";
    return msg || "音频播放失败";
  }

  function formatSpeechError(errName) {
    const code = String(errName || "").toLowerCase();
    if (code === "not-allowed" || code === "service-not-allowed") return "浏览器未授予系统语音权限";
    if (code === "audio-busy") return "系统音频通道被占用";
    if (code === "synthesis-unavailable") return "手机系统未安装或未启用 TTS 语音引擎";
    if (code === "language-unavailable") return "当前系统缺少中文语音包";
    if (code === "voice-unavailable") return "所选系统音色不可用";
    if (code === "network") return "系统在线语音网络不可用";
    if (code === "audio-hardware") return "音频输出设备异常";
    return code ? ("系统朗读错误: " + code) : "系统朗读引擎异常";
  }

  function previewVoice(voiceObj) {
    if (!window.speechSynthesis || typeof window.SpeechSynthesisUtterance !== "function") {
      showMsg("当前浏览器不支持系统语音朗读", 3200);
      return;
    }
    if (T.playing) pause();
    const didCancel = cancelSpeechIfActive();
    const fire = () => {
      const utt = new window.SpeechSynthesisUtterance("你好呀，这是当前的朗读音色试听效果。");
      if (voiceObj) utt.voice = voiceObj;
      utt.lang = (voiceObj && voiceObj.lang) || "zh-CN";
      utt.rate = T.rate;
      currentUtterance = utt;
      UTTERANCE_POOL.push(utt);
      const cleanup = () => {
        const idx = UTTERANCE_POOL.indexOf(utt);
        if (idx >= 0) UTTERANCE_POOL.splice(idx, 1);
        if (currentUtterance === utt) currentUtterance = null;
      };
      utt.onend = cleanup;
      utt.onerror = (ev) => {
        cleanup();
        const errName = String((ev && ev.error) || "").toLowerCase();
        if (errName === "canceled" || errName === "interrupted") return;
        showMsg("⚠️ " + formatSpeechError(errName) + "，可切换「✨ Edge 高清」", 4200);
      };
      window.speechSynthesis.speak(utt);
    };
    if (didCancel) setTimeout(fire, 50);
    else fire();
  }

  async function previewEdgeVoice(voiceName) {
    unlockAudioElement();
    if (T.playing) pause();
    stopAudioOnly();
    const ctrl = new AbortController();
    T.previewAbortCtrl = ctrl;
    try {
      const blobUrl = await fetchEdgeAudio("你好呀，这是内置 Edge 高清语音的试听效果。", T.sessionToken, ctrl.signal, voiceName);
      if (T.previewAbortCtrl !== ctrl || !blobUrl) {
        if (blobUrl) { try { URL.revokeObjectURL(blobUrl); } catch (_) {} }
        return;
      }
      T.previewAbortCtrl = null;
      await playAudioBlob(blobUrl, {
        playbackRate: 1.0,
        onEnded: () => releaseActiveBlobUrl(),
        onError: () => {
          releaseActiveBlobUrl();
          showMsg("试听播放失败，请检查网络连接或稍后再试", 3200);
        },
      });
    } catch (err) {
      if (err && err.name === "AbortError") return;
      showMsg("Edge 试听失败：" + ((err && err.message) || "接口不可用"), 3400);
    } finally {
      if (T.previewAbortCtrl === ctrl) T.previewAbortCtrl = null;
    }
  }

  function engineDisplayName(eng) {
    if (eng === "auto") return "自动（优先 Edge 高清）";
    if (eng === "edge") return "内置 Edge 朗读（高清）";
    if (eng === "ext") return "扩展语音";
    return "系统朗读";
  }

  function openVoiceSheet() {
    if (!T.hooks || !T.hooks.openSheet) return;
    loadEdgeVoices().then(() => {
      const sheetBody = $("sheetBody");
      if (sheetBody && sheetBody.dataset.ttsVoiceSheet === "1" && (T.engine === "auto" || T.engine === "edge")) {
        renderVoiceSheetBody(sheetBody);
      }
    });
    T.hooks.openSheet("🗣️ 语音引擎与音色", (body) => {
      renderVoiceSheetBody(body);
    }, "toc-half-sheet");
  }

  function renderVoiceSheetBody(body) {
    while (body.firstChild) body.removeChild(body.firstChild);
    body.dataset.ttsVoiceSheet = "1";

    const mk = (tag, cls, text) => {
      const el = document.createElement(tag);
      if (cls) el.className = cls;
      if (text !== undefined && text !== null) el.textContent = String(text);
      return el;
    };

    const tabs = mk("div", "tts-dock-pills");
    tabs.style.marginBottom = "10px";
    [
      ["auto", "⚡ 自动"],
      ["edge", "✨ Edge"],
      ["system", "🔊 系统"],
      ["ext", "🎙 扩展"],
    ].forEach(([eng, label]) => {
      const btn = mk("button", "tts-pill" + (T.engine === eng ? " active" : ""), label);
      btn.type = "button";
      btn.addEventListener("click", () => {
        if (eng !== "system") unlockAudioElement();
        if (T.engine === eng) return;
        T.engine = eng;
        T.lastError = "";
        if (eng === "auto" || eng === "edge") T.edgeFallbackNotified = false;
        if (eng === "ext") T.extFallbackNotified = false;
        savePrefs();
        clearPrefetch();
        renderVoiceSheetBody(body);
        if (T.playing) playCurrent();
        else renderDock();
      });
      tabs.append(btn);
    });
    body.append(tabs);

    const list = mk("div", "toc-list");

    if (T.engine === "auto" || T.engine === "edge") {
      body.append(
        mk(
          "div",
          "entity-sub",
          T.engine === "auto"
            ? "自动模式优先使用后端 Edge 神经网络高清音频流；可点击下方提前离线缓存整章语音，听书零延迟！"
            : "强制使用后端微软 Edge 神经网络高清朗读（已内置 28+ 中文/方言音色，支持提前离线缓存整章音频）。"
        )
      );
      const pfRow = mk("div", "tts-dock-pills");
      pfRow.style.margin = "8px 0 6px";
      const pfStatus = mk("div", "entity-sub", "");
      pfStatus.style.marginBottom = "6px";
      const pf1 = mk("button", "tts-pill", "📥 缓存本章语音");
      pf1.type = "button";
      pf1.addEventListener("click", () => triggerChapterAudioPrefetch(1, pfStatus));
      const pf3 = mk("button", "tts-pill active", "📥 缓存后3章语音");
      pf3.type = "button";
      pf3.addEventListener("click", () => triggerChapterAudioPrefetch(3, pfStatus));
      pfRow.append(pf1, pf3);
      body.append(pfRow, pfStatus);
      T.edgeVoices.forEach((v) => {
        const vName = v.name || v.short_name;
        const isCur = T.edgeVoice === vName;
        const row = mk("div", "voice-row" + (isCur ? " active" : ""));
        const pickBtn = mk("button", "voice-pick-btn");
        pickBtn.type = "button";
        const main = mk("div", "toc-item-main");
        main.append(
          mk("span", "toc-item-title", v.label || vName),
          mk("span", "toc-item-sub", vName + (v.style ? " · " + v.style : ""))
        );
        pickBtn.append(main, mk("span", "toc-item-badge", v.locale || "zh-CN"));
        pickBtn.addEventListener("click", () => {
          unlockAudioElement();
          T.edgeVoice = vName;
          if (T.engine !== "auto" && T.engine !== "edge") T.engine = "auto";
          T.edgeFallbackNotified = false;
          T.lastError = "";
          savePrefs();
          clearPrefetch();
          if (T.hooks.closeSheet) T.hooks.closeSheet();
          showMsg("已切换 Edge 音色：" + (v.label || vName), 1800);
          if (T.playing || T.open) playCurrent();
          else renderDock();
        });

        const testBtn = mk("button", "voice-test-btn", "▶ 试听");
        testBtn.type = "button";
        testBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          previewEdgeVoice(vName);
        });
        row.append(pickBtn, testBtn);
        list.append(row);
      });
      body.append(list);
      return;
    }

    if (T.engine === "ext") {
      body.append(
        mk("div", "entity-sub", "使用完整版扩展语音接口（/api/ext/voice/speak，如 GPT-SoVITS / CosyVoice2 / 自定义 HTTP TTS）。若未配置或不可用，将自动降级为系统朗读。")
      );
      const applyBtn = mk("button", "tts-btn primary", T.playing ? "重新按扩展语音朗读" : "启用并开始朗读");
      applyBtn.type = "button";
      applyBtn.style.marginTop = "8px";
      applyBtn.addEventListener("click", () => {
        unlockAudioElement();
        T.engine = "ext";
        T.extFallbackNotified = false;
        T.lastError = "";
        savePrefs();
        clearPrefetch();
        if (T.hooks.closeSheet) T.hooks.closeSheet();
        playCurrent();
      });
      list.append(applyBtn);
      body.append(list);
      return;
    }

    if (hasAndroidTtsBridge()) {
      const nStatus = getAndroidNativeTtsStatus();
      if (nStatus !== "ready" || !isAndroidNativeTts()) {
        const stBar = mk("div", "tts-dock-pills");
        stBar.style.margin = "8px 0";
        const retryBtn = mk("button", "tts-pill active", "🔄 重试初始化");
        retryBtn.type = "button";
        retryBtn.addEventListener("click", () => {
          retryAndroidNativeTts();
          showMsg("正在重新初始化手机系统朗读引擎…", 1600);
          setTimeout(() => { if (body.isConnected) renderVoiceSheetBody(body); }, 1500);
        });
        const setBtn = mk("button", "tts-pill", "⚙️ 系统文字转语音设置");
        setBtn.type = "button";
        setBtn.addEventListener("click", () => {
          try { window.AgyAndroid.openSystemTtsSettings(); } catch (_) {}
        });
        stBar.append(retryBtn, setBtn);
        body.append(
          mk(
            "div",
            "entity-sub",
            nStatus === "failed"
              ? "⚠️ 未检测到可用的手机「文字转语音」引擎。请在系统设置中安装/启用引擎（如 MultiTTS / SherpaTTS / 讲讯飞语音）后点「重试」，或切换「✨ Edge」。" + (T.lastError ? "（" + T.lastError + "）" : "")
              : "⏳ 手机系统朗读引擎正在初始化…若长时间无响应，请点「重试」或前往系统设置检查默认引擎。"
          ),
          stBar
        );
        if (nStatus !== "failed") {
          setTimeout(() => {
            if (body.isConnected && body.dataset.ttsVoiceSheet === "1" && T.engine === "system" && isAndroidNativeTts()) {
              renderVoiceSheetBody(body);
            }
          }, 1200);
        }
        return;
      }
      const info = getAndroidNativeTtsInfo();
      const topBar = mk("div", "tts-dock-pills");
      topBar.style.margin = "6px 0 8px";
      const openSysBtn = mk("button", "tts-pill active", "⚙️ 切换手机离线引擎（MultiTTS / SherpaTTS）");
      openSysBtn.type = "button";
      openSysBtn.addEventListener("click", () => {
        try { window.AgyAndroid.openSystemTtsSettings(); } catch (_) {}
      });
      topBar.append(openSysBtn);
      body.append(
        mk("div", "entity-sub", "⚡ 安卓原生离线听书（<50ms 零延迟）：可直接调用手机系统语音及 MultiTTS / SherpaTTS / 讯飞等第三方离线高拟真语音包！" + (info.engine ? (" 当前引擎：" + info.engine) : "")),
        topBar
      );

      const addNativeRow = (label, sub, badge, voiceName) => {
        const isCur = T.nativeVoiceName === voiceName;
        const row = mk("div", "voice-row" + (isCur ? " active" : ""));
        const pickBtn = mk("button", "voice-pick-btn");
        pickBtn.type = "button";
        const main = mk("div", "toc-item-main");
        main.append(mk("span", "toc-item-title", label), mk("span", "toc-item-sub", sub));
        pickBtn.append(main);
        if (badge) pickBtn.append(mk("span", "toc-item-badge", badge));
        pickBtn.addEventListener("click", () => {
          T.nativeVoiceName = voiceName;
          T.engine = "system";
          T.lastError = "";
          savePrefs();
          if (T.hooks.closeSheet) T.hooks.closeSheet();
          showMsg("⚡ 已切换手机离线音色：" + label, 1800);
          if (T.playing || T.open) playCurrent();
          else renderDock();
        });
        const testBtn = mk("button", "voice-test-btn", "▶ 试听");
        testBtn.type = "button";
        testBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (T.playing) pause();
          try {
            window.AgyAndroid.speakNativeTts("你好呀，这是手机原生离线零延迟语音的试听效果。", voiceName, Number(T.rate || 1.0), "preview_" + Date.now());
          } catch (_) {}
        });
        row.append(pickBtn, testBtn);
        list.append(row);
      };

      addNativeRow("⚡ 系统当前默认离线音色", "跟随手机「文字转语音」默认引擎与音色", "零延迟", "");
      info.voices.slice(0, 60).forEach((v) => {
        const badge = v.networkRequired ? "☁️ 在线" : "⚡ 离线";
        addNativeRow(
          formatAndroidVoiceLabel(v),
          (v.displayLocale || v.locale || "中文") + " · " + v.name,
          badge,
          String(v.name || "")
        );
      });
      body.append(list);
      return;
    }

    const allVoices = getSortedVoices();
    const zhVoices = allVoices.filter((v) => voiceRank(v) < 90);
    const listVoices = zhVoices.length ? zhVoices : allVoices.slice(0, 30);

    const addSystemVoiceRow = (label, sub, badge, uri, voiceObj) => {
      const isCur = T.voiceURI === uri;
      const row = mk("div", "voice-row" + (isCur ? " active" : ""));
      const pickBtn = mk("button", "voice-pick-btn");
      pickBtn.type = "button";
      const main = mk("div", "toc-item-main");
      main.append(mk("span", "toc-item-title", label), mk("span", "toc-item-sub", sub));
      pickBtn.append(main);
      if (badge) pickBtn.append(mk("span", "toc-item-badge", badge));
      pickBtn.addEventListener("click", () => {
        T.voiceURI = uri;
        T.engine = "system";
        T.lastError = "";
        savePrefs();
        if (T.hooks.closeSheet) T.hooks.closeSheet();
        showMsg("已切换音色：" + label, 1800);
        if (T.playing || T.open) playCurrent();
        else renderDock();
      });

      const testBtn = mk("button", "voice-test-btn", "▶ 试听");
      testBtn.type = "button";
      testBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        previewVoice(voiceObj || pickChineseVoice());
      });

      row.append(pickBtn, testBtn);
      list.append(row);
    };

    const autoBest = (() => {
      const saved = T.voiceURI;
      T.voiceURI = "";
      const best = pickChineseVoice();
      T.voiceURI = saved;
      return best;
    })();
    addSystemVoiceRow(
      "✨ 自动优选（与卷轴一致）",
      autoBest ? ("当前自动命中：" + friendlyVoiceName(autoBest)) : "自动挑选最自然的中文语音",
      autoBest ? voiceTagText(autoBest) : "推荐",
      "",
      autoBest
    );

    listVoices.slice(0, 45).forEach((v) => {
      addSystemVoiceRow(
        friendlyVoiceName(v),
        v.name + " (" + v.lang + ")",
        voiceTagText(v),
        v.voiceURI,
        v
      );
    });

    if (!listVoices.length) {
      list.append(mk("div", "entity-sub", "当前浏览器尚未返回系统语音列表，建议切换为「✨ Edge 高清」。"));
    }
    body.append(
      mk("div", "entity-sub", "使用设备本地/系统自带 TTS 引擎（部分手机浏览器需系统预装中文语音包；若无声请切换上方「✨ Edge 高清」）。"),
      list
    );
  }

  async function fetchEdgeAudio(text, sessionToken, signal, voiceOverride) {
    const voice = String(voiceOverride || T.edgeVoice || DEFAULT_EDGE_VOICE);
    let resp = await fetch("/api/tts/edge/speak", {
      method: "POST",
      credentials: "same-origin",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice, rate: T.rate }),
    });
    if (resp.status === 405) {
      const qs = new URLSearchParams({ text, voice, rate: String(T.rate) });
      resp = await fetch("/api/tts/edge/speak?" + qs.toString(), {
        method: "GET",
        credentials: "same-origin",
        signal,
      });
    }
    if (!resp.ok) {
      let detail = "HTTP " + resp.status;
      try {
        const errJson = await resp.json();
        if (errJson && (errJson.error || errJson.detail)) detail = String(errJson.error || errJson.detail);
      } catch (_) {}
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }

    const ctype = String(resp.headers.get("Content-Type") || "").toLowerCase();
    let blob = null;
    if (ctype.includes("application/json")) {
      const data = await resp.json().catch(() => ({}));
      if (!data || data.ok === false || !data.audio_url) {
        throw new Error((data && (data.error || data.reason)) || "Edge 语音返回无效响应");
      }
      const audioResp = await fetch(data.audio_url, { credentials: "same-origin", signal });
      if (!audioResp.ok) throw new Error("音频拉取失败 (" + audioResp.status + ")");
      blob = await audioResp.blob();
    } else {
      blob = await resp.blob();
    }

    if (!blob || blob.size <= 0) {
      throw new Error("未收到有效音频流");
    }
    const blobUrl = URL.createObjectURL(blob);
    if (sessionToken !== T.sessionToken || (signal && signal.aborted)) {
      try { URL.revokeObjectURL(blobUrl); } catch (_) {}
      return null;
    }
    return blobUrl;
  }

  async function fetchExtAudio(text, sessionToken, signal) {
    const resp = await fetch("/api/ext/voice/speak", {
      method: "POST",
      credentials: "same-origin",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, actor: "", mood: "normal", bypass_quotes_filter: true }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok || data.disabled || data.skipped || !data.audio_url) {
      throw new Error(data.error || data.reason || ("扩展语音不可用 (" + resp.status + ")"));
    }
    const audioResp = await fetch(data.audio_url, { credentials: "same-origin", signal });
    if (!audioResp.ok) throw new Error("音频拉取失败 (" + audioResp.status + ")");
    const blob = await audioResp.blob();
    if (!blob || blob.size <= 0) throw new Error("扩展语音返回空音频");
    const blobUrl = URL.createObjectURL(blob);
    if (sessionToken !== T.sessionToken || (signal && signal.aborted)) {
      try { URL.revokeObjectURL(blobUrl); } catch (_) {}
      return null;
    }
    return blobUrl;
  }

  function ensurePrefetch(segIdx, sessionToken) {
    const backendEng = (T.engine === "auto" || T.engine === "edge") ? "edge" : (T.engine === "ext" ? "ext" : "");
    if (!backendEng || segIdx < 0 || segIdx >= T.segments.length) return;
    if (sessionToken !== T.sessionToken) return;
    const voice = backendEng === "edge" ? T.edgeVoice : "";
    const rate = backendEng === "edge" ? T.rate : 1.0;
    const existing = T.prefetch.get(segIdx);
    if (existing && existing.sessionToken === sessionToken && existing.engine === backendEng && existing.voice === voice && existing.rate === rate) return;
    if (existing) {
      if (existing.ctrl) { try { existing.ctrl.abort(); } catch (_) {} }
      if (existing.blobUrl) { try { URL.revokeObjectURL(existing.blobUrl); } catch (_) {} }
      T.prefetch.delete(segIdx);
    }

    const seg = T.segments[segIdx];
    const ctrl = new AbortController();
    const entry = { sessionToken, engine: backendEng, voice, rate, blobUrl: "", ctrl, promise: null };
    const fetcher = backendEng === "edge"
      ? fetchEdgeAudio(seg.text, sessionToken, ctrl.signal, voice)
      : fetchExtAudio(seg.text, sessionToken, ctrl.signal);

    entry.promise = fetcher
      .then((url) => {
        entry.blobUrl = url || "";
        return entry.blobUrl;
      })
      .catch((err) => {
        if (T.prefetch.get(segIdx) === entry) T.prefetch.delete(segIdx);
        if (err && err.name === "AbortError") return "";
        throw err;
      });
    // Prevent unhandledrejection when a prefetched segment is aborted or fails before being awaited
    entry.promise.catch(() => {});
    T.prefetch.set(segIdx, entry);
  }

  async function playAudioBlob(blobUrl, opts) {
    const options = opts || {};
    const el = getAudioEl();
    releaseActiveBlobUrl();
    T.activeBlobUrl = blobUrl;
    el.dataset.unlocking = "0";
    el.muted = false;
    el.onended = options.onEnded || null;
    el.onerror = options.onError || null;
    el.src = blobUrl;
    el.playbackRate = Number(options.playbackRate || 1.0);
    await el.play();
  }

  function updateMediaSession() {
    if (!("mediaSession" in navigator)) return;
    try {
      const info = T.hooks && T.hooks.getMeta ? T.hooks.getMeta() : {};
      if (typeof window.MediaMetadata === "function") {
        navigator.mediaSession.metadata = new window.MediaMetadata({
          title: info.chapterTitle || "AGY-Tavern 听书",
          artist: info.bookTitle || "AGY-Tavern",
          album: "极简阅读器",
        });
      }
      navigator.mediaSession.playbackState = T.playing ? "playing" : (T.paused ? "paused" : "none");
    } catch (_) {}
  }

  function bindMediaSessionHandlers() {
    if (!("mediaSession" in navigator)) return;
    const safeSet = (act, fn) => { try { navigator.mediaSession.setActionHandler(act, fn); } catch (_) {} };
    safeSet("play", () => { if (!T.playing) resumeOrStart(); });
    safeSet("pause", () => { if (T.playing) pause(); });
    safeSet("stop", () => stop(true));
    safeSet("previoustrack", () => prevSegment());
    safeSet("nexttrack", () => nextSegment());
  }

  function stopWithError(msg, toastMs) {
    T.token += 1;
    T.playing = false;
    T.paused = false;
    T.lastError = String(msg || "朗读失败");
    clearSpeechRefs();
    clearHighlight();
    updateMediaSession();
    renderDock();
    showMsg("⚠️ " + T.lastError, toastMs || 5200);
  }

  function handleBlobEngineFailure(fromEngine, err, seg, token) {
    if (token !== T.token || !T.playing) return;
    const isAutoplayBlocked =
      err && (err.name === "NotAllowedError" || /notallowederror|autoplay|user didn't interact/i.test(String(err.message || "")));
    const reason = isAutoplayBlocked
      ? formatAudioPlayError(err)
      : ((err && err.message) ? String(err.message) : "服务不可用");
    const label = fromEngine === "edge" ? "Edge 朗读" : "扩展语音";

    // Autoplay blocked by mobile browser: never fall back to Web Speech; tell user clearly
    if (isAutoplayBlocked) {
      stopWithError(reason, 4800);
      return;
    }

    // In "ext" mode, prefer falling back to Edge backend before giving up
    if (fromEngine === "ext") {
      showMsg("扩展语音不可用（" + reason + "），正在尝试内置 Edge 朗读…", 3000);
      speakBlobEngine("edge", seg, token, { allowSystemFallback: true, prevReason: label + "失败：" + reason });
      return;
    }

    // In "auto" mode only: fall back to system Web Speech ONLY when browser actually supports it
    const canFallbackSystem = T.engine === "auto" && isSystemSpeechSupported();
    if (canFallbackSystem) {
      if (!T.edgeFallbackNotified) {
        T.edgeFallbackNotified = true;
        showMsg(label + "不可用（" + reason + "），已临时改用系统朗读", 4200);
      }
      speakSystem(seg, token, false, { fallbackReason: label + "失败（" + reason + "）" });
      return;
    }

    // Strict "edge" mode OR mobile browser without Web Speech: report REAL backend error directly!
    stopWithError(label + "失败：" + reason, 5500);
  }

  function onSegmentFinished(token) {
    if (token !== T.token || !T.playing) return;
    if (T.idx + 1 < T.segments.length) {
      T.idx += 1;
      playCurrent({ fromAutoNext: true });
    } else if (T.hooks && T.hooks.onChapterEnd) {
      T.hooks.onChapterEnd();
    } else {
      T.playing = false;
      T.paused = false;
      clearHighlight();
      updateMediaSession();
      renderDock();
    }
  }

  function speakSystem(seg, token, delayAfterCancel, opts) {
    const options = opts || {};
    if (isAndroidNativeTts()) {
      const startNative = () => {
        if (token !== T.token || !T.playing) return;
        const uttId = "agy_ntts_" + token + "_" + T.idx + "_" + Date.now();
        T.nativeUttId = uttId;
        T.nativeToken = token;
        try {
          const ok = window.AgyAndroid.speakNativeTts(seg.text, T.nativeVoiceName || "", Number(T.rate || 1.0), uttId);
          if (!ok) {
            T.nativeUttId = "";
            stopWithError("手机原生 TTS 启动失败，请检查系统文字转语音引擎", 4800);
          }
        } catch (err) {
          T.nativeUttId = "";
          stopWithError("手机原生 TTS 异常：" + ((err && err.message) || "未知错误"), 4800);
        }
      };
      if (delayAfterCancel) {
        T.speechTimer = setTimeout(() => { T.speechTimer = null; startNative(); }, 30);
      } else {
        startNative();
      }
      return;
    }
    if (hasAndroidTtsBridge()) {
      // Native bridge present but engine not ready yet: wait briefly instead of claiming "browser unsupported".
      if (getAndroidNativeTtsStatus() !== "failed") {
        let tries = 0;
        showMsg("⏳ 正在初始化手机系统朗读引擎…", 1600);
        const pollNative = () => {
          T.speechTimer = null;
          if (token !== T.token || !T.playing) return;
          if (isAndroidNativeTts()) { speakSystem(seg, token, false, opts); return; }
          tries += 1;
          if (tries >= 20 || getAndroidNativeTtsStatus() === "failed") {
            stopWithError("手机系统朗读引擎未就绪：请在音色设置里点「重试」或「⚙️ 系统文字转语音设置」，也可切换「✨ Edge」", 6000);
            return;
          }
          T.speechTimer = setTimeout(pollNative, 200);
        };
        T.speechTimer = setTimeout(pollNative, 150);
        return;
      }
      stopWithError("未检测到手机「文字转语音」引擎：请在系统设置安装/启用引擎（如 MultiTTS）后重试，或切换「✨ Edge」", 6000);
      return;
    }
    if (!isSystemSpeechSupported()) {
      const msg = options.fallbackReason
        ? options.fallbackReason
        : "当前浏览器不支持系统语音朗读，请切换「⚡ 自动」或「✨ Edge」";
      stopWithError(msg, 5200);
      return;
    }

    const startSpeak = () => {
      if (token !== T.token || !T.playing) return;
      const utt = new window.SpeechSynthesisUtterance(seg.text);
      const voice = pickChineseVoice();
      if (voice) utt.voice = voice;
      utt.lang = (voice && voice.lang) || "zh-CN";
      utt.rate = T.rate;

      currentUtterance = utt;
      UTTERANCE_POOL.push(utt);
      if (UTTERANCE_POOL.length > 8) UTTERANCE_POOL.shift();

      const releaseUtt = () => {
        const idx = UTTERANCE_POOL.indexOf(utt);
        if (idx >= 0) UTTERANCE_POOL.splice(idx, 1);
        if (currentUtterance === utt) currentUtterance = null;
        utt.onend = null;
        utt.onerror = null;
      };

      utt.onend = () => {
        releaseUtt();
        onSegmentFinished(token);
      };

      utt.onerror = (ev) => {
        releaseUtt();
        const errName = String((ev && ev.error) || "").toLowerCase();
        // Intentional cancel/interrupt from stop(), pause(), or segment switch
        if (errName === "canceled" || errName === "interrupted" || T.cancelingSpeech) {
          return;
        }
        if (token !== T.token || !T.playing) return;

        // Fatal engine/permission/voice error: STOP loop immediately instead of skipping chapter!
        const detail = formatSpeechError(errName);
        const combined = options.fallbackReason
          ? (options.fallbackReason + "；" + detail)
          : (detail + "，建议切换「⚡ 自动」或「✨ Edge」高清朗读");
        stopWithError(combined, 5500);
      };

      try {
        window.speechSynthesis.speak(utt);
      } catch (err) {
        releaseUtt();
        const errText = (err && err.message) || "未知错误";
        const combined = options.fallbackReason
          ? (options.fallbackReason + "；系统朗读启动失败：" + errText)
          : ("系统朗读启动失败：" + errText + "，请切换「⚡ 自动」或「✨ Edge」");
        stopWithError(combined, 5200);
      }
    };

    if (delayAfterCancel) {
      T.speechTimer = setTimeout(() => {
        T.speechTimer = null;
        startSpeak();
      }, 50);
    } else {
      startSpeak();
    }
  }

  function sleepMs(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function fetchBlobWithRetry(engine, seg, segIdx, token, sessionToken) {
    let lastErr = null;
    for (let attempt = 0; attempt < 3; attempt++) {
      if (token !== T.token || !T.playing) return "";
      let blobUrl = "";
      try {
        if (attempt === 0) {
          let entry = T.prefetch.get(segIdx);
          if (!entry || entry.engine !== engine || entry.sessionToken !== sessionToken) {
            if ((engine === "edge" && (T.engine === "auto" || T.engine === "edge")) || (engine === "ext" && T.engine === "ext")) {
              ensurePrefetch(segIdx, sessionToken);
              entry = T.prefetch.get(segIdx);
            } else {
              entry = null;
            }
          }
          if (entry) {
            T.activeAbortCtrl = entry.ctrl;
            blobUrl = await entry.promise;
            if (T.prefetch.get(segIdx) === entry) {
              entry.blobUrl = "";
              T.prefetch.delete(segIdx);
            }
          } else {
            const ctrl = new AbortController();
            T.activeAbortCtrl = ctrl;
            blobUrl = engine === "edge"
              ? await fetchEdgeAudio(seg.text, sessionToken, ctrl.signal, T.edgeVoice)
              : await fetchExtAudio(seg.text, sessionToken, ctrl.signal);
          }
        } else {
          // Retry with a fresh request bypassing any stale prefetch state
          await sleepMs(attempt === 1 ? 350 : 900);
          if (token !== T.token || !T.playing) return "";
          const ctrl = new AbortController();
          T.activeAbortCtrl = ctrl;
          blobUrl = engine === "edge"
            ? await fetchEdgeAudio(seg.text, sessionToken, ctrl.signal, T.edgeVoice)
            : await fetchExtAudio(seg.text, sessionToken, ctrl.signal);
        }
        if (token !== T.token || !T.playing) {
          if (blobUrl) { try { URL.revokeObjectURL(blobUrl); } catch (_) {} }
          return "";
        }
        if (blobUrl) return blobUrl;
        lastErr = new Error("未获取到音频");
      } catch (err) {
        if (err && err.name === "AbortError") throw err;
        lastErr = err;
        // 400 (bad/empty text) doesn't benefit from retries
        if (err && Number(err.status) === 400) break;
      }
    }
    throw lastErr || new Error("未获取到音频");
  }

  async function speakBlobEngine(engine, seg, token, opts) {
    const options = opts || {};
    const sessionToken = T.sessionToken;
    const curIdx = T.idx;
    try {
      prunePrefetchWindow(curIdx, curIdx + 3);
      if (T.engine === "auto" || T.engine === "edge" || T.engine === "ext") {
        ensurePrefetch(curIdx + 1, sessionToken);
        ensurePrefetch(curIdx + 2, sessionToken);
      }

      const blobUrl = await fetchBlobWithRetry(engine, seg, curIdx, token, sessionToken);
      if (token !== T.token || !T.playing) {
        if (blobUrl) { try { URL.revokeObjectURL(blobUrl); } catch (_) {} }
        return;
      }
      if (!blobUrl) throw new Error("未获取到音频");

      T.consecutiveErrors = 0;
      await playAudioBlob(blobUrl, {
        playbackRate: engine === "edge" ? 1.0 : T.rate,
        onEnded: () => {
          releaseActiveBlobUrl();
          onSegmentFinished(token);
        },
        onError: () => {
          releaseActiveBlobUrl();
          if (token !== T.token || !T.playing) return;
          handleBlobEngineFailure(engine, new Error("音频解码或播放失败"), seg, token);
        },
      });
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (token !== T.token || !T.playing) return;
      if (options.prevReason) {
        const curMsg = formatAudioPlayError(err);
        stopWithError(options.prevReason + "；Edge 朗读也失败：" + curMsg, 5500);
        return;
      }
      // Single bad/empty segment in a multi-segment chapter: skip smoothly instead of halting playback
      const isAutoplayBlocked =
        err && (err.name === "NotAllowedError" || /notallowederror|autoplay|user didn't interact/i.test(String(err.message || "")));
      if (!isAutoplayBlocked && engine === "edge" && curIdx + 1 < T.segments.length && T.consecutiveErrors < 1) {
        T.consecutiveErrors += 1;
        onSegmentFinished(token);
        return;
      }
      handleBlobEngineFailure(engine, err, seg, token);
    }
  }

  function playCurrent(opts) {
    const options = opts || {};
    if (!T.segments.length) {
      T.segments = buildSegments();
      T.idx = 0;
    }
    if (!T.segments.length) {
      showMsg("当前页没有可朗读的正文");
      return;
    }
    T.idx = Math.max(0, Math.min(T.segments.length - 1, T.idx));
    T.lastError = "";
    if (!options.fromAutoNext) T.consecutiveErrors = 0;
    const token = ++T.token;

    const didCancelSpeech = stopAudioOnly({
      skipSpeechCancel: Boolean(options.fromAutoNext && T.engine === "system"),
      keepAudioSrc: Boolean(options.fromAutoNext && T.engine !== "system"),
    });

    T.playing = true;
    T.paused = false;
    const seg = T.segments[T.idx];
    highlightSegment(seg);
    updateMediaSession();
    renderDock();

    if (T.engine === "auto" || T.engine === "edge") {
      speakBlobEngine("edge", seg, token);
    } else if (T.engine === "ext") {
      speakBlobEngine("ext", seg, token);
    } else {
      speakSystem(seg, token, didCancelSpeech);
    }
  }

  function pause() {
    T.token += 1;
    T.playing = false;
    T.paused = true;
    stopAudioOnly();
    updateMediaSession();
    renderDock();
  }

  function resumeOrStart() {
    if (T.engine !== "system") unlockAudioElement();
    if (!T.segments.length) T.segments = buildSegments();
    playCurrent();
  }

  function prevSegment() {
    if (T.engine !== "system") unlockAudioElement();
    if (!T.segments.length) T.segments = buildSegments();
    if (T.idx > 0) {
      T.idx -= 1;
      playCurrent();
    } else if (T.hooks && T.hooks.onPrevChapter) {
      T.hooks.onPrevChapter();
    }
  }

  function nextSegment() {
    if (T.engine !== "system") unlockAudioElement();
    if (!T.segments.length) T.segments = buildSegments();
    if (T.idx + 1 < T.segments.length) {
      T.idx += 1;
      playCurrent();
    } else if (T.hooks && T.hooks.onChapterEnd) {
      T.hooks.onChapterEnd();
    }
  }

  function cycleRate() {
    const pos = RATES.indexOf(T.rate);
    T.rate = RATES[(pos + 1) % RATES.length];
    savePrefs();
    if (T.engine === "auto" || T.engine === "edge") {
      clearPrefetch();
      if (T.playing) {
        unlockAudioElement();
        playCurrent();
        return;
      }
    } else if (T.engine === "ext" && T.audio && T.playing) {
      T.audio.playbackRate = T.rate;
    } else if (T.playing) {
      playCurrent();
      return;
    }
    renderDock();
  }

  function clearSleepTimer() {
    if (T.sleepInterval) {
      clearInterval(T.sleepInterval);
      T.sleepInterval = null;
    }
    T.sleepMins = 0;
    T.sleepEndAt = 0;
  }

  function cycleSleepTimer() {
    const pos = TIMERS.indexOf(T.sleepMins);
    const next = TIMERS[(pos + 1) % TIMERS.length];
    clearSleepTimer();
    T.sleepMins = next;
    if (next > 0) {
      T.sleepEndAt = Date.now() + next * 60000;
      T.sleepInterval = setInterval(() => {
        if (!T.open || !T.sleepEndAt) { clearSleepTimer(); return; }
        if (Date.now() >= T.sleepEndAt) {
          clearSleepTimer();
          pause();
          showMsg("⏰ 定时听书已到点，已自动暂停", 3200);
        } else {
          renderDock();
        }
      }, 15000);
    }
    renderDock();
  }

  function toggleEngine() {
    const pos = ENGINES.indexOf(T.engine);
    T.engine = ENGINES[(pos + 1) % ENGINES.length];
    T.lastError = "";
    if (T.engine === "auto" || T.engine === "edge") T.edgeFallbackNotified = false;
    if (T.engine === "ext") T.extFallbackNotified = false;
    if (T.engine !== "system") unlockAudioElement();
    savePrefs();
    clearPrefetch();
    showMsg("已切换：" + engineDisplayName(T.engine), 1600);
    if (T.playing) playCurrent();
    else renderDock();
  }

  function setDockVisibility(visible) {
    const dock = $("ttsDock");
    const scroll = $("readerScroll");
    const topBtn = $("topTtsBtn");
    if (dock) {
      dock.classList.toggle("hidden", !visible);
      dock.setAttribute("aria-hidden", String(!visible));
    }
    if (scroll) scroll.classList.toggle("tts-open", Boolean(visible));
    if (topBtn) topBtn.classList.toggle("active", Boolean(visible));
  }

  function stop(closeUi) {
    T.token += 1;
    T.playing = false;
    T.paused = false;
    T.lastError = "";
    stopAudioOnly();
    clearPrefetch();
    clearHighlight();
    if (closeUi) {
      clearSleepTimer();
      T.open = false;
      T.segments = [];
      T.idx = 0;
      setDockVisibility(false);
    } else {
      renderDock();
    }
    updateMediaSession();
    if (closeUi && window.ReaderPager && window.ReaderPager.isPaged()) {
      window.ReaderPager.relayoutPreserve();
    }
  }

  function renderDock() {
    const dock = $("ttsDock");
    if (!dock || !T.open) return;
    while (dock.firstChild) dock.removeChild(dock.firstChild);

    const mk = (tag, cls, text, onClick, attrs) => {
      const el = document.createElement(tag);
      if (cls) el.className = cls;
      if (text !== undefined && text !== null) el.textContent = String(text);
      if (attrs) Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, String(v)));
      if (onClick) el.addEventListener("click", onClick);
      return el;
    };

    const total = Math.max(1, T.segments.length);
    const statusText = T.lastError
      ? ("⚠️ " + T.lastError)
      : ((T.playing ? "正在朗读 " : "已暂停 ") + (T.idx + 1) + "/" + total + " 段");
    const topRow = mk("div", "tts-dock-top");
    const ctrl = mk("div", "tts-dock-controls");
    ctrl.append(
      mk("button", "tts-btn", "⏮", prevSegment, { type: "button", title: "上一句", "aria-label": "上一句" }),
      mk("button", "tts-btn primary", T.playing ? "⏸" : "▶", () => (T.playing ? pause() : resumeOrStart()), { type: "button", title: T.playing ? "暂停" : "播放", "aria-label": T.playing ? "暂停" : "播放" }),
      mk("button", "tts-btn", "⏭", nextSegment, { type: "button", title: "下一句", "aria-label": "下一句" })
    );
    topRow.append(
      ctrl,
      mk("div", "tts-dock-status", statusText),
      mk("button", "tts-btn", "✕", () => stop(true), { type: "button", title: "退出听书", "aria-label": "退出听书" })
    );

    const remainMin = T.sleepEndAt ? Math.max(1, Math.ceil((T.sleepEndAt - Date.now()) / 60000)) : 0;
    const timerText = remainMin > 0 ? ("⏰ " + remainMin + "分") : "⏰ 定时";

    let voiceLabel = "🗣️ 扩展音色";
    if (T.engine === "auto" || T.engine === "edge") {
      voiceLabel = "🗣️ " + shortEdgeVoiceName(T.edgeVoice);
    } else if (T.engine === "system") {
      if (isAndroidNativeTts()) {
        const lbl = T.nativeVoiceName ? formatAndroidVoiceLabel({ name: T.nativeVoiceName }) : "离线声";
        voiceLabel = "⚡ " + (lbl.length > 6 ? lbl.slice(0, 6) : lbl);
      } else {
        voiceLabel = "🗣️ " + shortVoiceName(pickChineseVoice());
      }
    }

    const engineBadge =
      T.engine === "auto" ? "⚡ 自动"
        : (T.engine === "edge" ? "✨ Edge" : (T.engine === "ext" ? "🎙 扩展" : "🔊 系统"));
    const pillsRow = mk("div", "tts-dock-pills");
    pillsRow.append(
      mk("button", "tts-pill" + (T.engine !== "ext" ? " active" : ""), voiceLabel, openVoiceSheet, { type: "button", title: "选择朗读引擎与音色" }),
      mk("button", "tts-pill", "语速 " + T.rate + "x", cycleRate, { type: "button" }),
      mk("button", "tts-pill" + (remainMin > 0 ? " active" : ""), timerText, cycleSleepTimer, { type: "button" }),
      mk("button", "tts-pill" + (T.engine !== "system" ? " active" : ""), engineBadge, toggleEngine, { type: "button", title: "切换 自动 / Edge 高清 / 系统朗读 / 扩展语音" })
    );

    dock.append(topRow, pillsRow);
  }

  function startFromVisible() {
    if (T.engine !== "system") unlockAudioElement();
    T.segments = buildSegments();
    T.idx = 0;
    if (T.segments.length) {
      if (window.ReaderPager && window.ReaderPager.isPaged()) {
        const vp = $("pagedViewport");
        const leftBound = vp ? vp.getBoundingClientRect().left - 4 : 0;
        const rightBound = vp ? vp.getBoundingClientRect().right + 4 : window.innerWidth;
        const hitIdx = T.segments.findIndex((s) => {
          const r = s.el.getBoundingClientRect();
          return r.right > leftBound && r.left < rightBound;
        });
        if (hitIdx >= 0) T.idx = hitIdx;
      } else {
        const hitIdx = T.segments.findIndex((s) => {
          const r = s.el.getBoundingClientRect();
          return r.bottom >= 60;
        });
        if (hitIdx >= 0) T.idx = hitIdx;
      }
    }
    T.open = true;
    setDockVisibility(true);
    if (window.ReaderPager && window.ReaderPager.isPaged()) window.ReaderPager.relayoutPreserve();
    playCurrent();
  }

  window.ReaderTTS = {
    init(hooks) {
      T.hooks = hooks || {};
      loadPrefs();
      getAudioEl();
      bindMediaSessionHandlers();
      if (window.speechSynthesis && typeof window.speechSynthesis.getVoices === "function") {
        window.speechSynthesis.getVoices();
        if ("onvoiceschanged" in window.speechSynthesis) {
          window.speechSynthesis.onvoiceschanged = () => { if (T.open) renderDock(); };
        }
      }
      // Note: deliberately NOT binding `pagehide` so backgrounding / screen-lock on mobile keeps reading alive
    },
    toggle() {
      if (T.open) stop(true);
      else startFromVisible();
    },
    open() {
      if (!T.open) startFromVisible();
      else if (!T.playing) resumeOrStart();
    },
    stop(closeUi) { stop(Boolean(closeUi)); },
    isOpen() { return T.open; },
    isPlaying() { return T.playing; },
    onChapterChanged(autoContinue) {
      T.token += 1;
      stopAudioOnly();
      clearPrefetch();
      clearHighlight();
      if (!T.open) return;
      T.segments = buildSegments();
      T.idx = 0;
      if (autoContinue) playCurrent();
      else renderDock();
    },
  };
})();
