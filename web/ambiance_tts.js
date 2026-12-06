/* AGY-Tavern — Adaptive Light/Dark Weather Ambiance Particle Layer & Chunked Web Speech TTS */

const AMBIANCE_PREFS_KEY = "agy_tavern_ambiance_v1";
const TTS_PREFS_KEY = "agy_tavern_tts_v1";
const AMBIANCE_VALID_MODES = ["auto", "snow", "sakura", "rain", "stardust", "off"];

let AMBIANCE_MODE = "auto"; // auto | snow | sakura | rain | stardust | off
let AMBIANCE_ACTIVE_EFFECT = "off";
let _AMB_RAF = null;
let _AMB_PARTICLES = [];
let _AMB_RIPPLES = [];
let _AMB_SNOW_BANK = [];
let _AMB_SNOW_STEP = 4;
let _AMB_LEDGE_KEY = "";
let _AMB_SETTLED_PETALS = [];
let _AMB_CANVAS = null;

let TTS_PREFS = { voiceURI: "", rate: 1.05, autoRead: false };
let TTS_SPEAKING_FLOOR = null;
let TTS_QUEUE = [];
let TTS_STOP_TOKEN = 0;
let _TTS_LAST_AUTO_KEY = "";

function _isLightAmbianceTheme() {
  const t = (document.documentElement.dataset.theme || "midnight").toLowerCase();
  return t === "parchment" || t === "daylight" || t === "matcha";
}

function getAmbianceMode() {
  return AMBIANCE_MODE;
}

