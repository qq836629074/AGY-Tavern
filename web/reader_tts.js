(function () {
  "use strict";

  const TTS_PREFS_KEY = "agy_reader_tts_v1";
  const TAVERN_TTS_KEY = "agy_tavern_tts_v1";
  const RATES = [0.8, 1.0, 1.25, 1.5, 2.0];
  const TIMERS = [0, 15, 30, 60];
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

  const T = {
    open: false,
    playing: false,
    paused: false,
    engine: "system",
    voiceURI: "",
    rate: 1.0,
    sleepMins: 0,
    sleepEndAt: 0,
    sleepInterval: null,
    segments: [],
    idx: 0,
    token: 0,
    activeEl: null,
    audio: null,
    prefetch: new Map(),
    extFallbackNotified: false,
    hooks: null,
  };

  const $ = (id) => document.getElementById(id);

  function loadPrefs() {
    try {
      const p = JSON.parse(localStorage.getItem(TTS_PREFS_KEY) || "null");
      if (p && typeof p === "object") {
        if (p.engine === "ext" || p.engine === "system") T.engine = p.engine;
        if (RATES.includes(Number(p.rate))) T.rate = Number(p.rate);
        if (typeof p.voiceURI === "string") T.voiceURI = p.voiceURI;
      }
    } catch (_) {}
    if (!T.voiceURI) {
      try {
        const tp = JSON.parse(localStorage.getItem(TAVERN_TTS_KEY) || "null");
        if (tp && typeof tp.voiceURI === "string" && tp.voiceURI) T.voiceURI = tp.voiceURI;
      } catch (_) {}
    }
  }

  function savePrefs() {
    try {
      localStorage.setItem(TTS_PREFS_KEY, JSON.stringify({ engine: T.engine, rate: T.rate, voiceURI: T.voiceURI }));
    } catch (_) {}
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

  function buildSegments() {
    const art = $("readerArticle");
    if (!art) return [];
    const nodes = Array.from(art.querySelectorAll(".chapter-heading, .novel-para, .turn-ai-body p"));
    const segs = [];
    nodes.forEach((el) => {
      const text = (el.textContent || "").trim();
      if (!text) return;
      const chunks = splitSentences(text, 150);
      chunks.forEach((chunk) => segs.push({ el, text: chunk }));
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
    T.prefetch.forEach((entry) => {
      if (entry && entry.blobUrl) {
        try { URL.revokeObjectURL(entry.blobUrl); } catch (_) {}
      }
    });
    T.prefetch.clear();
  }

  function stopAudioOnly() {
    if (T.audio) {
      try {
        T.audio.onended = null;
        T.audio.onerror = null;
        T.audio.pause();
        T.audio.removeAttribute("src");
        T.audio.load();
      } catch (_) {}
      T.audio = null;
    }
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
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

  function previewVoice(voiceObj) {
    if (!window.speechSynthesis || typeof window.SpeechSynthesisUtterance !== "function") return;
    const wasPlaying = T.playing;
    if (wasPlaying) pause();
    try { window.speechSynthesis.cancel(); } catch (_) {}
    const utt = new window.SpeechSynthesisUtterance("你好呀，这是当前的朗读音色试听效果。");
    if (voiceObj) utt.voice = voiceObj;
    utt.lang = (voiceObj && voiceObj.lang) || "zh-CN";
    utt.rate = T.rate;
    window.speechSynthesis.speak(utt);
  }

  function openVoiceSheet() {
    if (!T.hooks || !T.hooks.openSheet) return;
    const allVoices = getSortedVoices();
    const zhVoices = allVoices.filter((v) => voiceRank(v) < 90);
    const listVoices = zhVoices.length ? zhVoices : allVoices.slice(0, 30);

    T.hooks.openSheet("🗣️ 选择朗读音色", (body) => {
      const mk = (tag, cls, text) => {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (text !== undefined && text !== null) el.textContent = String(text);
        return el;
      };
      const list = mk("div", "toc-list");

      const addVoiceRow = (label, sub, badge, uri, voiceObj) => {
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
          savePrefs();
          if (T.hooks.closeSheet) T.hooks.closeSheet();
          if (T.hooks.showToast) T.hooks.showToast("已切换音色：" + label, 1800);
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
      addVoiceRow(
        "✨ 自动优选（与卷轴一致）",
        autoBest ? ("当前自动命中：" + friendlyVoiceName(autoBest)) : "自动挑选最自然的中文语音",
        autoBest ? voiceTagText(autoBest) : "推荐",
        "",
        autoBest
      );

      listVoices.slice(0, 45).forEach((v) => {
        addVoiceRow(
          friendlyVoiceName(v),
          v.name + " (" + v.lang + ")",
          voiceTagText(v),
          v.voiceURI,
          v
        );
      });

      if (!listVoices.length) {
        list.append(mk("div", "entity-sub", "当前浏览器尚未返回系统语音列表，请稍候重试或切换为「扩展语音」。"));
      }
      body.append(
        mk("div", "entity-sub", "已按「✨ 自然在线神经网络 → 本地女声 → 其他」排序（Edge 桌面端内置晓晓/云希等多款自然人声；手机端可按系统语音包切换，或在完整版接入扩展语音）。"),
        list
      );
    }, "toc-half-sheet");
  }

  async function fetchExtAudio(text, token) {
    const resp = await fetch("/api/ext/voice/speak", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, actor: "", mood: "normal", bypass_quotes_filter: true }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok || data.disabled || data.skipped || !data.audio_url) {
      throw new Error(data.error || data.reason || ("扩展语音不可用 (" + resp.status + ")"));
    }
    const audioResp = await fetch(data.audio_url, { credentials: "same-origin" });
    if (!audioResp.ok) throw new Error("音频拉取失败 (" + audioResp.status + ")");
    const blob = await audioResp.blob();
    const blobUrl = URL.createObjectURL(blob);
    if (token !== T.token) {
      try { URL.revokeObjectURL(blobUrl); } catch (_) {}
      return null;
    }
    return blobUrl;
  }

  function ensurePrefetch(segIdx, token) {
    if (T.engine !== "ext" || segIdx < 0 || segIdx >= T.segments.length) return;
    if (T.prefetch.has(segIdx)) return;
    const seg = T.segments[segIdx];
    const entry = { blobUrl: "", promise: null };
    entry.promise = fetchExtAudio(seg.text, token)
      .then((url) => { entry.blobUrl = url || ""; return entry.blobUrl; })
      .catch((err) => { T.prefetch.delete(segIdx); throw err; });
    T.prefetch.set(segIdx, entry);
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

  function fallbackToSystem(reason) {
    T.engine = "system";
    savePrefs();
    clearPrefetch();
    if (!T.extFallbackNotified) {
      T.extFallbackNotified = true;
      if (T.hooks && T.hooks.showToast) {
        T.hooks.showToast("扩展语音不可用（" + reason + "），已自动切换系统朗读", 3400);
      }
    }
    renderDock();
  }

  function onSegmentFinished(token) {
    if (token !== T.token || !T.playing) return;
    if (T.idx + 1 < T.segments.length) {
      T.idx += 1;
      playCurrent();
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

  function speakSystem(seg, token) {
    if (!window.speechSynthesis || typeof window.SpeechSynthesisUtterance !== "function") {
      T.playing = false;
      renderDock();
      if (T.hooks && T.hooks.showToast) T.hooks.showToast("当前浏览器不支持系统语音朗读", 3200);
      return;
    }
    try { window.speechSynthesis.cancel(); } catch (_) {}
    const utt = new window.SpeechSynthesisUtterance(seg.text);
    const voice = pickChineseVoice();
    if (voice) utt.voice = voice;
    utt.lang = (voice && voice.lang) || "zh-CN";
    utt.rate = T.rate;
    utt.onend = () => onSegmentFinished(token);
    utt.onerror = (ev) => {
      if (token !== T.token || !T.playing) return;
      const errName = (ev && ev.error) || "";
      if (errName === "canceled" || errName === "interrupted") return;
      onSegmentFinished(token);
    };
    window.speechSynthesis.speak(utt);
  }

  async function speakExt(seg, token) {
    try {
      let entry = T.prefetch.get(T.idx);
      if (!entry) {
        ensurePrefetch(T.idx, token);
        entry = T.prefetch.get(T.idx);
      }
      ensurePrefetch(T.idx + 1, token);
      const blobUrl = entry ? await entry.promise : "";
      if (token !== T.token || !T.playing) return;
      if (!blobUrl) throw new Error("未获取到音频");

      const audio = new Audio(blobUrl);
      audio.playbackRate = T.rate;
      T.audio = audio;
      audio.onended = () => {
        const used = T.prefetch.get(T.idx);
        if (used && used.blobUrl) {
          try { URL.revokeObjectURL(used.blobUrl); } catch (_) {}
        }
        T.prefetch.delete(T.idx);
        onSegmentFinished(token);
      };
      audio.onerror = () => {
        if (token !== T.token || !T.playing) return;
        fallbackToSystem("音频播放失败");
        speakSystem(seg, token);
      };
      await audio.play();
    } catch (err) {
      if (token !== T.token || !T.playing) return;
      fallbackToSystem((err && err.message) || "接口未配置");
      speakSystem(seg, token);
    }
  }

  function playCurrent() {
    if (!T.segments.length) {
      T.segments = buildSegments();
      T.idx = 0;
    }
    if (!T.segments.length) {
      if (T.hooks && T.hooks.showToast) T.hooks.showToast("当前页没有可朗读的正文");
      return;
    }
    T.idx = Math.max(0, Math.min(T.segments.length - 1, T.idx));
    const token = ++T.token;
    stopAudioOnly();
    T.playing = true;
    T.paused = false;
    const seg = T.segments[T.idx];
    highlightSegment(seg);
    updateMediaSession();
    renderDock();
    if (T.engine === "ext") speakExt(seg, token);
    else speakSystem(seg, token);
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
    if (!T.segments.length) T.segments = buildSegments();
    playCurrent();
  }

  function prevSegment() {
    if (!T.segments.length) T.segments = buildSegments();
    if (T.idx > 0) {
      T.idx -= 1;
      playCurrent();
    } else if (T.hooks && T.hooks.onPrevChapter) {
      T.hooks.onPrevChapter();
    }
  }

  function nextSegment() {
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
    if (T.audio) T.audio.playbackRate = T.rate;
    else if (T.playing) playCurrent();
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
          if (T.hooks && T.hooks.showToast) T.hooks.showToast("⏰ 定时听书已到点，已自动暂停", 3200);
        } else {
          renderDock();
        }
      }, 15000);
    }
    renderDock();
  }

  function toggleEngine() {
    T.engine = T.engine === "system" ? "ext" : "system";
    T.extFallbackNotified = false;
    savePrefs();
    clearPrefetch();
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
    const statusText = (T.playing ? "正在朗读 " : "已暂停 ") + (T.idx + 1) + "/" + total + " 段";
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
    const curVoice = T.engine === "system" ? pickChineseVoice() : null;
    const voiceLabel = T.engine === "system" ? ("🗣️ " + shortVoiceName(curVoice)) : "🗣️ 音色";
    const pillsRow = mk("div", "tts-dock-pills");
    pillsRow.append(
      mk("button", "tts-pill" + (T.engine === "system" ? " active" : ""), voiceLabel, openVoiceSheet, { type: "button", title: "选择朗读音色" }),
      mk("button", "tts-pill", "语速 " + T.rate + "x", cycleRate, { type: "button" }),
      mk("button", "tts-pill" + (remainMin > 0 ? " active" : ""), timerText, cycleSleepTimer, { type: "button" }),
      mk("button", "tts-pill" + (T.engine === "ext" ? " active" : ""), T.engine === "ext" ? "🎙 扩展" : "🔊 系统", toggleEngine, { type: "button", title: "切换系统朗读 / 扩展语音" })
    );

    dock.append(topRow, pillsRow);
  }

  function startFromVisible() {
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
      bindMediaSessionHandlers();
      if (window.speechSynthesis && typeof window.speechSynthesis.getVoices === "function") {
        window.speechSynthesis.getVoices();
        if ("onvoiceschanged" in window.speechSynthesis) {
          window.speechSynthesis.onvoiceschanged = () => { if (T.open) renderDock(); };
        }
      }
      window.addEventListener("pagehide", () => stop(false));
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
