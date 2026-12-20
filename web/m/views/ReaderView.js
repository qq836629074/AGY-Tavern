import { shelfApi, legadoApi, toolsApi, aiSyncApi } from '../services/api_client.js';
import { prefs, setTheme, applyPrefsToDom } from '../store/prefs_store.js';
import { lib, showToast, openTheater, goHome } from '../store/library_store.js';
import { parseContentToBlocks, paginateChapter, findPageByCharOffset } from '../engines/layout_paginator.js';
import { createGestureRouter, bindVolumeKeys } from '../engines/gesture_router.js';
import { createCurlRenderer } from '../engines/curl_renderer.js';
import { ttsController, ttsState } from '../services/tts_controller.js';

const { ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } = window.Vue;

const THEME_OPTIONS = [
  { id: 'paper', label: '纸白', bg: '#f7f3e8' },
  { id: 'parchment', label: '羊皮', bg: '#efe4c8' },
  { id: 'green', label: '护眼', bg: '#d8e9d5' },
  { id: 'dark', label: '夜间', bg: '#1e1f22' },
  { id: 'amoled', label: '纯黑', bg: '#000000' },
];

const PAGE_MODES = [
  { id: 'scroll', label: '滚屏' },
  { id: 'cover', label: '覆盖' },
  { id: 'slide', label: '滑动' },
  { id: 'curl', label: '仿真' },
  { id: 'none', label: '无动画' },
];

const FONT_OPTIONS = [
  { id: 'sans', label: '黑体' },
  { id: 'serif', label: '宋体' },
  { id: 'kai', label: '楷体' },
];