function _loadImmersionPrefs() {
  try {
    let a = localStorage.getItem(AMBIANCE_PREFS_KEY);
    if (a === "blizzard") a = "snow";
    if (a && AMBIANCE_VALID_MODES.includes(a)) {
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

function _getLandingLedge(w, h) {
  const dock = document.getElementById("actionDock");
  if (dock && dock.style.display !== "none" && dock.offsetHeight > 0) {
    const r = dock.getBoundingClientRect();
    if (r.width > 120 && r.top > 120 && r.top < h - 8) {
      return {
        left: Math.max(8, Math.round(r.left) + 12),
        right: Math.min(w - 8, Math.round(r.right) - 12),
        y: Math.round(r.top) + 1,
        isDock: true,
      };
    }
  }
  return { left: 10, right: Math.max(20, w - 10), y: h, isDock: false };
}

function _resetBottomAccumulation(w, ledge) {
  const span = ledge ? Math.max(80, ledge.right - ledge.left) : (w || window.innerWidth);
  const cols = Math.max(32, Math.ceil(span / _AMB_SNOW_STEP) + 2);
  _AMB_SNOW_BANK = new Float32Array(cols);
  _AMB_LEDGE_KEY = ledge ? `${ledge.left}:${ledge.right}:${ledge.y}` : "";
  _AMB_SETTLED_PETALS = [];
  _AMB_RIPPLES = [];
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
    _resetBottomAccumulation(_AMB_CANVAS.width, _getLandingLedge(_AMB_CANVAS.width, _AMB_CANVAS.height));
  };
  resize();
  window.addEventListener("resize", resize);
  return c;
}

function _initParticles(effect, w, h) {
  const count = effect === "rain" ? 56 : effect === "snow" ? 84 : effect === "sakura" ? 28 : 34;
  const arr = [];
  for (let i = 0; i < count; i++) {
    const depth = Math.random();
    if (effect === "rain") {
      arr.push({
        x: Math.random() * w,
        y: Math.random() * h,
        vx: -1.1 - depth * 0.65,
        vy: 8.5 + depth * 6.0,
        size: 9 + depth * 9,
        alpha: 0.22 + depth * 0.30,
        phase: Math.random() * Math.PI * 2,
        depth,
      });
    } else if (effect === "snow") {
      arr.push({
        x: Math.random() * w,
        y: Math.random() * h,
        vx: (Math.random() - 0.5) * 0.22,
        vy: 0.34 + depth * 0.56,
        size: 0.9 + depth * 1.35,
        alpha: 0.34 + depth * 0.46,
        phase: Math.random() * Math.PI * 2,
        swayAmp: 0.14 + depth * 0.26,
        depth,
      });
    } else if (effect === "sakura") {
      arr.push({
        x: Math.random() * w,
        y: Math.random() * h,
        vx: -0.35 - Math.random() * 0.45,
        vy: 0.62 + depth * 0.85,
        size: 3.2 + depth * 3.0,
        alpha: 0.32 + depth * 0.36,
        phase: Math.random() * Math.PI * 2,
        rot: Math.random() * Math.PI * 2,
        rotSpeed: (Math.random() - 0.5) * 0.032,
        depth,
      });
    } else {
      // stardust
      arr.push({
        x: Math.random() * w,
        y: Math.random() * h,
        vx: (Math.random() - 0.5) * 0.24,
        vy: -(0.14 + depth * 0.32),
        size: 1.2 + depth * 1.9,
        alpha: 0.26 + depth * 0.40,
        phase: Math.random() * Math.PI * 2,
        warm: i % 3 === 0,
        depth,
      });
    }
  }
  return arr;
}

function _depositSnow(x, size, ledge) {
  if (!_AMB_SNOW_BANK.length || x < ledge.left || x > ledge.right) return;
  const idx = Math.max(0, Math.min(_AMB_SNOW_BANK.length - 1, Math.round((x - ledge.left) / _AMB_SNOW_STEP)));
  const add = 0.58 + size * 0.28;
  const maxH = 7.5;
  const weights = [1.0, 0.82, 0.52, 0.24];
  for (let d = -3; d <= 3; d++) {
    const k = idx + d;
    if (k >= 0 && k < _AMB_SNOW_BANK.length) {
      const jitter = 0.88 + Math.random() * 0.24;
      _AMB_SNOW_BANK[k] = Math.min(maxH, _AMB_SNOW_BANK[k] + add * weights[Math.abs(d)] * jitter);
    }
  }
}

function _renderSnowBank(ctx, ledge, isLight) {
  const n = _AMB_SNOW_BANK.length;
  if (!n) return;
  const span = ledge.right - ledge.left;
  if (span < 40) return;

  let peak = 0;
  // Gentle micro-leveling keeping organic bumpy snowdrift silhouette + subtle equilibrium melt
  for (let i = 0; i < n; i++) {
    let v = _AMB_SNOW_BANK[i];
    if (v > 0.02) {
      const left = i > 0 ? _AMB_SNOW_BANK[i - 1] : v;
      const right = i < n - 1 ? _AMB_SNOW_BANK[i + 1] : v;
      v = v * 0.997 + ((left + right) * 0.5) * 0.003;
      if (v > 5.2) v -= 0.0014;
      else v -= 0.00022;
      _AMB_SNOW_BANK[i] = v > 0 ? v : 0;
      if (v > peak) peak = v;
    }
  }
  if (peak < 0.25) return;

  const baseY = ledge.y;
  const taperPx = Math.min(26, span * 0.08);
  const hAt = (i) => {
    const px = i * _AMB_SNOW_STEP;
    const edgeDist = Math.min(px, Math.max(0, span - px));
    const taper = edgeDist >= taperPx ? 1 : Math.sin((edgeDist / taperPx) * (Math.PI / 2));
    return _AMB_SNOW_BANK[i] * taper;
  };

  ctx.save();
  ctx.beginPath();
  ctx.moveTo(ledge.left, baseY);
  ctx.lineTo(ledge.left, baseY - hAt(0));
  for (let i = 0; i < n - 1; i++) {
    const x0 = ledge.left + i * _AMB_SNOW_STEP;
    if (x0 > ledge.right) break;
    const y0 = baseY - hAt(i);
    const x1 = Math.min(ledge.right, ledge.left + (i + 1) * _AMB_SNOW_STEP);
    const y1 = baseY - hAt(i + 1);
    ctx.quadraticCurveTo(x0, y0, (x0 + x1) * 0.5, (y0 + y1) * 0.5);
  }
  ctx.lineTo(ledge.right, baseY);
  ctx.closePath();

  const grad = ctx.createLinearGradient(0, baseY - Math.max(3, peak + 1), 0, baseY + 1);
  if (isLight) {
    grad.addColorStop(0, "rgba(255, 255, 255, 0.98)");
    grad.addColorStop(1, "rgba(232, 241, 251, 0.92)");
  } else {
    grad.addColorStop(0, "rgba(255, 255, 255, 0.95)");
    grad.addColorStop(1, "rgba(218, 232, 248, 0.84)");
  }
  ctx.shadowColor = isLight ? "rgba(116, 154, 196, 0.32)" : "rgba(210, 232, 255, 0.48)";
  ctx.shadowBlur = 4;
  ctx.fillStyle = grad;
  ctx.fill();

  ctx.shadowBlur = 0;
  ctx.beginPath();
  ctx.moveTo(ledge.left, baseY - hAt(0));
  for (let i = 0; i < n - 1; i++) {
    const x0 = ledge.left + i * _AMB_SNOW_STEP;
    if (x0 > ledge.right) break;
    const y0 = baseY - hAt(i);
    const x1 = Math.min(ledge.right, ledge.left + (i + 1) * _AMB_SNOW_STEP);
    const y1 = baseY - hAt(i + 1);
    ctx.quadraticCurveTo(x0, y0, (x0 + x1) * 0.5, (y0 + y1) * 0.5);
  }
  ctx.strokeStyle = isLight ? "rgba(122, 160, 200, 0.48)" : "rgba(255, 255, 255, 0.72)";
  ctx.lineWidth = 0.85;
  ctx.stroke();
  ctx.restore();
}

function _settleSakuraPetal(p, baseY) {
  _AMB_SETTLED_PETALS.push({
    x: p.x,
    y: baseY - 1.5 - Math.random() * 5.5,
    size: p.size * (0.78 + Math.random() * 0.24),
    rot: (Math.random() - 0.5) * 1.1,
    alpha: Math.min(0.64, p.alpha),
    life: 1,
  });
  if (_AMB_SETTLED_PETALS.length > 68) {
    _AMB_SETTLED_PETALS[0].fading = true;
  }
}

function _renderSettledSakura(ctx, isLight) {
  if (!_AMB_SETTLED_PETALS.length) return;
  for (let i = _AMB_SETTLED_PETALS.length - 1; i >= 0; i--) {
    const sp = _AMB_SETTLED_PETALS[i];
    if (sp.fading || i < _AMB_SETTLED_PETALS.length - 64) {
      sp.life -= 0.008;
    } else {
      sp.life -= 0.00055;
    }
    if (sp.life <= 0.02) {
      _AMB_SETTLED_PETALS.splice(i, 1);
      continue;
    }
    const a = sp.alpha * Math.min(1, sp.life);
    ctx.save();
    ctx.translate(sp.x, sp.y);
    ctx.rotate(sp.rot);
    ctx.fillStyle = isLight
      ? `rgba(226, 114, 156, ${Math.min(0.68, a * 1.05)})`
      : `rgba(255, 186, 214, ${a})`;
    ctx.beginPath();
    ctx.ellipse(0, 0, sp.size * 0.78, sp.size * 0.36, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
}

function _stopAmbianceLoop() {
  if (_AMB_RAF !== null) {
    cancelAnimationFrame(_AMB_RAF);
    _AMB_RAF = null;
  }
  _resetBottomAccumulation(window.innerWidth);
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
  const initW = canvas.width || window.innerWidth;
  const initH = canvas.height || window.innerHeight;
  _resetBottomAccumulation(initW, _getLandingLedge(initW, initH));
  _AMB_PARTICLES = _initParticles(effect, initW, initH);

  if (_AMB_RAF !== null) cancelAnimationFrame(_AMB_RAF);
  const tick = () => {
    if (document.hidden) {
      _AMB_RAF = requestAnimationFrame(tick);
      return;
    }
    const w = canvas.width;
    const h = canvas.height;
    const isLight = _isLightAmbianceTheme();
    const ledge = _getLandingLedge(w, h);
    const lKey = `${ledge.left}:${ledge.right}:${ledge.y}`;
    if (lKey !== _AMB_LEDGE_KEY) {
      _resetBottomAccumulation(w, ledge);
    }
    ctx.clearRect(0, 0, w, h);

    if (effect === "snow") {
      _renderSnowBank(ctx, ledge, isLight);
    } else if (effect === "sakura") {
      _renderSettledSakura(ctx, isLight);
    }

    for (const p of _AMB_PARTICLES) {
      p.phase += 0.022;
      if (effect === "snow") {
        p.x += p.vx + Math.sin(p.phase) * p.swayAmp;
        p.y += p.vy;
      } else if (effect === "sakura") {
        p.x += p.vx + Math.sin(p.phase) * 0.5;
        p.y += p.vy;
        p.rot += p.rotSpeed;
      } else {
        p.x += p.vx;
        p.y += p.vy;
      }

      const inLedge = p.x >= ledge.left && p.x <= ledge.right;
      if (effect === "snow") {
        if (inLedge) {
          const col = Math.max(0, Math.min(_AMB_SNOW_BANK.length - 1, Math.round((p.x - ledge.left) / _AMB_SNOW_STEP)));
          const floorY = ledge.y - (_AMB_SNOW_BANK[col] || 0);
          if (p.y >= floorY && p.y <= ledge.y + 8) {
            _depositSnow(p.x, p.size, ledge);
            p.y = -8 - Math.random() * 16;
            p.x = Math.random() * w;
          }
        }
        if (p.y > h + 10) {
          p.y = -8 - Math.random() * 16;
          p.x = Math.random() * w;
        }
      } else if (effect === "sakura") {
        if (inLedge && p.y >= ledge.y - 3 && p.y <= ledge.y + 8) {
          _settleSakuraPetal(p, ledge.y);
          p.y = -12 - Math.random() * 14;
          p.x = Math.random() * w;
        } else if (p.y > h + 12) {
          p.y = -12 - Math.random() * 14;
          p.x = Math.random() * w;
        }
      } else if (effect === "rain") {
        if (inLedge && p.y >= ledge.y - 3 && p.y <= ledge.y + 18) {
          if (_AMB_RIPPLES.length < 22 && Math.random() < 0.42) {
            _AMB_RIPPLES.push({
              x: p.x,
              y: ledge.y - 1.5 - Math.random() * (ledge.isDock ? 3 : 8),
              r: 1.2,
              maxR: 7 + Math.random() * 6,
              alpha: isLight ? 0.44 : 0.38,
            });
          }
          p.y = -14 - Math.random() * 20;
          p.x = Math.random() * w;
        } else if (p.y > h + 14) {
          p.y = -14 - Math.random() * 20;
          p.x = Math.random() * w;
        }
      } else {
        if (p.y > h + 16) { p.y = -12; p.x = Math.random() * w; }
        if (p.y < -16) { p.y = h + 12; p.x = Math.random() * w; }
      }
      if (p.x > w + 18) p.x = -14;
      if (p.x < -18) p.x = w + 14;

      if (effect === "rain") {
        ctx.strokeStyle = isLight
          ? `rgba(74, 118, 168, ${Math.min(0.52, p.alpha * 0.92)})`
          : `rgba(148, 198, 255, ${p.alpha})`;
        ctx.lineWidth = isLight ? 1.05 : 0.95;
        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(p.x + p.vx * 1.4, p.y + p.size);
        ctx.stroke();
      } else if (effect === "snow") {
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        if (isLight) {
          ctx.fillStyle = `rgba(255, 255, 255, ${Math.min(0.92, p.alpha + 0.16)})`;
          ctx.fill();
          ctx.strokeStyle = `rgba(116, 154, 196, ${Math.min(0.45, p.alpha * 0.56)})`;
          ctx.lineWidth = 0.7;
          ctx.stroke();
        } else {
          ctx.fillStyle = `rgba(244, 249, 255, ${p.alpha})`;
          ctx.fill();
        }
      } else if (effect === "sakura") {
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.scale(1, 0.56 + 0.44 * Math.abs(Math.cos(p.phase)));
        ctx.fillStyle = isLight
          ? `rgba(230, 112, 158, ${Math.min(0.68, p.alpha * 1.02)})`
          : `rgba(255, 184, 214, ${Math.min(0.72, p.alpha + 0.06)})`;
        ctx.beginPath();
        ctx.ellipse(0, 0, p.size * 0.85, p.size * 0.46, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else {
        const tw = p.alpha * (0.45 + 0.55 * Math.abs(Math.sin(p.phase * 1.35)));
        ctx.fillStyle = isLight
          ? (p.warm ? `rgba(176, 126, 46, ${Math.min(0.62, tw * 0.96)})` : `rgba(116, 92, 178, ${Math.min(0.60, tw * 0.94)})`)
          : (p.warm ? `rgba(255, 224, 156, ${tw})` : `rgba(214, 198, 255, ${tw})`);
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    if (effect === "rain" && _AMB_RIPPLES.length) {
      for (let i = _AMB_RIPPLES.length - 1; i >= 0; i--) {
        const rp = _AMB_RIPPLES[i];
        rp.r += 0.45;
        rp.alpha *= 0.92;
        if (rp.r >= rp.maxR || rp.alpha < 0.025) {
          _AMB_RIPPLES.splice(i, 1);
          continue;
        }
        ctx.strokeStyle = isLight
          ? `rgba(74, 118, 168, ${rp.alpha})`
          : `rgba(154, 206, 255, ${rp.alpha})`;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.ellipse(rp.x, rp.y, rp.r, rp.r * 0.3, 0, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    _AMB_RAF = requestAnimationFrame(tick);
  };
  _AMB_RAF = requestAnimationFrame(tick);
}

function syncAmbianceWithSession() {
  let nextEffect = "off";
  if (AMBIANCE_MODE === "off") {
    nextEffect = "off";
  } else if (AMBIANCE_MODE === "auto") {
    const ts = (typeof DATA !== "undefined" && DATA && DATA.time_sense) ? DATA.time_sense : null;
    if (ts && ts.mode === "realtime" && ts.weather_enabled && window.__REAL_WEATHER_AMBIANCE) {
      nextEffect = window.__REAL_WEATHER_AMBIANCE;
    } else {
      const onStage = (typeof ACTIVE_TAB !== "undefined") && ACTIVE_TAB === "stage" && Boolean(DATA && DATA.active_session);
      nextEffect = onStage ? _detectWeatherEffectFromSession() : "off";
    }
  } else {
    // Explicit user selection (snow / sakura / rain / stardust) stays active across all tabs
    nextEffect = AMBIANCE_MODE;
  }
  if (nextEffect === AMBIANCE_ACTIVE_EFFECT) return;
  AMBIANCE_ACTIVE_EFFECT = nextEffect;
  _startAmbianceLoop(nextEffect);
}

function setAmbianceMode(mode) {
  if (!AMBIANCE_VALID_MODES.includes(mode)) return;
  AMBIANCE_MODE = mode;
  _saveImmersionPrefs();
  AMBIANCE_ACTIVE_EFFECT = "__dirty__";
  syncAmbianceWithSession();
  if (typeof _refreshThemeSurfaces === "function") _refreshThemeSurfaces();
  const labels = {
    auto: "自动匹配天气",
    snow: "❄️ 飘雪",
    sakura: "🌸 落樱",
    rain: "🌧️ 细雨",
    stardust: "⭐ 星尘",
    off: "已关闭",
  };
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
  // Prefer neural/natural pleasant Chinese voices and avoid defaulting to robotic desktop male voices
  return (
    zhVoices.find(v => /Xiaoxiao|Xiaoyi|Xiaoshuang|Xiaohan|Tingting|Meijia|Google\s*普通话/i.test(v.name || "")) ||
    zhVoices.find(v => /Natural|Online|Google/i.test(v.name || "")) ||
    zhVoices.find(v => /Huihui|Yaoyao|HsiaoChen|Female|女/i.test(v.name || "")) ||
    zhVoices.find(v => !/Kangkang/i.test(v.name || "")) ||
    zhVoices[0] ||
    voices[0]
  );
}

function _refreshTtsButtons() {
  document.querySelectorAll("[data-tts-floor]").forEach(btn => {
    const fl = Number(btn.getAttribute("data-tts-floor"));
    const active = typeof TTS_SPEAKING_FLOOR === "number" && fl === TTS_SPEAKING_FLOOR;
    btn.textContent = active ? "⏹ 停止" : "🔊 朗读";
    btn.classList.toggle("primary", active);
  });
  const testBtn = document.getElementById("ttsTestBtn");
  if (testBtn) {
    const testing = TTS_SPEAKING_FLOOR === "__test__";
    testBtn.textContent = testing ? "⏹ 停止试听" : "▶ 试听测试";
    testBtn.classList.toggle("danger", testing);
    testBtn.classList.toggle("primary", !testing);
  }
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

let _TTS_LAST_BRANCH_KEY = "";

function maybeAutoReadLatestFloor(sess) {
  if (!TTS_PREFS.autoRead || !sess || !isTtsSupported()) return;
  if (typeof API_STREAMING !== "undefined" && API_STREAMING) return;
  const msgs = sess.messages || [];
  const last = msgs[msgs.length - 1];
  const branchKey = `${sess.id}:${sess.active_branch}`;
  if (!last || last.role !== "assistant" || Number(last.floor) <= 0) {
    _TTS_LAST_BRANCH_KEY = branchKey;
    _TTS_LAST_AUTO_KEY = "";
    return;
  }
  const key = `${branchKey}:${last.floor}:${last.swipe_index}`;
  // Switching session or branch only resets baseline; never auto-read historical floor!
  if (!_TTS_LAST_AUTO_KEY || branchKey !== _TTS_LAST_BRANCH_KEY) {
    _TTS_LAST_BRANCH_KEY = branchKey;
    _TTS_LAST_AUTO_KEY = key;
    return;
  }
  if (key !== _TTS_LAST_AUTO_KEY) {
    _TTS_LAST_AUTO_KEY = key;
    speakFloor(last.floor);
  }
}

function _buildTtsVoiceOptionsHtml() {
  if (!isTtsSupported()) {
    return `<option value="">当前浏览器不支持原生 Web Speech 语音</option>`;
  }
  const voices = window.speechSynthesis.getVoices() || [];
  const sorted = [...voices].sort((a, b) => {
    const az = /zh|cmn|chinese/i.test(a.lang || "") ? 0 : 1;
    const bz = /zh|cmn|chinese/i.test(b.lang || "") ? 0 : 1;
    return az - bz || String(a.name).localeCompare(String(b.name));
  });
  const escapeFn = typeof esc === "function" ? esc : (s => String(s || "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m])));
  return (
    `<option value="">✨ 自动选择最佳中文音色</option>` +
    sorted
      .slice(0, 60)
      .map(v => `<option value="${escapeFn(v.voiceURI)}" ${v.voiceURI === TTS_PREFS.voiceURI ? "selected" : ""}>${escapeFn(v.name)} (${escapeFn(v.lang)})</option>`)
      .join("")
  );
}

function _refreshSettingsTtsVoiceSelect() {
  const sel = document.getElementById("settingsTtsVoiceSel");
  if (!sel) return;
  sel.innerHTML = _buildTtsVoiceOptionsHtml();
}

function updateTtsVoice(uri) {
  TTS_PREFS.voiceURI = String(uri || "");
  _saveImmersionPrefs();
  toast("🔊 已切换朗读音色，可点击「试听测试」听效果");
}

function updateTtsRate(val) {
  const r = Math.max(0.7, Math.min(1.6, Number(val || 1.05)));
  TTS_PREFS.rate = Math.round(r * 100) / 100;
  const lbl = document.getElementById("settingsTtsRateVal");
  if (lbl) lbl.textContent = `${TTS_PREFS.rate.toFixed(2)}x`;
  _saveImmersionPrefs();
}

function updateTtsAutoRead(checked) {
  TTS_PREFS.autoRead = Boolean(checked);
  _saveImmersionPrefs();
  toast(TTS_PREFS.autoRead ? "🔊 已开启新回复自动分句朗读" : "🔇 已关闭自动朗读");
}

function testTtsVoice() {
  if (!isTtsSupported()) {
    toast("当前浏览器不支持原生 Web Speech 语音朗读");
    return;
  }
  if (TTS_SPEAKING_FLOOR === "__test__") {
    stopTts();
    return;
  }
  stopTts();
  const token = TTS_STOP_TOKEN;
  TTS_SPEAKING_FLOOR = "__test__";
  _refreshTtsButtons();

  const voice = _pickPreferredVoice();
  const sample = "你好，欢迎回到本机酒馆，当前音色与语速试听正常。";
  const utt = new SpeechSynthesisUtterance(sample);
  if (voice) utt.voice = voice;
  utt.lang = (voice && voice.lang) || "zh-CN";
  utt.rate = TTS_PREFS.rate || 1.05;
  const done = () => {
    if (token === TTS_STOP_TOKEN) {
      TTS_SPEAKING_FLOOR = null;
      _refreshTtsButtons();
    }
  };
  utt.onend = done;
  utt.onerror = done;
  window.speechSynthesis.speak(utt);
}

function renderTtsSettingsCard() {
  const supported = isTtsSupported();
  const rate = Number(TTS_PREFS.rate || 1.05);
  const testing = TTS_SPEAKING_FLOOR === "__test__";
  return `
    <div class="panel-box tts-settings-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <div>
          <h3 style="margin:0;font-size:14px;">🔊 语音朗读设置（浏览器原生 Web Speech）</h3>
          <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">零外链本地原生朗读，修改即刻生效；剧场每条剧情气泡也可随时点「🔊 朗读」播放</div>
        </div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
          <button type="button" class="btn sm" onclick="if(typeof openVoicePackModal==='function') openVoicePackModal()">🎧 Galgame 可选语音包</button>
          <button type="button" class="btn sm" onclick="if(typeof openImageSourcesModal==='function') openImageSourcesModal()">🌐 图源测速与管理</button>
          <button id="ttsTestBtn" type="button" class="btn sm ${testing ? "danger" : "primary"}" ${supported ? "" : "disabled"} onclick="testTtsVoice()">${testing ? "⏹ 停止试听" : "▶ 试听测试"}</button>
          <button type="button" class="btn sm" ${supported ? "" : "disabled"} onclick="stopTts();toast('已停止当前朗读')">⏹ 停止</button>
        </div>
      </div>
      <div class="tts-settings-grid">
        <div class="form-row" style="margin:0;">
          <label>🎙️ 朗读音色</label>
          <select id="settingsTtsVoiceSel" ${supported ? "" : "disabled"} onchange="updateTtsVoice(this.value)">
            ${_buildTtsVoiceOptionsHtml()}
          </select>
        </div>
        <div class="form-row" style="margin:0;">
          <label>⏱️ 朗读语速：<strong id="settingsTtsRateVal">${rate.toFixed(2)}x</strong></label>
          <input id="settingsTtsRate" type="range" min="0.7" max="1.6" step="0.05" value="${rate.toFixed(2)}" ${supported ? "" : "disabled"} oninput="updateTtsRate(this.value)" />
        </div>
      </div>
      <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;margin-top:10px;color:var(--text-body);cursor:pointer;">
        <input id="settingsTtsAuto" type="checkbox" ${TTS_PREFS.autoRead ? "checked" : ""} ${supported ? "" : "disabled"} onchange="updateTtsAutoRead(this.checked)" />
        收到最新剧情回复后自动分句朗读
      </label>
    </div>
  `;
}

function openImmersionModal() {
  if (typeof switchTab === "function") switchTab("settings");
}

/* ---- v0.4.0 Dual-Track Time Sense & Real Weather Linkage ---- */
let _REAL_WEATHER_INFO = null;
let _REAL_WEATHER_LAST_KEY = "";

async function syncRealWeatherAmbiance(force = false) {
  const ts = (typeof DATA !== "undefined" && DATA && DATA.time_sense) ? DATA.time_sense : null;
  if (!ts || ts.mode !== "realtime" || !ts.weather_enabled || !ts.city) {
    window.__REAL_WEATHER_AMBIANCE = null;
    _REAL_WEATHER_INFO = null;
    return;
  }
  const key = `${ts.mode}:${ts.city}`;
  if (!force && key === _REAL_WEATHER_LAST_KEY && _REAL_WEATHER_INFO) return;
  _REAL_WEATHER_LAST_KEY = key;
  try {
    const res = await fetch("/api/time_sense/weather", { cache: "no-store" });
    const data = await res.json();
    if (data && data.ok && data.weather) {
      _REAL_WEATHER_INFO = data.weather;
      window.__REAL_WEATHER_AMBIANCE = data.suggested_ambiance || null;
      syncAmbianceWithSession();
      const lbl = document.getElementById("tsWeatherStatus");
      if (lbl) {
        lbl.textContent = `当前实时天气：${data.weather.city} · ${data.weather.condition} ${data.weather.temp_c || ""}°C`;
      }
    }
  } catch {}
}

async function saveTimeSenseConfig() {
  const mode = document.getElementById("tsModeSel")?.value || "story";
  const city = (document.getElementById("tsCityInp")?.value || "").trim();
  const weather_enabled = Boolean(document.getElementById("tsWeatherCb")?.checked);
  try {
    await api("/api/time_sense/config", { mode, city, weather_enabled });
    toast(mode === "realtime" ? "🌍 已开启「现实时空同步」模式（仅尾部注入，不破缓存）" : "⏳ 已切换为「剧情历法（默认，防架空串戏）」");
    if (typeof refresh === "function") await refresh(true);
    await syncRealWeatherAmbiance(true);
  } catch (e) {
    toast("保存时空设置失败：" + e.message);
  }
}

function renderTimeSenseSettingsCard() {
  const ts = (typeof DATA !== "undefined" && DATA && DATA.time_sense) ? DATA.time_sense : { mode: "story", city: "", weather_enabled: false, holidays: [] };
  const holText = (ts.holidays && ts.holidays.length) ? ` · 今日：${ts.holidays.join(" / ")}` : "";
  const wText = _REAL_WEATHER_INFO
    ? `当前实时天气：${_REAL_WEATHER_INFO.city} · ${_REAL_WEATHER_INFO.condition} ${_REAL_WEATHER_INFO.temp_c || ""}°C`
    : (ts.mode === "realtime" && ts.weather_enabled && ts.city ? "⏳ 待同步城市实时天气（3 小时缓存，离线静默降级）" : "仅在「现实时空同步」下生效，所有提示严格挂载在尾部以保 Prefix Cache");
  return `
    <div class="panel-box tts-settings-card" style="margin-bottom:14px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <div>
          <h3 style="margin:0;font-size:14px;">🕰️ 双轨时空 · 节假日 · 真实天气联动</h3>
          <div id="tsWeatherStatus" style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">${esc(wText)}${esc(holText)}</div>
        </div>
        <button type="button" class="btn sm primary" onclick="saveTimeSenseConfig()">💾 保存时空设置</button>
      </div>
      <div class="tts-settings-grid">
        <div class="form-row" style="margin:0;">
          <label>⏳ 时空轨道模式</label>
          <select id="tsModeSel">
            <option value="story" ${ts.mode !== "realtime" ? "selected" : ""}>⏳ 剧情历法（默认 · 按剧本内时间推进，防架空串戏）</option>
            <option value="realtime" ${ts.mode === "realtime" ? "selected" : ""}>🌍 现实时空同步（适合 1v1 伴侣 · 阔别重逢 / 节日 / 生日）</option>
          </select>
        </div>
        <div class="form-row" style="margin:0;">
          <label>🌦️ 现实城市（可选，免 Key 天气同步）</label>
          <input id="tsCityInp" type="text" value="${esc(ts.city || "")}" placeholder="例如：Shanghai / 北京 / Tokyo" />
        </div>
      </div>
      <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;margin-top:10px;color:var(--text-body);cursor:pointer;">
        <input id="tsWeatherCb" type="checkbox" ${ts.weather_enabled ? "checked" : ""} />
        开启免 Key 真实天气联动（自动同步雨/雪/星尘氛围粒子，3 小时缓存，离线自动降级）
      </label>
    </div>
  `;
}

_loadImmersionPrefs();
if (isTtsSupported() && typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
  window.speechSynthesis.onvoiceschanged = () => {
    _refreshSettingsTtsVoiceSelect();
  };
}
document.addEventListener("DOMContentLoaded", () => {
  syncAmbianceWithSession();
  setTimeout(() => syncRealWeatherAmbiance(false), 1800);
});
