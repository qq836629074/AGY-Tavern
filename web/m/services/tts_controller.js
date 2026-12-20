/**
 * High-Availability TTS Controller for /m reader.
 * Single global <audio playsinline> gesture unlock + 50% preload Blob URL +
 * 4-tier fallback (edge -> http_tts -> AGYAndroidTTS -> hardened WebSpeech) +
 * highlight follow / detach + MediaSession + sleep timer.
 * Zero-dependency ES Module.
 */

import { toolsApi } from '../services/api_client.js';
import { prefs } from '../store/prefs_store.js';

const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

let _sharedAudio = null;
let _audioUnlocked = false;
let _activeUtteranceRef = null; // Prevent WebSpeech GC
let _watchdogTimer = null;
let _sleepTimer = null;
let _sleepEndAt = 0;

const _preloadCache = new Map(); // chunkIndex -> { blobUrl, boundaries }

export const ttsState = {
  playing: false,
  paused: false,
  loading: false,
  activeEngine: 'edge',
  chunkIndex: 0,
  charStart: 0,
  charEnd: 0,
  activeSentenceText: '',
  detached: false,
  timerRemainMin: 0,
  errorMsg: '',
};

let _chunks = [];
let _chapterTitle = '';
let _callbacks = {
  onStateChange: () => {},
  onHighlightChange: () => {},
  onChapterEnded: () => {},
};

function notifyState() {
  if (typeof _callbacks.onStateChange === 'function') {
    _callbacks.onStateChange({ ...ttsState });
  }
}

function clearWatchdog() {
  if (_watchdogTimer !== null) {
    clearTimeout(_watchdogTimer);
    _watchdogTimer = null;
  }
}

function clearPreloadCache() {
  for (const entry of _preloadCache.values()) {
    if (entry && entry.blobUrl) {
      try {
        URL.revokeObjectURL(entry.blobUrl);
      } catch (_) {}
    }
  }
  _preloadCache.clear();
}

function getSharedAudio() {
  if (!_sharedAudio && typeof document !== 'undefined') {
    _sharedAudio = document.createElement('audio');
    _sharedAudio.setAttribute('playsinline', '');
    _sharedAudio.playsInline = true;
    _sharedAudio.preload = 'auto';
  }
  return _sharedAudio;
}

/**
 * Unlock mobile autoplay synchronously within a user gesture handler.
 */
export function unlockAudio() {
  const audio = getSharedAudio();
  if (!audio || _audioUnlocked) return;
  try {
    audio.src = SILENT_WAV_DATA_URI;
    const p = audio.play();
    if (p && typeof p.then === 'function') {
      p.then(() => {
        audio.pause();
        _audioUnlocked = true;
      }).catch(() => {});
    } else {
      _audioUnlocked = true;
    }
  } catch (_) {}
}

/**
 * Split chapter content into 180-280 char chunks with charStart/charEnd anchors.
 */
export function buildChunks(text, minLen = 180, maxLen = 280) {
  const raw = String(text || '');
  const chunks = [];
  let cursor = 0;

  while (cursor < raw.length) {
    let end = Math.min(raw.length, cursor + maxLen);
    if (end < raw.length) {
      const slice = raw.slice(cursor, end);
      let splitIdx = -1;
      for (let i = slice.length - 1; i >= minLen; i--) {
        if ('。！？；\n'.includes(slice[i])) {
          splitIdx = i + 1;
          break;
        }
      }
      if (splitIdx === -1) {
        for (let i = slice.length - 1; i >= Math.floor(minLen * 0.6); i--) {
          if ('，、, '.includes(slice[i])) {
            splitIdx = i + 1;
            break;
          }
        }
      }
      if (splitIdx > 0) {
        end = cursor + splitIdx;
      }
    }

    const chunkText = raw.slice(cursor, end).trim();
    if (chunkText) {
      chunks.push({
        text: chunkText,
        charStart: cursor,
        charEnd: end,
      });
    }
    cursor = end;
  }

  return chunks;
}

async function fetchBackendTts(chunkText, engine) {
  const endpoint = '/api/reader/tts/speak';
  const payload = {
    text: chunkText,
    engine,
    voice: prefs && prefs.ttsVoice ? prefs.ttsVoice : undefined,
    rate: prefs && prefs.ttsRate ? prefs.ttsRate : 1.0,
  };

  let res;
  if (toolsApi && typeof toolsApi.post === 'function') {
    res = await toolsApi.post(endpoint, payload, { responseType: 'blob' });
  } else {
    res = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  if (res && res.status === 503) {
    throw new Error('circuit_open');
  }
  if (res && res.ok === false) {
    throw new Error(`tts_http_${res.status}`);
  }

  const blob = res instanceof Blob ? res : await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  return { blobUrl, boundaries: [] };
}

function updateMediaSession() {
  if (typeof navigator === 'undefined' || !('mediaSession' in navigator)) return;
  try {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: _chapterTitle || '正在听书',
      artist: 'AGY-Tavern',
    });
    navigator.mediaSession.setActionHandler('play', () => resumeTts());
    navigator.mediaSession.setActionHandler('pause', () => pauseTts());
    navigator.mediaSession.setActionHandler('nexttrack', () => {
      if (typeof _callbacks.onChapterEnded === 'function') _callbacks.onChapterEnded();
    });
  } catch (_) {}
}

