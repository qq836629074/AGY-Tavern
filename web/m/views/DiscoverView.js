import { legadoApi, shelfApi } from '../services/api_client.js';

const { defineComponent, ref, computed, onMounted } = window.Vue;

export default defineComponent({
  name: 'DiscoverView',
  emits: ['open-reader', 'toast'],
  setup(_, { emit }) {
    const searchQuery = ref('');
    const searching = ref(false);
    const searchResults = ref([]);
    const expandedResultKey = ref('');

    // 发现区状态
    const sources = ref([]);
    const selectedSourceId = ref('');
    const categories = ref([]);
    const activeCategory = ref(null);
    const exploreBooks = ref([]);
    const explorePage = ref(1);
    const loadingExplore = ref(false);

    // 书源管理抽屉
    const showSourceDrawer = ref(false);
    const sourceFilterKeyword = ref('');
    const sourceFilterHealth = ref('all'); // all | green | yellow | red

    // 导入书源弹窗
    const showImportSheet = ref(false);
    const importMode = ref('json'); // json | file | url
    const importJsonText = ref('');
    const importUrlText = ref('');
    const importing = ref(false);
    const importReport = ref(null);
    const jsonFileInputRef = ref(null);

    // 5 入口单步调试面板
    const showDebugSheet = ref(false);
    const debugSource = ref(null);
    const debugKey = ref('三体');
    const debugging = ref(false);
    const debugResult = ref(null);

    function notify(msg, type = 'info') {
      emit('toast', { message: msg, type });
    }

    const exploreSources = computed(() => {
      return sources.value.filter((s) => s.enabled !== false && (s.explore_url || s.has_explore || s.ruleExplore));
    });

    const healthStats = computed(() => {
      const stats = { total: sources.value.length, green: 0, yellow: 0, red: 0 };
      for (const s of sources.value) {
        const h = s.health || s.status || 'yellow';
        if (h === 'green' || h === 'ok') stats.green++;
        else if (h === 'red' || h === 'error') stats.red++;
        else stats.yellow++;
      }
      return stats;
    });

    const filteredSources = computed(() => {
      const kw = sourceFilterKeyword.value.trim().toLowerCase();
      return sources.value.filter((s) => {
        const h = s.health || s.status || 'yellow';
        if (sourceFilterHealth.value !== 'all') {
          const norm = h === 'ok' ? 'green' : (h === 'error' ? 'red' : h);
          if (norm !== sourceFilterHealth.value) return false;
        }
        if (kw) {
          const hay = `${s.name || s.bookSourceName || ''} ${s.url || s.bookSourceUrl || ''}`.toLowerCase();
          if (!hay.includes(kw)) return false;
        }
        return true;
      });
    });

    function healthDot(source) {
      const h = source.health || source.status || 'yellow';
      if (h === 'green' || h === 'ok') return '🟢';
      if (h === 'red' || h === 'error') return '🔴';
      return '🟡';
    }

    function coverProxyUrl(raw, sourceUrl = '') {
      if (!raw) return '';
      if (raw.startsWith('/api/') || raw.startsWith('data:')) return raw;
      return `/api/reader/image_proxy?url=${encodeURIComponent(raw)}&source_url=${encodeURIComponent(sourceUrl)}`;
    }

    async function runSearch() {
      const q = searchQuery.value.trim();
      if (!q || searching.value) return;
      searching.value = true;
      expandedResultKey.value = '';
      try {
        let res;
        if (legadoApi?.search) {
          res = await legadoApi.search({ keyword: q, aggregate: true });
        } else {
          const r = await fetch('/api/legado/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keyword: q, query: q, aggregate: true })
          });
          res = await r.json();
        }
        searchResults.value = Array.isArray(res) ? res : (res?.results || res?.books || res?.data || []);
      } catch (err) {
        notify(`搜书失败：${err.message || err}`, 'error');
      } finally {
        searching.value = false;
      }
    }

    function toggleExpandResult(item) {
      const key = `${item.title || item.name}-${item.author || ''}`;
      expandedResultKey.value = expandedResultKey.value === key ? '' : key;
    }

    async function addToShelf(item, readNow = false) {
      try {
        let res;
        if (shelfApi?.addFromLegado) {
          res = await shelfApi.addFromLegado(item);
        } else {
          const r = await fetch('/api/legado/shelf/add', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(item)
          });
          res = await r.json();
        }
        notify(`已加入书架：《${item.title || item.name}》`, 'success');
        if (readNow) {
          emit('open-reader', res?.book || res || item);
        }
      } catch (err) {
        notify(`加入书架失败：${err.message || err}`, 'error');
      }
    }

    async function fetchSources() {
      try {
        let res;
        if (legadoApi?.listSources) {
          res = await legadoApi.listSources();
        } else {
          const r = await fetch('/api/legado/sources');
          res = await r.json();
        }
        sources.value = Array.isArray(res) ? res : (res?.sources || res?.data || []);
        if (!selectedSourceId.value && exploreSources.value.length > 0) {
          selectedSourceId.value = exploreSources.value[0].id || exploreSources.value[0].url || exploreSources.value[0].bookSourceUrl;
          await fetchCategories();
        }
      } catch (err) {
        notify(`加载书源失败：${err.message || err}`, 'error');
      }
    }

    async function fetchCategories() {
      if (!selectedSourceId.value) return;
      categories.value = [];
      activeCategory.value = null;
      exploreBooks.value = [];
      try {
        let res;
        if (legadoApi?.getExploreCategories) {
          res = await legadoApi.getExploreCategories(selectedSourceId.value);
        } else {
          const r = await fetch(`/api/legado/explore/categories?source_id=${encodeURIComponent(selectedSourceId.value)}`);
          res = await r.json();
        }
        const list = Array.isArray(res) ? res : (res?.categories || res?.data || []);
        categories.value = list;
        if (list.length > 0) {
          await selectCategory(list[0]);
        }
      } catch (err) {
        notify(`加载分类失败：${err.message || err}`, 'error');
      }
    }

    async function selectCategory(cat) {
      activeCategory.value = cat;
      explorePage.value = 1;
      await fetchExploreBooks(1);
    }

    async function fetchExploreBooks(page = 1) {
      if (!selectedSourceId.value || !activeCategory.value) return;
      loadingExplore.value = true;
      try {
        const catUrl = activeCategory.value.url || activeCategory.value.value || activeCategory.value.title;
        let res;
        if (legadoApi?.getExploreBooks) {
          res = await legadoApi.getExploreBooks({
            source_id: selectedSourceId.value,
            category_url: catUrl,
            page
          });
        } else {
          const qs = new URLSearchParams({
            source_id: selectedSourceId.value,
            url: catUrl,
            page: String(page)
          });
          const r = await fetch(`/api/legado/explore/books?${qs.toString()}`);
          res = await r.json();
        }
        const list = Array.isArray(res) ? res : (res?.books || res?.data || []);
        exploreBooks.value = page === 1 ? list : exploreBooks.value.concat(list);
        explorePage.value = page;
      } catch (err) {
        notify(`加载发现书单失败：${err.message || err}`, 'error');
      } finally {
        loadingExplore.value = false;
      }
    }

    async function onSourceChange() {
      await fetchCategories();
    }

    async function toggleSourceEnabled(source) {
      const next = source.enabled === false;
      const id = source.id || source.url || source.bookSourceUrl;
      try {
        if (legadoApi?.updateSource) {
          await legadoApi.updateSource(id, { enabled: next });
        } else {
          await fetch(`/api/legado/sources/${encodeURIComponent(id)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: next })
          });
        }
        source.enabled = next;
      } catch (err) {
        notify(`操作失败：${err.message || err}`, 'error');
      }
    }

    async function deleteSource(source) {
      const id = source.id || source.url || source.bookSourceUrl;
      try {
        if (legadoApi?.deleteSource) {
          await legadoApi.deleteSource(id);
        } else {
          await fetch(`/api/legado/sources/${encodeURIComponent(id)}`, { method: 'DELETE' });
        }
        sources.value = sources.value.filter((s) => (s.id || s.url || s.bookSourceUrl) !== id);
        notify('已删除书源', 'success');
      } catch (err) {
        notify(`删除失败：${err.message || err}`, 'error');
      }
    }

    function exportSources() {
      window.open('/api/legado/sources/export', '_blank', 'noopener');
    }

    async function restoreDemoSources() {
      try {
        if (legadoApi?.restoreDemoSources) {
          await legadoApi.restoreDemoSources();
        } else {
          await fetch('/api/legado/sources/restore_demo', { method: 'POST' });
        }
        notify('已恢复公版演示源', 'success');
        await fetchSources();
      } catch (err) {
        notify(`恢复失败：${err.message || err}`, 'error');
      }
    }

    function handleJsonFileSelected(event) {
      const file = event.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        importJsonText.value = String(reader.result || '');
      };
      reader.readAsText(file);
    }

    async function submitImportSources() {
      if (importing.value) return;
      importing.value = true;
      importReport.value = null;
      try {
        let payload;
        if (importMode.value === 'url') {
          payload = { url: importUrlText.value.trim() };
        } else {
          payload = { raw_json: importJsonText.value.trim() };
        }
        let res;
        if (legadoApi?.importSources) {
          res = await legadoApi.importSources(payload);
        } else {
          const r = await fetch('/api/legado/sources/import', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
          });
          res = await r.json();
        }
        importReport.value = res;
        notify('书源导入完成', 'success');
        await fetchSources();
      } catch (err) {
        notify(`导入失败：${err.message || err}`, 'error');
      } finally {
        importing.value = false;
      }
    }

    function openDebugSheet(source) {
      debugSource.value = source;
      debugResult.value = null;
      showDebugSheet.value = true;
    }

    async function runDebug() {
      if (!debugSource.value || debugging.value) return;
      debugging.value = true;
      debugResult.value = null;
      try {
        const id = debugSource.value.id || debugSource.value.url || debugSource.value.bookSourceUrl;
        let res;
        if (legadoApi?.debugSource) {
          res = await legadoApi.debugSource({ source_id: id, key: debugKey.value.trim() });
        } else {
          const r = await fetch('/api/legado/sources/debug', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ source_id: id, key: debugKey.value.trim() })
          });
          res = await r.json();
        }
        debugResult.value = res;
      } catch (err) {
        debugResult.value = { error: String(err.message || err) };
      } finally {
        debugging.value = false;
      }
    }

    onMounted(() => {
      fetchSources();
    });

    return {
      searchQuery,
      searching,
      searchResults,
      expandedResultKey,
      sources,
      selectedSourceId,
      categories,
      activeCategory,
      exploreBooks,
      explorePage,
      loadingExplore,
      showSourceDrawer,
      sourceFilterKeyword,
      sourceFilterHealth,
      showImportSheet,
      importMode,
      importJsonText,
      importUrlText,
      importing,
      importReport,
      jsonFileInputRef,
      showDebugSheet,
      debugSource,
      debugKey,
      debugging,
      debugResult,
      exploreSources,
      healthStats,
      filteredSources,
      healthDot,
      coverProxyUrl,
      runSearch,
      toggleExpandResult,
      addToShelf,
      onSourceChange,
      selectCategory,
      fetchExploreBooks,
      toggleSourceEnabled,
      deleteSource,
      exportSources,
      restoreDemoSources,
      handleJsonFileSelected,
      submitImportSources,
      openDebugSheet,
      runDebug
    };
  },
  template: `
    <div class="m-view m-discover-view">
      <!-- 顶部搜索与书源管理入口 -->
      <header class="m-topbar">
        <form class="m-search-bar" @submit.prevent="runSearch">
          <input
            v-model="searchQuery"
            type="search"
            class="m-input"
            placeholder="多源聚合搜书名 / 作者…"
          />
          <button type="submit" class="m-btn m-btn-primary" :disabled="searching">
            {{ searching ? '搜索中…' : '搜索' }}
          </button>
        </form>
        <button type="button" class="m-icon-btn" @click="showSourceDrawer = true">书源管理</button>
      </header>

      <!-- 聚合搜索结果 -->
      <section v-if="searchResults.length > 0" class="m-section">
        <div class="m-section-head">
          <h3>聚合结果（{{ searchResults.length }}）</h3>
          <button type="button" class="m-link-btn" @click="searchResults = []">收起</button>
        </div>
        <div class="m-search-results">
          <article
            v-for="item in searchResults"
            :key="(item.title || item.name) + '-' + (item.author || '')"
            class="m-agg-card"
          >
            <div class="m-agg-main" @click="toggleExpandResult(item)">
              <div class="m-agg-cover">
                <img
                  v-if="item.cover || item.cover_url"
                  :src="coverProxyUrl(item.cover || item.cover_url, item.source_url)"
                  :alt="item.title || item.name"
                  loading="lazy"
                />
                <span v-else class="m-agg-cover-text">{{ (item.title || item.name || '书').slice(0, 2) }}</span>
              </div>
              <div class="m-agg-info">
                <div class="m-agg-title">
                  {{ item.title || item.name }}
                  <span class="m-source-count-badge">{{ (item.sources && item.sources.length) || item.source_count || 1 }} 源</span>
                </div>
                <div class="m-agg-author">{{ item.author || '佚名' }}</div>
                <div class="m-agg-latest">{{ item.latest_chapter || item.latestChapter || '点击查看可选书源' }}</div>
              </div>
            </div>

            <div class="m-agg-actions">
              <button type="button" class="m-btn m-btn-sm" @click="addToShelf(item, false)">加入书架</button>
              <button type="button" class="m-btn m-btn-sm m-btn-primary" @click="addToShelf(item, true)">立即阅读</button>
            </div>

            <div v-if="expandedResultKey === ((item.title || item.name) + '-' + (item.author || '')) && item.sources && item.sources.length" class="m-agg-sources">
              <div v-for="src in item.sources" :key="src.source_id || src.book_url" class="m-agg-source-row">
                <span>{{ src.source_name || src.origin_name }}</span>
                <button type="button" class="m-link-btn" @click="addToShelf(src, true)">用此源阅读</button>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- 书源发现区 -->
      <section class="m-section">
        <div class="m-section-head">
          <h3>发现书单</h3>
          <select v-model="selectedSourceId" class="m-select" @change="onSourceChange">
            <option v-if="exploreSources.length === 0" value="">暂无支持发现的书源</option>
            <option v-for="s in exploreSources" :key="s.id || s.url || s.bookSourceUrl" :value="s.id || s.url || s.bookSourceUrl">
              {{ s.name || s.bookSourceName }}
            </option>
          </select>
        </div>

        <div v-if="categories.length > 0" class="m-pill-scroll">
          <button
            v-for="cat in categories"
            :key="cat.url || cat.title"
            type="button"
            class="m-pill"
            :class="{ active: activeCategory && activeCategory.url === cat.url }"
            @click="selectCategory(cat)"
          >{{ cat.title || cat.name }}</button>
        </div>

        <div v-if="loadingExplore && exploreBooks.length === 0" class="m-empty-state">加载中…</div>
        <div v-else-if="exploreBooks.length === 0" class="m-empty-state">当前分类暂无书单</div>
        <div v-else class="m-explore-grid">
          <article v-for="book in exploreBooks" :key="book.book_url || book.url || book.title" class="m-explore-card">
            <div class="m-explore-title">{{ book.title || book.name }}</div>
            <div class="m-explore-author">{{ book.author || '佚名' }}</div>
            <div class="m-explore-actions">
              <button type="button" class="m-btn m-btn-sm" @click="addToShelf(book, false)">加书架</button>
              <button type="button" class="m-btn m-btn-sm m-btn-primary" @click="addToShelf(book, true)">阅读</button>
            </div>
          </article>
        </div>

        <div v-if="exploreBooks.length > 0" class="m-load-more">
          <button type="button" class="m-btn" :disabled="loadingExplore" @click="fetchExploreBooks(explorePage + 1)">
            {{ loadingExplore ? '加载中…' : '加载更多' }}
          </button>
        </div>
      </section>

      <!-- 书源管理底抽屉 -->
      <div v-if="showSourceDrawer" class="m-sheet-backdrop" @click.self="showSourceDrawer = false">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">书源管理（{{ healthStats.total }}）</h3>
            <button type="button" class="m-icon-btn" @click="showSourceDrawer = false">关闭</button>
          </div>

          <div class="m-health-summary">
            <button type="button" class="m-pill" :class="{ active: sourceFilterHealth === 'all' }" @click="sourceFilterHealth = 'all'">全部 {{ healthStats.total }}</button>
            <button type="button" class="m-pill" :class="{ active: sourceFilterHealth === 'green' }" @click="sourceFilterHealth = 'green'">🟢 {{ healthStats.green }}</button>
            <button type="button" class="m-pill" :class="{ active: sourceFilterHealth === 'yellow' }" @click="sourceFilterHealth = 'yellow'">🟡 {{ healthStats.yellow }}</button>
            <button type="button" class="m-pill" :class="{ active: sourceFilterHealth === 'red' }" @click="sourceFilterHealth = 'red'">🔴 {{ healthStats.red }}</button>
          </div>

          <div class="m-inline-actions">
            <button type="button" class="m-btn m-btn-primary m-btn-sm" @click="showImportSheet = true">导入书源</button>
            <button type="button" class="m-btn m-btn-sm" @click="exportSources">导出书源</button>
            <button type="button" class="m-btn m-btn-sm" @click="restoreDemoSources">恢复公版演示源</button>
          </div>

          <input v-model="sourceFilterKeyword" type="search" class="m-input" placeholder="搜索书源名称或 URL…" />

          <div class="m-source-list">
            <div v-for="s in filteredSources" :key="s.id || s.url || s.bookSourceUrl" class="m-source-row">
              <div class="m-source-info">
                <div class="m-source-name">{{ healthDot(s) }} {{ s.name || s.bookSourceName }}</div>
                <div class="m-source-url">{{ s.url || s.bookSourceUrl }}</div>
                <div v-if="s.health_reason" class="m-source-reason">{{ s.health_reason }}</div>
              </div>
              <div class="m-source-btns">
                <button type="button" class="m-btn m-btn-sm" @click="openDebugSheet(s)">🧪 调试</button>
                <button type="button" class="m-btn m-btn-sm" @click="toggleSourceEnabled(s)">
                  {{ s.enabled === false ? '启用' : '停用' }}
                </button>
                <button type="button" class="m-btn m-btn-sm m-btn-danger" @click="deleteSource(s)">删除</button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 导入书源弹窗 -->
      <div v-if="showImportSheet" class="m-sheet-backdrop" @click.self="showImportSheet = false">
        <div class="m-sheet-panel">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">导入 Legado 书源</h3>
            <button type="button" class="m-icon-btn" @click="showImportSheet = false">关闭</button>
          </div>
          <div class="m-subtabs">
            <button type="button" class="m-subtab" :class="{ active: importMode === 'json' }" @click="importMode = 'json'">粘贴 JSON</button>
            <button type="button" class="m-subtab" :class="{ active: importMode === 'file' }" @click="importMode = 'file'">上传文件</button>
            <button type="button" class="m-subtab" :class="{ active: importMode === 'url' }" @click="importMode = 'url'">远程 URL</button>
          </div>
          <div v-if="importMode === 'json'">
            <textarea v-model="importJsonText" class="m-textarea" rows="6" placeholder="粘贴 Legado 3.0 书源 JSON…"></textarea>
          </div>
          <div v-else-if="importMode === 'file'">
            <input ref="jsonFileInputRef" type="file" accept=".json,application/json" @change="handleJsonFileSelected" />
          </div>
          <div v-else>
            <input v-model="importUrlText" type="url" class="m-input" placeholder="https://.../sources.json" />
          </div>
          <button type="button" class="m-btn m-btn-primary m-btn-block" :disabled="importing" @click="submitImportSources">
            {{ importing ? '导入体检中…' : '开始导入' }}
          </button>
          <pre v-if="importReport" class="m-debug-pre">{{ JSON.stringify(importReport, null, 2) }}</pre>
        </div>
      </div>

      <!-- 5 入口单步调试面板 -->
      <div v-if="showDebugSheet && debugSource" class="m-sheet-backdrop" @click.self="showDebugSheet = false">
        <div class="m-sheet-panel m-sheet-tall">
          <div class="m-sheet-header">
            <h3 class="m-sheet-title">🧪 调试：{{ debugSource.name || debugSource.bookSourceName }}</h3>
            <button type="button" class="m-icon-btn" @click="showDebugSheet = false">关闭</button>
          </div>
          <p class="m-hint">支持 5 种入口：关键词 / <code>分类::URL</code> / <code>详情URL</code> / <code>++目录URL</code> / <code>--正文URL</code></p>
          <div class="m-inline-group">
            <input v-model="debugKey" type="text" class="m-input" placeholder="输入关键词或调试地址" />
            <button type="button" class="m-btn m-btn-primary" :disabled="debugging" @click="runDebug">
              {{ debugging ? '调试中…' : '运行' }}
            </button>
          </div>
          <div v-if="debugResult" class="m-debug-result">
            <pre class="m-debug-pre">{{ JSON.stringify(debugResult, null, 2) }}</pre>
          </div>
        </div>
      </div>
    </div>
  `
});
