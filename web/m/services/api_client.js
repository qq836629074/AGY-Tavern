/**
 * AGY-Tavern v0.8.0 /m 统一后端 API 客户端
 * 严格对齐后端 B3/B5b/B7b 真实路由并兼容全部视图调用方法名
 */

function _buildQuery(params = {}) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v === undefined || v === null || v === '') continue;
    qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `?${s}` : '';
}

async function _handleResponse(res, opts = {}) {
  if (res.status === 401) {
    const err = new Error('需要局域网 PIN 验证，请先完成登录');
    err.status = 401;
    throw err;
  }
  if (opts.responseType === 'blob') {
    if (!res.ok) {
      let msg = `请求失败 (${res.status})`;
      try {
        const j = await res.json();
        msg = j.error || j.message || msg;
        const err = new Error(msg);
        err.status = res.status;
        err.data = j;
        throw err;
      } catch (e) {
        if (e.status) throw e;
        const err = new Error(msg);
        err.status = res.status;
        throw err;
      }
    }
    const blob = await res.blob();
    return {
      ok: true,
      blob,
      headers: res.headers,
      duration_ms: Number(res.headers.get('X-TTS-Duration-Ms') || 0),
      engine: res.headers.get('X-TTS-Engine') || 'edge',
    };
  }
  const ct = (res.headers.get('Content-Type') || '').toLowerCase();
  let data = null;
  if (ct.includes('application/json')) {
    data = await res.json();
  } else {
    const text = await res.text();
    try {
      data = JSON.parse(text);
    } catch {
      data = { ok: res.ok, text };
    }
  }
  if (!res.ok) {
    const err = new Error((data && (data.error || data.message)) || `请求失败 (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export async function apiGet(url, params = null, opts = {}) {
  const fullUrl = params ? `${url}${_buildQuery(params)}` : url;
  const res = await fetch(fullUrl, {
    method: 'GET',
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    signal: opts.signal,
  });
  return _handleResponse(res, opts);
}

export async function apiPost(url, body = {}, opts = {}) {
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body ?? {}),
    signal: opts.signal,
  });
  return _handleResponse(res, opts);
}

export async function apiUploadFile(url, fileOrFormData, extraFields = {}) {
  let fd;
  if (fileOrFormData instanceof FormData) {
    fd = fileOrFormData;
  } else {
    fd = new FormData();
    fd.append('file', fileOrFormData);
  }
  for (const [k, v] of Object.entries(extraFields || {})) {
    if (v !== undefined && v !== null) fd.append(k, String(v));
  }
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    body: fd,
  });
  return _handleResponse(res);
}

export const shelfApi = {
  listBooks(groupOrParams) {
    const params =
      typeof groupOrParams === 'string'
        ? { group: groupOrParams }
        : groupOrParams && typeof groupOrParams === 'object'
          ? groupOrParams
          : {};
    return apiGet('/api/reader/shelf', params);
  },
  listGroups() {
    return apiGet('/api/reader/shelf').then((r) => ({ ok: true, groups: r.groups || [] }));
  },
  getBook(bookId, includeToc = 0) {
    return apiGet('/api/reader/book', { book_id: bookId, include_toc: includeToc ? 1 : 0 });
  },
  getToc(bookId, refresh = 0) {
    return apiGet('/api/reader/toc', { book_id: bookId, refresh: refresh ? 1 : 0 });
  },
  getChapter(bookIdOrParams, index = 0, refresh = 0, includeToc = 0) {
    if (bookIdOrParams && typeof bookIdOrParams === 'object') {
      return apiGet('/api/reader/chapter', bookIdOrParams);
    }
    return apiGet('/api/reader/chapter', {
      book_id: bookIdOrParams,
      index,
      refresh: refresh ? 1 : 0,
      include_toc: includeToc ? 1 : 0,
    });
  },
  addBook(payload) {
    return apiPost('/api/reader/shelf/add', payload);
  },
  addFromLegado(item) {
    return apiPost('/api/reader/shelf/add', {
      name: item.name || item.book_name || '未命名',
      author: item.author || '',
      origin: item.source_url || item.origin || '',
      origin_name: item.source_name || item.origin_name || '',
      book_url: item.book_url || '',
      toc_url: item.toc_url || '',
      cover_url: item.cover_url || '',
      intro: item.intro || '',
      kind: item.kind || '',
      fetch_toc: true,
    });
  },
  updateBook(bookId, patch = {}) {
    return apiPost('/api/reader/shelf/update', { book_id: bookId, ...patch });
  },
  updateBookMeta(bookId, patch = {}) {
    return apiPost('/api/reader/shelf/update', { book_id: bookId, ...patch });
  },
  deleteBook(bookId) {
    return apiPost('/api/reader/shelf/delete', { book_id: bookId });
  },
  removeBook(bookId) {
    return apiPost('/api/reader/shelf/delete', { book_id: bookId });
  },
  checkUpdates(bookIds) {
    return apiPost('/api/reader/shelf/check_updates', Array.isArray(bookIds) && bookIds.length ? { book_ids: bookIds } : {});
  },
  saveProgress(payload) {
    return apiPost('/api/reader/progress', payload);
  },
  importNovel(fileOrFd, extra) {
    return apiUploadFile('/api/import/novel', fileOrFd, extra);
  },
  importBook(fileOrFd, extra) {
    return apiUploadFile('/api/import/novel', fileOrFd, extra);
  },
  reparseTxt(bookId, ruleId, ruleRegex = '') {
    return apiPost('/api/reader/txt_toc_rules/resplit', { book_id: bookId, rule_id: ruleId, rule_regex: ruleRegex });
  },
  listBookmarks(bookId) {
    return apiGet('/api/reader/bookmarks', bookId ? { book_id: bookId } : {});
  },
  addBookmark(payload) {
    return apiPost('/api/reader/bookmarks/add', payload);
  },
  deleteBookmark(idOrPayload) {
    const bookmark_id = typeof idOrPayload === 'string' ? idOrPayload : (idOrPayload?.bookmark_id || idOrPayload?.id);
    return apiPost('/api/reader/bookmarks/delete', { bookmark_id });
  },
  getStats(days = 30) {
    return apiGet('/api/reader/stats', { days });
  },
  recordStats(payload) {
    return apiPost('/api/reader/stats/record', {
      book_id: payload.book_id,
      read_seconds: payload.read_seconds ?? payload.seconds ?? 0,
      chars_read: payload.chars_read ?? 0,
      chapters_finished: payload.chapters_finished ?? 0,
    });
  },
  exportTxtUrl(bookId) {
    return `/api/reader/export_txt${_buildQuery({ book_id: bookId })}`;
  },
  imageProxyUrl(url, sourceUrl = '', referer = '') {
    if (!url) return '';
    if (url.startsWith('/') || url.startsWith('data:')) return url;
    return `/api/reader/image_proxy${_buildQuery({ url, source_url: sourceUrl, referer })}`;
  },
};

export const legadoApi = {
  listSources(params = {}) {
    return apiGet('/api/legado/sources', params);
  },
  exportSources(params = { format: 'json' }) {
    return apiGet('/api/legado/sources/export', params);
  },
  importSources(payload) {
    if (Array.isArray(payload)) return apiPost('/api/legado/sources/import', { sources: payload });
    if (typeof payload === 'string') return apiPost('/api/legado/sources/import', { raw_text: payload });
    return apiPost('/api/legado/sources/import', payload || {});
  },
  updateSource(sourceUrl, patch = {}) {
    return apiPost('/api/legado/sources/update', { source_url: sourceUrl, ...patch });
  },
  saveSource(sourceObj) {
    return apiPost('/api/legado/sources/import', { sources: [sourceObj] });
  },
  deleteSource(sourceUrl) {
    return apiPost('/api/legado/sources/delete', { source_url: sourceUrl });
  },
  restoreDemoSources(force = true) {
    return apiPost('/api/legado/sources/seed_demo', { force });
  },
  search(payload) {
    return apiPost('/api/legado/search', payload);
  },
  searchBooks(keyword, extra = {}) {
    return apiPost('/api/legado/search', { keyword, aggregate: true, ...extra });
  },
  getExploreCategories(sourceUrl) {
    return apiGet('/api/legado/explore/categories', { source_url: sourceUrl });
  },
  getExploreBooks(params) {
    return apiGet('/api/legado/explore/books', {
      source_url: params.source_url || params.source_id || params.sourceUrl,
      explore_url: params.explore_url || params.url || params.exploreUrl,
      page: params.page || 1,
    });
  },
  explore(sourceUrl, exploreUrl, page = 1) {
    return apiGet('/api/legado/explore/books', { source_url: sourceUrl, explore_url: exploreUrl, page });
  },
  getBookInfo(sourceUrl, bookUrl, fetchToc = true) {
    return apiPost('/api/legado/book_info', { source_url: sourceUrl, book_url: bookUrl, fetch_toc: fetchToc });
  },
  getChapter(params) {
    return apiGet('/api/reader/chapter', params);
  },
  switchSource(payload) {
    return apiPost('/api/legado/switch_source', payload);
  },
  checkUpdates(bookIds) {
    return shelfApi.checkUpdates(bookIds);
  },
  cacheChapters(bookId, opts = {}) {
    return apiPost('/api/reader/chapter/cache_batch', {
      book_id: bookId,
      start_index: opts.start_index ?? opts.from_index ?? 0,
      count: opts.count ?? 20,
    });
  },
  debugSource(payload) {
    return apiPost('/api/legado/debug', {
      source_url: payload.source_url || payload.source_id || '',
      source: payload.source,
      query: payload.query || payload.key || '',
    });
  },
  addBookFromSource(item) {
    return shelfApi.addFromLegado(item);
  },
  listReplaceRules(enabledOnly = false) {
    return toolsApi.listReplaceRules(enabledOnly);
  },
  saveReplaceRule(rule) {
    return toolsApi.saveReplaceRule(rule);
  },
  deleteReplaceRule(ruleId) {
    return toolsApi.deleteReplaceRule(ruleId);
  },
};

export const toolsApi = {
  get: apiGet,
  post: apiPost,
  listReplaceRules(enabledOnly = false) {
    return apiGet('/api/reader/replace_rules', enabledOnly ? { enabled_only: 1 } : {});
  },
  saveReplaceRule(rule) {
    return apiPost('/api/reader/replace_rules/upsert', rule);
  },
  addPurifyRule(rule) {
    return apiPost('/api/reader/replace_rules/upsert', rule);
  },
  importReplaceRules(payload) {
    return apiPost('/api/reader/replace_rules/import', payload);
  },
  deleteReplaceRule(ruleId) {
    return apiPost('/api/reader/replace_rules/delete', { rule_id: ruleId });
  },
  purifyPreview(payload) {
    return apiPost('/api/reader/purify_preview', payload);
  },
  listTxtRules() {
    return apiGet('/api/reader/txt_toc_rules');
  },
  saveTxtRule(rule) {
    return apiPost('/api/reader/txt_toc_rules/import', { rules: [rule] });
  },
  deleteTxtRule(ruleId) {
    return apiPost('/api/reader/txt_toc_rules/delete', { rule_id: ruleId });
  },
  resplitTxt(payload) {
    return apiPost('/api/reader/txt_toc_rules/resplit', payload);
  },
  listBookmarks(bookId) {
    return shelfApi.listBookmarks(bookId);
  },
  saveBookmark(payload) {
    return shelfApi.addBookmark(payload);
  },
  deleteBookmark(id) {
    return shelfApi.deleteBookmark(id);
  },
  cacheChapters(bookId, fromIndex = 0, count = 20) {
    return legadoApi.cacheChapters(bookId, { start_index: fromIndex, count });
  },
  listTtsVoices() {
    return apiGet('/api/reader/tts/voices');
  },
  getHttpTtsConfigs() {
    return apiGet('/api/reader/tts/http_config');
  },
  saveHttpTtsConfig(payload) {
    return apiPost('/api/reader/tts/http_config', payload);
  },
  resetTtsCircuit() {
    return apiPost('/api/reader/tts/reset_circuit', {});
  },
  synthesizeTts(payload, opts = {}) {
    return apiPost('/api/reader/tts/speak', payload, opts);
  },
  async searchInBook({ book_id, query }) {
    const tocRes = await shelfApi.getToc(book_id);
    const q = String(query || '').trim().toLowerCase();
    const matches = (tocRes.chapters || [])
      .filter((c) => String(c.title || '').toLowerCase().includes(q))
      .slice(0, 50)
      .map((c) => ({ chapter_index: c.chapter_index, title: c.title, snippet: c.title }));
    return { ok: true, matches };
  },
};

export const aiSyncApi = {
  transmigrate(payload) {
    return apiPost('/api/reader/transmigrate', payload);
  },
  prepareContinue(payload) {
    return apiPost('/api/reader/continue/prepare', payload);
  },
  generateIf(payload) {
    return apiPost('/api/reader/continue/generate', payload);
  },
  continueChapter(payload) {
    return apiPost('/api/reader/continue/generate', payload);
  },
  listVirtualChapters(bookId, afterIndex) {
    return apiGet('/api/reader/ai/virtual_chapters', {
      book_id: bookId,
      after_chapter_index: afterIndex,
    });
  },
  getVirtualChapter(vchapId) {
    return apiGet('/api/reader/ai/virtual_chapter', { vchap_id: vchapId });
  },
  deleteVirtualChapter(vchapId) {
    return apiPost('/api/reader/ai/virtual_chapter/delete', { vchap_id: vchapId });
  },
  saveLore(payload) {
    return apiPost('/api/reader/ai/lore/save', payload);
  },
  lookup(payload) {
    return apiPost('/api/reader/ai/lookup', payload);
  },
  ask(payload) {
    return apiPost('/api/reader/ai/ask', payload);
  },
  explainSelection(payload) {
    return apiPost('/api/reader/ai/ask', payload);
  },
  getWebdavConfig() {
    return apiGet('/api/reader/sync/config');
  },
  getSyncStatus() {
    return apiGet('/api/reader/sync/config');
  },
  saveWebdavConfig(payload) {
    return apiPost('/api/reader/sync/config', payload);
  },
  testWebdav() {
    return apiPost('/api/reader/sync/test', {});
  },
  syncState(payload = {}) {
    return apiPost('/api/reader/sync/run', payload);
  },
  runWebdavSync(payload = {}) {
    return apiPost('/api/reader/sync/run', payload);
  },
};

export const sessionApi = {
  getState() {
    return apiGet('/api/session/state');
  },
  listSessions() {
    return apiGet('/api/session/state');
  },
  getSession(sessionId) {
    return apiGet('/api/session/state', sessionId ? { session_id: sessionId } : {});
  },
  loadSession(sessionId) {
    return apiPost('/api/session/load', { session_id: sessionId });
  },
  rewind(payload = {}) {
    return apiPost('/api/session/rewind', payload);
  },
  swipe(payload = {}) {
    return apiPost('/api/session/swipe', payload);
  },
  deleteSession(sessionId) {
    return apiPost('/api/session/delete', { session_id: sessionId });
  },
};