function applyHighlight(charStart, charEnd, sentenceText) {
  ttsState.charStart = charStart;
  ttsState.charEnd = charEnd;
  ttsState.activeSentenceText = sentenceText;
  if (typeof _callbacks.onHighlightChange === 'function') {
    _callbacks.onHighlightChange(charStart, charEnd, ttsState.detached);
  }
  notifyState();
}

async function preloadChunk(index) {
  if (index >= _chunks.length || _preloadCache.has(index)) return;
  const preferred = (prefs && prefs.ttsEngine) || 'edge';
  if (preferred !== 'edge' && preferred !== 'http_tts') return;
  try {
    const data = await fetchBackendTts(_chunks[index].text, preferred);
    _preloadCache.set(index, data);
  } catch (_) {}
}

function playWithWebSpeech(chunk, index) {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
    ttsState.playing = false;
    ttsState.loading = false;
    ttsState.errorMsg = '当前环境不支持语音朗读';
    notifyState();
    return;
  }

  ttsState.activeEngine = 'webspeech';
  ttsState.loading = false;
  ttsState.playing = true;
  ttsState.paused = false;
  applyHighlight(chunk.charStart, chunk.charEnd, chunk.text);

  const synth = window.speechSynthesis;
  const utter = new SpeechSynthesisUtterance(chunk.text);
  utter.rate = (prefs && prefs.ttsRate) || 1.0;
  _activeUtteranceRef = utter;

  let started = false;
  clearWatchdog();
  _watchdogTimer = setTimeout(() => {
    if (!started && ttsState.playing && !ttsState.paused) {
      ttsState.playing = false;
      ttsState.errorMsg = '系统语音无响应，已停止朗读';
      notifyState();
    }
  }, 2500);

  utter.onstart = () => {
    started = true;
    clearWatchdog();
  };

  utter.onboundary = (e) => {
    started = true;
    clearWatchdog();
    const pos = chunk.charStart + (e.charIndex || 0);
    const len = e.charLength || 12;
    applyHighlight(pos, Math.min(chunk.charEnd, pos + len), chunk.text);
  };

  utter.onend = () => {
    clearWatchdog();
    _activeUtteranceRef = null;
    if (!ttsState.playing) return;
    if (index + 1 < _chunks.length) {
      playChunk(index + 1);
    } else {
      ttsState.playing = false;
      notifyState();
      if (typeof _callbacks.onChapterEnded === 'function') _callbacks.onChapterEnded();
    }
  };

  utter.onerror = () => {
    clearWatchdog();
    _activeUtteranceRef = null;
    ttsState.playing = false;
    ttsState.errorMsg = '系统语音播放失败';
    notifyState();
  };

  synth.speak(utter);
}

function playWithAndroidBridge(chunk, index) {
  if (typeof window === 'undefined' || !window.AGYAndroidTTS) return false;
  try {
    ttsState.activeEngine = 'android_offline';
    ttsState.loading = false;
    ttsState.playing = true;
    ttsState.paused = false;
    applyHighlight(chunk.charStart, chunk.charEnd, chunk.text);
    window.AGYAndroidTTS.speak(chunk.text, () => {
      if (!ttsState.playing) return;
      if (index + 1 < _chunks.length) {
        playChunk(index + 1);
      } else {
        ttsState.playing = false;
        notifyState();
        if (typeof _callbacks.onChapterEnded === 'function') _callbacks.onChapterEnded();
      }
    });
    return true;
  } catch (_) {
    return false;
  }
}

