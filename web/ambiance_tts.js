/* AGY-Tavern v0.3.0 — Lightweight Weather Ambiance Particle Layer & Chunked Web Speech TTS */

const AMBIANCE_PREFS_KEY = "agy_tavern_ambiance_v1";
const TTS_PREFS_KEY = "agy_tavern_tts_v1";

let AMBIANCE_MODE = "auto"; // auto | rain | snow | sakura | stardust | off
let AMBIANCE_ACTIVE_EFFECT = "off";
let _AMB_RAF = null;
let _AMB_PARTICLES = [];
let _AMB_CANVAS = null;

let TTS_PREFS = { voiceURI: "", rate: 1.05, autoRead: false };
let TTS_SPEAKING_FLOOR = null;
let TTS_QUEUE = [];
let TTS_STOP_TOKEN = 0;
let _TTS_LAST_AUTO_KEY = "";

function _loadImmersionPrefs() {
  try {
    const a = localStorage.getItem(AMBIANCE_PREFS_KEY);
    if (a && ["auto", "rain", "snow", "sakura", "stardust", "off"].includes(a)) {
      AMBIANCE_MODE = a;
    }
  } catch {}
  try {
    const raw = localStorage.getItem(TTS_PREFS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        TTS_PREFS = {
          voiceURI: String(parsed.voiceURI || ""),
          rate: Math.max(0.7, Math.min(1.8, Number(parsed.rate || 1.05))),
          autoRead: Boolean(parsed.autoRead),
        };
      }
    }
  } catch {}
}

function _saveImmersionPrefs() {
  try {
    localStorage.setItem(AMBIANCE_PREFS_KEY, AMBIANCE_MODE);
    localStorage.setItem(TTS_PREFS_KEY, JSON.stringify(TTS_PREFS));
  } catch {}
}

function _detectWeatherEffectFromSession() {
  const sess = (typeof DATA !== "undefined" && DATA) ? DATA.active_session : null;
  if (!sess || !sess.state) return "stardust";
  const st = sess.state;
  const hay = `${st.weather || ""} ${st.time || ""} ${st.location || ""}`;
  if (/雨|雷|瀑|潮湿|梅雨|骤雨|细雨|暴雨/.test(hay)) return "rain";
  if (/雪|冰|霜|暴风雪|严寒|冬/.test(hay)) return "snow";
  if (/樱|花|春|落英|桃|花瓣/.test(hay)) return "sakura";
  if (/夜|星|月|午夜|黎明|星空|深空|钟楼/.test(hay)) return "stardust";
  return "off";
}

function _ensureAmbianceCanvas() {
  if (_AMB_CANVAS && document.body.contains(_AMB_CANVAS)) return _AMB_CANVAS;
  const c = document.createElement("canvas");
  c.id = "ambianceCanvas";
  c.className = "ambiance-canvas";
  document.body.appendChild(c);
  _AMB_CANVAS = c;
  const resize = () => {
    if (!_AMB_CANVAS) return;
    _AMB_CANVAS.width = window.innerWidth;
    _AMB_CANVAS.height = window.innerHeight;
  };
  resize();
  window.addEventListener("resize", resize);
  return c;
}

function _initParticles(effect, w, h) {
  const count = effect === "rain" ? 56 : effect === "snow" ? 42 : effect === "sakura" ? 28 : 34;
  const arr = [];
  for (let i = 0; i < count; i++) {
    arr.push({
      x: Math.random() * w,
      y: Math.random() * h,
      vx: effect === "rain" ? -1.4 : (Math.random() - 0.5) * (effect === "sakura" ? 1.1 : 0.6),
      vy: effect === "rain" ? 8 + Math.random() * 5 : effect === "stardust" ? -(0.18 + Math.random() * 0.35) : 0.7 + Math.random() * 1.1,
      size: effect === "rain" ? 10 + Math.random() * 10 : effect === "sakura" ? 4 + Math.random() * 4 : 1.5 + Math.random() * 2.5,
      alpha: 0.16 + Math.random() * 0.34,
      phase: Math.random() * Math.PI * 2,
    });
  }
  return arr;
}

function _stopAmbianceLoop() {
  if (_AMB_RAF !== null) {
    cancelAnimationFrame(_AMB_RAF);
    _AMB_RAF = null;
  }
  if (_AMB_CANVAS) {
    const ctx = _AMB_CANVAS.getContext("2d");
    if (ctx) ctx.clearRect(0, 0, _AMB_CANVAS.width, _AMB_CANVAS.height);
    _AMB_CANVAS.style.display = "none";
  }
}

