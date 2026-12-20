// AGY-Tavern v0.8.0 Mobile Reader Preferences Store (Native ESM)

const PREFS_KEY = 'agy_m_prefs_v8';
const THEME_KEY = 'agy_tavern_theme_v1';
const VALID_THEMES = ['midnight', 'dusk', 'parchment', 'daylight', 'matcha'];

const FONT_FAMILY_MAP = {
  sans: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif',
  serif: '"Songti SC", "STSong", "Noto Serif CJK SC", "SimSun", Georgia, serif',
  kai: '"Kaiti SC", "STKaiti", "KaiTi", "DFKai-SB", serif',
};

function createDefaultPrefs() {
  return {
    theme: 'parchment',
    fontSize: 18,
    lineHeight: 1.8,
    fontFamily: 'sans',
    pageMode: 'slide',
    brightnessDim: 0,
    pureReadingMode: false,
    hideImages: false,
    paragraphSpacing: 0.65,
    stripDuplicateTitle: true,
    shelfLayout: 'grid',
    statusBarTop: ['chapter', 'time'],
    statusBarBottom: ['progress', 'battery', 'page'],
    tapZones: [
      ['prev', 'prev', 'next'],
      ['prev', 'menu', 'next'],
      ['prev', 'next', 'next'],
    ],
    ttsRate: 1.0,
    ttsVoice: 'zh-CN-XiaoxiaoNeural',
    ttsEngine: 'edge',
  };
}

function clamp(val, min, max, fallback) {
  const n = Number(val);
  if (isNaN(n)) return fallback;
  if (n < min) return min;
  if (n > max) return max;
  return n;
}

function loadInitialPrefs() {
  const base = createDefaultPrefs();
  try {
    const savedTheme = localStorage.getItem(THEME_KEY);
    if (savedTheme && VALID_THEMES.indexOf(savedTheme) !== -1) {
      base.theme = savedTheme;
    }
    const raw = localStorage.getItem(PREFS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        Object.assign(base, parsed);
      }
    }
  } catch (e) {
    // ignore storage errors
  }
  base.theme = VALID_THEMES.indexOf(base.theme) !== -1 ? base.theme : 'parchment';
  base.fontSize = clamp(base.fontSize, 14, 36, 18);
  base.lineHeight = clamp(base.lineHeight, 1.4, 2.4, 1.8);
  base.brightnessDim = clamp(base.brightnessDim, 0, 0.65, 0);
  base.paragraphSpacing = clamp(base.paragraphSpacing, 0, 2.0, 0.65);
  base.ttsRate = clamp(base.ttsRate, 0.5, 2.5, 1.0);
  return base;
}

const VueRef = typeof window !== 'undefined' && window.Vue ? window.Vue : null;
const makeReactive = VueRef && typeof VueRef.reactive === 'function'
  ? VueRef.reactive
  : function (obj) { return obj; };

export const prefs = makeReactive(loadInitialPrefs());

export function applyPrefsToDom() {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  const theme = VALID_THEMES.indexOf(prefs.theme) !== -1 ? prefs.theme : 'parchment';
  root.dataset.theme = theme;
  root.style.setProperty('--reader-font-size', clamp(prefs.fontSize, 14, 36, 18) + 'px');
  root.style.setProperty('--reader-line-height', String(clamp(prefs.lineHeight, 1.4, 2.4, 1.8)));
  root.style.setProperty('--reader-font-family', FONT_FAMILY_MAP[prefs.fontFamily] || FONT_FAMILY_MAP.sans);
  root.style.setProperty('--reader-paragraph-spacing', clamp(prefs.paragraphSpacing, 0, 2.0, 0.65) + 'em');
  root.style.setProperty('--reader-dim-opacity', String(clamp(prefs.brightnessDim, 0, 0.65, 0)));
}

function persistPrefs() {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    localStorage.setItem(THEME_KEY, prefs.theme);
  } catch (e) {
    // ignore quota errors
  }
}

export function setTheme(themeName) {
  if (VALID_THEMES.indexOf(themeName) === -1) return;
  prefs.theme = themeName;
  applyPrefsToDom();
  persistPrefs();
}

export function resetPrefs() {
  const defaults = createDefaultPrefs();
  Object.keys(defaults).forEach(function (k) {
    prefs[k] = defaults[k];
  });
  applyPrefsToDom();
  persistPrefs();
}

if (VueRef && typeof VueRef.watch === 'function') {
  VueRef.watch(
    function () {
      return JSON.stringify(prefs);
    },
    function () {
      applyPrefsToDom();
      persistPrefs();
    }
  );
}

applyPrefsToDom();

export const prefsStore = {
  prefs,
  state: prefs,
  setTheme,
  applyPrefsToDom,
  resetPrefs,
  save() {
    applyPrefsToDom();
    persistPrefs();
  },
};
