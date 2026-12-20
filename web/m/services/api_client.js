// AGY-Tavern v0.8.0 Mobile Reader API Client (Native ESM)

function extractErrorMessage(data, fallback) {
  if (!data) return fallback;
  if (typeof data === 'string') return data || fallback;
  if (data.error) return String(data.error);
  if (data.message) return String(data.message);
  if (data.detail) return String(data.detail);
  return fallback;
}

async function parseJsonSafe(res) {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch (e) {
    return { raw: text };
  }
}

function handleError(res, data) {
  if (res.status === 401) {
    const err = new Error('需要局域网 PIN 验证（401），请先完成授权后再重试');
    err.status = 401;
    err.data = data;
    throw err;
  }
  const msg = extractErrorMessage(data, '请求失败（HTTP ' + res.status + '）');
  const err = new Error(msg);
  err.status = res.status;
  err.data = data;
  throw err;
}

export async function apiGet(url) {
  const res = await fetch(url, {
    method: 'GET',
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  });
  const data = await parseJsonSafe(res);
  if (!res.ok) handleError(res, data);
  return data;
}

export async function apiPost(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: body === undefined ? '{}' : JSON.stringify(body),
  });
  const data = await parseJsonSafe(res);
  if (!res.ok) handleError(res, data);
  return data;
}

export async function apiUploadFile(url, file, extraFields) {
  const fd = new FormData();
  fd.append('file', file);
  if (extraFields && typeof extraFields === 'object') {
    Object.keys(extraFields).forEach(function (key) {
      if (extraFields[key] !== undefined && extraFields[key] !== null) {
        fd.append(key, String(extraFields[key]));
      }
    });
  }
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    body: fd,
  });
  const data = await parseJsonSafe(res);
  if (!res.ok) handleError(res, data);
  return data;
}

// 书架与阅读器核心 API
export const shelfApi = {
  listBooks: function (group) {
    const q = group ? '?group=' + encodeURIComponent(group) : '';
    return apiGet('/api/reader/books' + q);
  },
  getBook: function (bookId) {
    return apiGet('/api/reader/book/' + encodeURIComponent(bookId));
  },
  getToc: function (bookId) {
    return apiGet('/api/reader/book/' + encodeURIComponent(bookId) + '/toc');
  },
  getChapter: function (bookId, chapterIndex) {
    return apiGet(
      '/api/reader/book/' +
        encodeURIComponent(bookId) +
        '/chapter/' +
        encodeURIComponent(String(chapterIndex))
    );
  },
  saveProgress: function (payload) {
    return apiPost('/api/reader/progress', payload);
  },
  updateBookMeta: function (payload) {
    return apiPost('/api/reader/book/meta', payload);
  },
  deleteBook: function (bookId) {
    return apiPost('/api/reader/book/delete', { book_id: bookId });
  },
  listGroups: function () {
    return apiGet('/api/reader/groups');
  },
  saveGroup: function (payload) {
    return apiPost('/api/reader/groups/save', payload);
  },
  importNovel: function (file, extraFields) {
    return apiUploadFile('/api/import/novel', file, extraFields);
  },
  checkUpdates: function (bookIds) {
    return apiPost('/api/reader/check_updates', { book_ids: bookIds || [] });
  },
};

// 书源 / 发现 / 净化规则 API (Legado 兼容)
export const legadoApi = {
  listSources: function () {
    return apiGet('/api/legado/sources');
  },
  saveSource: function (source) {
    return apiPost('/api/legado/sources/save', source);
  },
  importSources: function (payload) {
    return apiPost('/api/legado/sources/import', payload);
  },
  deleteSource: function (id) {
    return apiPost('/api/legado/sources/delete', { id: id });
  },
  searchBooks: function (query, sourceId) {
    return apiPost('/api/legado/search', { query: query, source_id: sourceId || '' });
  },
  explore: function (sourceId, url) {
    return apiPost('/api/legado/explore', { source_id: sourceId, url: url || '' });
  },
  addBookFromSource: function (payload) {
    return apiPost('/api/legado/add_book', payload);
  },
  listReplaceRules: function () {
    return apiGet('/api/legado/replace_rules');
  },
  saveReplaceRule: function (rule) {
    return apiPost('/api/legado/replace_rules/save', rule);
  },
  deleteReplaceRule: function (id) {
    return apiPost('/api/legado/replace_rules/delete', { id: id });
  },
};

// 工具类 API（书签/划线/TTS/缓存/导出）
export const toolsApi = {
  listBookmarks: function (bookId) {
    return apiGet('/api/reader/bookmarks?book_id=' + encodeURIComponent(bookId));
  },
  saveBookmark: function (payload) {
    return apiPost('/api/reader/bookmarks/save', payload);
  },
  deleteBookmark: function (id) {
    return apiPost('/api/reader/bookmarks/delete', { id: id });
  },
  listHighlights: function (bookId) {
    return apiGet('/api/reader/highlights?book_id=' + encodeURIComponent(bookId));
  },
  saveHighlight: function (payload) {
    return apiPost('/api/reader/highlights/save', payload);
  },
  deleteHighlight: function (id) {
    return apiPost('/api/reader/highlights/delete', { id: id });
  },
  synthesizeTts: function (payload) {
    return apiPost('/api/reader/tts', payload);
  },
  cacheChapters: function (bookId, fromIndex, count) {
    return apiPost('/api/reader/cache', {
      book_id: bookId,
      from_index: fromIndex,
      count: count,
    });
  },
};

// AI 续写 / 划词解释 / 状态同步 API
export const aiSyncApi = {
  continueChapter: function (payload) {
    return apiPost('/api/reader/ai/continue', payload);
  },
  explainSelection: function (payload) {
    return apiPost('/api/reader/ai/explain', payload);
  },
  syncState: function (payload) {
    return apiPost('/api/reader/sync', payload);
  },
  getSyncStatus: function () {
    return apiGet('/api/reader/sync/status');
  },
};

// 互动剧场 Session API
export const sessionApi = {
  listSessions: function () {
    return apiGet('/api/session/list');
  },
  getSession: function (sessionId) {
    return apiGet('/api/session/' + encodeURIComponent(sessionId));
  },
  createSession: function (payload) {
    return apiPost('/api/session/create', payload);
  },
  sendMessage: function (payload) {
    return apiPost('/api/session/send', payload);
  },
  deleteSession: function (sessionId) {
    return apiPost('/api/session/delete', { session_id: sessionId });
  },
};