function _startAmbianceLoop(effect) {
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduced || effect === "off") {
    _stopAmbianceLoop();
    return;
  }
  const canvas = _ensureAmbianceCanvas();
  canvas.style.display = "block";
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  _AMB_PARTICLES = _initParticles(effect, canvas.width || window.innerWidth, canvas.height || window.innerHeight);

  if (_AMB_RAF !== null) cancelAnimationFrame(_AMB_RAF);
  const tick = () => {
    if (document.hidden) {
      _AMB_RAF = requestAnimationFrame(tick);
      return;
    }
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    for (const p of _AMB_PARTICLES) {
      p.phase += 0.025;
      p.x += p.vx + (effect === "snow" || effect === "sakura" ? Math.sin(p.phase) * 0.45 : 0);
      p.y += p.vy;

      if (p.y > h + 20) { p.y = -15; p.x = Math.random() * w; }
      if (p.y < -20) { p.y = h + 15; p.x = Math.random() * w; }
      if (p.x > w + 20) p.x = -15;
      if (p.x < -20) p.x = w + 15;

      if (effect === "rain") {
        ctx.strokeStyle = `rgba(148, 198, 255, ${p.alpha})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(p.x + p.vx * 1.4, p.y + p.size);
        ctx.stroke();
      } else if (effect === "snow") {
        ctx.fillStyle = `rgba(236, 244, 255, ${p.alpha})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        ctx.fill();
      } else if (effect === "sakura") {
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.phase);
        ctx.fillStyle = `rgba(255, 178, 212, ${p.alpha + 0.08})`;
        ctx.beginPath();
        ctx.ellipse(0, 0, p.size, p.size * 0.55, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else {
        // stardust
        const tw = p.alpha * (0.55 + 0.45 * Math.sin(p.phase * 1.6));
        ctx.fillStyle = `rgba(214, 198, 255, ${tw})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size * 0.85, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    _AMB_RAF = requestAnimationFrame(tick);
  };
  _AMB_RAF = requestAnimationFrame(tick);
}

function syncAmbianceWithSession() {
  const onStage = (typeof ACTIVE_TAB !== "undefined") && ACTIVE_TAB === "stage" && Boolean(DATA && DATA.active_session);
  const nextEffect = !onStage ? "off" : (AMBIANCE_MODE === "auto" ? _detectWeatherEffectFromSession() : AMBIANCE_MODE);
  if (nextEffect === AMBIANCE_ACTIVE_EFFECT) return;
  AMBIANCE_ACTIVE_EFFECT = nextEffect;
  _startAmbianceLoop(nextEffect);
}

function setAmbianceMode(mode) {
  AMBIANCE_MODE = mode;
  _saveImmersionPrefs();
  AMBIANCE_ACTIVE_EFFECT = "__dirty__";
  syncAmbianceWithSession();
  const labels = { auto: "自动匹配天气", rain: "细雨", snow: "飘雪", sakura: "樱瓣", stardust: "星尘", off: "已关闭" };
  toast(`✨ 环境氛围已切换：${labels[mode] || mode}`);
}

/* ---- Chunked Web Speech API TTS ---- */

function isTtsSupported() {
  return typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";
}

function _cleanTextForTts(raw) {
  return String(raw || "")
    .replace(/<!--\s*META[\s\S]*?META\s*-->/g, "")
    .replace(/[\[【]\/?(?:群聊|手机群聊|微信群|微信|PRTS|PRTS通讯|终端|终端通讯)(?:[:：][^\]】\n]+)?[\]】]/gi, "")
    .replace(/[*_`#>~]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function _splitTtsChunks(text) {
  const clean = _cleanTextForTts(text);
  if (!clean) return [];
  const rawParts = clean.split(/(?<=[。！？!?；;\n])/);
  const chunks = [];
  let buf = "";
  for (const part of rawParts) {
    const p = part.trim();
    if (!p) continue;
    if ((buf + p).length > 110 && buf) {
      chunks.push(buf.trim());
      buf = p;
    } else {
      buf += (buf ? " " : "") + p;
    }
  }
  if (buf.trim()) chunks.push(buf.trim());
  return chunks;
}

function _pickPreferredVoice() {
  if (!isTtsSupported()) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;
  if (TTS_PREFS.voiceURI) {
    const hit = voices.find(v => v.voiceURI === TTS_PREFS.voiceURI);
    if (hit) return hit;
  }
  const zhVoices = voices.filter(v => /zh|cmn|chinese/i.test(v.lang || ""));
  // Prefer neural/natural Microsoft or Google Chinese voices when available
  return (
    zhVoices.find(v => /Xiaoxiao|Xiaoyi|Yunxi|Natural|Online|Google/i.test(v.name || "")) ||
    zhVoices[0] ||
    voices[0]
  );
}

function _refreshTtsButtons() {
  document.querySelectorAll("[data-tts-floor]").forEach(btn => {
    const fl = Number(btn.getAttribute("data-tts-floor"));
    const active = TTS_SPEAKING_FLOOR !== null && fl === TTS_SPEAKING_FLOOR;
    btn.textContent = active ? "⏹ 停止" : "🔊 朗读";
    btn.classList.toggle("primary", active);
  });
}

function stopTts() {
  TTS_STOP_TOKEN += 1;
  TTS_QUEUE = [];
  TTS_SPEAKING_FLOOR = null;
  if (isTtsSupported()) {
    try { window.speechSynthesis.cancel(); } catch {}
  }
  _refreshTtsButtons();
}

function speakFloor(floor) {
  if (!isTtsSupported()) {
    toast("当前浏览器不支持原生 Web Speech 语音朗读");
    return;
  }
  if (TTS_SPEAKING_FLOOR === floor) {
    stopTts();
    return;
  }
  const sess = (typeof DATA !== "undefined" && DATA) ? DATA.active_session : null;
  const msg = sess && (sess.messages || []).find(m => Number(m.floor) === Number(floor));
  if (!msg || !msg.content) return;

  const chunks = _splitTtsChunks(msg.content);
  if (!chunks.length) return toast("本楼没有可朗读的文本");

  stopTts();
  const token = TTS_STOP_TOKEN;
  TTS_SPEAKING_FLOOR = Number(floor);
  TTS_QUEUE = chunks;
  _refreshTtsButtons();

  const voice = _pickPreferredVoice();
  const speakNext = () => {
    if (token !== TTS_STOP_TOKEN) return;
    if (!TTS_QUEUE.length) {
      TTS_SPEAKING_FLOOR = null;
      _refreshTtsButtons();
      return;
    }
    const seg = TTS_QUEUE.shift();
    const utt = new SpeechSynthesisUtterance(seg);
    if (voice) utt.voice = voice;
    utt.lang = (voice && voice.lang) || "zh-CN";
    utt.rate = TTS_PREFS.rate || 1.05;
    utt.onend = () => {
      if (token === TTS_STOP_TOKEN) speakNext();
    };
    utt.onerror = () => {
      if (token === TTS_STOP_TOKEN) {
        TTS_SPEAKING_FLOOR = null;
        _refreshTtsButtons();
      }
    };
    window.speechSynthesis.speak(utt);
  };
  speakNext();
}

function maybeAutoReadLatestFloor(sess) {
  if (!TTS_PREFS.autoRead || !sess || !isTtsSupported()) return;
  if (typeof API_STREAMING !== "undefined" && API_STREAMING) return;
  const msgs = sess.messages || [];
  const last = msgs[msgs.length - 1];
  if (!last || last.role !== "assistant" || Number(last.floor) <= 0) return;
  const key = `${sess.id}:${sess.active_branch}:${last.floor}:${last.swipe_index}`;
  if (!_TTS_LAST_AUTO_KEY) {
    _TTS_LAST_AUTO_KEY = key;
    return;
  }
  if (key !== _TTS_LAST_AUTO_KEY) {
    _TTS_LAST_AUTO_KEY = key;
    speakFloor(last.floor);
  }
}

function openImmersionModal() {
  const ambSel = document.getElementById("immAmbianceSel");
  const voiceSel = document.getElementById("immTtsVoiceSel");
  const rateSel = document.getElementById("immTtsRate");
  const rateLbl = document.getElementById("immTtsRateVal");
  const autoCb = document.getElementById("immTtsAuto");

  if (ambSel) ambSel.value = AMBIANCE_MODE;
  if (rateSel) rateSel.value = String(TTS_PREFS.rate || 1.05);
  if (rateLbl) rateLbl.textContent = `${Number(TTS_PREFS.rate || 1.05).toFixed(2)}x`;
  if (autoCb) autoCb.checked = Boolean(TTS_PREFS.autoRead);

  if (voiceSel) {
    if (!isTtsSupported()) {
      voiceSel.innerHTML = `<option value="">当前浏览器不支持 Web Speech 语音</option>`;
    } else {
      const voices = window.speechSynthesis.getVoices() || [];
      const sorted = [...voices].sort((a, b) => {
        const az = /zh|cmn|chinese/i.test(a.lang || "") ? 0 : 1;
        const bz = /zh|cmn|chinese/i.test(b.lang || "") ? 0 : 1;
        return az - bz || String(a.name).localeCompare(String(b.name));
      });
      voiceSel.innerHTML =
        `<option value="">✨ 自动选择最佳中文音色</option>` +
        sorted
          .slice(0, 60)
          .map(v => `<option value="${esc(v.voiceURI)}" ${v.voiceURI === TTS_PREFS.voiceURI ? "selected" : ""}>${esc(v.name)} (${esc(v.lang)})</option>`)
          .join("");
    }
  }
  openModal("immersionModal");
}

function saveImmersionSettings() {
  const ambSel = document.getElementById("immAmbianceSel");
  const voiceSel = document.getElementById("immTtsVoiceSel");
  const rateSel = document.getElementById("immTtsRate");
  const autoCb = document.getElementById("immTtsAuto");

  if (ambSel) setAmbianceMode(ambSel.value);
  TTS_PREFS.voiceURI = voiceSel ? voiceSel.value : "";
  TTS_PREFS.rate = rateSel ? Number(rateSel.value || 1.05) : 1.05;
  TTS_PREFS.autoRead = Boolean(autoCb && autoCb.checked);
  _saveImmersionPrefs();
  closeModal("immersionModal");
  toast("✨ 氛围与语音设置已保存！");
}

_loadImmersionPrefs();
if (isTtsSupported() && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
  window.speechSynthesis.onvoiceschanged = () => {};
}
