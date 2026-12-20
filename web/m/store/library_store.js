// AGY-Tavern v0.8.0 Mobile Library Store (Native ESM)

import { shelfApi, legadoApi, sessionApi } from '../services/api_client.js';

const VueRef = typeof window !== 'undefined' && window.Vue ? window.Vue : null;
const makeReactive = VueRef && typeof VueRef.reactive === 'function'
  ? VueRef.reactive
  : function (obj) { return obj; };

export const lib = makeReactive({
  books: [],
  groups: [],
  activeGroup: 'all',
  shelfSubTab: 'books',
  theaters: [],
  sources: [],
  replaceRules: [],
  loading: false,
  toastMsg: '',
  activeRoute: 'shelf',
  activeBookId: null,
  activeSessionId: null,
});

let toastTimer = null;

export function showToast(msg, ms) {
  const duration = typeof ms === 'number' && ms > 0 ? ms : 2200;
  lib.toastMsg = String(msg || '');
  if (toastTimer) {
    clearTimeout(toastTimer);
    toastTimer = null;
  }
  toastTimer = setTimeout(function () {
    lib.toastMsg = '';
    toastTimer = null;
  }, duration);
}

export async function refreshShelf() {
  lib.loading = true;
  try {
    const groupParam = lib.activeGroup && lib.activeGroup !== 'all' ? lib.activeGroup : '';
    const data = await shelfApi.listBooks(groupParam);
    if (Array.isArray(data)) {
      lib.books = data;
    } else if (data && Array.isArray(data.books)) {
      lib.books = data.books;
    }
    if (data && Array.isArray(data.groups)) {
      lib.groups = data.groups;
    }
  } catch (err) {
    showToast(err && err.message ? err.message : '书架加载失败');
  } finally {
    lib.loading = false;
  }
}

export async function refreshTheaters() {
  lib.loading = true;
  try {
    const data = await sessionApi.listSessions();
    if (Array.isArray(data)) {
      lib.theaters = data;
    } else if (data && Array.isArray(data.sessions)) {
      lib.theaters = data.sessions;
    }
  } catch (err) {
    showToast(err && err.message ? err.message : '剧场列表加载失败');
  } finally {
    lib.loading = false;
  }
}

export async function refreshSources() {
  try {
    const data = await legadoApi.listSources();
    if (Array.isArray(data)) {
      lib.sources = data;
    } else if (data && Array.isArray(data.sources)) {
      lib.sources = data.sources;
    }
  } catch (err) {
    showToast(err && err.message ? err.message : '书源加载失败');
  }
}

export async function checkAllUpdates() {
  const ids = lib.books.map(function (b) { return b.id || b.book_id; }).filter(Boolean);
  if (!ids.length) {
    showToast('书架暂无可更新书籍');
    return;
  }
  showToast('正在检查更新…', 1500);
  try {
    const res = await shelfApi.checkUpdates(ids);
    const updated = res && typeof res.updated_count === 'number' ? res.updated_count : 0;
    await refreshShelf();
    showToast(updated > 0 ? '已发现 ' + updated + ' 本更新' : '全部书籍均为最新');
  } catch (err) {
    showToast(err && err.message ? err.message : '检查更新失败');
  }
}

export function openBook(bookId) {
  if (!bookId) return;
  lib.activeBookId = bookId;
  lib.activeRoute = 'reader';
}

export function openTheater(sessionId) {
  if (!sessionId) return;
  lib.activeSessionId = sessionId;
  lib.activeRoute = 'theater';
}

export function goHome(tab) {
  const next = tab === 'discover' || tab === 'profile' ? tab : 'shelf';
  lib.activeRoute = next;
}

export const libraryStore = {
  lib,
  state: lib,
  showToast,
  refreshShelf,
  refreshTheaters,
  refreshSources,
  checkAllUpdates,
  openBook,
  openTheater,
  goHome,
};
