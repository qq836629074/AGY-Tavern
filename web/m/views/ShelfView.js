import { shelfApi, legadoApi, toolsApi, sessionApi } from '../services/api_client.js';
import { prefsStore } from '../store/prefs_store.js';
import { libraryStore } from '../store/library_store.js';

const { defineComponent, ref, computed, onMounted } = window.Vue;

const COVER_GRADIENTS = [
  'linear-gradient(135deg, #667eea 0%, #764ba2 100%)',
  'linear-gradient(135deg, #2b5876 0%, #4e4376 100%)',
  'linear-gradient(135deg, #134e5e 0%, #71b280 100%)',
  'linear-gradient(135deg, #c33764 0%, #1d2671 100%)',
  'linear-gradient(135deg, #3a6186 0%, #89253e 100%)',
  'linear-gradient(135deg, #5f2c82 0%, #49a09d 100%)'
];

function hashString(str) {
  let hash = 0;
  const s = String(str || '');
  for (let i = 0; i < s.length; i++) {
    hash = ((hash << 5) - hash) + s.charCodeAt(i);
    hash |= 0;
  }
  return Math.abs(hash);
}

export default defineComponent({
  name: 'ShelfView',
  emits: ['open-reader', 'open-theater', 'toast'],
  setup(_, { emit }) {
    const prefs = prefsStore?.state || prefsStore || ref({});
    const library = libraryStore?.state || libraryStore || ref({ books: [] });

    const activeSubTab = ref('books'); // 'books' | 'theater'
    const viewMode = ref('grid'); // 'grid' | 'list'
    const activeGroup = ref('全部');
    const keyword = ref('');
    const loading = ref(false);
    const checkingUpdates = ref(false);
    const importing = ref(false);

    const books = ref([]);
    const theaterSessions = ref([]);
    const txtRules = ref([]);

    // 管理底抽屉状态
    const activeBook = ref(null);
    const showManageSheet = ref(false);
    const renameInput = ref('');
    const groupInput = ref('');
    const selectedTxtRuleId = ref('');
    const cachingBook = ref(false);
    const exportingBook = ref(false);

    // 导入文件 input 引用
    const fileInputRef = ref(null);
    let longPressTimer = null;

    const pureReadingMode = computed(() => {
      const p = prefs?.value !== undefined ? prefs.value : prefs;
      return Boolean(p?.pureReadingMode);
    });

    const groups = computed(() => {
      const set = new Set(['全部', '默认']);
      for (const b of books.value) {
        if (b.group && String(b.group).trim()) {
          set.add(String(b.group).trim());
        }
      }
      return Array.from(set);
    });

    const filteredBooks = computed(() => {
      const kw = keyword.value.trim().toLowerCase();
      return books.value
        .filter((b) => {
          if (activeGroup.value !== '全部') {
            const g = (b.group && String(b.group).trim()) || '默认';
            if (g !== activeGroup.value) return false;
          }
          if (kw) {
            const hay = `${b.title || ''} ${b.author || ''}`.toLowerCase();
            if (!hay.includes(kw)) return false;
          }
          return true;
        })
        .sort((a, b) => {
          const pinA = a.pinned || a.is_pinned ? 1 : 0;
          const pinB = b.pinned || b.is_pinned ? 1 : 0;
          if (pinA !== pinB) return pinB - pinA;
          return (b.last_read_at || b.updated_at || 0) - (a.last_read_at || a.updated_at || 0);
        });
    });

    function notify(msg, type = 'info') {
      emit('toast', { message: msg, type });
    }

    function coverSrc(book) {
      const raw = book.cover || book.cover_url || '';
      if (!raw) return '';
      if (raw.startsWith('/api/') || raw.startsWith('data:') || raw.startsWith('blob:')) {
        return raw;
      }
      const sourceUrl = book.source_url || book.origin || '';
      return `/api/reader/image_proxy?url=${encodeURIComponent(raw)}&source_url=${encodeURIComponent(sourceUrl)}`;
    }

    function coverStyle(book) {
      const idx = hashString(book.title || book.id) % COVER_GRADIENTS.length;
      return { background: COVER_GRADIENTS[idx] };
    }

    function progressText(book) {
      const cur = (Number(book.current_chapter_index ?? book.read_index ?? 0) + 1);
      const total = Number(book.total_chapters ?? book.chapter_count ?? 0);
      if (total > 0) return `第 ${Math.min(cur, total)} / ${total} 章`;
      return book.latest_chapter_title || '未开始阅读';
    }

    async function fetchBooks() {
      loading.value = true;
      try {
        let res;
        if (shelfApi?.listBooks) {
          res = await shelfApi.listBooks();
        } else {
          const r = await fetch('/api/reader/shelf');
          res = await r.json();
        }
        const list = Array.isArray(res) ? res : (res?.books || res?.items || res?.data || []);
        books.value = list;
        if (library?.value) {
          library.value.books = list;
        }
      } catch (err) {
        notify(`加载书架失败：${err.message || err}`, 'error');
      } finally {
        loading.value = false;
      }
    }

    async function fetchTheaterSessions() {
      if (pureReadingMode.value) return;
      try {
        let res;
        if (sessionApi?.getState) {
          res = await sessionApi.getState();
        } else {
          const r = await fetch('/api/session/state');
          res = await r.json();
        }
        if (Array.isArray(res?.sessions)) {
          theaterSessions.value = res.sessions;
        } else if (res && (res.session_id || res.title || res.id)) {
          theaterSessions.value = [res];
        } else if (res?.data && Array.isArray(res.data.sessions)) {
          theaterSessions.value = res.data.sessions;
        } else {
          theaterSessions.value = [];
        }
      } catch {
        theaterSessions.value = [];
      }
    }

    async function fetchTxtRules() {
      try {
        if (toolsApi?.listTxtRules) {
          const res = await toolsApi.listTxtRules();
          txtRules.value = Array.isArray(res) ? res : (res?.rules || res?.data || []);
        } else {
          const r = await fetch('/api/reader/txt_rules');
          const res = await r.json();
          txtRules.value = Array.isArray(res) ? res : (res?.rules || res?.data || []);
        }
      } catch {
        txtRules.value = [];
      }
    }

    async function checkAllUpdates() {
      if (checkingUpdates.value) return;
      checkingUpdates.value = true;
      try {
        let res;
        if (legadoApi?.checkUpdates) {
          res = await legadoApi.checkUpdates();
        } else {
          const r = await fetch('/api/legado/shelf/check_updates', { method: 'POST' });
          res = await r.json();
        }
        const updatedCount = res?.updated_count ?? res?.updated ?? 0;
        notify(updatedCount > 0 ? `追更完成，发现 ${updatedCount} 本书有新章节` : '追更完成，暂无新章节', 'success');
        await fetchBooks();
      } catch (err) {
        notify(`查更新失败：${err.message || err}`, 'error');
      } finally {
        checkingUpdates.value = false;
      }
    }

    function triggerImport() {
      if (fileInputRef.value) {
        fileInputRef.value.value = '';
        fileInputRef.value.click();
      }
    }

    async function handleFileImport(event) {
      const file = event.target.files?.[0];
      if (!file) return;
      importing.value = true;
      try {
        const fd = new FormData();
        fd.append('file', file);
        let res;
        if (shelfApi?.importBook) {
          res = await shelfApi.importBook(fd);
        } else {
          const r = await fetch('/api/reader/import', { method: 'POST', body: fd });
          res = await r.json();
        }
        notify(`已导入《${res?.title || file.name}》`, 'success');
        await fetchBooks();
      } catch (err) {
        notify(`导入失败：${err.message || err}`, 'error');
      } finally {
        importing.value = false;
      }
    }

    function toggleViewMode() {
      viewMode.value = viewMode.value === 'grid' ? 'list' : 'grid';
    }

    function openBook(book) {
      emit('open-reader', book);
    }

    function openManageSheet(book) {
      activeBook.value = book;
      renameInput.value = book.title || '';
      groupInput.value = book.group || '默认';
      selectedTxtRuleId.value = book.txt_rule_id || '';
      showManageSheet.value = true;
    }

    function closeManageSheet() {
      showManageSheet.value = false;
      activeBook.value = null;
    }

    function onCardTouchStart(book) {
      clearTimeout(longPressTimer);
      longPressTimer = setTimeout(() => {
        openManageSheet(book);
      }, 550);
    }

    function onCardTouchEnd() {
      clearTimeout(longPressTimer);
    }

    async function updateBookMeta(patch, successMsg) {
      if (!activeBook.value) return;
      const bookId = activeBook.value.id || activeBook.value.book_id;
      try {
        if (shelfApi?.updateBook) {
          await shelfApi.updateBook(bookId, patch);
        } else {
          await fetch(`/api/reader/shelf/${encodeURIComponent(bookId)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(patch)
          });
        }
        Object.assign(activeBook.value, patch);
        const idx = books.value.findIndex((b) => (b.id || b.book_id) === bookId);
        if (idx >= 0) Object.assign(books.value[idx], patch);
        if (successMsg) notify(successMsg, 'success');
      } catch (err) {
        notify(`更新失败：${err.message || err}`, 'error');
      }
    }

    async function saveRename() {
      const title = renameInput.value.trim();
      if (!title) return;
      await updateBookMeta({ title }, '已重命名');
    }

    async function saveGroup() {
      const group = groupInput.value.trim() || '默认';
      await updateBookMeta({ group }, `已移动到「${group}」`);
    }

    async function togglePin() {
      if (!activeBook.value) return;
      const next = !(activeBook.value.pinned || activeBook.value.is_pinned);
      await updateBookMeta({ pinned: next, is_pinned: next }, next ? '已置顶' : '已取消置顶');
    }

    async function toggleCanUpdate() {
      if (!activeBook.value) return;
      const current = activeBook.value.can_update !== false;
      const next = !current;
      await updateBookMeta({ can_update: next }, next ? '已允许追更' : '已禁止追更');
    }

    async function toggleOfflinePinned() {
      if (!activeBook.value) return;
      const next = !activeBook.value.is_offline_pinned;
      await updateBookMeta({ is_offline_pinned: next }, next ? '已开启常驻离线保护' : '已关闭常驻离线保护');
    }

    async function batchCacheNext20() {
      if (!activeBook.value || cachingBook.value) return;
      const bookId = activeBook.value.id || activeBook.value.book_id;
      cachingBook.value = true;
      try {
        if (legadoApi?.cacheChapters) {
          await legadoApi.cacheChapters(bookId, { count: 20 });
        } else {
          await fetch(`/api/reader/books/${encodeURIComponent(bookId)}/cache`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ count: 20 })
          });
        }
        notify('已开始/完成缓存后 20 章', 'success');
      } catch (err) {
        notify(`缓存失败：${err.message || err}`, 'error');
      } finally {
        cachingBook.value = false;
      }
    }

    async function exportBookTxt() {
      if (!activeBook.value || exportingBook.value) return;
      const bookId = activeBook.value.id || activeBook.value.book_id;
      exportingBook.value = true;
      try {
        const url = `/api/reader/books/${encodeURIComponent(bookId)}/export?format=txt`;
        window.open(url, '_blank', 'noopener');
        notify('正在导出 TXT', 'info');
      } finally {
        exportingBook.value = false;
      }
    }

    async function reparseWithTxtRule() {
      if (!activeBook.value || !selectedTxtRuleId.value) return;
      const bookId = activeBook.value.id || activeBook.value.book_id;
      try {
        if (shelfApi?.reparseTxt) {
          await shelfApi.reparseTxt(bookId, selectedTxtRuleId.value);
        } else {
          await fetch(`/api/reader/books/${encodeURIComponent(bookId)}/reparse`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rule_id: selectedTxtRuleId.value })
          });
        }
        notify('已使用新目录规则重新切章', 'success');
        await fetchBooks();
      } catch (err) {
        notify(`重切失败：${err.message || err}`, 'error');
      }
    }

    async function removeBook() {
      if (!activeBook.value) return;
      const bookId = activeBook.value.id || activeBook.value.book_id;
      try {
        if (shelfApi?.removeBook) {
          await shelfApi.removeBook(bookId);
        } else {
          await fetch(`/api/reader/shelf/${encodeURIComponent(bookId)}`, { method: 'DELETE' });
        }
        books.value = books.value.filter((b) => (b.id || b.book_id) !== bookId);
        closeManageSheet();
        notify('已移出书架', 'success');
      } catch (err) {
        notify(`移出失败：${err.message || err}`, 'error');
      }
    }

    async function openTheaterSession(sess) {
      try {
        const sid = sess.session_id || sess.id;
        if (sessionApi?.loadSession) {
          await sessionApi.loadSession(sid);
        } else {
          await fetch('/api/session/load', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sid })
          });
        }
        emit('open-theater', sess);
      } catch (err) {
        notify(`加载存档失败：${err.message || err}`, 'error');
      }
    }

    onMounted(() => {
      fetchBooks();
      fetchTxtRules();
      if (!pureReadingMode.value) {
        fetchTheaterSessions();
      }
    });

    return {
      activeSubTab,
      viewMode,
      activeGroup,
      keyword,
      loading,
      checkingUpdates,
      importing,
      books,
      theaterSessions,
      txtRules,
      pureReadingMode,
      groups,
      filteredBooks,
      activeBook,
      showManageSheet,
      renameInput,
      groupInput,
      selectedTxtRuleId,
      cachingBook,
      exportingBook,
      fileInputRef,
      coverSrc,
      coverStyle,
      progressText,
      checkAllUpdates,
      triggerImport,
      handleFileImport,
      toggleViewMode,
      openBook,
      openManageSheet,
      closeManageSheet,
      onCardTouchStart,
      onCardTouchEnd,
      saveRename,
      saveGroup,
      togglePin,
      toggleCanUpdate,
      toggleOfflinePinned,
      batchCacheNext20,
      exportBookTxt,
      reparseWithTxtRule,
      removeBook,
      openTheaterSession
    };
  },
  template: `
    <div class="m-view m-shelf-view">
      <!-- 顶部栏 -->
      <header class="m-topbar">
        <div class="m-subtabs">
          <button
            type="button"
            class="m-subtab"
            :class="{ active: activeSubTab === 'books' }"
            @click="activeSubTab = 'books'"
          >书架</button>
          <button
            v-if="!pureReadingMode"
            type="button"
            class="m-subtab"
            :class="{ active: activeSubTab === 'theater' }"
            @click="activeSubTab = 'theater'"
          >我的剧场</button>
        </div>

        <div class="m-topbar-actions" v-if="activeSubTab === 'books'">
          <button
            type="button"
            class="m-icon-btn"
            :disabled="checkingUpdates"
            title="查更新"
            @click="checkAllUpdates"
          >{{ checkingUpdates ? '刷新中…' : '查更新' }}</button>
          <button
            type="button"
            class="m-icon-btn"
            :disabled="importing"
            title="导入 TXT/EPUB"
            @click="triggerImport"
          >{{ importing ? '导入中…' : '导入' }}</button>
          <button
            type="button"
            class="m-icon-btn"
            title="切换宫格/列表"
            @click="toggleViewMode"
          >{{ viewMode === 'grid' ? '列表' : '宫格' }}</button>
          <input
            ref="fileInputRef"
            type="file"
            accept=".txt,.epub,text/plain,application/epub+zip"
            style="display:none"
            @change="handleFileImport"
          />
        </div>
      </header>

      <!-- 书架子栏 -->
      <template v-if="activeSubTab === 'books'">
        <!-- 分组胶囊横滚条 + 过滤框 -->
        <div class="m-shelf-filters">
          <div class="m-pill-scroll">
            <button
              v-for="g in groups"
              :key="g"
              type="button"
              class="m-pill"
              :class="{ active: activeGroup === g }"
              @click="activeGroup = g"
            >{{ g }}</button>
          </div>
          <div class="m-filter-input-wrap">
            <input
              v-model="keyword"
              type="search"
              class="m-input"
              placeholder="筛选书名 / 作者…"
            />
          </div>
        </div>

        <!-- 书籍列表 / 宫格 -->
        <div v-if="loading" class="m-empty-state">正在加载书架…</div>
        <div v-else-if="filteredBooks.length === 0" class="m-empty-state">
          书架空空如也，可点击右上角「导入」或前往「发现」搜书。
        </div>
        <div v-else :class="viewMode === 'grid' ? 'm-book-grid' : 'm-book-list'">
          <article
            v-for="book in filteredBooks"
            :key="book.id || book.book_id"
            class="m-book-card"
            :class="{ pinned: book.pinned || book.is_pinned }"
            @click="openBook(book)"
            @touchstart="onCardTouchStart(book)"
            @touchend="onCardTouchEnd"
            @touchmove="onCardTouchEnd"
          >
            <div class="m-book-cover" :style="coverSrc(book) ? {} : coverStyle(book)">
              <img
                v-if="coverSrc(book)"
                :src="coverSrc(book)"
                :alt="book.title"
                loading="lazy"
                class="m-book-cover-img"
              />
              <div v-else class="m-book-cover-fallback">
                <span>{{ (book.title || '无题').slice(0, 6) }}</span>
              </div>
              <span v-if="book.unread_count > 0" class="m-unread-badge">
                {{ book.unread_count > 99 ? '99+' : book.unread_count }}
              </span>
              <span v-if="book.pinned || book.is_pinned" class="m-pin-badge" title="已置顶">置顶</span>
            </div>

            <div class="m-book-meta">
              <div class="m-book-title">{{ book.title || '未命名书籍' }}</div>
              <div class="m-book-author">{{ book.author || '佚名' }}</div>
              <div class="m-book-progress">{{ progressText(book) }}</div>
            </div>

            <button
              type="button"
              class="m-book-more-btn"
              title="管理"
              @click.stop="openManageSheet(book)"
            >⋯</button>
          </article>
        </div>
      </template>

      <!-- 我的剧场子栏 -->
      <template v-else-if="!pureReadingMode">
        <div class="m-theater-list">
          <div v-if="theaterSessions.length === 0" class="m-empty-state">
            暂无互动跑团存档，可先在控制台创建或开始新的剧场。
          </div>
          <article
            v-for="sess in theaterSessions"
            :key="sess.session_id || sess.id"
            class="m-theater-card"
            @click="openTheaterSession(sess)"
          >
            <div class="m-theater-title">{{ sess.title || sess.name || '未命名存档' }}</div>
            <div class="m-theater-desc">{{ sess.summary || sess.last_message || '点击继续跑团对话' }}</div>
            <div class="m-theater-time">{{ sess.updated_at || sess.created_at || '' }}</div>
          </article>
        </div>
      </template>

      <!-- 书籍管理底抽屉 -->
      <div v-if="showManageSheet && activeBook" class="m-sheet-backdrop" @click.self="closeManageSheet">
        <div class="m-sheet-panel">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">{{ activeBook.title || '书籍管理' }}</h3>
            <button type="button" class="m-icon-btn" @click="closeManageSheet">关闭</button>
          </div>

          <div class="m-sheet-body">
            <div class="m-form-row">
              <label class="m-label">重命名</label>
              <div class="m-inline-group">
                <input v-model="renameInput" type="text" class="m-input" placeholder="输入新书名" />
                <button type="button" class="m-btn m-btn-primary" @click="saveRename">保存</button>
              </div>
            </div>

            <div class="m-form-row">
              <label class="m-label">修改分组</label>
              <div class="m-inline-group">
                <input v-model="groupInput" type="text" class="m-input" placeholder="如：默认、玄幻、收藏" />
                <button type="button" class="m-btn m-btn-primary" @click="saveGroup">应用</button>
              </div>
            </div>

            <div class="m-toggle-list">
              <button type="button" class="m-list-action" @click="togglePin">
                <span>置顶显示</span>
                <span>{{ (activeBook.pinned || activeBook.is_pinned) ? '已置顶' : '未置顶' }}</span>
              </button>
              <button type="button" class="m-list-action" @click="toggleCanUpdate">
                <span>允许追更</span>
                <span>{{ activeBook.can_update !== false ? '开启' : '禁更新' }}</span>
              </button>
              <button type="button" class="m-list-action" @click="toggleOfflinePinned">
                <span>常驻离线保护</span>
                <span>{{ activeBook.is_offline_pinned ? '已保护' : '关闭' }}</span>
              </button>
              <button type="button" class="m-list-action" :disabled="cachingBook" @click="batchCacheNext20">
                <span>批量缓存后 20 章</span>
                <span>{{ cachingBook ? '处理中…' : '立即缓存' }}</span>
              </button>
              <button type="button" class="m-list-action" :disabled="exportingBook" @click="exportBookTxt">
                <span>导出 TXT</span>
                <span>下载</span>
              </button>
            </div>

            <div class="m-form-row" v-if="txtRules.length > 0">
              <label class="m-label">更换本地 TXT 目录规则重切</label>
              <div class="m-inline-group">
                <select v-model="selectedTxtRuleId" class="m-select">
                  <option value="">请选择规则</option>
                  <option v-for="rule in txtRules" :key="rule.id || rule.name" :value="rule.id || rule.name">
                    {{ rule.name }}
                  </option>
                </select>
                <button type="button" class="m-btn" @click="reparseWithTxtRule">重切</button>
              </div>
            </div>

            <div class="m-sheet-danger">
              <button type="button" class="m-btn m-btn-danger m-btn-block" @click="removeBook">移出书架</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  `
});