export const ReaderView = {
  name: 'ReaderView',
  setup() {
    const readerRootRef = ref(null);
    const scrollContainerRef = ref(null);
    const pagedContainerRef = ref(null);
    const curlCanvasRef = ref(null);

    const loading = ref(false);
    const errorMsg = ref('');
    const chapter = ref(null);
    const chapterIndex = ref(0);
    const tocList = ref([]);
    const bookmarks = ref([]);
    const ifBranches = ref([]);
    const activeIfBranch = ref(null);

    const menuVisible = ref(false);
    const drawerTab = ref('toc'); // 'toc' | 'bookmarks' | 'if'
    const drawerOpen = ref(false);
    const settingsOpen = ref(false);
    const sourceModalOpen = ref(false);
    const sourceList = ref([]);
    const sourceLoading = ref(false);

    const tocReversed = ref(false);
    const tocQuery = ref('');

    const pages = ref([]);
    const currentPage = ref(0);
    const currentCharOffset = ref(0);
    const dragOffsetX = ref(0);
    const isDragging = ref(false);
    const disableTransition = ref(false);

    const batteryLevel = ref(null);
    const clockText = ref('');

    const purifyEnabled = ref(true);
    const dedupTitle = ref(true);
    const purifyModalOpen = ref(false);
    const purifyRuleForm = reactive({ pattern: '', replacement: '', name: '' });

    const selMenu = reactive({
      visible: false,
      aiExpanded: false,
      text: '',
      top: 0,
      left: 0,
    });

    const aiModal = reactive({
      open: false,
      mode: '', // 'lookup' | 'ask' | 'lore'
      title: '',
      loading: false,
      question: '',
      result: '',
      sourceText: '',
    });

    const transmigrateDrawer = reactive({
      open: false,
      protagonist: '',
      mode: 'fast', // 'fast' | 'distill'
      wish: '',
      submitting: false,
    });

    const ifForm = reactive({
      direction: '',
      generating: false,
    });

    const lightbox = reactive({
      open: false,
      src: '',
      scale: 1,
    });

    const searchOpen = ref(false);
    const searchQuery = ref('');
    const searchHits = ref([]);
    const searchLoading = ref(false);

    const ttsFollowed = ref(true);
    const showBackToTts = computed(() => ttsState.playing && !ttsFollowed.value);

    const chapterCache = new Map();
    let progressTimer = null;
    let clockTimer = null;
    let sessionStartMs = Date.now();
    let gestureRouter = null;
    let unbindVolumeKeys = null;
    let curlRenderer = null;

    const bookId = computed(() => lib.activeBook?.id || lib.activeBookId || '');
    const bookTitle = computed(() => lib.activeBook?.title || chapter.value?.book_title || '未命名书籍');
    const chapterTitle = computed(() => {
      if (activeIfBranch.value) return activeIfBranch.value.title || 'IF 续写线';
      return chapter.value?.title || `第 ${chapterIndex.value + 1} 章`;
    });

    const isLastChapter = computed(() => {
      if (!chapter.value) return false;
      return chapter.value.next_index == null;
    });

    const canShowIfFooter = computed(() => isLastChapter.value && !prefs.pureReadingMode);

    const filteredToc = computed(() => {
      const list = tocReversed.value ? [...tocList.value].reverse() : tocList.value;
      const q = tocQuery.value.trim().toLowerCase();
      if (!q) return list;
      return list.filter((item) => (item.title || '').toLowerCase().includes(q));
    });

    const progressPercent = computed(() => {
      if (prefs.pageMode === 'scroll') {
        const el = scrollContainerRef.value;
        if (!el || el.scrollHeight <= el.clientHeight) return 100;
        return Math.min(100, Math.max(0, Math.round((el.scrollTop / (el.scrollHeight - el.clientHeight)) * 100)));
      }
      if (!pages.value.length) return 0;
      return Math.min(100, Math.round(((currentPage.value + 1) / pages.value.length) * 100));
    });

    const cleanChapterText = (rawText, title) => {
      let text = String(rawText || '');
      if (dedupTitle.value && title) {
        const lines = text.split(/\r?\n/);
        const normTitle = title.replace(/\s+/g, '');
        if (lines.length && lines[0].replace(/\s+/g, '') === normTitle) {
          lines.shift();
          text = lines.join('\n');
        }
      }
      text = text.replace(/\n{3,}/g, '\n\n').trim();
      return text;
    };

    const parsedBlocks = computed(() => {
      const raw = activeIfBranch.value
        ? activeIfBranch.value.content
        : (purifyEnabled.value ? (chapter.value?.purified_content || chapter.value?.content) : chapter.value?.content);
      const cleaned = cleanChapterText(raw, chapterTitle.value);
      return parseContentToBlocks(cleaned);
    });

    const repaginate = (anchorOffset = currentCharOffset.value) => {
      if (prefs.pageMode === 'scroll') return;
      const el = pagedContainerRef.value;
      const width = el ? el.clientWidth : window.innerWidth;
      const height = el ? el.clientHeight : window.innerHeight - 64;
      const result = paginateChapter(parsedBlocks.value, {
        width: Math.max(240, width - 32),
        height: Math.max(200, height - 24),
        fontSize: prefs.fontSize || 18,
        lineHeight: prefs.lineHeight || 1.75,
        paragraphSpacing: prefs.paragraphSpacing ?? 12,
        fontFamily: prefs.fontFamily || 'serif',
      });
      pages.value = Array.isArray(result) ? result : (result?.pages || []);
      if (pages.value.length > 0) {
        const idx = findPageByCharOffset(pages.value, anchorOffset);
        currentPage.value = Math.max(0, Math.min(pages.value.length - 1, idx));
      } else {
        currentPage.value = 0;
      }
    };

    const getCurrentFingerprint = () => {
      const raw = activeIfBranch.value
        ? activeIfBranch.value.content
        : (chapter.value?.content || '');
      const start = Math.max(0, Math.floor(currentCharOffset.value || 0));
      return String(raw).slice(start, start + 32);
    };

    const saveProgressNow = async () => {
      if (!bookId.value || !chapter.value || activeIfBranch.value) return;
      try {
        await shelfApi.saveProgress({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          char_offset: currentCharOffset.value || 0,
          fingerprint: getCurrentFingerprint(),
          page_index: currentPage.value,
        });
      } catch (_) {
        // silent fallback
      }
    };

    const scheduleSaveProgress = () => {
      if (progressTimer) clearTimeout(progressTimer);
      progressTimer = setTimeout(() => {
        saveProgressNow();
      }, 600);
    };

    const prefetchNeighbors = async (idx) => {
      const targets = [idx + 1, idx + 2];
      for (const target of targets) {
        if (target < 0 || chapterCache.has(`${bookId.value}:${target}`)) continue;
        if (tocList.value.length && target >= tocList.value.length) continue;
        legadoApi.getChapter({ book_id: bookId.value, index: target, include_toc: 0 })
          .then((res) => {
            if (res) chapterCache.set(`${bookId.value}:${target}`, res);
          })
          .catch(() => {});
      }
    };

    const loadChapter = async (idx, opts = {}) => {
      if (!bookId.value) return;
      const force = Boolean(opts.force);
      const cacheKey = `${bookId.value}:${idx}`;
      activeIfBranch.value = null;
      errorMsg.value = '';
      selMenu.visible = false;

      if (!force && chapterCache.has(cacheKey)) {
        chapter.value = chapterCache.get(cacheKey);
        chapterIndex.value = idx;
        currentCharOffset.value = opts.charOffset || 0;
        await nextTick();
        repaginate(currentCharOffset.value);
        if (prefs.pageMode === 'scroll' && scrollContainerRef.value) {
          scrollContainerRef.value.scrollTop = 0;
        }
        prefetchNeighbors(idx);
        scheduleSaveProgress();
        return;
      }

      loading.value = true;
      try {
        const res = await legadoApi.getChapter({
          book_id: bookId.value,
          index: idx,
          include_toc: tocList.value.length ? 0 : 1,
          refresh: force ? 1 : 0,
        });
        chapter.value = res;
        chapterIndex.value = idx;
        if (res?.toc && Array.isArray(res.toc)) {
          tocList.value = res.toc;
        }
        if (res?.bookmarks && Array.isArray(res.bookmarks)) {
          bookmarks.value = res.bookmarks;
        }
        chapterCache.set(cacheKey, res);
        currentCharOffset.value = opts.charOffset ?? res?.saved_char_offset ?? 0;
        await nextTick();
        repaginate(currentCharOffset.value);
        if (prefs.pageMode === 'scroll' && scrollContainerRef.value) {
          scrollContainerRef.value.scrollTop = 0;
        }
        prefetchNeighbors(idx);
        scheduleSaveProgress();
      } catch (err) {
        errorMsg.value = err?.message || '章节加载失败，请重试或换源';
      } finally {
        loading.value = false;
      }
    };

    const refreshCurrentChapter = async () => {
      chapterCache.delete(`${bookId.value}:${chapterIndex.value}`);
      showToast('正在刷新本章…');
      await loadChapter(chapterIndex.value, { force: true });
      showToast('已刷新本章');
    };

    const openSourceSwitcher = async () => {
      sourceModalOpen.value = true;
      sourceLoading.value = true;
      try {
        const res = await legadoApi.listSources({ book_id: bookId.value });
        sourceList.value = Array.isArray(res) ? res : (res?.sources || []);
      } catch (err) {
        showToast(err?.message || '获取书源列表失败');
      } finally {
        sourceLoading.value = false;
      }
    };

    const switchSource = async (src) => {
      try {
        await legadoApi.switchSource({
          book_id: bookId.value,
          source_id: src.id || src.source_id,
          chapter_index: chapterIndex.value,
        });
        sourceModalOpen.value = false;
        chapterCache.clear();
        showToast(`已切换至：${src.name || '新书源'}`);
        await loadChapter(chapterIndex.value, { force: true });
      } catch (err) {
        showToast(err?.message || '换源失败');
      }
    };

    const togglePurify = () => {
      purifyEnabled.value = !purifyEnabled.value;
      nextTick(() => repaginate(currentCharOffset.value));
      showToast(purifyEnabled.value ? '已开启净化' : '已关闭净化');
    };

    const addBookmark = async () => {
      try {
        const bm = await shelfApi.addBookmark({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          chapter_title: chapterTitle.value,
          char_offset: currentCharOffset.value || 0,
          excerpt: getCurrentFingerprint(),
        });
        if (bm) bookmarks.value.unshift(bm);
        showToast('已添加书签');
      } catch (err) {
        showToast(err?.message || '添加书签失败');
      }
    };

    const deleteBookmark = async (bm) => {
      try {
        await shelfApi.deleteBookmark({ id: bm.id });
        bookmarks.value = bookmarks.value.filter((x) => x.id !== bm.id);
        showToast('已删除书签');
      } catch (err) {
        showToast(err?.message || '删除书签失败');
      }
    };

    const prevChapter = () => {
      if (chapterIndex.value <= 0) {
        showToast('已经是第一章');
        return;
      }
      loadChapter(chapterIndex.value - 1);
    };

    const nextChapter = () => {
      if (chapter.value?.next_index == null) {
        showToast('已经是最新章');
        return;
      }
      loadChapter(chapter.value.next_index);
    };

    const flipPage = (dir) => {
      if (prefs.pageMode === 'scroll') {
        const el = scrollContainerRef.value;
        if (el) {
          el.scrollBy({ top: dir * Math.round(el.clientHeight * 0.85), behavior: 'smooth' });
        }
        return;
      }
      const next = currentPage.value + dir;
      if (next < 0) {
        prevChapter();
        return;
      }
      if (next >= pages.value.length) {
        nextChapter();
        return;
      }
      if (ttsState.playing) ttsFollowed.value = false;
      currentPage.value = next;
      const p = pages.value[next];
      if (p && typeof p.startOffset === 'number') {
        currentCharOffset.value = p.startOffset;
      }
      scheduleSaveProgress();
    };

    const toggleMenu = () => {
      if (selMenu.visible) {
        selMenu.visible = false;
        return;
      }
      menuVisible.value = !menuVisible.value;
      if (!menuVisible.value) {
        drawerOpen.value = false;
        settingsOpen.value = false;
      }
    };

    const quickToggleTheme = () => {
      const nextTheme = prefs.theme === 'dark' || prefs.theme === 'amoled' ? 'paper' : 'dark';
      setTheme(nextTheme);
      applyPrefsToDom();
    };

    const adjustFontSize = (delta) => {
      const next = Math.max(14, Math.min(36, (prefs.fontSize || 18) + delta));
      prefs.fontSize = next;
      applyPrefsToDom();
      nextTick(() => repaginate(currentCharOffset.value));
    };

    const setPageMode = (mode) => {
      prefs.pageMode = mode;
      applyPrefsToDom();
      nextTick(() => {
        if (mode !== 'scroll') repaginate(currentCharOffset.value);
      });
    };

    const onScroll = () => {
      scheduleSaveProgress();
    };

    const handleSelectionChange = () => {
      const sel = window.getSelection();
      const text = sel ? String(sel.toString() || '').trim() : '';
      if (!text) {
        selMenu.visible = false;
        selMenu.aiExpanded = false;
        return;
      }
      try {
        const range = sel.getRangeAt(0);
        const rect = range.getBoundingClientRect();
        selMenu.text = text;
        selMenu.top = Math.max(12, rect.top - 48);
        selMenu.left = Math.min(window.innerWidth - 220, Math.max(12, rect.left));
        selMenu.visible = true;
      } catch (_) {
        selMenu.visible = false;
      }
    };

    const copySelection = async () => {
      try {
        await navigator.clipboard.writeText(selMenu.text);
        showToast('已复制');
      } catch (_) {
        showToast('复制失败');
      }
      selMenu.visible = false;
    };

    const speakFromSelection = () => {
      const text = selMenu.text;
      selMenu.visible = false;
      ttsFollowed.value = true;
      ttsController.start({ text, bookTitle: bookTitle.value, chapterTitle: chapterTitle.value });
    };

    const openPurifyFromSelection = () => {
      purifyRuleForm.pattern = selMenu.text;
      purifyRuleForm.replacement = '';
      purifyRuleForm.name = `净化-${selMenu.text.slice(0, 8)}`;
      selMenu.visible = false;
      purifyModalOpen.value = true;
    };

    const savePurifyRule = async () => {
      if (!purifyRuleForm.pattern) return;
      try {
        await toolsApi.addPurifyRule({
          name: purifyRuleForm.name || purifyRuleForm.pattern,
          pattern: purifyRuleForm.pattern,
          replacement: purifyRuleForm.replacement || '',
          scope_book_id: bookId.value,
        });
        purifyModalOpen.value = false;
        showToast('已添加净化规则并生效');
        await refreshCurrentChapter();
      } catch (err) {
        showToast(err?.message || '保存净化规则失败');
      }
    };

    const openSearchFromSelection = async () => {
      searchQuery.value = selMenu.text;
      selMenu.visible = false;
      searchOpen.value = true;
      await runBookSearch();
    };

    const runBookSearch = async () => {
      const q = searchQuery.value.trim();
      if (!q) return;
      searchLoading.value = true;
      try {
        const res = await toolsApi.searchInBook({ book_id: bookId.value, query: q });
        searchHits.value = Array.isArray(res) ? res : (res?.hits || []);
      } catch (err) {
        showToast(err?.message || '搜索失败');
      } finally {
        searchLoading.value = false;
      }
    };

    const runAiLookup = async () => {
      const term = selMenu.text;
      selMenu.visible = false;
      selMenu.aiExpanded = false;
      aiModal.open = true;
      aiModal.mode = 'lookup';
      aiModal.title = `防脸盲：${term}`;
      aiModal.sourceText = term;
      aiModal.result = '';
      aiModal.loading = true;
      try {
        const res = await aiSyncApi.lookup({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          term,
        });
        aiModal.result = res?.summary || res?.result || JSON.stringify(res);
      } catch (err) {
        aiModal.result = err?.message || '查询失败';
      } finally {
        aiModal.loading = false;
      }
    };

    const openAiAsk = () => {
      const term = selMenu.text;
      selMenu.visible = false;
      selMenu.aiExpanded = false;
      aiModal.open = true;
      aiModal.mode = 'ask';
      aiModal.title = '问 AI（零剧透）';
      aiModal.sourceText = term;
      aiModal.question = `关于「${term}」，请结合已读章节帮我解释一下。`;
      aiModal.result = '';
      aiModal.loading = false;
    };

    const submitAiAsk = async () => {
      if (!aiModal.question.trim()) return;
      aiModal.loading = true;
      try {
        const res = await aiSyncApi.ask({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          selection: aiModal.sourceText,
          question: aiModal.question,
        });
        aiModal.result = res?.answer || res?.result || '';
      } catch (err) {
        aiModal.result = err?.message || 'AI 回复失败';
      } finally {
        aiModal.loading = false;
      }
    };

    const saveToLore = async () => {
      const term = selMenu.text;
      selMenu.visible = false;
      selMenu.aiExpanded = false;
      try {
        await aiSyncApi.saveLore({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          key: term,
          content: term,
          constant: false,
        });
        showToast('已加入世界书（非常驻）');
      } catch (err) {
        showToast(err?.message || '加入世界书失败');
      }
    };

    const openTransmigrate = () => {
      selMenu.visible = false;
      selMenu.aiExpanded = false;
      menuVisible.value = false;
      transmigrateDrawer.open = true;
    };

    const submitTransmigrate = async () => {
      if (transmigrateDrawer.submitting) return;
      transmigrateDrawer.submitting = true;
      try {
        const res = await aiSyncApi.transmigrate({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          protagonist: transmigrateDrawer.protagonist.trim() || '主角',
          mode: transmigrateDrawer.mode,
          wish: transmigrateDrawer.wish.trim(),
        });
        transmigrateDrawer.open = false;
        showToast('穿书剧场已生成');
        openTheater(res?.theater_id || res?.id || bookId.value, res);
      } catch (err) {
        showToast(err?.message || '穿书创建失败');
      } finally {
        transmigrateDrawer.submitting = false;
      }
    };

    const generateIfContinuation = async () => {
      if (ifForm.generating) return;
      ifForm.generating = true;
      try {
        const res = await aiSyncApi.generateIf({
          book_id: bookId.value,
          chapter_index: chapterIndex.value,
          direction: ifForm.direction.trim(),
        });
        if (res) {
          ifBranches.value.unshift(res);
          activeIfBranch.value = res;
          ifForm.direction = '';
          showToast('已生成 IF 续写线');
          nextTick(() => repaginate(0));
        }
      } catch (err) {
        showToast(err?.message || '续写生成失败');
      } finally {
        ifForm.generating = false;
      }
    };

    const deleteIfBranch = (branch) => {
      ifBranches.value = ifBranches.value.filter((x) => x.id !== branch.id);
      if (activeIfBranch.value?.id === branch.id) {
        activeIfBranch.value = null;
        nextTick(() => repaginate(currentCharOffset.value));
      }
      showToast('已删除分支');
    };

    const toggleTts = () => {
      if (ttsState.playing) {
        ttsController.pause();
      } else if (ttsState.active) {
        ttsController.resume();
      } else {
        const text = parsedBlocks.value.map((b) => b.text || '').join('\n');
        ttsFollowed.value = true;
        ttsController.start({ text, bookTitle: bookTitle.value, chapterTitle: chapterTitle.value });
      }
    };

    const backToTtsPosition = () => {
      ttsFollowed.value = true;
      if (typeof ttsState.charOffset === 'number') {
        currentCharOffset.value = ttsState.charOffset;
        repaginate(currentCharOffset.value);
      }
    };

    const openImageLightbox = (src) => {
      lightbox.src = src;
      lightbox.scale = 1;
      lightbox.open = true;
    };

    const updateClock = () => {
      const now = new Date();
      clockText.value = `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`;
    };

    const initBattery = async () => {
      if (typeof window.__AGY_BATTERY__ === 'number') {
        batteryLevel.value = window.__AGY_BATTERY__;
        return;
      }
      if (navigator.getBattery) {
        try {
          const b = await navigator.getBattery();
          batteryLevel.value = Math.round(b.level * 100);
          b.addEventListener('levelchange', () => {
            batteryLevel.value = Math.round(b.level * 100);
          });
        } catch (_) {}
      }
    };

    const handleExit = async () => {
      await saveProgressNow();
      const durationSec = Math.max(1, Math.round((Date.now() - sessionStartMs) / 1000));
      try {
        await shelfApi.recordStats({ book_id: bookId.value, seconds: durationSec });
      } catch (_) {}
      goHome();
    };

    const setupInteractions = () => {
      if (readerRootRef.value) {
        gestureRouter = createGestureRouter(readerRootRef.value, {
          onZoneTap: (zone) => {
            if (zone === 'center') toggleMenu();
            else if (zone === 'prev') flipPage(-1);
            else if (zone === 'next') flipPage(1);
          },
          onSwipe: (dir) => {
            if (prefs.pageMode === 'scroll') return;
            if (dir === 'left') flipPage(1);
            else if (dir === 'right') flipPage(-1);
          },
        });
      }
      unbindVolumeKeys = bindVolumeKeys({
        onPrev: () => {
          if (!ttsState.playing) flipPage(-1);
        },
        onNext: () => {
          if (!ttsState.playing) flipPage(1);
        },
      });
      if (curlCanvasRef.value) {
        curlRenderer = createCurlRenderer(curlCanvasRef.value);
      }
    };

    watch(() => prefs.fontSize, () => nextTick(() => repaginate(currentCharOffset.value)));
    watch(() => prefs.lineHeight, () => nextTick(() => repaginate(currentCharOffset.value)));
    watch(() => prefs.fontFamily, () => nextTick(() => repaginate(currentCharOffset.value)));

    const onResize = () => repaginate(currentCharOffset.value);

    onMounted(() => {
      sessionStartMs = Date.now();
      updateClock();
      clockTimer = setInterval(updateClock, 30000);
      initBattery();
      setupInteractions();
      window.addEventListener('resize', onResize);
      document.addEventListener('selectionchange', handleSelectionChange);
      const startIdx = lib.activeChapterIndex ?? lib.activeBook?.last_chapter_index ?? 0;
      loadChapter(startIdx);
    });

    onBeforeUnmount(() => {
      if (progressTimer) clearTimeout(progressTimer);
      if (clockTimer) clearInterval(clockTimer);
      window.removeEventListener('resize', onResize);
      document.removeEventListener('selectionchange', handleSelectionChange);
      gestureRouter?.destroy?.();
      unbindVolumeKeys?.();
      curlRenderer?.destroy?.();
      saveProgressNow();
      const durationSec = Math.max(1, Math.round((Date.now() - sessionStartMs) / 1000));
      shelfApi.recordStats?.({ book_id: bookId.value, seconds: durationSec }).catch(() => {});
    });

    return {
      prefs,
      ttsState,
      THEME_OPTIONS,
      PAGE_MODES,
      FONT_OPTIONS,
      readerRootRef,
      scrollContainerRef,
      pagedContainerRef,
      curlCanvasRef,
      loading,
      errorMsg,
      chapter,
      chapterIndex,
      tocList,
      bookmarks,
      ifBranches,
      activeIfBranch,
      menuVisible,
      drawerTab,
      drawerOpen,
      settingsOpen,
      sourceModalOpen,
      sourceList,
      sourceLoading,
      tocReversed,
      tocQuery,
      filteredToc,
      pages,
      currentPage,
      dragOffsetX,
      isDragging,
      disableTransition,
      batteryLevel,
      clockText,
      progressPercent,
      parsedBlocks,
      bookTitle,
      chapterTitle,
      isLastChapter,
      canShowIfFooter,
      purifyEnabled,
      dedupTitle,
      purifyModalOpen,
      purifyRuleForm,
      selMenu,
      aiModal,
      transmigrateDrawer,
      ifForm,
      lightbox,
      searchOpen,
      searchQuery,
      searchHits,
      searchLoading,
      showBackToTts,
      loadChapter,
      refreshCurrentChapter,
      openSourceSwitcher,
      switchSource,
      togglePurify,
      addBookmark,
      deleteBookmark,
      prevChapter,
      nextChapter,
      flipPage,
      toggleMenu,
      quickToggleTheme,
      adjustFontSize,
      setPageMode,
      setTheme,
      onScroll,
      copySelection,
      speakFromSelection,
      openPurifyFromSelection,
      savePurifyRule,
      openSearchFromSelection,
      runBookSearch,
      runAiLookup,
      openAiAsk,
      submitAiAsk,
      saveToLore,
      openTransmigrate,
      submitTransmigrate,
      generateIfContinuation,
      deleteIfBranch,
      toggleTts,
      backToTtsPosition,
      openImageLightbox,
      handleExit,
      ttsController,
    };
  },
  template: `
    <div ref="readerRootRef" class="reader-root" :data-theme="prefs.theme">
      <!-- Top Status Bar -->
      <div v-if="prefs.statusBarTop !== false" class="reader-status-top">
        <span class="status-title">{{ chapterTitle }}</span>
        <span class="status-meta">{{ clockText }}</span>
      </div>

      <!-- Brightness Dimmer -->
      <div
        v-if="prefs.brightnessDim > 0"
        class="reader-dimmer"
        :style="{ opacity: prefs.brightnessDim / 100 }"
      ></div>

      <!-- Loading / Error -->
      <div v-if="loading" class="reader-center-msg">正在加载章节…</div>
      <div v-else-if="errorMsg" class="reader-center-msg">
        <p>{{ errorMsg }}</p>
        <button class="btn-ghost" @click="refreshCurrentChapter">重试</button>
        <button class="btn-ghost" @click="openSourceSwitcher">换源</button>
      </div>

      <!-- Scroll Mode -->
      <div
        v-else-if="prefs.pageMode === 'scroll'"
        ref="scrollContainerRef"
        class="reader-scroll-canvas"
        @scroll="onScroll"
      >
        <h2 class="chapter-heading">{{ chapterTitle }}</h2>
        <div
          v-for="(blk, i) in parsedBlocks"
          :key="i"
          class="reader-block"
        >
          <img
            v-if="blk.type === 'image'"
            :src="blk.src"
            class="reader-inline-img"
            @click.stop="openImageLightbox(blk.src)"
          />
          <p v-else class="reader-para">{{ blk.text }}</p>
        </div>

        <!-- Discontinued / IF Continuation Footer Card -->
        <div v-if="canShowIfFooter" class="if-footer-card">
          <div class="if-footer-title">作者暂未更新 · AI 同文风续写 / IF 番外</div>
          <div class="if-footer-row">
            <input
              v-model="ifForm.direction"
              class="if-input"
              placeholder="输入分支走向（可选）"
            />
            <button
              class="btn-accent"
              :disabled="ifForm.generating"
              @click="generateIfContinuation"
            >{{ ifForm.generating ? '生成中…' : '生成续写' }}</button>
          </div>
          <div v-if="ifBranches.length" class="if-branch-list">
            <div v-for="br in ifBranches" :key="br.id" class="if-branch-item">
              <button class="btn-link" @click="activeIfBranch = br">{{ br.title || 'IF 分支' }}</button>
              <button class="btn-link danger" @click="deleteIfBranch(br)">删除</button>
            </div>
          </div>
        </div>

        <div class="scroll-chapter-nav">
          <button class="btn-ghost" @click="prevChapter">上一章</button>
          <button class="btn-ghost" @click="nextChapter">下一章</button>
        </div>
      </div>

      <!-- Paged Mode -->
      <div v-else ref="pagedContainerRef" class="reader-paged-canvas">
        <canvas
          v-show="prefs.pageMode === 'curl'"
          ref="curlCanvasRef"
          class="reader-curl-canvas"
        ></canvas>
        <div
          class="reader-page-sheet"
          :class="{ 'no-transition': disableTransition || prefs.pageMode === 'none' }"
          :style="{ transform: isDragging ? 'translate3d(' + dragOffsetX + 'px, 0, 0)' : 'translate3d(0, 0, 0)' }"
        >
          <div v-if="pages[currentPage]">
            <div
              v-for="(ln, idx) in pages[currentPage].lines"
              :key="idx"
              class="page-line"
              :class="{ justify: ln.justify }"
            >{{ ln.text }}</div>
          </div>
        </div>
      </div>

      <!-- Bottom Status Bar -->
      <div v-if="prefs.statusBarBottom !== false" class="reader-status-bottom">
        <span>{{ progressPercent }}%</span>
        <span v-if="batteryLevel != null">{{ batteryLevel }}%</span>
        <span v-if="prefs.pageMode !== 'scroll' && pages.length">{{ currentPage + 1 }}/{{ pages.length }}</span>
      </div>

      <!-- Back to TTS Pill -->
      <button v-if="showBackToTts" class="back-to-tts-pill" @click="backToTtsPosition">
        回到朗读处
      </button>

      <!-- Two-Stage Selection Menu -->
      <div
        v-if="selMenu.visible"
        class="sel-menu"
        :style="{ top: selMenu.top + 'px', left: selMenu.left + 'px' }"
        @mousedown.prevent
      >
        <div class="sel-menu-row">
          <button @click="copySelection">复制</button>
          <button @click="speakFromSelection">朗读</button>
          <button @click="openPurifyFromSelection">净化</button>
          <button @click="openSearchFromSelection">搜本书</button>
          <button v-if="!prefs.pureReadingMode" class="sel-ai-btn" @click="selMenu.aiExpanded = !selMenu.aiExpanded">
            ✦ AI ▾
          </button>
        </div>
        <div v-if="selMenu.aiExpanded && !prefs.pureReadingMode" class="sel-menu-row ai-sub">
          <button @click="runAiLookup">防脸盲</button>
          <button @click="openAiAsk">问 AI</button>
          <button @click="saveToLore">入世界书</button>
          <button @click="openTransmigrate">从此穿书</button>
        </div>
      </div>

      <!-- Reader Menu Overlay -->
      <div v-if="menuVisible" class="reader-menu-overlay">
        <div class="menu-topbar">
          <button class="btn-icon" @click="handleExit">‹ 书架</button>
          <div class="menu-title-wrap">
            <div class="menu-book-title">{{ bookTitle }}</div>
            <div class="menu-chap-title">{{ chapterTitle }}</div>
          </div>
          <div class="menu-topbar-actions">
            <button title="刷新本章" @click="refreshCurrentChapter">🔄</button>
            <button title="换源" @click="openSourceSwitcher">🔀</button>
            <button :class="{ active: purifyEnabled }" title="净化开关" @click="togglePurify">🧹</button>
            <button title="书签" @click="addBookmark">🔖</button>
            <button v-if="!prefs.pureReadingMode" title="从此章穿书" @click="openTransmigrate">⚡</button>
          </div>
        </div>

        <div class="menu-bottombar">
          <div class="progress-slider-row">
            <button @click="prevChapter">上一章</button>
            <input
              type="range"
              :min="0"
              :max="Math.max(0, tocList.length - 1)"
              :value="chapterIndex"
              @change="loadChapter(Number($event.target.value))"
            />
            <button @click="nextChapter">下一章</button>
          </div>
          <div class="menu-action-grid">
            <button @click="drawerOpen = true; settingsOpen = false">目录/书签</button>
            <button @click="toggleTts">{{ ttsState.playing ? '暂停听书' : '🎧 听书' }}</button>
            <button @click="quickToggleTheme">🌙 日夜</button>
            <button @click="settingsOpen = !settingsOpen; drawerOpen = false">⚙️ 设置</button>
          </div>
        </div>
      </div>

      <!-- TOC / Bookmarks / IF Drawer -->
      <div v-if="drawerOpen" class="reader-drawer">
        <div class="drawer-tabs">
          <button :class="{ active: drawerTab === 'toc' }" @click="drawerTab = 'toc'">目录</button>
          <button :class="{ active: drawerTab === 'bookmarks' }" @click="drawerTab = 'bookmarks'">书签</button>
          <button :class="{ active: drawerTab === 'if' }" @click="drawerTab = 'if'">IF 续写线</button>
          <button class="drawer-close" @click="drawerOpen = false">关闭</button>
        </div>

        <div v-if="drawerTab === 'toc'" class="drawer-body">
          <div class="toc-tools">
            <input v-model="tocQuery" placeholder="搜索章名…" />
            <button @click="tocReversed = !tocReversed">{{ tocReversed ? '倒序' : '正序' }}</button>
          </div>
          <div
            v-for="item in filteredToc"
            :key="item.index"
            class="toc-item"
            :class="{ current: item.index === chapterIndex }"
            @click="loadChapter(item.index); drawerOpen = false; menuVisible = false"
          >
            <span>{{ item.title }}</span>
            <span v-if="item.cached" class="badge-cached">已缓存</span>
          </div>
        </div>

        <div v-else-if="drawerTab === 'bookmarks'" class="drawer-body">
          <div v-if="!bookmarks.length" class="empty-tip">暂无书签</div>
          <div v-for="bm in bookmarks" :key="bm.id" class="toc-item">
            <div @click="loadChapter(bm.chapter_index, { charOffset: bm.char_offset }); drawerOpen = false">
              <div>{{ bm.chapter_title }}</div>
              <small>{{ bm.excerpt }}</small>
            </div>
            <button class="btn-link danger" @click="deleteBookmark(bm)">删除</button>
          </div>
        </div>

        <div v-else class="drawer-body">
          <div v-if="!ifBranches.length" class="empty-tip">暂无 IF 分支</div>
          <div v-for="br in ifBranches" :key="br.id" class="toc-item">
            <span @click="activeIfBranch = br; drawerOpen = false">{{ br.title || 'IF 分支' }}</span>
            <button class="btn-link danger" @click="deleteIfBranch(br)">删除</button>
          </div>
        </div>
      </div>

      <!-- Settings Sheet -->
      <div v-if="settingsOpen" class="reader-settings-sheet">
        <div class="setting-row">
          <span>字号</span>
          <div class="btn-group">
            <button @click="adjustFontSize(-1)">A-</button>
            <span>{{ prefs.fontSize }}px</span>
            <button @click="adjustFontSize(1)">A+</button>
          </div>
        </div>
        <div class="setting-row">
          <span>字体</span>
          <div class="btn-group">
            <button
              v-for="f in FONT_OPTIONS"
              :key="f.id"
              :class="{ active: prefs.fontFamily === f.id }"
              @click="prefs.fontFamily = f.id"
            >{{ f.label }}</button>
          </div>
        </div>
        <div class="setting-row">
          <span>主题</span>
          <div class="theme-dots">
            <button
              v-for="t in THEME_OPTIONS"
              :key="t.id"
              class="theme-dot"
              :class="{ active: prefs.theme === t.id }"
              :style="{ background: t.bg }"
              :title="t.label"
              @click="setTheme(t.id)"
            ></button>
          </div>
        </div>
        <div class="setting-row">
          <span>翻页</span>
          <div class="btn-group">
            <button
              v-for="m in PAGE_MODES"
              :key="m.id"
              :class="{ active: prefs.pageMode === m.id }"
              @click="setPageMode(m.id)"
            >{{ m.label }}</button>
          </div>
        </div>
        <div class="setting-row">
          <span>压暗</span>
          <input type="range" min="0" max="60" v-model.number="prefs.brightnessDim" />
        </div>
        <div class="setting-row">
          <label><input type="checkbox" v-model="dedupTitle" /> 防重标题</label>
          <label><input type="checkbox" v-model="prefs.pureReadingMode" /> 纯享阅读模式</label>
        </div>
      </div>

      <!-- TTS Floating Bar -->
      <div v-if="ttsState.active" class="tts-bar">
        <button @click="ttsController.prevSentence()">上一句</button>
        <button @click="toggleTts">{{ ttsState.playing ? '暂停' : '播放' }}</button>
        <button @click="ttsController.nextSentence()">下一句</button>
        <span>{{ ttsState.rate || 1 }}x</span>
        <button @click="ttsController.stop()">退出</button>
      </div>

      <!-- Source Switcher Modal -->
      <div v-if="sourceModalOpen" class="reader-modal">
        <div class="modal-card">
          <div class="modal-head">
            <span>换源</span>
            <button @click="sourceModalOpen = false">关闭</button>
          </div>
          <div v-if="sourceLoading">正在搜索可用书源…</div>
          <div v-else class="modal-list">
            <div v-for="s in sourceList" :key="s.id" class="source-item" @click="switchSource(s)">
              <div>{{ s.name }}</div>
              <small>{{ s.latest_chapter || '' }}</small>
            </div>
          </div>
        </div>
      </div>

      <!-- Purify Rule Modal -->
      <div v-if="purifyModalOpen" class="reader-modal">
        <div class="modal-card">
          <div class="modal-head">
            <span>一键加净化</span>
            <button @click="purifyModalOpen = false">取消</button>
          </div>
          <input v-model="purifyRuleForm.name" placeholder="规则名" />
          <input v-model="purifyRuleForm.pattern" placeholder="匹配文本/正则" />
          <input v-model="purifyRuleForm.replacement" placeholder="替换为（留空即删除）" />
          <button class="btn-accent" @click="savePurifyRule">保存并应用</button>
        </div>
      </div>

      <!-- AI Modal -->
      <div v-if="aiModal.open" class="reader-modal">
        <div class="modal-card">
          <div class="modal-head">
            <span>{{ aiModal.title }}</span>
            <button @click="aiModal.open = false">关闭</button>
          </div>
          <div v-if="aiModal.mode === 'ask'" class="ask-box">
            <textarea v-model="aiModal.question" rows="3"></textarea>
            <button class="btn-accent" :disabled="aiModal.loading" @click="submitAiAsk">发送</button>
          </div>
          <div class="ai-result-body">
            {{ aiModal.loading ? '思考中…' : aiModal.result }}
          </div>
        </div>
      </div>

      <!-- Transmigrate Drawer -->
      <div v-if="transmigrateDrawer.open" class="reader-modal">
        <div class="modal-card">
          <div class="modal-head">
            <span>从此穿书</span>
            <button @click="transmigrateDrawer.open = false">取消</button>
          </div>
          <input v-model="transmigrateDrawer.protagonist" placeholder="你的主角名" />
          <select v-model="transmigrateDrawer.mode">
            <option value="fast">极速 0-Token 开局</option>
            <option value="distill">轻蒸馏（保留更多人物关系）</option>
          </select>
          <textarea v-model="transmigrateDrawer.wish" rows="2" placeholder="意难平改写意愿（可选）"></textarea>
          <button class="btn-accent" :disabled="transmigrateDrawer.submitting" @click="submitTransmigrate">
            {{ transmigrateDrawer.submitting ? '穿书中…' : '立即穿书' }}
          </button>
        </div>
      </div>

      <!-- Book Search Modal -->
      <div v-if="searchOpen" class="reader-modal">
        <div class="modal-card">
          <div class="modal-head">
            <span>搜本书</span>
            <button @click="searchOpen = false">关闭</button>
          </div>
          <div class="toc-tools">
            <input v-model="searchQuery" @keyup.enter="runBookSearch" />
            <button @click="runBookSearch">搜索</button>
          </div>
          <div v-if="searchLoading">搜索中…</div>
          <div v-else class="modal-list">
            <div v-for="(h, idx) in searchHits" :key="idx" class="toc-item" @click="loadChapter(h.chapter_index); searchOpen = false">
              <div><strong>{{ h.chapter_title }}</strong></div>
              <small>{{ h.excerpt }}</small>
            </div>
          </div>
        </div>
      </div>

      <!-- Image Lightbox -->
      <div v-if="lightbox.open" class="reader-lightbox" @click="lightbox.open = false">
        <img :src="lightbox.src" :style="{ transform: 'scale(' + lightbox.scale + ')' }" @click.stop="lightbox.scale = lightbox.scale === 1 ? 2 : 1" />
        <a :href="lightbox.src" download class="lightbox-dl" @click.stop>下载原图</a>
      </div>
    </div>
  `,
};
