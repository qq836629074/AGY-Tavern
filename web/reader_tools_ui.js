(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === undefined || v === null || v === false) continue;
        if (k === "cls") node.className = String(v);
        else if (k === "data") Object.assign(node.dataset, v);
        else if (k === "style") Object.assign(node.style, v);
        else if (k === "on") Object.entries(v).forEach(([ev, fn]) => node.addEventListener(ev, fn));
        else if (k in node) node[k] = v;
        else node.setAttribute(k, String(v));
      }
    }
    for (const ch of children.flat()) {
      if (ch === undefined || ch === null || ch === false) continue;
      node.appendChild(typeof ch === "string" || typeof ch === "number" ? document.createTextNode(String(ch)) : ch);
    }
    return node;
  }

  const clearEl = (node) => { while (node && node.firstChild) node.removeChild(node.firstChild); };

  let toastTimer = null;
  function showToast(msg, ms) {
    const box = $("readerToast");
    if (!box) return;
    box.textContent = String(msg || "");
    box.classList.remove("hidden");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => box.classList.add("hidden"), ms || 2600);
  }

  function openSheet(title, renderFn, extraClass) {
    const titleEl = $("sheetTitle");
    const panel = $("sheetPanel");
    const body = $("sheetBody");
    const backdrop = $("sheetBackdrop");
    if (!titleEl || !body || !backdrop) return;
    titleEl.textContent = title;
    if (panel) {
      panel.classList.remove("toc-half-sheet", "legado-sheet-wide");
      if (extraClass) panel.classList.add(extraClass);
    }
    clearEl(body);
    if (typeof renderFn === "function") renderFn(body);
    backdrop.classList.remove("hidden");
  }

  function closeSheet() {
    const backdrop = $("sheetBackdrop");
    const panel = $("sheetPanel");
    if (backdrop) backdrop.classList.add("hidden");
    if (panel) panel.classList.remove("toc-half-sheet", "legado-sheet-wide");
  }

  async function apiGet(url) {
    const resp = await fetch(url, { credentials: "same-origin", cache: "no-store" });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) throw new Error(data.error || ("请求失败 (" + resp.status + ")"));
    return data;
  }

  async function apiPost(url, payload) {
    const resp = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || data.ok === false) throw new Error(data.error || ("请求失败 (" + resp.status + ")"));
    return data;
  }

  /* ── 1. Non-invasive ReaderPager & ReaderTTS Hook Bridge (runs before reader.js) ─ */

  function installOnlineHooksBridge() {
    if (window.ReaderPager && typeof window.ReaderPager.init === "function" && !window.ReaderPager.__bridgeWrapped) {
      const origInit = window.ReaderPager.init.bind(window.ReaderPager);
      window.ReaderPager.init = function (origHooks) {
        const base = origHooks || {};
        const pick = (name) => (...args) => {
          const br = window.ReaderOnlineBridge;
          if (br && br.isActive && br.isActive() && br.pagerHooks && typeof br.pagerHooks[name] === "function") {
            return br.pagerHooks[name](...args);
          }
          return typeof base[name] === "function" ? base[name](...args) : undefined;
        };
        return origInit({
          getChapterInfo: pick("getChapterInfo"),
          isModalOpen: pick("isModalOpen"),
          closeMenusIfOpen: pick("closeMenusIfOpen"),
          onPageChange: pick("onPageChange"),
          onNextChapter: pick("onNextChapter"),
          onPrevChapter: pick("onPrevChapter"),
        });
      };
      window.ReaderPager.__bridgeWrapped = true;
    }

    if (window.ReaderTTS && typeof window.ReaderTTS.init === "function" && !window.ReaderTTS.__bridgeWrapped) {
      const origTtsInit = window.ReaderTTS.init.bind(window.ReaderTTS);
      window.ReaderTTS.init = function (origHooks) {
        const base = origHooks || {};
        const pick = (name) => (...args) => {
          const br = window.ReaderOnlineBridge;
          if (br && br.isActive && br.isActive() && br.ttsHooks && typeof br.ttsHooks[name] === "function") {
            return br.ttsHooks[name](...args);
          }
          return typeof base[name] === "function" ? base[name](...args) : undefined;
        };
        return origTtsInit({
          ...base,
          getMeta: pick("getMeta"),
          onChapterEnd: pick("onChapterEnd"),
          onPrevChapter: pick("onPrevChapter"),
        });
      };
      window.ReaderTTS.__bridgeWrapped = true;
    }
  }

  installOnlineHooksBridge();

  /* ── 2. Resolve Active Book Context (Online OR Local Novel) ──────────────── */

  async function resolveCurrentBookContext(preferredCtx) {
    if (preferredCtx && preferredCtx.book_id) {
      const bid = String(preferredCtx.book_id);
      return {
        book_id: bid,
        local_novel_id: String(preferredCtx.local_novel_id || (bid.startsWith("local:") ? bid.slice(6) : "")),
        book_name: String(preferredCtx.book_name || preferredCtx.name || "当前书籍"),
        origin: String(preferredCtx.origin || (bid.startsWith("local:") ? "local" : "online")),
        chapter_index: Math.max(0, Number(preferredCtx.chapter_index || 0)),
        chapter_title: String(preferredCtx.chapter_title || ""),
        total_chapters: Math.max(1, Number(preferredCtx.total_chapters || 1)),
      };
    }
    const br = window.ReaderOnlineBridge;
    if (br && br.isActive && br.isActive() && typeof br.getContext === "function") {
      const ctx = br.getContext();
      if (ctx) return ctx;
    }
    const lb = window.ReaderLocalBridge;
    if (lb && lb.isActive && lb.isActive() && typeof lb.getContext === "function") {
      const lctx = lb.getContext();
      if (lctx && lctx.book_id) return lctx;
    }
    const rv = $("readerView");
    if (!rv || rv.classList.contains("hidden")) return null;
    const dock = $("theaterDock");
    if (dock && !dock.classList.contains("hidden")) return null; // Theater mode, not novel reading

    // Local novel reading: resolve book_id from ReaderDB shelf by matching title
    const subTxt = ($("readerSub") ? $("readerSub").textContent : "") || "";
    const titleTxt = ($("readerTitle") ? $("readerTitle").textContent : "") || "";
    const stripTxt = ($("stripBookTitle") ? $("stripBookTitle").textContent : "") || "";
    const metaTxt = ($("stripChapterMeta") ? $("stripChapterMeta").textContent : "") || "";
    const mIdx = metaTxt.match(/(\d+)\s*\/\s*(\d+)/);
    const chIdx = mIdx ? Math.max(0, Number(mIdx[1]) - 1) : 0;
    const bookNameGuess = (subTxt.split("·")[0] || stripTxt.split("·")[0] || "").trim();

    try {
      const res = await apiGet("/api/reader/shelf");
      const books = Array.isArray(res.books) ? res.books : [];
      let hit = books.find((b) => String(b.name || "").trim() === bookNameGuess);
      if (!hit && bookNameGuess) {
        hit = books.find((b) => String(b.name || "").includes(bookNameGuess) || bookNameGuess.includes(String(b.name || "")));
      }
      if (!hit) hit = books.find((b) => b.origin === "local") || books[0];
      if (hit) {
        const bid = String(hit.book_id || "");
        return {
          book_id: bid,
          local_novel_id: String(hit.local_novel_id || (bid.startsWith("local:") ? bid.slice(6) : "")),
          book_name: String(hit.name || bookNameGuess || "当前书籍"),
          origin: String(hit.origin || "local"),
          chapter_index: chIdx,
          chapter_title: titleTxt,
          total_chapters: Number(hit.total_chapters || (mIdx ? Number(mIdx[2]) : 1)),
        };
      }
    } catch (_) {}
    return null;
  }

  /* ── 3. Bookmarks Sheet ──────────────────────────────────────────────────── */

  async function openBookmarksSheet(bookObj, prefillQuote) {
    const ctx = bookObj ? {
      book_id: bookObj.book_id,
      book_name: bookObj.name || bookObj.book_name || "本书",
      chapter_index: Number(bookObj.dur_chapter_index || bookObj.chapter_index || 0),
      chapter_title: String(bookObj.dur_chapter_title || bookObj.chapter_title || ""),
    } : await resolveCurrentBookContext();
    if (!ctx || !ctx.book_id) {
      showToast("请先打开一本书籍再使用书签", 2400);
      return;
    }

    openSheet("🔖 书签 · " + ctx.book_name, (body) => {
      const quoteInp = h("input", { cls: "field-input", type: "text", value: prefillQuote || "", placeholder: "摘录句子（可选）" });
      const noteInp = h("input", { cls: "field-input", type: "text", placeholder: "添加书签备注（可选）" });
      const listEl = h("div", { cls: "legado-source-list" });

      const loadList = async () => {
        clearEl(listEl);
        listEl.append(h("div", { cls: "entity-sub" }, "正在加载书签…"));
        try {
          const res = await apiGet("/api/reader/bookmarks?book_id=" + encodeURIComponent(ctx.book_id));
          const items = Array.isArray(res.bookmarks) ? res.bookmarks : [];
          clearEl(listEl);
          if (!items.length) {
            listEl.append(h("div", { cls: "entity-sub" }, "还没有书签，点上方「+ 添加当前章书签」记录精彩片段。"));
            return;
          }
          items.forEach((bm) => {
            const jumpBtn = h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: {
                click: () => {
                  closeSheet();
                  if (window.ReaderLegado && ctx.origin !== "local") {
                    window.ReaderLegado.openOnlineBook(ctx.book_id, Number(bm.chapter_index || 0));
                  } else {
                    showToast("书签位于第 " + (Number(bm.chapter_index || 0) + 1) + " 章：" + (bm.chapter_title || ""), 2800);
                  }
                },
              },
            }, "跳转");
            const delBtn = h("button", {
              cls: "legado-btn-sm danger",
              type: "button",
              on: {
                click: async () => {
                  try {
                    await apiPost("/api/reader/bookmarks/delete", { bookmark_id: bm.bookmark_id });
                    showToast("已删除书签");
                    loadList();
                  } catch (err) {
                    showToast("删除失败：" + err.message, 3000);
                  }
                },
              },
            }, "删除");
            listEl.append(h("div", { cls: "legado-source-row" },
              h("div", { cls: "legado-source-head" },
                h("span", { cls: "legado-source-name" }, (bm.chapter_title || ("第 " + (Number(bm.chapter_index || 0) + 1) + " 章"))),
                h("div", { cls: "legado-row-inline" }, jumpBtn, delBtn)
              ),
              bm.quote_text ? h("div", { cls: "legado-source-note" }, "「" + bm.quote_text + "」") : null,
              bm.note ? h("div", { cls: "legado-source-url" }, "备注：" + bm.note) : null
            ));
          });
        } catch (err) {
          clearEl(listEl);
          listEl.append(h("div", { cls: "entity-sub" }, "加载书签失败：" + err.message));
        }
      };

      const addBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        on: {
          click: async () => {
            addBtn.disabled = true;
            try {
              await apiPost("/api/reader/bookmarks/add", {
                book_id: ctx.book_id,
                chapter_index: Number(ctx.chapter_index || 0),
                chapter_title: ctx.chapter_title || ("第 " + (Number(ctx.chapter_index || 0) + 1) + " 章"),
                quote_text: quoteInp.value.trim(),
                note: noteInp.value.trim(),
              });
              quoteInp.value = "";
              noteInp.value = "";
              showToast("已添加书签");
              loadList();
            } catch (err) {
              showToast("添加失败：" + err.message, 3000);
            } finally {
              addBtn.disabled = false;
            }
          },
        },
      }, "+ 添加当前章书签");

      body.append(
        h("div", { cls: "legado-card-box" },
          h("div", { cls: "entity-sub" }, "当前章节：" + (ctx.chapter_title || ("第 " + (Number(ctx.chapter_index || 0) + 1) + " 章"))),
          quoteInp,
          noteInp,
          addBtn
        ),
        listEl
      );
      loadList();
    }, "legado-sheet-wide");
  }

  /* ── 4. Batch & Full-Book Offline Cache Engine ─────────────────────────────── */

  const FULL_CACHE = {
    running: false,
    bookId: "",
    bookName: "",
    bookObj: null,
    token: 0,
    cachedTotal: 0,
    totalChapters: 0,
    failedTotal: 0,
    doneHideTimer: null,
    listeners: new Set(),
  };

  function getCacheProgress(bookId) {
    if (bookId && FULL_CACHE.bookId && FULL_CACHE.bookId !== bookId) {
      return { running: false, cachedTotal: 0, totalChapters: 0, pct: 0, failedTotal: 0 };
    }
    const tot = Math.max(0, Number(FULL_CACHE.totalChapters || 0));
    const cur = Math.max(0, Number(FULL_CACHE.cachedTotal || 0));
    const pct = tot > 0 ? Math.min(100, Math.round((cur / tot) * 100)) : 0;
    return {
      running: Boolean(FULL_CACHE.running),
      bookId: FULL_CACHE.bookId,
      cachedTotal: cur,
      totalChapters: tot,
      pct,
      failedTotal: Number(FULL_CACHE.failedTotal || 0),
    };
  }

  function ensureTopCachePills() {
    let stripPill = $("stripCacheBadge");
    const strip = $("novelStatusStrip");
    if (!stripPill && strip) {
      stripPill = h("button", {
        id: "stripCacheBadge",
        cls: "reader-cache-pill hidden",
        type: "button",
        title: "点击查看或管理离线缓存进度",
        on: {
          click: (e) => {
            e.preventDefault();
            e.stopPropagation();
            const br = window.ReaderOnlineBridge;
            const ctx = (br && br.getContext) ? br.getContext() : null;
            const targetBook = FULL_CACHE.bookObj || (ctx ? { book_id: ctx.book_id, name: ctx.book_name, origin: ctx.origin, dur_chapter_index: ctx.chapter_index } : null);
            if (targetBook) openCacheBatchSheet(targetBook, ctx ? ctx.chapter_index : 0);
          },
        },
      });
      const meta = $("stripChapterMeta");
      if (meta && meta.parentNode === strip) strip.insertBefore(stripPill, meta);
      else strip.append(stripPill);
    }

    let topPill = $("topCachePill");
    const topRight = document.querySelector("#readerTopBar .bar-right");
    if (!topPill && topRight) {
      topPill = h("button", {
        id: "topCachePill",
        cls: "reader-cache-pill hidden",
        type: "button",
        title: "点击查看或管理离线缓存进度",
        on: {
          click: (e) => {
            e.preventDefault();
            e.stopPropagation();
            const br = window.ReaderOnlineBridge;
            const ctx = (br && br.getContext) ? br.getContext() : null;
            const targetBook = FULL_CACHE.bookObj || (ctx ? { book_id: ctx.book_id, name: ctx.book_name, origin: ctx.origin, dur_chapter_index: ctx.chapter_index } : null);
            if (targetBook) openCacheBatchSheet(targetBook, ctx ? ctx.chapter_index : 0);
          },
        },
      });
      topRight.insertBefore(topPill, topRight.firstChild);
    }
    return { stripPill, topPill };
  }

  function syncTopCacheIndicators(justCompleted) {
    const { stripPill, topPill } = ensureTopCachePills();
    const pills = [stripPill, topPill].filter(Boolean);
    if (!pills.length) return;

    if (FULL_CACHE.doneHideTimer) {
      clearTimeout(FULL_CACHE.doneHideTimer);
      FULL_CACHE.doneHideTimer = null;
    }

    const br = window.ReaderOnlineBridge;
    const ctx = (br && br.isActive && br.isActive() && br.getContext) ? br.getContext() : null;
    const isSameReading = Boolean(ctx && FULL_CACHE.bookId && ctx.book_id === FULL_CACHE.bookId);

    if (FULL_CACHE.running && (isSameReading || !ctx)) {
      const pct = FULL_CACHE.totalChapters > 0
        ? Math.min(100, Math.round((FULL_CACHE.cachedTotal / FULL_CACHE.totalChapters) * 100))
        : 0;
      const stripTxt = "📥 缓存 " + pct + "%";
      const topTxt = "📥 " + pct + "%";
      if (stripPill) {
        stripPill.textContent = stripTxt;
        stripPill.title = "正在离线缓存：" + FULL_CACHE.cachedTotal + " / " + (FULL_CACHE.totalChapters || "…") + " 章（点击查看或停止）";
        stripPill.classList.remove("hidden", "done");
        stripPill.classList.add("running");
      }
      if (topPill) {
        topPill.textContent = topTxt;
        topPill.title = "正在离线缓存：" + FULL_CACHE.cachedTotal + " / " + (FULL_CACHE.totalChapters || "…") + " 章（点击查看或停止）";
        topPill.classList.remove("hidden", "done");
        topPill.classList.add("running");
      }
      return;
    }

    if (justCompleted && isSameReading) {
      const pct = FULL_CACHE.totalChapters > 0
        ? Math.min(100, Math.round((FULL_CACHE.cachedTotal / FULL_CACHE.totalChapters) * 100))
        : 100;
      pills.forEach((p) => {
        p.textContent = "✓ 缓存 " + pct + "%";
        p.classList.remove("hidden", "running");
        p.classList.add("done");
      });
      FULL_CACHE.doneHideTimer = setTimeout(() => {
        if (!FULL_CACHE.running) {
          pills.forEach((p) => p.classList.add("hidden"));
        }
      }, 6000);
      return;
    }

    pills.forEach((p) => {
      p.classList.add("hidden");
      p.classList.remove("running", "done");
    });
  }

  function notifyFullCacheListeners(justCompleted) {
    syncTopCacheIndicators(Boolean(justCompleted));
    FULL_CACHE.listeners.forEach((fn) => {
      try { fn(FULL_CACHE); } catch (_) {}
    });
  }

  function stopFullBookCache() {
    FULL_CACHE.token++;
    FULL_CACHE.running = false;
    notifyFullCacheListeners(false);
  }

  async function startFullBookCache(bookObj, opts) {
    const o = opts || {};
    if (!bookObj || !bookObj.book_id) { showToast("未找到可缓存的书籍", 2400); return; }
    if (bookObj.origin === "local") { showToast("本地导入书籍已在本地完整保存，无需缓存", 2600); return; }
    const myToken = ++FULL_CACHE.token;
    const sameBook = FULL_CACHE.bookId === bookObj.book_id;
    FULL_CACHE.running = true;
    FULL_CACHE.bookId = bookObj.book_id;
    FULL_CACHE.bookName = bookObj.name || bookObj.book_name || "当前书籍";
    FULL_CACHE.bookObj = bookObj;
    if (!sameBook) {
      FULL_CACHE.cachedTotal = Number(o.initialCached || 0);
      FULL_CACHE.totalChapters = Number(o.initialTotal || bookObj.total_chapters || 0);
    } else {
      if (o.initialCached !== undefined) FULL_CACHE.cachedTotal = Math.max(FULL_CACHE.cachedTotal, Number(o.initialCached || 0));
      if (o.initialTotal !== undefined) FULL_CACHE.totalChapters = Math.max(FULL_CACHE.totalChapters, Number(o.initialTotal || 0));
    }
    FULL_CACHE.failedTotal = 0;
    let startIndex = Math.max(0, Number(o.startIndex || 0));
    const maxChapters = o.maxChapters ? Math.max(1, Number(o.maxChapters)) : 0; // 0 = full book
    const endLimit = maxChapters > 0 ? (startIndex + maxChapters) : 0;
    const force = Boolean(o.force);
    notifyFullCacheListeners(false);
    try {
      while (myToken === FULL_CACHE.token) {
        const batchCount = endLimit > 0 ? Math.min(20, Math.max(1, endLimit - startIndex)) : 20;
        const res = await apiPost("/api/reader/chapter/cache_batch", {
          book_id: bookObj.book_id,
          start_index: startIndex,
          count: batchCount,
          force,
        });
        if (myToken !== FULL_CACHE.token) break;
        FULL_CACHE.totalChapters = Number(res.total_chapters || FULL_CACHE.totalChapters || 0);
        FULL_CACHE.cachedTotal = Number(res.cached_total || FULL_CACHE.cachedTotal || 0);
        FULL_CACHE.failedTotal += Number(res.failed || 0);
        const nextIdx = Number(res.next_index || (startIndex + batchCount));
        const reachedEndLimit = endLimit > 0 && nextIdx >= endLimit;
        const hasMore = Boolean(res.has_more) && nextIdx > startIndex && !reachedEndLimit;
        startIndex = nextIdx;
        notifyFullCacheListeners(false);
        if (!hasMore) break;
      }
      if (myToken === FULL_CACHE.token) {
        FULL_CACHE.running = false;
        notifyFullCacheListeners(true);
        const pct = FULL_CACHE.totalChapters > 0 ? Math.min(100, Math.round((FULL_CACHE.cachedTotal / FULL_CACHE.totalChapters) * 100)) : 100;
        showToast(
          "📥 缓存完成：" + FULL_CACHE.cachedTotal + "/" + FULL_CACHE.totalChapters + " 章（" + pct + "%）" +
          (FULL_CACHE.failedTotal ? ("，失败 " + FULL_CACHE.failedTotal + " 章") : ""),
          3800
        );
      }
    } catch (err) {
      if (myToken === FULL_CACHE.token) {
        FULL_CACHE.running = false;
        notifyFullCacheListeners(false);
        showToast("离线缓存中断：" + err.message, 3400);
      }
    } finally {
      if (myToken === FULL_CACHE.token && FULL_CACHE.running) {
        FULL_CACHE.running = false;
        notifyFullCacheListeners(false);
      }
    }
  }

  function openCacheBatchSheet(bookObj, startIndex) {
    if (!bookObj || !bookObj.book_id) {
      showToast("未找到可缓存的书籍", 2400);
      return;
    }
    if (bookObj.origin === "local") {
      showToast("本地导入书籍已在本地完整保存，无需缓存", 2600);
      return;
    }
    const baseIdx = Math.max(0, Number(startIndex || bookObj.dur_chapter_index || 0));
    openSheet("💾 离线缓存 · " + (bookObj.name || bookObj.book_name || "本书"), (body) => {
      let count = -1; // Default to Full Book for one-tap convenience
      let latestCached = 0;
      let latestTotal = Number(bookObj.total_chapters || 0);
      const forceChk = h("input", { type: "checkbox" });
      const statusEl = h("div", { cls: "entity-sub" }, "正在统计当前离线缓存进度…");
      const barFill = h("div", { style: { height: "100%", width: "0%", background: "var(--accent, #6366f1)", transition: "width .25s ease", borderRadius: "999px" } });
      const barTrack = h("div", { style: { height: "7px", width: "100%", background: "rgba(128,128,128,.22)", borderRadius: "999px", overflow: "hidden", margin: "6px 0" } }, barFill);

      const seg = h("div", { cls: "seg-group" });
      [
        { val: -1, label: "全本（推荐）" },
        { val: 20, label: "后 20 章" },
        { val: 50, label: "后 50 章" },
        { val: 100, label: "后 100 章" },
      ].forEach((it) => {
        const btn = h("button", {
          cls: "seg-btn" + (it.val === count ? " active" : ""),
          type: "button",
          on: {
            click: () => {
              count = it.val;
              seg.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
              btn.classList.add("active");
              syncActionText();
            },
          },
        }, it.label);
        seg.append(btn);
      });

      const stopBtn = h("button", {
        cls: "legado-btn-sm danger hidden",
        type: "button",
        on: { click: () => { stopFullBookCache(); } },
      }, "⏹ 停止缓存");

      const startBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        on: {
          click: async () => {
            if (count === -1) {
              await startFullBookCache(bookObj, {
                startIndex: 0,
                force: forceChk.checked,
                initialCached: latestCached,
                initialTotal: latestTotal,
              });
            } else {
              await startFullBookCache(bookObj, {
                startIndex: baseIdx,
                maxChapters: count,
                force: forceChk.checked,
                initialCached: latestCached,
                initialTotal: latestTotal,
              });
            }
          },
        },
      }, "📥 一键缓存全文");

      const syncActionText = () => {
        if (FULL_CACHE.running && FULL_CACHE.bookId === bookObj.book_id) {
          startBtn.disabled = true;
          startBtn.textContent = "⏳ 后台高速缓存中…（可关窗继续看书）";
          stopBtn.classList.remove("hidden");
        } else {
          startBtn.disabled = false;
          startBtn.textContent = count === -1 ? "📥 一键缓存全文" : ("📥 缓存从第 " + (baseIdx + 1) + " 章起后 " + count + " 章");
          stopBtn.classList.add("hidden");
        }
      };

      const syncUi = (cachedN, totalN, running, failedN) => {
        if (!document.body.contains(statusEl)) return;
        const tot = Math.max(0, Number(totalN || latestTotal || 0));
        const cur = Math.max(0, Number(cachedN || 0));
        latestCached = cur;
        latestTotal = tot;
        const pct = tot > 0 ? Math.min(100, Math.round((cur / tot) * 100)) : 0;
        barFill.style.width = pct + "%";
        if (running) {
          statusEl.textContent = "⏳ 正在后台缓存：" + cur + " / " + (tot || "…") + " 章（" + pct + "%）· 顶部栏实时显示进度";
        } else {
          statusEl.textContent = "离线缓存进度：已缓存 " + cur + " / " + (tot || "…") + " 章（" + pct + "%）" + (failedN ? (" · 失败 " + failedN + " 章") : "");
        }
        syncActionText();
      };

      const onProg = (st) => {
        if (!document.body.contains(statusEl)) { FULL_CACHE.listeners.delete(onProg); return; }
        if (st.bookId === bookObj.book_id) syncUi(st.cachedTotal, st.totalChapters, st.running, st.failedTotal);
      };
      FULL_CACHE.listeners.add(onProg);

      if (FULL_CACHE.running && FULL_CACHE.bookId === bookObj.book_id) {
        syncUi(FULL_CACHE.cachedTotal, FULL_CACHE.totalChapters, true, FULL_CACHE.failedTotal);
      } else {
        syncActionText();
        apiPost("/api/reader/chapter/cache_batch", { book_id: bookObj.book_id, status_only: true }).then((st) => {
          syncUi(st.cached_total, st.total_chapters, false, 0);
        }).catch(() => {
          syncUi(0, latestTotal, false, 0);
        });
      }

      body.append(
        h("div", { cls: "legado-card-box" },
          h("div", { cls: "set-label" }, "实时离线缓存进度（6 线程并发 · 顶部上栏同步显示 %）"),
          statusEl,
          barTrack,
          h("div", { cls: "setting-label", style: { marginTop: "8px" } }, "缓存范围"),
          seg,
          h("label", { cls: "legado-switch-row" }, h("span", null, "强制重新拉取已缓存章节"), forceChk),
          h("div", { cls: "legado-row-inline", style: { gap: "8px", marginTop: "4px" } }, startBtn, stopBtn)
        )
      );
    });
  }

  /* ── 4.5 Unified Two-Step Chapter Transmigrate Setup Form (Shared by AI Hub & Chapter End) */

  function mountTransmigrateSetupForm(body, ctx, opts) {
    const o = opts || {};
    const chIdx = o.chIdx !== undefined && o.chIdx !== null && !Number.isNaN(Number(o.chIdx))
      ? Math.max(0, Number(o.chIdx))
      : Math.max(0, Number(ctx.chapter_index || 0));
    const chTitle = String(o.chTitle || ctx.chapter_title || ("第 " + (chIdx + 1) + " 章"));
    const isLocal = ctx.origin === "local";

    clearEl(body);
    body.append(h("div", { cls: "entity-sub" }, "正在读取酒馆人设、文风预设与世界书…"));

    (async () => {
      let state = {};
      try { state = await apiGet("/api/live"); } catch (_) {}
      if (!document.body.contains(body)) return;
      clearEl(body);

      const personas = Array.isArray(state.personas) ? state.personas : [];
      const presets = Array.isArray(state.presets) ? state.presets : [];
      const lorebooks = Array.isArray(state.lorebooks) ? state.lorebooks : [];
      const characters = Array.isArray(state.characters) ? state.characters : [];
      const cfg = state.config || {};
      const defaultPresetId = (presets.find((p) => p.id === cfg.active_preset) ? cfg.active_preset : "")
        || (presets.find((p) => p.id === "literary_immersion") ? "literary_immersion" : "")
        || (presets[0] ? presets[0].id : "");
      const selectedLoreIds = new Set();
      const selectedCastIds = new Set();

        let mode = "fast";
        let cacheStrategy = "fast"; // "fast" | "full" | "all_cached"
        let openingMode = "natural"; // "natural" | "butterfly" | "custom"
        let launchTarget = "mobile"; // "mobile" | "full"
        let preCacheAborted = false;
        let preCacheSkipped = false;
        let preCacheRunning = false;

        const modeSeg = h("div", { cls: "seg-group" });
        [{ id: "fast", label: "⚡ 极速直读穿团" }, { id: "distill", label: "🧪 精细蒸馏模式" }].forEach((m) => {
          const b = h("button", {
            cls: "seg-btn" + (mode === m.id ? " active" : ""),
            type: "button",
            on: {
              click: () => {
                mode = m.id;
                modeSeg.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
                b.classList.add("active");
              },
            },
          }, m.label);
          modeSeg.append(b);
        });

        // Pre-transmigrate cache strategy (online books only)
        let cacheBox = null;
        let cacheSummaryEl = null;
        let cacheProgressWrap = null;
        let cacheProgressText = null;
        let cacheBarFill = null;
        let cacheSkipBtn = null;
        let cacheCancelBtn = null;
        let latestCachedChapters = 0;
        let latestTotalChapters = Number(ctx.total_chapters || 0);

        if (!isLocal) {
          cacheSummaryEl = h("div", { cls: "entity-sub" }, "正在统计本书离线缓存进度…");
          cacheProgressText = h("div", { cls: "entity-sub" }, "准备缓存全文…");
          cacheBarFill = h("div", { cls: "isekai-cache-bar-fill" });
          cacheSkipBtn = h("button", {
            cls: "legado-btn-sm primary",
            type: "button",
            on: {
              click: () => {
                preCacheSkipped = true;
                cacheProgressText.textContent = "⏭ 正在跳过剩余等待，立即用当前已缓存章节进入…";
              },
            },
          }, "⏭ 跳过等待，先用已缓存进入");
          cacheCancelBtn = h("button", {
            cls: "legado-btn-sm danger",
            type: "button",
            on: {
              click: () => {
                preCacheAborted = true;
                cacheProgressText.textContent = "已取消前置缓存";
              },
            },
          }, "✕ 取消");
          cacheProgressWrap = h("div", { cls: "isekai-cache-progress-wrap hidden" },
            cacheProgressText,
            h("div", { cls: "isekai-cache-bar-track" }, cacheBarFill),
            h("div", { cls: "legado-row-inline", style: { gap: "8px", flexWrap: "wrap" } }, cacheSkipBtn, cacheCancelBtn)
          );

          const radioName = "isekai_cache_strategy_" + Date.now();
          const optDefs = [
            {
              id: "fast",
              title: "⚡ 快速穿团（默认·推荐）",
              desc: "优先物化当前章附近窗口（前 5 / 后 30 章）秒进开局，后台低并发自动续缓后续章节。",
            },
            {
              id: "full",
              title: "📥 缓存全文后再进入设置",
              desc: "先批量拉取全书章节并实时显示进度，随时可点击「跳过等待」用已缓存章节进入。",
            },
            {
              id: "all_cached",
              title: "💾 仅用已缓存章节（零联网）",
              desc: "不发网络请求，直接物化本地数据库里已缓存的全部章节进入剧本。",
            },
          ];
          const optLabels = [];
          const optsWrap = h("div", { style: { display: "flex", flexDirection: "column", gap: "6px" } });
          optDefs.forEach((opt) => {
            const radio = h("input", {
              type: "radio",
              name: radioName,
              value: opt.id,
              checked: cacheStrategy === opt.id,
              on: {
                change: () => {
                  cacheStrategy = opt.id;
                  optLabels.forEach((item) => item.el.classList.toggle("active", item.id === cacheStrategy));
                },
              },
            });
            const lbl = h("label", { cls: "isekai-cache-option" + (cacheStrategy === opt.id ? " active" : "") },
              radio,
              h("div", null,
                h("div", { cls: "isekai-cache-opt-title" }, opt.title),
                h("div", { cls: "isekai-cache-opt-desc" }, opt.desc)
              )
            );
            optLabels.push({ id: opt.id, el: lbl });
            optsWrap.append(lbl);
          });

          cacheBox = h("div", { cls: "isekai-cache-box" },
            h("div", { cls: "set-label" }, "步骤 0 · 书源章节缓存策略"),
            cacheSummaryEl,
            optsWrap,
            cacheProgressWrap
          );

          apiPost("/api/reader/chapter/cache_batch", { book_id: ctx.book_id, status_only: true }).then((st) => {
            if (!document.body.contains(cacheSummaryEl)) return;
            latestCachedChapters = Number(st.cached_total || 0);
            latestTotalChapters = Number(st.total_chapters || latestTotalChapters || 0);
            const pct = latestTotalChapters > 0 ? Math.min(100, Math.round((latestCachedChapters / latestTotalChapters) * 100)) : 0;
            cacheSummaryEl.textContent = "当前已离线缓存：" + latestCachedChapters + " / " + (latestTotalChapters || "?") + " 章（" + pct + "%）";
          }).catch(() => {
            if (document.body.contains(cacheSummaryEl)) {
              cacheSummaryEl.textContent = "离线缓存状态待检测（默认快速穿团不阻塞）";
            }
          });
        }

        async function runPreTransmigrateFullCache() {
          if (!cacheProgressWrap) return { proceed: true };
          preCacheAborted = false;
          preCacheSkipped = false;
          preCacheRunning = true;
          cacheProgressWrap.classList.remove("hidden");
          let cursor = 0;
          let failedSum = 0;
          let cachedNow = latestCachedChapters;
          let totalNow = latestTotalChapters;
          const updateBar = () => {
            const pct = totalNow > 0 ? Math.min(100, Math.round((cachedNow / totalNow) * 100)) : 0;
            cacheBarFill.style.width = pct + "%";
            cacheProgressText.textContent =
              "⏳ 正在缓存全文：已缓存 " + cachedNow + " / " + (totalNow || "…") + " 章（" + pct + "%）" +
              (failedSum > 0 ? (" · 失败 " + failedSum + " 章") : "");
          };
          updateBar();
          try {
            while (!preCacheAborted && !preCacheSkipped && document.body.contains(body)) {
              const res = await apiPost("/api/reader/chapter/cache_batch", {
                book_id: ctx.book_id,
                start_index: cursor,
                count: 20,
                force: false,
              });
              totalNow = Number(res.total_chapters || totalNow || 0);
              cachedNow = Number(res.cached_total || cachedNow || 0);
              failedSum += Number(res.failed || 0);
              latestCachedChapters = cachedNow;
              latestTotalChapters = totalNow;
              updateBar();
              const nextIdx = Number(res.next_index || (cursor + 20));
              if (!res.has_more || nextIdx <= cursor) break;
              cursor = nextIdx;
            }
          } catch (err) {
            if (!preCacheAborted && !preCacheSkipped) {
              cacheProgressText.textContent = "⚠️ 缓存中断（" + err.message + "），将使用已缓存 " + cachedNow + " 章继续";
            }
          } finally {
            preCacheRunning = false;
          }
          if (preCacheAborted || !document.body.contains(body)) {
            cacheProgressWrap.classList.add("hidden");
            return { proceed: false };
          }
          if (cacheSummaryEl) {
            const pct = totalNow > 0 ? Math.min(100, Math.round((cachedNow / totalNow) * 100)) : 0;
            cacheSummaryEl.textContent = "当前已离线缓存：" + cachedNow + " / " + (totalNow || "?") + " 章（" + pct + "%）" + (failedSum ? (" · 失败 " + failedSum + " 章") : "");
          }
          return { proceed: true, skipped: preCacheSkipped, cached: cachedNow, total: totalNow, failed: failedSum };
        }

        const personaSel = h("select", { cls: "field-input" },
          h("option", { value: "" }, "✨ 自动识别原著主角（推荐）"),
          ...personas.map((p) => h("option", { value: p.id }, (p.name || p.id) + (p.world ? (" · " + p.world) : "")))
        );

        const presetSel = h("select", { cls: "field-input" },
          h("option", { value: "" }, "（跟随剧本/全局默认文风）"),
          ...presets.map((p) => h("option", { value: p.id, selected: p.id === defaultPresetId }, (p.name || p.id) + (p.description ? (" · " + String(p.description).slice(0, 22)) : "")))
        );

        const protagInp = h("input", { cls: "field-input", type: "text", maxLength: 48, placeholder: "主角名（留空则按所选人设或自动识别原著主角）" });
        const roleInp = h("input", { cls: "field-input", type: "text", maxLength: 100, placeholder: "身份设定（可选，如：穿越成路人师弟 / 拥有剧透记忆的旁观者）" });

        const openingSeg = h("div", { cls: "seg-group" });
        const butterflyWrap = h("div", { cls: "hidden" });
        const customOpenWrap = h("div", { cls: "hidden" });
        const wishInp = h("textarea", { cls: "legado-textarea", placeholder: "输入蝴蝶效应愿望：你想在本章改写什么剧情、截胡什么机缘或救下谁…" });
        const customOpenInp = h("textarea", { cls: "legado-textarea", placeholder: "手写你的第一楼自定义开场白（留空则按原著本章场景自动生成开场）…" });
        butterflyWrap.append(h("label", { cls: "field-label" }, "🦋 蝴蝶效应 / 改写目标", wishInp));
        customOpenWrap.append(h("label", { cls: "field-label" }, "✍️ 自定义开场白（直接作为第一楼开演）", customOpenInp));

        const syncOpeningUi = () => {
          butterflyWrap.classList.toggle("hidden", openingMode !== "butterfly");
          customOpenWrap.classList.toggle("hidden", openingMode !== "custom");
        };
        [
          { id: "natural", label: "📖 顺承本章" },
          { id: "butterfly", label: "🦋 改写命运" },
          { id: "custom", label: "✍️ 自定义开场白" },
        ].forEach((it) => {
          const b = h("button", {
            cls: "seg-btn" + (openingMode === it.id ? " active" : ""),
            type: "button",
            on: {
              click: () => {
                openingMode = it.id;
                openingSeg.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
                b.classList.add("active");
                syncOpeningUi();
              },
            },
          }, it.label);
          openingSeg.append(b);
        });

        const timeInp = h("input", { cls: "field-input", type: "text", maxLength: 40, placeholder: "开局时间（可选，留空随原著）" });
        const locInp = h("input", { cls: "field-input", type: "text", maxLength: 40, placeholder: "开局地点（可选，留空随原著）" });
        const extraInp = h("input", { cls: "field-input", type: "text", maxLength: 160, placeholder: "额外剧情/文风指令（可选，如：慢节奏多互动、禁用剧透）" });
        const diceChk = h("input", { type: "checkbox" });

        const targetSeg = h("div", { cls: "seg-group" });
        [{ id: "mobile", label: "📱 极简剧场 (/m)" }, { id: "full", label: "🖥️ 完整控制台 (/)" }].forEach((t) => {
          const b = h("button", {
            cls: "seg-btn" + (launchTarget === t.id ? " active" : ""),
            type: "button",
            on: {
              click: () => {
                launchTarget = t.id;
                targetSeg.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
                b.classList.add("active");
              },
            },
          }, t.label);
          targetSeg.append(b);
        });

        const loreListWrap = lorebooks.length
          ? h("div", { style: { display: "flex", flexWrap: "wrap", gap: "6px" } },
              ...lorebooks.map((lb) => {
                const lbId = String(lb.id || lb.name || "");
                const chk = h("input", {
                  type: "checkbox",
                  on: {
                    change: () => {
                      if (chk.checked) selectedLoreIds.add(lbId);
                      else selectedLoreIds.delete(lbId);
                    },
                  },
                });
                return h("label", { cls: "legado-switch-row", style: { padding: "4px 8px", border: "1px solid var(--border)", borderRadius: "8px", gap: "5px", fontSize: "12px" } },
                  chk,
                  h("span", null, lb.name || lbId)
                );
              })
            )
          : h("div", { cls: "entity-sub" }, "暂无可挂载的额外世界书（将自动启用本书设定）。");

        const castListWrap = characters.length
          ? h("div", { style: { display: "flex", flexWrap: "wrap", gap: "6px" } },
              ...characters.slice(0, 24).map((ch) => {
                const cId = String(ch.id || "");
                const chk = h("input", {
                  type: "checkbox",
                  on: {
                    change: () => {
                      if (chk.checked) selectedCastIds.add(cId);
                      else selectedCastIds.delete(cId);
                    },
                  },
                });
                return h("label", { cls: "legado-switch-row", style: { padding: "4px 8px", border: "1px solid var(--border)", borderRadius: "8px", gap: "5px", fontSize: "12px" } },
                  chk,
                  h("span", null, ch.name || cId)
                );
              })
            )
          : null;

        const advDetails = h("details", { style: { marginTop: "6px" } },
          h("summary", { cls: "entity-sub", style: { cursor: "pointer", padding: "4px 0" } }, "⚙️ 进阶开局调配（世界书 / 客串角色 / 时间地点 / 骰子 / 额外指令）"),
          h("div", { style: { display: "flex", flexDirection: "column", gap: "8px", marginTop: "6px" } },
            h("div", { cls: "setting-label" }, "📚 额外挂载世界书（可选）"),
            loreListWrap,
            castListWrap ? h("div", { cls: "setting-label", style: { marginTop: "4px" } }, "🎭 客串同台角色卡（可选）") : null,
            castListWrap,
            h("div", { cls: "legado-row-inline" }, timeInp, locInp),
            h("label", { cls: "field-label" }, "额外剧情/基调要求", extraInp),
            h("label", { cls: "legado-switch-row" }, h("span", null, "🎲 开启 TRPG 骰子检定系统"), diceChk)
          )
        );

        const statusEl = h("div", { cls: "entity-sub" }, "切入点：《" + ctx.book_name + "》 · " + chTitle + "（第 " + (chIdx + 1) + " 章，严守零剧透窗口）");

        const goBtn = h("button", {
          cls: "btn-primary",
          type: "button",
          on: {
            click: async () => {
              if (preCacheRunning) return;
              goBtn.disabled = true;
              const personaId = personaSel.value || "";
              const presetId = presetSel.value || "";
              const protagonistName = protagInp.value.trim();
              const playerRole = roleInp.value.trim();
              const customOpening = openingMode === "custom" ? customOpenInp.value.trim() : "";
              const butterflyWish = openingMode === "butterfly" ? wishInp.value.trim() : "";
              const extraNote = extraInp.value.trim();
              const customTime = timeInp.value.trim();
              const customLocation = locInp.value.trim();
              const diceEnabled = Boolean(diceChk.checked);

              try {
                let effectiveStrategy = cacheStrategy;
                if (!isLocal && cacheStrategy === "full") {
                  goBtn.textContent = "⏳ 正在缓存全文…";
                  statusEl.textContent = "正在批量缓存全文，可随时点「跳过等待」先用已缓存章节进入…";
                  const cacheRes = await runPreTransmigrateFullCache();
                  if (!cacheRes.proceed) {
                    goBtn.disabled = false;
                    goBtn.textContent = "🚀 确认调配，进入剧本";
                    statusEl.textContent = "已取消前置缓存，可重新调整策略后开局。";
                    return;
                  }
                  effectiveStrategy = (cacheRes.skipped || preCacheSkipped) ? "all_cached" : "full";
                }
                goBtn.textContent = "正在构建剧本并开局…";
                statusEl.textContent = "正在根据你的二步调配创建世界线并启动剧本…";
                let sid = "";
                if (isLocal && ctx.local_novel_id) {
                  const combinedNote = [butterflyWish, extraNote].filter(Boolean).join("\n");
                  const cr = await apiPost("/api/novel/direct_read_create", {
                    novel_id: ctx.local_novel_id,
                    start_chapter: chIdx + 1,
                    protagonist_name: protagonistName,
                    player_role: playerRole,
                    extra_note: combinedNote,
                    auto_start: false,
                  });
                  const scId = cr.scenario_id || (cr.scenario && cr.scenario.id) || "";
                  if (!scId) throw new Error("剧本创建未返回 scenario_id");
                  const stRes = await apiPost("/api/session/start", {
                    scenario_id: scId,
                    persona_id: personaId || null,
                    preset_id: presetId || null,
                    lorebook_ids: selectedLoreIds.size ? Array.from(selectedLoreIds) : undefined,
                    cast_ids: selectedCastIds.size ? Array.from(selectedCastIds) : undefined,
                    custom_opening: customOpening || null,
                    custom_time: customTime || null,
                    custom_location: customLocation || null,
                    dice_enabled: diceEnabled,
                  });
                  sid = stRes.session_id || "";
                } else {
                  const res = await apiPost("/api/reader/transmigrate", {
                    book_id: ctx.book_id,
                    chapter_index: chIdx,
                    protagonist_name: protagonistName,
                    mode,
                    cache_strategy: effectiveStrategy,
                    persona_id: personaId || null,
                    preset_id: presetId || null,
                    lorebook_ids: selectedLoreIds.size ? Array.from(selectedLoreIds) : undefined,
                    cast_ids: selectedCastIds.size ? Array.from(selectedCastIds) : undefined,
                    player_role: playerRole,
                    butterfly_wish: butterflyWish,
                    custom_opening: customOpening || null,
                    custom_time: customTime || null,
                    custom_location: customLocation || null,
                    extra_note: extraNote,
                    dice_enabled: diceEnabled,
                    auto_start: true,
                  });
                  sid = res.session_id || (res.session && res.session.id) || "";
                }
                closeSheet();
                showToast("✨ 开局成功！正在进入剧本…", 2800);
                if (sid) {
                  try { await apiPost("/api/session/resume", { session_id: sid }); } catch (_) {}
                }
                if (launchTarget === "full") {
                  window.location.href = "/";
                } else if (sid) {
                  window.location.href = "/m?session=" + encodeURIComponent(sid);
                } else {
                  window.location.href = "/m";
                }
              } catch (err) {
                goBtn.disabled = false;
                goBtn.textContent = "🚀 确认调配，进入剧本";
                statusEl.textContent = "穿团开局失败：" + err.message;
                showToast("穿团失败：" + err.message, 3600);
              }
            },
          },
        }, "🚀 确认调配，进入剧本");

        const bodyNodes = [
          h("div", { cls: "entity-item" },
            h("div", { cls: "entity-head" }, h("span", null, "📖 " + ctx.book_name), h("span", { cls: "legado-badge accent" }, "第 " + (chIdx + 1) + " 章")),
            h("div", { cls: "entity-sub" }, "切入章节：" + chTitle)
          ),
        ];
        if (cacheBox) bodyNodes.push(cacheBox);
        bodyNodes.push(
          h("div", { cls: "legado-card-box" },
            h("div", { cls: "set-label" }, "步骤 1 · 穿团方式与开局人设"),
            !isLocal ? modeSeg : null,
            h("label", { cls: "field-label" }, "扮演人设（Persona）", personaSel),
            h("label", { cls: "field-label" }, "主角名（可选，覆盖人设名）", protagInp),
            h("label", { cls: "field-label" }, "穿越身份 / 立场设计（可选）", roleInp)
          ),
          h("div", { cls: "legado-card-box" },
            h("div", { cls: "set-label" }, "步骤 2 · 文风预设与开场白调配"),
            h("label", { cls: "field-label" }, "叙事文风预设（Preset）", presetSel),
            h("div", { cls: "setting-label" }, "开场白模式"),
            openingSeg,
            butterflyWrap,
            customOpenWrap,
            advDetails,
            h("div", { cls: "setting-label", style: { marginTop: "8px" } }, "开局后进入界面"),
            targetSeg
          ),
          statusEl,
          goBtn
        );
        body.append(...bodyNodes);
      })();
  }

  async function openTransmigrateSetupSheet(overrideOpts) {
    const ov = overrideOpts || {};
    const prefCtx = ov.bookContext || (ov.book_id || ov.bookId ? {
      book_id: ov.book_id || ov.bookId,
      local_novel_id: ov.local_novel_id || ov.localNovelId || "",
      book_name: ov.book_name || ov.bookName || "当前书籍",
      origin: ov.origin || "local",
      chapter_index: ov.chapterIndex || 0,
      chapter_title: ov.chapterTitle || "",
      total_chapters: ov.totalChapters || 1,
    } : null);
    const ctx = await resolveCurrentBookContext(prefCtx);
    if (!ctx || !ctx.book_id) {
      showToast("请先打开一本小说再从本章穿团", 2600);
      return;
    }
    const chIdx = ov.chapterIndex !== undefined && ov.chapterIndex !== null && !Number.isNaN(Number(ov.chapterIndex))
      ? Math.max(0, Number(ov.chapterIndex))
      : Math.max(0, Number(ctx.chapter_index || 0));
    const chTitle = String(ov.chapterTitle || ctx.chapter_title || ("第 " + (chIdx + 1) + " 章"));

    openSheet("✨ 从本章一键穿团 · 开局调配", (body) => {
      mountTransmigrateSetupForm(body, ctx, { chIdx, chTitle });
    }, "legado-sheet-wide");
  }

  /* ── 5. AI Reading Hub (Transmigrate / Spoiler-Free Lookup & Ask / Continue) ─ */

  async function openAiHubSheet(initialTab, prefillText) {
    const ctx = await resolveCurrentBookContext();
    if (!ctx || !ctx.book_id) {
      showToast("请先打开一本小说再使用 AI 伴读功能", 2600);
      return;
    }
    let tab = initialTab || "transmigrate"; // "transmigrate" | "lookup" | "continue"
    let l0Entities = [];
    let lookupAnswer = "";
    let lookupSummary = "";
    let vchaps = [];
    let activeVchapContent = null;

    openSheet("✨ AI 伴读 · " + ctx.book_name, (body) => {
      const renderInner = () => {
        clearEl(body);
        const tabs = h("div", { cls: "legado-mode-tabs" },
          ...[
            { id: "transmigrate", label: "🌀 一键穿书" },
            { id: "lookup", label: "🔍 零剧透速查" },
            { id: "continue", label: "✍️ AI 续写" },
          ].map((t) => h("button", {
            cls: "legado-mode-tab" + (tab === t.id ? " active" : ""),
            type: "button",
            on: { click: () => { tab = t.id; renderInner(); } },
          }, t.label))
        );
        body.append(
          h("div", { cls: "legado-row-between" },
            tabs,
            h("span", { cls: "entity-sub" }, "第 " + (ctx.chapter_index + 1) + " 章")
          )
        );

        if (tab === "transmigrate") {
          const transWrap = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
          body.append(transWrap);
          mountTransmigrateSetupForm(transWrap, ctx, {
            chIdx: ctx.chapter_index,
            chTitle: ctx.chapter_title,
          });
          return;
        }

        if (tab === "lookup") {
          const termInp = h("input", { cls: "field-input", type: "text", value: prefillText || "", placeholder: "输入角色名、势力、功法或划词内容…" });
          const qInp = h("input", { cls: "field-input", type: "text", placeholder: "可选：想向 AI 提问什么？（留空则执行零剧透速查）" });
          const chipWrap = h("div", { cls: "legado-chip-wrap" });
          const outWrap = h("div", { cls: "legado-card-box" });

          const renderOut = () => {
            clearEl(outWrap);
            if (!lookupAnswer) {
              outWrap.append(h("div", { cls: "entity-sub" }, "查询严格限定在已读章节（≤ 第 " + (ctx.chapter_index + 1) + " 章），绝不剧透后续剧情。"));
              return;
            }
            const saveLoreBtn = h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: {
                click: async () => {
                  const name = termInp.value.trim() || "阅读设定";
                  saveLoreBtn.disabled = true;
                  try {
                    await apiPost("/api/reader/ai/lore/save", {
                      book_id: ctx.book_id,
                      book_name: ctx.book_name,
                      entry_name: name,
                      summary: lookupSummary || lookupAnswer.slice(0, 800),
                      keys: [name],
                      chapter_index: ctx.chapter_index,
                    });
                    showToast("📖 已存入《" + ctx.book_name + "》世界书词条！");
                  } catch (err) {
                    showToast("存入世界书失败：" + err.message, 3200);
                  } finally {
                    saveLoreBtn.disabled = false;
                  }
                },
              },
            }, "📖 一键存入世界书");
            outWrap.append(
              h("div", { cls: "legado-row-between" }, h("strong", null, "零剧透结果"), saveLoreBtn),
              h("div", { cls: "legado-pre-answer" }, lookupAnswer)
            );
          };

          const runLookup = async (askAi) => {
            const term = termInp.value.trim();
            if (!term) { showToast("请先输入或点选一个词条"); return; }
            lookupAnswer = "正在检索已读章节…";
            renderOut();
            try {
              if (askAi || qInp.value.trim()) {
                const res = await apiPost("/api/reader/ai/ask", {
                  book_id: ctx.book_id,
                  selected_text: term,
                  question: qInp.value.trim() || ("请用零剧透方式介绍一下「" + term + "」截至目前的设定与经历"),
                  current_chapter_index: ctx.chapter_index,
                });
                if (res.answer) {
                  lookupAnswer = res.answer;
                  lookupSummary = res.answer;
                } else {
                  const lkp = res.lookup || {};
                  const snippets = Array.isArray(lkp.mentions) ? lkp.mentions.map((m) => "· 第" + (Number(m.chapter_index || 0) + 1) + "章：" + (m.snippet || "")).join("\n") : "";
                  lookupAnswer = (res.hint ? "【提示】" + res.hint + "\n\n" : "") + (lkp.summary || snippets || "未在已读章节中找到相关片段。");
                  lookupSummary = lookupAnswer;
                }
              } else {
                const res = await apiPost("/api/reader/ai/lookup", {
                  book_id: ctx.book_id,
                  entity_name: term,
                  current_chapter_index: ctx.chapter_index,
                  use_llm: false,
                });
                const mentions = Array.isArray(res.mentions) ? res.mentions : [];
                const lines = [];
                if (res.summary) lines.push(res.summary);
                if (mentions.length) {
                  lines.push("已读章节出现 " + mentions.length + " 处：");
                  mentions.slice(0, 8).forEach((m) => {
                    lines.push("· 第 " + (Number(m.chapter_index || 0) + 1) + " 章：" + (m.snippet || m.text || ""));
                  });
                }
                lookupAnswer = lines.join("\n") || "在已读章节中暂未找到「" + term + "」的记录。";
                lookupSummary = lookupAnswer;
              }
              renderOut();
            } catch (err) {
              lookupAnswer = "查询失败：" + err.message;
              renderOut();
            }
          };

          const drawEntities = () => {
            clearEl(chipWrap);
            if (!l0Entities.length) {
              chipWrap.append(h("span", { cls: "entity-sub" }, "点击「扫描已读人物」可零耗 Token 提取截至本章的高频人名/专名"));
              return;
            }
            l0Entities.slice(0, 24).forEach((ent) => {
              const name = typeof ent === "string" ? ent : (ent.name || ent.entity || "");
              if (!name) return;
              const cnt = typeof ent === "object" && ent.count ? (" (" + ent.count + ")") : "";
              chipWrap.append(h("button", {
                cls: "legado-cat-pill",
                type: "button",
                on: { click: () => { termInp.value = name; runLookup(false); } },
              }, name + cnt));
            });
          };

          const scanBtn = h("button", {
            cls: "legado-btn-sm",
            type: "button",
            on: {
              click: async () => {
                scanBtn.disabled = true;
                try {
                  const res = await apiGet("/api/reader/ai/entities_l0?book_id=" + encodeURIComponent(ctx.book_id) + "&up_to_index=" + encodeURIComponent(String(ctx.chapter_index)));
                  l0Entities = Array.isArray(res.entities) ? res.entities : [];
                  drawEntities();
                  showToast("提取到 " + l0Entities.length + " 个已读词条（0 Token）");
                } catch (err) {
                  showToast("提取失败：" + err.message, 3000);
                } finally {
                  scanBtn.disabled = false;
                }
              },
            },
          }, "📇 扫描已读人物 (0 Token)");

          body.append(
            h("div", { cls: "legado-card-box" },
              termInp,
              qInp,
              h("div", { cls: "legado-row-inline" },
                h("button", { cls: "legado-btn-sm primary", type: "button", on: { click: () => runLookup(false) } }, "🔍 本地速查 (0 Token)"),
                h("button", { cls: "legado-btn-sm ok", type: "button", on: { click: () => runLookup(true) } }, "💬 问 AI 伴读"),
                scanBtn
              ),
              chipWrap
            ),
            outWrap
          );
          drawEntities();
          renderOut();
          return;
        }

        if (tab === "continue") {
          const titleInp = h("input", { cls: "field-input", type: "text", placeholder: "虚拟续写章标题（留空自动命名）" });
          const dirInp = h("textarea", { cls: "legado-textarea", placeholder: "输入你希望的后续剧情走向（例如：主角在拍卖会上截胡神秘残图，触发隐藏支线…）" });
          const listWrap = h("div", { cls: "legado-source-list" });
          const viewerWrap = h("div", { cls: "legado-card-box" });

          const renderViewer = () => {
            clearEl(viewerWrap);
            if (!activeVchapContent) {
              viewerWrap.style.display = "none";
              return;
            }
            viewerWrap.style.display = "";
            viewerWrap.append(
              h("div", { cls: "legado-row-between" },
                h("strong", null, activeVchapContent.title || "AI 续写章"),
                h("button", { cls: "legado-btn-sm", type: "button", on: { click: () => { activeVchapContent = null; renderViewer(); } } }, "收起")
              ),
              h("div", { cls: "legado-vchap-body" }, activeVchapContent.content || "")
            );
          };

          const loadVchaps = async () => {
            clearEl(listWrap);
            try {
              const res = await apiGet("/api/reader/ai/virtual_chapters?book_id=" + encodeURIComponent(ctx.book_id));
              vchaps = Array.isArray(res.chapters) ? res.chapters : [];
              if (!vchaps.length) {
                listWrap.append(h("div", { cls: "entity-sub" }, "暂无 AI 续写虚拟章，在上方输入剧情走向即可贴合原著文风续写。"));
                return;
              }
              vchaps.forEach((vc) => {
                const vid = vc.vchap_id || vc.id || "";
                listWrap.append(h("div", { cls: "legado-source-row" },
                  h("div", { cls: "legado-source-head" },
                    h("span", { cls: "legado-source-name" }, vc.title || "虚拟续写章"),
                    h("div", { cls: "legado-row-inline" },
                      h("button", {
                        cls: "legado-btn-sm primary",
                        type: "button",
                        on: {
                          click: async () => {
                            try {
                              const r = await apiGet("/api/reader/ai/virtual_chapter?vchap_id=" + encodeURIComponent(vid));
                              activeVchapContent = r.chapter || vc;
                              renderViewer();
                            } catch (err) {
                              showToast("读取失败：" + err.message, 3000);
                            }
                          },
                        },
                      }, "阅读"),
                      h("button", {
                        cls: "legado-btn-sm danger",
                        type: "button",
                        on: {
                          click: async () => {
                            try {
                              await apiPost("/api/reader/ai/virtual_chapter/delete", { vchap_id: vid });
                              if (activeVchapContent && (activeVchapContent.vchap_id === vid || activeVchapContent.id === vid)) {
                                activeVchapContent = null;
                                renderViewer();
                              }
                              loadVchaps();
                              showToast("已删除虚拟章节");
                            } catch (err) {
                              showToast("删除失败：" + err.message, 3000);
                            }
                          },
                        },
                      }, "删除")
                    )
                  ),
                  vc.direction ? h("div", { cls: "legado-source-url" }, "走向：" + vc.direction) : null
                ));
              });
            } catch (err) {
              listWrap.append(h("div", { cls: "entity-sub" }, "加载虚拟章失败：" + err.message));
            }
          };

          const genBtn = h("button", {
            cls: "btn-primary",
            type: "button",
            on: {
              click: async () => {
                genBtn.disabled = true;
                genBtn.textContent = "AI 正在仿照原著文风续写…";
                try {
                  const res = await apiPost("/api/reader/continue/generate", {
                    book_id: ctx.book_id,
                    after_chapter_index: ctx.chapter_index,
                    title: titleInp.value.trim(),
                    direction: dirInp.value.trim(),
                  });
                  showToast("✍️ 续写虚拟章已生成！");
                  if (res.virtual_chapter) {
                    activeVchapContent = res.virtual_chapter;
                    renderViewer();
                  }
                  loadVchaps();
                } catch (err) {
                  showToast("续写失败：" + err.message, 3600);
                } finally {
                  genBtn.disabled = false;
                  genBtn.textContent = "✍️ 生成 AI 续写虚拟章";
                }
              },
            },
          }, "✍️ 生成 AI 续写虚拟章");

          body.append(
            h("div", { cls: "legado-card-box" },
              titleInp,
              dirInp,
              genBtn
            ),
            viewerWrap,
            listWrap
          );
          renderViewer();
          loadVchaps();
        }
      };

      renderInner();
    }, "legado-sheet-wide");
  }

  /* ── 6. Unified Reader Toolbox (Purify / TXT TOC / WebDAV / TTS / Stats) ─── */

  function openToolboxSheet(initialTab) {
    let tab = initialTab || "purify"; // "purify" | "toc" | "webdav" | "tts" | "stats"

    openSheet("🧰 阅读工具箱", (body) => {
      const renderTab = () => {
        clearEl(body);
        const tabRow = h("div", { cls: "legado-mode-tabs toolbox-mode-tabs" },
          ...[
            { id: "purify", label: "🧹 净化" },
            { id: "toc", label: "📑 TXT目录" },
            { id: "webdav", label: "☁️ WebDAV" },
            { id: "tts", label: "🎙️ 听书引擎" },
            { id: "stats", label: "📊 统计" },
          ].map((t) => h("button", {
            cls: "legado-mode-tab" + (tab === t.id ? " active" : ""),
            type: "button",
            data: { toolsTab: t.id },
            on: { click: () => { tab = t.id; renderTab(); } },
          }, t.label))
        );
        body.append(tabRow);

        const content = h("div", { cls: "legado-card-box", style: { background: "transparent", border: "none", padding: "0" } });
        body.append(content);

        if (tab === "purify") renderPurifyTab(content);
        else if (tab === "toc") renderTxtTocTab(content);
        else if (tab === "webdav") renderWebDavTab(content);
        else if (tab === "tts") renderTtsEngineTab(content);
        else if (tab === "stats") renderStatsTab(content);
      };

      const renderPurifyTab = async (wrap) => {
        const nameInp = h("input", { cls: "field-input", type: "text", placeholder: "规则名称（如：去求月票广告）" });
        const patInp = h("input", { cls: "field-input", type: "text", placeholder: "匹配文本或正则表达式" });
        const repInp = h("input", { cls: "field-input", type: "text", placeholder: "替换为（留空即删除）" });
        const scopeInp = h("input", { cls: "field-input", type: "text", placeholder: "作用书名/书源（留空全局生效）" });
        const regexChk = h("input", { type: "checkbox", checked: true });
        const listEl = h("div", { cls: "legado-source-list" });
        const importArea = h("textarea", { cls: "legado-textarea", placeholder: "粘贴 Legado 净化规则 JSON（支持单个对象或数组）…" });
        const prevInput = h("textarea", { cls: "legado-textarea", placeholder: "输入测试正文片段，点击下方「预览净化效果」…" });
        const prevOut = h("div", { cls: "legado-pre-answer", style: { display: "none" } });

        const loadRules = async () => {
          clearEl(listEl);
          try {
            const res = await apiGet("/api/reader/replace_rules");
            const rules = Array.isArray(res.rules) ? res.rules : [];
            if (!rules.length) {
              listEl.append(h("div", { cls: "entity-sub" }, "暂无净化替换规则，可在上方新增或导入 Legado 净化规则 JSON。"));
              return;
            }
            rules.forEach((r) => {
              const rid = String(r.rule_id || r.id || "");
              const enabled = Boolean(r.enabled);
              listEl.append(h("div", { cls: "legado-source-row" + (enabled ? "" : " disabled") },
                h("div", { cls: "legado-source-head" },
                  h("span", { cls: "legado-source-name" }, r.name || "未命名规则"),
                  h("span", { cls: "legado-badge " + (r.is_regex ? "accent" : "green") }, r.is_regex ? "正则" : "纯文本")
                ),
                h("div", { cls: "legado-source-url" }, "匹配：" + (r.pattern || "") + "  →  " + (r.replacement || "（删除）")),
                r.scope ? h("div", { cls: "legado-source-note" }, "范围：" + r.scope) : null,
                h("div", { cls: "legado-row-inline" },
                  h("button", {
                    cls: "legado-btn-sm " + (enabled ? "ok" : ""),
                    type: "button",
                    on: {
                      click: async () => {
                        try {
                          await apiPost("/api/reader/replace_rules/upsert", { ...r, enabled: !enabled });
                          loadRules();
                          showToast(!enabled ? "已启用净化规则" : "已禁用净化规则");
                        } catch (err) {
                          showToast("更新失败：" + err.message, 3000);
                        }
                      },
                    },
                  }, enabled ? "✓ 已启用" : "○ 已禁用"),
                  h("button", {
                    cls: "legado-btn-sm danger",
                    type: "button",
                    on: {
                      click: async () => {
                        try {
                          await apiPost("/api/reader/replace_rules/delete", { rule_id: rid });
                          loadRules();
                          showToast("已删除规则");
                        } catch (err) {
                          showToast("删除失败：" + err.message, 3000);
                        }
                      },
                    },
                  }, "删除")
                )
              ));
            });
          } catch (err) {
            listEl.append(h("div", { cls: "entity-sub" }, "加载净化规则失败：" + err.message));
          }
        };

        wrap.append(
          h("div", { cls: "legado-card-box" },
            h("div", { cls: "legado-row-between" },
              h("strong", null, "新增净化规则（阅读正文自动生效）"),
              h("a", { cls: "legado-btn-sm", href: "/api/reader/replace_rules/export", download: "legado_replace_rules.json" }, "📤 导出")
            ),
            nameInp,
            patInp,
            repInp,
            scopeInp,
            h("label", { cls: "legado-switch-row" }, h("span", null, "启用正则表达式（自动 ReDoS 防护）"), regexChk),
            h("button", {
              cls: "btn-primary",
              type: "button",
              on: {
                click: async () => {
                  if (!patInp.value.trim()) { showToast("请填写匹配规则"); return; }
                  try {
                    await apiPost("/api/reader/replace_rules/upsert", {
                      name: nameInp.value.trim() || patInp.value.trim().slice(0, 20),
                      pattern: patInp.value.trim(),
                      replacement: repInp.value,
                      is_regex: regexChk.checked,
                      scope: scopeInp.value.trim(),
                      enabled: true,
                    });
                    nameInp.value = "";
                    patInp.value = "";
                    repInp.value = "";
                    scopeInp.value = "";
                    showToast("净化规则已保存");
                    loadRules();
                  } catch (err) {
                    showToast("保存失败：" + err.message, 3200);
                  }
                },
              },
            }, "+ 保存规则")
          ),
          h("div", { cls: "legado-card-box" },
            h("strong", null, "批量导入 Legado 净化规则 JSON"),
            importArea,
            h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: {
                click: async () => {
                  if (!importArea.value.trim()) { showToast("请先粘贴净化规则 JSON"); return; }
                  try {
                    const res = await apiPost("/api/reader/replace_rules/import", { raw_text: importArea.value.trim() });
                    const r = res.result || {};
                    importArea.value = "";
                    showToast("导入完成：新增/更新 " + (r.imported || 0) + " 条 · 跳过 " + (r.skipped || 0) + " 条");
                    loadRules();
                  } catch (err) {
                    showToast("导入失败：" + err.message, 3200);
                  }
                },
              },
            }, "📥 导入 JSON")
          ),
          h("div", { cls: "legado-card-box" },
            h("strong", null, "实时净化预览"),
            prevInput,
            h("button", {
              cls: "legado-btn-sm",
              type: "button",
              on: {
                click: async () => {
                  if (!prevInput.value) { showToast("请先输入测试文本"); return; }
                  try {
                    const res = await apiPost("/api/reader/purify_preview", { text: prevInput.value });
                    const r = res.result;
                    const txt = (r && typeof r === "object") ? String(r.text || "") : String(r || "");
                    const applied = (r && typeof r === "object" && Array.isArray(r.applied_rules) && r.applied_rules.length)
                      ? ("【命中规则：" + r.applied_rules.join("、") + "】\n\n") : "";
                    prevOut.textContent = applied + txt;
                    prevOut.style.display = "";
                  } catch (err) {
                    showToast("预览失败：" + err.message, 3000);
                  }
                },
              },
            }, "🔍 预览净化效果"),
            prevOut
          ),
          listEl
        );
        loadRules();
      };

      const renderTxtTocTab = async (wrap) => {
        const bookSel = h("select", { cls: "field-input" });
        const ruleSel = h("select", { cls: "field-input" });
        const importArea = h("textarea", { cls: "legado-textarea", placeholder: '粘贴 Legado TXT 目录规则 JSON（如 [{"name":"第X章","rule":"^第[0-9一二三四五六七八九十百千万]+章.*"}]）…' });
        const listEl = h("div", { cls: "legado-source-list" });

        const loadAll = async () => {
          clearEl(bookSel);
          clearEl(ruleSel);
          clearEl(listEl);
          try {
            const [sRes, rRes] = await Promise.all([
              apiGet("/api/reader/shelf"),
              apiGet("/api/reader/txt_toc_rules"),
            ]);
            const locals = (Array.isArray(sRes.books) ? sRes.books : []).filter((b) => b.origin === "local");
            if (!locals.length) {
              bookSel.append(h("option", { value: "" }, "（暂无已同步的本地小说）"));
            } else {
              locals.forEach((b) => bookSel.append(h("option", { value: b.book_id }, b.name + "（" + (b.total_chapters || 0) + " 章）")));
            }
            const rules = Array.isArray(rRes.rules) ? rRes.rules : [];
            rules.forEach((r) => {
              const rid = String(r.rule_id || r.id || "");
              ruleSel.append(h("option", { value: rid }, r.name || rid));
              listEl.append(h("div", { cls: "legado-source-row" },
                h("div", { cls: "legado-source-head" },
                  h("span", { cls: "legado-source-name" }, r.name || "未命名规则"),
                  h("button", {
                    cls: "legado-btn-sm danger",
                    type: "button",
                    on: {
                      click: async () => {
                        try {
                          await apiPost("/api/reader/txt_toc_rules/delete", { rule_id: rid });
                          showToast("已删除目录规则");
                          loadAll();
                        } catch (err) {
                          showToast("删除失败：" + err.message, 3000);
                        }
                      },
                    },
                  }, "删除")
                ),
                h("div", { cls: "legado-source-url" }, r.rule || ""),
                r.example ? h("div", { cls: "legado-source-note" }, "示例：" + r.example) : null
              ));
            });
          } catch (err) {
            listEl.append(h("div", { cls: "entity-sub" }, "加载失败：" + err.message));
          }
        };

        const resplitBtn = h("button", {
          cls: "btn-primary",
          type: "button",
          on: {
            click: async () => {
              if (!bookSel.value || !ruleSel.value) { showToast("请选择本地小说和目录规则"); return; }
              resplitBtn.disabled = true;
              try {
                const res = await apiPost("/api/reader/txt_toc_rules/resplit", {
                  book_id: bookSel.value,
                  rule_id: ruleSel.value,
                });
                const st = res.stats || {};
                showToast("重切完成：共切出 " + (st.total_chapters || st.chapters || 0) + " 章！", 3200);
                loadAll();
              } catch (err) {
                showToast("重切失败：" + err.message, 3200);
              } finally {
                resplitBtn.disabled = false;
              }
            },
          },
        }, "✂️ 按所选规则重切本地书目录");

        wrap.append(
          h("div", { cls: "legado-card-box" },
            h("strong", null, "本地小说重切章节目录"),
            h("label", { cls: "field-label" }, "选择本地书籍", bookSel),
            h("label", { cls: "field-label" }, "选择目录正则规则", ruleSel),
            resplitBtn
          ),
          h("div", { cls: "legado-card-box" },
            h("strong", null, "导入自定义 TXT 目录规则"),
            importArea,
            h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: {
                click: async () => {
                  if (!importArea.value.trim()) { showToast("请先粘贴规则 JSON"); return; }
                  try {
                    const res = await apiPost("/api/reader/txt_toc_rules/import", { raw_text: importArea.value.trim() });
                    importArea.value = "";
                    showToast("已导入 " + ((res.result && res.result.imported) || 0) + " 条目录规则");
                    loadAll();
                  } catch (err) {
                    showToast("导入失败：" + err.message, 3200);
                  }
                },
              },
            }, "📥 导入规则")
          ),
          listEl
        );
        loadAll();
      };

      const renderWebDavTab = async (wrap) => {
        const urlInp = h("input", { cls: "field-input", type: "url", placeholder: "https://dav.jianguoyun.com/dav/" });
        const userInp = h("input", { cls: "field-input", type: "text", placeholder: "WebDAV 账号 / 邮箱" });
        const passInp = h("input", { cls: "field-input", type: "password", placeholder: "应用专用密码（留空不覆盖已有密码）" });
        const dirInp = h("input", { cls: "field-input", type: "text", placeholder: "远程目录（默认 AGY-Tavern）" });
        const enChk = h("input", { type: "checkbox" });
        const httpChk = h("input", { type: "checkbox" });
        const statusEl = h("div", { cls: "entity-sub" }, "正在读取 WebDAV 配置…");

        const loadCfg = async () => {
          try {
            const res = await apiGet("/api/reader/sync/config");
            const c = res.config || {};
            urlInp.value = c.url || "";
            userInp.value = c.username || "";
            dirInp.value = c.remote_dir || "AGY-Tavern";
            enChk.checked = Boolean(c.enabled);
            httpChk.checked = Boolean(c.allow_http);
            passInp.placeholder = c.has_password ? "已保存密码（留空保持不变）" : "输入 WebDAV 应用密码";
            const lastAt = c.last_sync_at ? new Date(Number(c.last_sync_at)).toLocaleString() : "尚未同步";
            statusEl.textContent = "上次同步：" + lastAt + (c.last_error ? (" · 上次错误：" + c.last_error) : "");
          } catch (err) {
            statusEl.textContent = "加载配置失败：" + err.message;
          }
        };

        const saveBtn = h("button", {
          cls: "btn-primary",
          type: "button",
          on: {
            click: async () => {
              saveBtn.disabled = true;
              try {
                const payload = {
                  url: urlInp.value.trim(),
                  username: userInp.value.trim(),
                  remote_dir: dirInp.value.trim() || "AGY-Tavern",
                  enabled: enChk.checked,
                  allow_http: httpChk.checked,
                };
                if (passInp.value) payload.password = passInp.value;
                await apiPost("/api/reader/sync/config", payload);
                passInp.value = "";
                showToast("WebDAV 配置已保存");
                loadCfg();
              } catch (err) {
                showToast("保存失败：" + err.message, 3200);
              } finally {
                saveBtn.disabled = false;
              }
            },
          },
        }, "💾 保存配置");

        const testBtn = h("button", {
          cls: "legado-btn-sm",
          type: "button",
          on: {
            click: async () => {
              testBtn.disabled = true;
              try {
                const res = await apiPost("/api/reader/sync/test", {});
                showToast("✅ WebDAV 连接测试成功！", 2800);
                statusEl.textContent = "连接测试通过：" + JSON.stringify(res.result || {});
              } catch (err) {
                showToast("连接测试失败：" + err.message, 3400);
                statusEl.textContent = "连接失败：" + err.message;
              } finally {
                testBtn.disabled = false;
              }
            },
          },
        }, "🔌 测试连接");

        const syncBtn = h("button", {
          cls: "legado-btn-sm primary",
          type: "button",
          on: {
            click: async () => {
              syncBtn.disabled = true;
              syncBtn.textContent = "同步中…";
              try {
                const res = await apiPost("/api/reader/sync/run", {});
                showToast("☁️ WebDAV 双向同步完成！", 3000);
                statusEl.textContent = "同步完成：" + JSON.stringify(res.summary || res.stats || { ok: true });
                if (window.ReaderLegado) {
                  window.ReaderLegado.refreshSources().catch(() => {});
                  window.ReaderLegado.refreshShelfBooks().catch(() => {});
                }
              } catch (err) {
                showToast("同步失败：" + err.message, 3400);
                statusEl.textContent = "同步失败：" + err.message;
              } finally {
                syncBtn.disabled = false;
                syncBtn.textContent = "☁️ 立即同步";
              }
            },
          },
        }, "☁️ 立即同步");

        wrap.append(
          h("div", { cls: "legado-card-box" },
            h("strong", null, "WebDAV 多端云同步（书架 / 进度 / 书签 / 书源 / 净化规则）"),
            h("label", { cls: "field-label" }, "服务器地址", urlInp),
            h("label", { cls: "field-label" }, "用户名", userInp),
            h("label", { cls: "field-label" }, "密码", passInp),
            h("label", { cls: "field-label" }, "远程目录", dirInp),
            h("label", { cls: "legado-switch-row" }, h("span", null, "启用 WebDAV 同步"), enChk),
            h("label", { cls: "legado-switch-row" }, h("span", null, "允许局域网 HTTP（默认强制 HTTPS）"), httpChk),
            statusEl,
            h("div", { cls: "legado-row-inline" }, saveBtn, testBtn, syncBtn)
          )
        );
        loadCfg();
      };

      const renderTtsEngineTab = async (wrap) => {
        const edgeBox = h("div", { cls: "legado-card-box" });
        const listEl = h("div", { cls: "legado-source-list" });
        const nameInp = h("input", { cls: "field-input", type: "text", placeholder: "配置名称（如：自建 MultiTTS / OpenAI TTS）" });
        const kindSel = h("select", { cls: "field-input" },
          h("option", { value: "legado_http" }, "Legado HttpTTS 模板 URL"),
          h("option", { value: "openai_speech" }, "OpenAI /audio/speech 兼容接口")
        );
        const urlInp = h("input", { cls: "field-input", type: "url", placeholder: "URL（模板支持 {{speakText}} 与 {{speakSpeed}}）" });
        const keyInp = h("input", { cls: "field-input", type: "password", placeholder: "可选 API Key（仅本机回环保存）" });

        const loadTts = async () => {
          clearEl(edgeBox);
          clearEl(listEl);
          try {
            const res = await apiGet("/api/reader/tts/voices");
            const openFlag = Boolean(res.circuit_open);
            const rem = Math.round(Number(res.cooldown_remaining_sec || 0));
            const voicesCnt = Array.isArray(res.edge_voices) ? res.edge_voices.length : 0;
            edgeBox.append(
              h("div", { cls: "legado-row-between" },
                h("strong", null, "✨ 内置 Edge-TTS 引擎"),
                h("span", { cls: "legado-badge " + (openFlag ? "yellow" : "green") }, openFlag ? ("熔断冷却 " + rem + "s") : ("正常 · " + voicesCnt + " 音色"))
              ),
              h("div", { cls: "entity-sub" }, openFlag ? "Edge-TTS 刚触发限流保护，已自动降级备用引擎，可点击下方手动重置熔断器。" : "当前处于高可用就绪状态，支持本地书与在线书源双轨朗读。"),
              h("div", { cls: "legado-row-inline" },
                h("button", {
                  cls: "legado-btn-sm primary",
                  type: "button",
                  on: {
                    click: async () => {
                      try {
                        await apiPost("/api/reader/tts/reset_circuit", {});
                        showToast("已重置 Edge-TTS 熔断状态");
                        loadTts();
                      } catch (err) {
                        showToast("重置失败：" + err.message, 3000);
                      }
                    },
                  },
                }, "↻ 重置熔断状态")
              )
            );
            const cfgs = Array.isArray(res.http_configs) ? res.http_configs : [];
            if (!cfgs.length) {
              listEl.append(h("div", { cls: "entity-sub" }, "尚未配置自定义 HttpTTS 语音接口（可留空直接使用内置 Edge-TTS / 系统朗读）。"));
            } else {
              cfgs.forEach((c) => {
                const cid = String(c.id || c.config_id || "");
                listEl.append(h("div", { cls: "legado-source-row" },
                  h("div", { cls: "legado-source-head" },
                    h("span", { cls: "legado-source-name" }, c.name || cid),
                    h("button", {
                      cls: "legado-btn-sm danger",
                      type: "button",
                      on: {
                        click: async () => {
                          try {
                            await apiPost("/api/reader/tts/http_config", { action: "delete", id: cid });
                            showToast("已删除 HttpTTS 配置");
                            loadTts();
                          } catch (err) {
                            showToast("删除失败：" + err.message, 3000);
                          }
                        },
                      },
                    }, "删除")
                  ),
                  h("div", { cls: "legado-source-url" }, "[" + (c.kind || "legado_http") + "] " + (c.url || ""))
                ));
              });
            }
          } catch (err) {
            edgeBox.append(h("div", { cls: "entity-sub" }, "读取听书状态失败：" + err.message));
          }
        };

        wrap.append(
          edgeBox,
          h("div", { cls: "legado-card-box" },
            h("strong", null, "新增自定义 HttpTTS 接口"),
            nameInp,
            kindSel,
            urlInp,
            keyInp,
            h("button", {
              cls: "btn-primary",
              type: "button",
              on: {
                click: async () => {
                  if (!urlInp.value.trim()) { showToast("请填写 HttpTTS URL"); return; }
                  try {
                    await apiPost("/api/reader/tts/http_config", {
                      action: "save",
                      config: {
                        name: nameInp.value.trim() || "自定义 HttpTTS",
                        kind: kindSel.value,
                        url: urlInp.value.trim(),
                        api_key: keyInp.value.trim(),
                      },
                    });
                    nameInp.value = "";
                    urlInp.value = "";
                    keyInp.value = "";
                    showToast("HttpTTS 配置已保存");
                    loadTts();
                  } catch (err) {
                    showToast("保存失败：" + err.message, 3200);
                  }
                },
              },
            }, "+ 保存 HttpTTS")
          ),
          listEl
        );
        loadTts();
      };

      const renderStatsTab = async (wrap) => {
        wrap.append(h("div", { cls: "entity-sub" }, "正在加载近 30 天阅读统计…"));
        try {
          const res = await apiGet("/api/reader/stats?days=30");
          clearEl(wrap);
          const sum = res.summary || {};
          const mins = Math.round(Number(sum.total_seconds || 0) / 60);
          const chars = Number(sum.total_chars || 0);
          const charsStr = chars >= 10000 ? ((chars / 10000).toFixed(1) + " 万") : String(chars);
          const chaps = Number(sum.total_chapters || 0);
          const daily = Array.isArray(res.daily) ? res.daily : [];

          const kpis = h("div", { cls: "stats-kpi-grid" },
            h("div", { cls: "stats-kpi-card" }, h("div", { cls: "stats-kpi-val" }, mins + " 分"), h("div", { cls: "stats-kpi-label" }, "累计阅读时长")),
            h("div", { cls: "stats-kpi-card" }, h("div", { cls: "stats-kpi-val" }, charsStr), h("div", { cls: "stats-kpi-label" }, "阅读字数")),
            h("div", { cls: "stats-kpi-card" }, h("div", { cls: "stats-kpi-val" }, String(chaps)), h("div", { cls: "stats-kpi-label" }, "读完章节"))
          );

          const bars = h("div", { cls: "stats-bars" });
          if (!daily.length) {
            bars.append(h("div", { cls: "entity-sub", style: { margin: "auto" } }, "近 30 天暂无阅读记录，开始看书后会自动统计。"));
          } else {
            const maxSec = Math.max(60, ...daily.map((d) => Number(d.read_seconds || 0)));
            daily.slice(-14).forEach((d) => {
              const s = Number(d.read_seconds || 0);
              const pct = Math.max(6, Math.round((s / maxSec) * 100));
              const dayLabel = String(d.stat_date || "").slice(5);
              bars.append(h("div", { cls: "stats-bar-col", title: d.stat_date + "：" + Math.round(s / 60) + " 分钟 / " + (d.chapters_finished || 0) + " 章" },
                h("div", { cls: "stats-bar-fill", style: { height: pct + "%" } }),
                h("span", { cls: "stats-bar-day" }, dayLabel)
              ));
            });
          }

          wrap.append(
            kpis,
            h("div", { cls: "entity-sub" }, "近 14 天每日阅读时长趋势："),
            bars
          );
        } catch (err) {
          clearEl(wrap);
          wrap.append(h("div", { cls: "entity-sub" }, "加载统计失败：" + err.message));
        }
      };

      renderTab();
    }, "legado-sheet-wide");
  }

  /* ── 7. Floating Text Selection Toolbar (Zero-Spoiler Lookup / Bookmark / Lore) ─ */

  let selTimer = null;
  let selOpenedScrollY = 0;
  let lastNativeSuppressState = null;

  function isTextEditingElement(el) {
    if (!el || el.nodeType !== 1) return false;
    const tag = String(el.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(el.isContentEditable);
  }

  function isNovelSelectionContext() {
    const rv = $("readerView");
    const dock = $("theaterDock");
    const backdrop = $("sheetBackdrop");
    if (!rv || rv.classList.contains("hidden")) return false;
    if (dock && !dock.classList.contains("hidden")) return false;
    if (backdrop && !backdrop.classList.contains("hidden")) return false;
    if (isTextEditingElement(document.activeElement)) return false;
    return true;
  }

  function syncNativeSelectionMenuSuppression(forceOff = false) {
    const next = forceOff ? false : isNovelSelectionContext();
    if (next === lastNativeSuppressState) return;
    lastNativeSuppressState = next;
    try {
      const b = window.AgyAndroid;
      if (b && typeof b.setSuppressNativeSelectionMenu === "function") {
        b.setSuppressNativeSelectionMenu(Boolean(next));
      }
    } catch (_) {}
  }

  async function copyTextSafe(text) {
    const value = String(text || "");
    if (!value) return false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_) {}
    try {
      const ta = document.createElement("textarea");
      ta.value = value;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "0";
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, value.length);
      const ok = document.execCommand("copy");
      ta.remove();
      return Boolean(ok);
    } catch (_) {
      return false;
    }
  }

  function clearSelectionSafe() {
    try {
      const sel = window.getSelection && window.getSelection();
      if (sel) sel.removeAllRanges();
    } catch (_) {}
  }

  function hideSelectionBar() {
    const bar = $("readerSelBar");
    if (bar) bar.classList.add("hidden");
  }

  function isSelectionInsideArticle(sel, art) {
    if (!sel || !art) return false;
    try {
      if (sel.rangeCount > 0) {
        const range = sel.getRangeAt(0);
        if (range && typeof range.intersectsNode === "function" && range.intersectsNode(art)) {
          return true;
        }
      }
    } catch (_) {}
    return Boolean(
      (sel.anchorNode && art.contains(sel.anchorNode)) ||
      (sel.focusNode && art.contains(sel.focusNode))
    );
  }

  function updateSelectionBar() {
    syncNativeSelectionMenuSuppression();
    const bar = $("readerSelBar");
    const rv = $("readerView");
    const art = $("readerArticle");
    const dock = $("theaterDock");
    if (!bar || !rv || !art || rv.classList.contains("hidden")) { hideSelectionBar(); return; }
    if (dock && !dock.classList.contains("hidden")) { hideSelectionBar(); return; }
    const sel = window.getSelection ? window.getSelection() : null;
    const text = sel ? String(sel.toString() || "").trim() : "";
    if (!text || text.length > 1200) { hideSelectionBar(); return; }
    if (!isSelectionInsideArticle(sel, art)) { hideSelectionBar(); return; }

    selOpenedScrollY = window.scrollY || 0;
    const shortText = text.slice(0, 160);
    clearEl(bar);
    [
      {
        label: "📋 复制",
        fn: async () => {
          const ok = await copyTextSafe(text);
          hideSelectionBar();
          clearSelectionSafe();
          showToast(ok ? "📋 已复制选中文本" : "复制失败，请重试");
        },
      },
      {
        label: "🔍 速查",
        fn: () => { hideSelectionBar(); openAiHubSheet("lookup", shortText); },
      },
      {
        label: "💬 问AI",
        fn: () => { hideSelectionBar(); openAiHubSheet("lookup", shortText); },
      },
      {
        label: "🔖 书签",
        fn: () => { hideSelectionBar(); openBookmarksSheet(null, shortText); },
      },
      {
        label: "🧹 净化此句",
        fn: async () => {
          hideSelectionBar();
          const ctx = await resolveCurrentBookContext();
          const scope = (ctx && (ctx.book_name || ctx.origin_name)) || "";
          try {
            await apiPost("/api/reader/replace_rules/upsert", {
              name: "划词净化：" + shortText.slice(0, 14),
              pattern: shortText,
              replacement: "",
              is_regex: false,
              scope,
              scope_content: true,
              enabled: true,
            });
            // Immediately strip matched substring from visible DOM paragraphs for instant feedback
            const paras = art.querySelectorAll(".novel-para");
            paras.forEach((p) => {
              if (p.textContent && p.textContent.includes(shortText)) {
                const next = p.textContent.split(shortText).join("").trim();
                if (!next) p.remove();
                else p.textContent = next;
              }
            });
            showToast("🧹 已加入净化规则并当场隐藏" + (scope ? ("（仅作用于《" + scope + "》）") : ""));
          } catch (err) {
            showToast("创建净化规则失败：" + err.message, 3000);
          }
        },
      },
      {
        label: "📖 存世界书",
        fn: async () => {
          hideSelectionBar();
          const ctx = await resolveCurrentBookContext();
          if (!ctx || !ctx.book_id) { showToast("无法定位当前书籍"); return; }
          try {
            await apiPost("/api/reader/ai/lore/save", {
              book_id: ctx.book_id,
              book_name: ctx.book_name,
              entry_name: shortText.slice(0, 24),
              summary: text,
              keys: [shortText.slice(0, 24)],
              chapter_index: ctx.chapter_index,
            });
            showToast("📖 已存入世界书词条！");
          } catch (err) {
            showToast("存入失败：" + err.message, 3000);
          }
        },
      },
    ].forEach((btn) => {
      bar.append(h("button", {
        cls: "reader-sel-btn",
        type: "button",
        on: {
          mousedown: (e) => { e.preventDefault(); e.stopPropagation(); },
          touchstart: (e) => { e.stopPropagation(); },
          click: (e) => { e.stopPropagation(); btn.fn(); },
        },
      }, btn.label));
    });
    bar.classList.remove("hidden");
  }

  /* ── 7.5 Extra Reading Prefs (Infinite Scroll / Tap-Next / AMOLED / Typography) ─ */

  const EXTRA_PREFS_KEY = "agy_reader_extra_prefs_v1";
  const DEFAULT_EXTRA_PREFS = {
    infiniteScroll: true,
    tapAllNext: false,
    amoledBlack: false,
    letterSpacing: 0,
    paraGap: 14,
    customFontUrl: "",
  };

  function getExtraPrefs() {
    try {
      const raw = JSON.parse(localStorage.getItem(EXTRA_PREFS_KEY) || "null");
      return Object.assign({}, DEFAULT_EXTRA_PREFS, raw && typeof raw === "object" ? raw : {});
    } catch (_) {
      return Object.assign({}, DEFAULT_EXTRA_PREFS);
    }
  }

  function saveExtraPrefs(patch) {
    const cur = Object.assign(getExtraPrefs(), patch || {});
    try { localStorage.setItem(EXTRA_PREFS_KEY, JSON.stringify(cur)); } catch (_) {}
    applyExtraPrefs(cur);
    return cur;
  }

  function applyExtraPrefs(prefs) {
    const p = prefs || getExtraPrefs();
    const root = document.documentElement;
    root.classList.toggle("amoled-black", Boolean(p.amoledBlack));
    root.style.setProperty("--reader-letter-spacing", (Number(p.letterSpacing) || 0) + "px");
    root.style.setProperty("--reader-para-gap", Math.max(6, Math.min(32, Number(p.paraGap) || 14)) + "px");
    let st = $("readerCustomFontStyle");
    const fontUrl = String(p.customFontUrl || "").trim();
    if (fontUrl && /^https?:\/\//i.test(fontUrl)) {
      if (!st) {
        st = document.createElement("style");
        st.id = "readerCustomFontStyle";
        document.head.appendChild(st);
      }
      st.textContent = '@font-face{font-family:"AgyCustomWebFont";src:url(' + JSON.stringify(fontUrl) + ');font-display:swap;}'
        + '.reader-article,.reader-article .novel-para{font-family:"AgyCustomWebFont",var(--reader-font,inherit)!important;}';
    } else if (st) {
      st.remove();
    }
  }

  function patchTapAllNext() {
    if (!window.ReaderPager || window.ReaderPager._tapAllPatched) return;
    const origTap = window.ReaderPager.handleTap;
    if (typeof origTap !== "function") return;
    window.ReaderPager.handleTap = function (clientX) {
      const p = getExtraPrefs();
      if (p.tapAllNext && window.ReaderPager.isPaged && window.ReaderPager.isPaged()) {
        const w = window.innerWidth || 390;
        if (clientX < w * 0.3) return origTap.call(this, w * 0.85);
      }
      return origTap.call(this, clientX);
    };
    window.ReaderPager._tapAllPatched = true;
  }

  function injectExtraSettingsRow() {
    setTimeout(() => {
      const body = $("sheetBody");
      const titleEl = $("sheetTitle");
      if (!body || !titleEl || !String(titleEl.textContent || "").includes("设置")) return;
      if (body.querySelector("[data-extra-prefs-box]")) return;
      const p = getExtraPrefs();
      const mkSwitch = (label, checked, onChange) => {
        const chk = h("input", { type: "checkbox", checked: Boolean(checked), on: { change: (e) => onChange(e.target.checked) } });
        return h("label", { cls: "legado-switch-row" }, h("span", null, label), chk);
      };
      const lsVal = h("span", { cls: "entity-sub" }, p.letterSpacing + "px");
      const pgVal = h("span", { cls: "entity-sub" }, p.paraGap + "px");
      const fontInp = h("input", {
        cls: "field-input",
        type: "url",
        value: p.customFontUrl || "",
        placeholder: "自定义网络字体直链（.woff2 / .ttf，留空恢复默认）",
      });
      const br = window.ReaderOnlineBridge;
      if (br && br.isActive && br.isActive() && typeof br.getContext === "function") {
        const ctx = br.getContext();
        if (ctx && ctx.book_id && ctx.origin !== "local") {
          const bookObj = { book_id: ctx.book_id, name: ctx.book_name, origin: ctx.origin, dur_chapter_index: ctx.chapter_index };
          const cacheInfoEl = h("div", { cls: "entity-sub" }, "正在统计本书离线缓存进度…");
          const barFill = h("div", { style: { height: "100%", width: "0%", background: "var(--accent, #6366f1)", transition: "width .25s ease", borderRadius: "999px" } });
          const barTrack = h("div", { style: { height: "6px", width: "100%", background: "rgba(128,128,128,.22)", borderRadius: "999px", overflow: "hidden", margin: "4px 0" } }, barFill);
          const stopFullBtn = h("button", {
            cls: "legado-btn-sm danger" + (FULL_CACHE.running && FULL_CACHE.bookId === ctx.book_id ? "" : " hidden"),
            type: "button",
            on: { click: () => stopFullBookCache() },
          }, "⏹ 停止");
          let latestCached = 0;
          let latestTotal = Number(ctx.total_chapters || 0);
          const fullBtn = h("button", {
            cls: "legado-btn-sm primary",
            type: "button",
            id: "settingsCacheFullBookBtn",
            disabled: FULL_CACHE.running && FULL_CACHE.bookId === ctx.book_id,
            on: { click: () => startFullBookCache(bookObj, { startIndex: 0, force: false, initialCached: latestCached, initialTotal: latestTotal }) },
          }, FULL_CACHE.running && FULL_CACHE.bookId === ctx.book_id ? "⏳ 缓存中…" : "📥 一键缓存全文");
          const partBtn = h("button", {
            cls: "legado-btn-sm",
            type: "button",
            on: { click: () => openCacheBatchSheet(bookObj, ctx.chapter_index) },
          }, "指定章数…");

          const syncCacheView = (cachedN, totalN, running, failedN) => {
            if (!document.body.contains(cacheInfoEl)) return;
            const tot = Math.max(0, Number(totalN || ctx.total_chapters || 0));
            const cur = Math.max(0, Number(cachedN || 0));
            latestCached = cur;
            latestTotal = tot;
            const pct = tot > 0 ? Math.min(100, Math.round((cur / tot) * 100)) : 0;
            barFill.style.width = pct + "%";
            if (running) {
              cacheInfoEl.textContent = "⏳ 正在后台缓存全文：" + cur + " / " + tot + " 章（" + pct + "%）";
              fullBtn.disabled = true;
              fullBtn.textContent = "⏳ 缓存中…";
              stopFullBtn.classList.remove("hidden");
            } else {
              cacheInfoEl.textContent = "离线缓存进度：已缓存 " + cur + " / " + tot + " 章（" + pct + "%）" + (failedN ? (" · 失败 " + failedN) : "");
              fullBtn.disabled = false;
              fullBtn.textContent = (tot > 0 && cur >= tot) ? "✓ 全文已缓存（点此补漏）" : "📥 一键缓存全文";
              stopFullBtn.classList.add("hidden");
            }
          };

          const listener = (st) => {
            if (!document.body.contains(cacheInfoEl)) { FULL_CACHE.listeners.delete(listener); return; }
            if (st.bookId === ctx.book_id) syncCacheView(st.cachedTotal, st.totalChapters, st.running, st.failedTotal);
          };
          FULL_CACHE.listeners.add(listener);

          if (FULL_CACHE.running && FULL_CACHE.bookId === ctx.book_id) {
            syncCacheView(FULL_CACHE.cachedTotal, FULL_CACHE.totalChapters, true, FULL_CACHE.failedTotal);
          } else {
            apiPost("/api/reader/chapter/cache_batch", { book_id: ctx.book_id, status_only: true }).then((st) => {
              syncCacheView(st.cached_total, st.total_chapters, false, 0);
            }).catch(() => {
              syncCacheView(0, ctx.total_chapters || 0, false, 0);
            });
          }

          body.append(h("div", { cls: "legado-card-box", data: { fullCacheSettingsBox: "1" }, style: { marginTop: "10px" } },
            h("div", { cls: "set-label" }, "💾 离线全文缓存"),
            cacheInfoEl,
            barTrack,
            h("div", { cls: "legado-row-inline", style: { flexWrap: "wrap", gap: "8px", marginTop: "4px" } }, fullBtn, stopFullBtn, partBtn)
          ));
        }
      }

      body.append(h("div", { cls: "legado-card-box", data: { extraPrefsBox: "1" }, style: { marginTop: "10px" } },
        h("div", { cls: "set-label" }, "✨ 进阶阅读体验"),
        mkSwitch("滚到底无缝拼接下一章（在线书源）", p.infiniteScroll, (v) => saveExtraPrefs({ infiniteScroll: v })),
        mkSwitch("单手躺平：左右翻页时点左侧也翻下一页", p.tapAllNext, (v) => { saveExtraPrefs({ tapAllNext: v }); patchTapAllNext(); }),
        mkSwitch("AMOLED 纯黑护眼（#000000 省电背景）", p.amoledBlack, (v) => saveExtraPrefs({ amoledBlack: v })),
        h("div", { cls: "legado-row-between" }, h("span", { cls: "entity-sub" }, "字距"), lsVal),
        h("input", {
          type: "range", min: "0", max: "3", step: "0.5", value: String(p.letterSpacing),
          on: { input: (e) => { const v = Number(e.target.value); lsVal.textContent = v + "px"; saveExtraPrefs({ letterSpacing: v }); } },
        }),
        h("div", { cls: "legado-row-between" }, h("span", { cls: "entity-sub" }, "段距"), pgVal),
        h("input", {
          type: "range", min: "6", max: "28", step: "2", value: String(p.paraGap),
          on: { input: (e) => { const v = Number(e.target.value); pgVal.textContent = v + "px"; saveExtraPrefs({ paraGap: v }); } },
        }),
        h("div", { cls: "legado-search-bar" },
          fontInp,
          h("button", {
            cls: "legado-btn-sm primary",
            type: "button",
            on: { click: () => { saveExtraPrefs({ customFontUrl: fontInp.value.trim() }); showToast(fontInp.value.trim() ? "已应用网络字体" : "已恢复默认字体"); } },
          }, "应用")
        )
      ));
    }, 45);
  }

  /* ── 8. Global Event Wiring ──────────────────────────────────────────────── */

  function installLocalPagedChapterEndCta() {
    const art = $("readerArticle");
    if (!art || typeof MutationObserver !== "function") return;
    let injecting = false;
    const ensureCta = () => {
      if (injecting) return;
      const br = window.ReaderOnlineBridge;
      if (br && br.isActive && br.isActive()) return; // Online reader already renders its own CTA
      const dock = $("theaterDock");
      if (dock && !dock.classList.contains("hidden")) return; // Theater mode
      if (!art.querySelector(".novel-para, .chapter-heading")) return;
      if (art.querySelector("[data-chapter-end-cta]")) return;
      injecting = true;
      try {
        const headingEl = art.querySelector(".chapter-heading");
        const chTitle = (headingEl ? headingEl.textContent : "") || ($("readerTitle") ? $("readerTitle").textContent : "") || "当前章";
        art.append(
          h("div", { cls: "paged-chapter-end-cta", data: { chapterEndCta: "1" } },
            h("div", { cls: "paged-cta-hint" }, "— 本章完 · " + chTitle + " —"),
            h("div", { cls: "paged-cta-actions" },
              h("button", {
                cls: "btn-primary",
                type: "button",
                data: { toolsAction: "open-isekai-setup", chapterTitle: chTitle },
              }, "✨ 从本章一键穿团")
            )
          )
        );
        if (window.ReaderPager && window.ReaderPager.isPaged()) {
          requestAnimationFrame(() => window.ReaderPager.layout());
        }
      } finally {
        injecting = false;
      }
    };
    const obs = new MutationObserver(() => ensureCta());
    obs.observe(art, { childList: true });
  }

  function bindToolEvents() {
    applyExtraPrefs();
    patchTapAllNext();
    installLocalPagedChapterEndCta();
    document.addEventListener("click", (e) => {
      const setBtn = e.target && typeof e.target.closest === "function" ? e.target.closest('[data-action="open-settings"]') : null;
      if (setBtn) injectExtraSettingsRow();
      const isekaiBtn = e.target && typeof e.target.closest === "function" ? e.target.closest('[data-action="open-isekai"]') : null;
      if (isekaiBtn) {
        e.preventDefault();
        e.stopPropagation();
        openTransmigrateSetupSheet();
        return;
      }
      const el = e.target && typeof e.target.closest === "function" ? e.target.closest("[data-tools-action]") : null;
      if (!el) return;
      e.preventDefault();
      e.stopPropagation();
      const act = el.dataset.toolsAction;
      if (act === "open-toolbox") openToolboxSheet("purify");
      else if (act === "open-ai-hub") openAiHubSheet("transmigrate");
      else if (act === "open-isekai-setup") {
        openTransmigrateSetupSheet({
          chapterIndex: el.dataset.chapterIndex !== undefined ? Number(el.dataset.chapterIndex) : undefined,
          chapterTitle: el.dataset.chapterTitle || "",
        });
      }
      else if (act === "open-bookmarks") openBookmarksSheet(null);
    }, true);

    // Support auto-opening a newly started theater session via /m?session=<sid>
    try {
      const params = new URLSearchParams(window.location.search || "");
      const targetSid = (params.get("session") || "").trim();
      if (targetSid) {
        try { window.history.replaceState({}, "", window.location.pathname || "/m"); } catch (_) {}
        let tries = 0;
        const timer = setInterval(() => {
          tries++;
          const btn = document.querySelector('[data-action="open-session"][data-session-id="' + targetSid.replace(/"/g, '\\"') + '"]');
          if (btn) {
            clearInterval(timer);
            btn.click();
          } else if (tries >= 30) {
            clearInterval(timer);
          }
        }, 160);
      }
    } catch (_) {}

    const scheduleSel = () => {
      if (selTimer) clearTimeout(selTimer);
      selTimer = setTimeout(updateSelectionBar, 120);
    };
    document.addEventListener("selectionchange", scheduleSel);
    document.addEventListener("mouseup", scheduleSel);
    document.addEventListener("touchend", scheduleSel, { passive: true });
    document.addEventListener("pointerup", scheduleSel, { passive: true });
    document.addEventListener("focusin", () => syncNativeSelectionMenuSuppression());
    document.addEventListener("focusout", () => setTimeout(() => syncNativeSelectionMenuSuppression(), 0));
    const artEl = $("readerArticle");
    if (artEl) {
      artEl.addEventListener("touchstart", () => syncNativeSelectionMenuSuppression(), { passive: true });
      artEl.addEventListener("contextmenu", () => {
        if (!isNovelSelectionContext()) return;
        setTimeout(updateSelectionBar, 120);
        setTimeout(updateSelectionBar, 360);
      });
    }
    if (typeof MutationObserver === "function") {
      const supObs = new MutationObserver(() => syncNativeSelectionMenuSuppression());
      ["readerView", "theaterDock", "sheetBackdrop"].forEach((id) => {
        const el = $(id);
        if (el) supObs.observe(el, { attributes: true, attributeFilter: ["class"] });
      });
    }
    window.addEventListener("pagehide", () => syncNativeSelectionMenuSuppression(true));
    window.addEventListener("scroll", () => {
      if (Math.abs((window.scrollY || 0) - selOpenedScrollY) > 36) {
        hideSelectionBar();
      }
    }, { passive: true });
    syncNativeSelectionMenuSuppression();
  }

  window.ReaderToolsUI = {
    openToolboxSheet,
    openAiHubSheet,
    openTransmigrateSetupSheet,
    openBookmarksSheet,
    openCacheBatchSheet,
    startFullBookCache,
    stopFullBookCache,
    getCacheProgress,
    resolveCurrentBookContext,
    getExtraPrefs,
    saveExtraPrefs,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindToolEvents, { once: true });
  } else {
    bindToolEvents();
  }
})();