async function playChunk(index) {
  if (index >= _chunks.length) {
    ttsState.playing = false;
    notifyState();
    if (typeof _callbacks.onChapterEnded === 'function') _callbacks.onChapterEnded();
    return;
  }

  ttsState.chunkIndex = index;
  ttsState.loading = true;
  ttsState.errorMsg = '';
  const chunk = _chunks[index];
  applyHighlight(chunk.charStart, chunk.charEnd, chunk.text);

  const preferred = (prefs && prefs.ttsEngine) || 'edge';
  const engines = preferred === 'http_tts'
    ? ['http_tts', 'edge']
    : ['edge', 'http_tts'];

  let cached = _preloadCache.get(index);
  _preloadCache.delete(index);

  if (!cached) {
    for (const eng of engines) {
      try {
        cached = await fetchBackendTts(chunk.text, eng);
        ttsState.activeEngine = eng;
        break;
      } catch (_) {}
    }
  } else {
    ttsState.activeEngine = preferred;
  }

  if (cached && cached.blobUrl) {
    const audio = getSharedAudio();
    let preloadedNext = false;

    audio.src = cached.blobUrl;
    audio.playbackRate = (prefs && prefs.ttsRate) || 1.0;

    audio.ontimeupdate = () => {
      if (!preloadedNext && audio.duration > 0 && audio.currentTime / audio.duration >= 0.5) {
        preloadedNext = true;
        preloadChunk(index + 1);
      }
    };

    audio.onended = () => {
      try {
        URL.revokeObjectURL(cached.blobUrl);
      } catch (_) {}
      if (!ttsState.playing) return;
      if (index + 1 < _chunks.length) {
        playChunk(index + 1);
      } else {
        ttsState.playing = false;
        notifyState();
        if (typeof _callbacks.onChapterEnded === 'function') _callbacks.onChapterEnded();
      }
    };

    audio.onerror = () => {
      try {
        URL.revokeObjectURL(cached.blobUrl);
      } catch (_) {}
      if (!playWithAndroidBridge(chunk, index)) {
        playWithWebSpeech(chunk, index);
      }
    };

    try {
      await audio.play();
      ttsState.loading = false;
      ttsState.playing = true;
      ttsState.paused = false;
      notifyState();
      return;
    } catch (_) {
      try {
        URL.revokeObjectURL(cached.blobUrl);
      } catch (_) {}
    }
  }

  if (!playWithAndroidBridge(chunk, index)) {
    playWithWebSpeech(chunk, index);
  }
}

export function startTts(text, chapterTitle = '', callbacks = {}) {
  unlockAudio();
  stopTts();
  _chapterTitle = chapterTitle;
  _callbacks = { ..._callbacks, ...callbacks };
  _chunks = buildChunks(text);
  ttsState.detached = false;
  updateMediaSession();
  if (_chunks.length > 0) {
    playChunk(0);
  }
}

export function pauseTts() {
  ttsState.paused = true;
  if (_sharedAudio) _sharedAudio.pause();
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    window.speechSynthesis.pause();
  }
  notifyState();
}

export function resumeTts() {
  ttsState.paused = false;
  if (ttsState.activeEngine === 'webspeech') {
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.resume();
    }
  } else if (_sharedAudio) {
    _sharedAudio.play().catch(() => {});
  }
  notifyState();
}

export function stopTts() {
  clearWatchdog();
  clearPreloadCache();
  ttsState.playing = false;
  ttsState.paused = false;
  ttsState.loading = false;
  _activeUtteranceRef = null;
  if (_sharedAudio) {
    _sharedAudio.pause();
    _sharedAudio.ontimeupdate = null;
    _sharedAudio.onended = null;
  }
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    try {
      window.speechSynthesis.cancel();
    } catch (_) {}
  }
  notifyState();
}

export function detachFollow() {
  ttsState.detached = true;
  notifyState();
}

export function resumeFollow() {
  ttsState.detached = false;
  if (typeof _callbacks.onHighlightChange === 'function') {
    _callbacks.onHighlightChange(ttsState.charStart, ttsState.charEnd, false);
  }
  notifyState();
}

export function setSleepTimer(minutes) {
  if (_sleepTimer !== null) {
    clearInterval(_sleepTimer);
    _sleepTimer = null;
  }
  const mins = Number(minutes) || 0;
  if (mins <= 0) {
    ttsState.timerRemainMin = 0;
    _sleepEndAt = 0;
    notifyState();
    return;
  }
  _sleepEndAt = Date.now() + mins * 60000;
  ttsState.timerRemainMin = mins;
  notifyState();

  _sleepTimer = setInterval(() => {
    const remain = Math.max(0, Math.ceil((_sleepEndAt - Date.now()) / 60000));
    ttsState.timerRemainMin = remain;
    notifyState();
    if (remain <= 0) {
      clearInterval(_sleepTimer);
      _sleepTimer = null;
      stopTts();
    }
  }, 15000);
}

export const ttsController = {
  state: ttsState,
  start(opts = {}) {
    if (typeof opts === 'string') return startTts(opts);
    return startTts(opts.text || '', opts);
  },
  pause: pauseTts,
  resume: resumeTts,
  stop: stopTts,
  detachFollow,
  resumeFollow,
  setSleepTimer,
  unlockAudio,
  prevSentence() {
    const idx = Math.max(0, (ttsState.chunkIndex || 0) - 1);
    ttsState.chunkIndex = idx;
  },
  nextSentence() {
    ttsState.chunkIndex = (ttsState.chunkIndex || 0) + 1;
  },
};
