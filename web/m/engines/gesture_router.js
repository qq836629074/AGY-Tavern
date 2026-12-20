/**
 * Gesture Router: 3x3 tap zones, horizontal drag/swipe, long-press selection guard, and APK volume keys.
 * Zero-dependency ES Module.
 */

export const DEFAULT_TAP_ZONES = [
  'prev', 'prev', 'next',
  'prev', 'menu', 'next',
  'prev', 'next', 'next',
];

function hasActiveTextSelection() {
  if (typeof window === 'undefined' || typeof window.getSelection !== 'function') return false;
  const sel = window.getSelection();
  return !!(sel && String(sel.toString()).trim().length > 0);
}

/**
 * Create gesture router bound to a reader container element.
 * @param {HTMLElement} el
 * @param {object} callbacks
 * @returns {{ destroy: () => void }}
 */
export function createGestureRouter(el, callbacks = {}) {
  const {
    onPrev = () => {},
    onNext = () => {},
    onMenu = () => {},
    onDragStart = () => {},
    onDragMove = () => {},
    onDragEnd = () => {},
    onLongPress = () => {},
    getTapZones = () => DEFAULT_TAP_ZONES,
    isPagedMode = () => true,
  } = callbacks;

  let pointerActive = false;
  let pointerId = null;
  let startX = 0;
  let startY = 0;
  let lastX = 0;
  let lastTime = 0;
  let velocity = 0;
  let isDragging = false;
  let longPressTriggered = false;
  let longPressTimer = null;

  const clearLongPress = () => {
    if (longPressTimer !== null) {
      clearTimeout(longPressTimer);
      longPressTimer = null;
    }
  };

  const handlePointerDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    pointerActive = true;
    pointerId = e.pointerId;
    startX = e.clientX;
    startY = e.clientY;
    lastX = e.clientX;
    lastTime = performance.now();
    velocity = 0;
    isDragging = false;
    longPressTriggered = false;

    clearLongPress();
    longPressTimer = setTimeout(() => {
      if (pointerActive && !isDragging) {
        longPressTriggered = true;
        onLongPress(startX, startY, e.target);
      }
    }, 350);
  };

  const handlePointerMove = (e) => {
    if (!pointerActive || (pointerId !== null && e.pointerId !== pointerId)) return;

    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    const dist = Math.hypot(dx, dy);

    if (dist >= 8) {
      clearLongPress();
    }

    if (longPressTriggered || hasActiveTextSelection()) return;

    const now = performance.now();
    const dt = Math.max(1, now - lastTime);
    velocity = (e.clientX - lastX) / dt;
    lastX = e.clientX;
    lastTime = now;

    if (!isDragging && isPagedMode() && Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(dy) * 1.2) {
      isDragging = true;
      onDragStart(dx, dy, e.clientX, e.clientY);
    }

    if (isDragging) {
      if (e.cancelable) e.preventDefault();
      onDragMove(dx, dy, e.clientX, e.clientY);
    }
  };

  const handlePointerUp = (e) => {
    if (!pointerActive || (pointerId !== null && e.pointerId !== pointerId)) return;

    clearLongPress();
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    const wasDragging = isDragging;
    const wasLongPress = longPressTriggered;

    pointerActive = false;
    pointerId = null;
    isDragging = false;
    longPressTriggered = false;

    if (wasLongPress || hasActiveTextSelection()) return;

    if (wasDragging) {
      onDragEnd(dx, dy, velocity);
      return;
    }

    if (Math.hypot(dx, dy) > 10) return;

    const rect = el.getBoundingClientRect();
    const relX = Math.max(0, Math.min(0.9999, (e.clientX - rect.left) / Math.max(1, rect.width)));
    const relY = Math.max(0, Math.min(0.9999, (e.clientY - rect.top) / Math.max(1, rect.height)));
    const col = Math.floor(relX * 3);
    const row = Math.floor(relY * 3);
    const zoneIndex = row * 3 + col;

    const zones = getTapZones() || DEFAULT_TAP_ZONES;
    const action = zones[zoneIndex] || DEFAULT_TAP_ZONES[zoneIndex];

    if (action === 'prev') onPrev();
    else if (action === 'next') onNext();
    else if (action === 'menu') onMenu();
  };

  const handlePointerCancel = () => {
    clearLongPress();
    if (isDragging) {
      onDragEnd(0, 0, 0);
    }
    pointerActive = false;
    pointerId = null;
    isDragging = false;
    longPressTriggered = false;
  };

  el.addEventListener('pointerdown', handlePointerDown);
  window.addEventListener('pointermove', handlePointerMove, { passive: false });
  window.addEventListener('pointerup', handlePointerUp);
  window.addEventListener('pointercancel', handlePointerCancel);

  return {
    destroy() {
      clearLongPress();
      el.removeEventListener('pointerdown', handlePointerDown);
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
      window.removeEventListener('pointercancel', handlePointerCancel);
    },
  };
}

/**
 * Bind hardware volume keys, keyboard page keys, and Android APK host bridge.
 * Returns cleanup function.
 */
export function bindVolumeKeys(onPrev, onNext, isTtsPlaying = () => false) {
  const dispatchDir = (dir) => {
    if (typeof isTtsPlaying === 'function' && isTtsPlaying()) {
      return false; // Yield back to system volume while TTS is playing
    }
    if (dir === 'prev' || dir === 'up') {
      if (typeof onPrev === 'function') onPrev();
      return true;
    }
    if (dir === 'next' || dir === 'down') {
      if (typeof onNext === 'function') onNext();
      return true;
    }
    return false;
  };

  const handleKeyDown = (e) => {
    const tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable)) {
      return;
    }

    switch (e.key) {
      case 'ArrowLeft':
      case 'PageUp':
      case 'AudioVolumeUp':
        if (dispatchDir('prev') && e.cancelable) e.preventDefault();
        break;
      case 'ArrowRight':
      case 'PageDown':
      case 'AudioVolumeDown':
        if (dispatchDir('next') && e.cancelable) e.preventDefault();
        break;
      default:
        break;
    }
  };

  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', handleKeyDown);
    window.__AGY_ON_VOLUME_KEY__ = (dir) => dispatchDir(dir);
  }

  return () => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('keydown', handleKeyDown);
      delete window.__AGY_ON_VOLUME_KEY__;
    }
  };
}
