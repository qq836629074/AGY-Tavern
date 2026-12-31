(function () {
  "use strict";

  const PALETTES = [
    ["#3e366b", "#1d1836"], ["#2f4c68", "#162536"], ["#5a3b52", "#2a1927"],
    ["#2d574c", "#152b25"], ["#634a2e", "#2e2114"], ["#3e4666", "#1d2236"],
  ];

  const L = {
    discoverActive: false,
    discoverMode: "search", // "search" | "explore"
    sources: [],
    healthCounts: { green: 0, yellow: 0, red: 0 },
    shelfBooks: [],
    searchKeyword: "",
    searchBooks: [],
    searchMeta: null,
    searchGroup: "",
    searchExactOnly: false,
    searching: false,
    searchRunToken: 0,
    searchPaused: false,
    tempOnlineBookId: "",
    infiniteScrollBusy: false,
    appendedChapterIdx: -1,
    exploreSourceUrl: "",
    exploreCategories: [],
    exploreSelectedUrl: "",
    exploreBooks: [],
    explorePage: 1,
    exploreLoading: false,
    pendingFileText: "",
    pendingFileName: "",
    pendingFileCount: 0,
    lastImportReport: null,
    onlineBook: null,
    onlineChapter: null,
    onlineToc: [],
    onlineTocBookId: "",
    chapterMemCache: new Map(),
    chapterInFlight: new Map(),
    onlineMenuVisible: false,
    onlineMoreOpen: false,
    onlineReqSeq: 0,
    onlineSaveTimer: null,
    preloadCtrl: null,
    preloadedKey: "",
    readStartAt: 0,
    statsTimer: null,
    injectingShelf: false,
    shelfObserver: null,
    toastTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === undefined || v === null || v === false) continue;
        if (k === "cls") node.className = String(v);
        else if (k === "data") Object.assign(node.dataset, v);
        else if (k === "style") {
          if (typeof v === "string") node.style.cssText = v;
          else Object.assign(node.style, v);
        }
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

  function normTitleKey(s) {
    return String(s || "").trim().toLowerCase().replace(/[\s\u3000《》<>「」『』【】\[\]()（）:：·\-—_]+/g, "");
  }

  function cleanAuthorDisplay(s) {
    return String(s || "")
      .trim()
      .replace(/^(?:作者|著者|文|by)\s*[:：/／\-]?\s*/i, "")
      .replace(/\s*(?:编著|原著|作品|著|撰)$/, "")
      .trim();
  }

  function normAuthorKey(s) {
    return normTitleKey(cleanAuthorDisplay(s));
  }

  function extractUrlHost(u) {
    const raw = String(u || "").trim().split("#")[0].trim();
    if (!raw) return "";
    try {
      const parsed = new URL(/^https?:\/\//i.test(raw) ? raw : ("https://" + raw));
      return String(parsed.hostname || "").toLowerCase();
    } catch (_) {
      return raw.toLowerCase();
    }
  }

  function diversifyCandidateSources(list) {
    // Keep index 0 (user's chosen primary source) first; sort & round-robin the rest by distinct host
    // so 4 mirrors of a broken site don't exhaust retries before other working hosts are tried.
    if (!Array.isArray(list) || list.length <= 2) return list;
    const first = list[0];
    const rest = list.slice(1).sort((a, b) => {
      const wDiff = Number(b.source_weight || 0) - Number(a.source_weight || 0);
      if (wDiff !== 0) return wDiff;
      const lDiff = (b.latest_chapter ? 1 : 0) - (a.latest_chapter ? 1 : 0);
      return lDiff;
    });
    const buckets = new Map();
    rest.forEach((s) => {
      const host = String(s.source_host || extractUrlHost(s.book_url) || extractUrlHost(s.source_url) || "_").toLowerCase();
      if (!buckets.has(host)) buckets.set(host, []);
      buckets.get(host).push(s);
    });
    const out = [first];
    const firstHost = String(first.source_host || extractUrlHost(first.book_url) || extractUrlHost(first.source_url) || "").toLowerCase();
    const hostKeys = Array.from(buckets.keys()).sort((a, b) => {
      if (a === firstHost && b !== firstHost) return 1;
      if (b === firstHost && a !== firstHost) return -1;
      return 0;
    });
    let progressed = true;
    while (progressed) {
      progressed = false;
      for (const hk of hostKeys) {
        const arr = buckets.get(hk);
        if (arr && arr.length) {
          out.push(arr.shift());
          progressed = true;
        }
      }
    }
    return out;
  }

  function scoreSearchBookRelevance(book, keyword) {
    const kw = normTitleKey(keyword);
    const nameKey = normTitleKey(book && (book.name || book.title));
    const authorKey = normTitleKey(book && book.author);
    let score = 0;
    if (kw) {
      if (nameKey === kw) score += 10000;
      else if (nameKey.startsWith(kw)) score += 6500 - Math.min(500, nameKey.length * 6);
      else if (nameKey.includes(kw)) score += 4500 - Math.min(800, (nameKey.length - kw.length) * 12);
      else if (nameKey && kw.includes(nameKey) && nameKey.length >= 2) score += 2200;
      if (authorKey === kw) score += 3600;
      else if (authorKey && authorKey.includes(kw)) score += 2000;
      if (score === 0) {
        const kwSet = new Set(kw.split(""));
        if (kwSet.size > 0) {
          let hitN = 0, hitA = 0;
          kwSet.forEach((c) => {
            if (nameKey.includes(c)) hitN++;
            if (authorKey.includes(c)) hitA++;
          });
          const ratio = Math.max(hitN, hitA) / kwSet.size;
          if (ratio >= 0.5) score += Math.round(ratio * 900);
        }
      }
    }
    const srcCnt = Math.max(1, Number((book && book.source_count) || (Array.isArray(book && book.sources) ? book.sources.length : 1) || 1));
    const srcBonus = Math.min(srcCnt, 25) * (score > 0 ? 80 : 5);
    const metaBonus = (book && book.cover_url ? 20 : 0) + (book && book.latest_chapter ? 20 : 0);
    return score + srcBonus + metaBonus;
  }

  function sortSearchBooksByRelevance(books, keyword) {
    books.sort((a, b) => {
      const diff = scoreSearchBookRelevance(b, keyword) - scoreSearchBookRelevance(a, keyword);
      if (diff !== 0) return diff;
      const scDiff = Number(b.source_count || 1) - Number(a.source_count || 1);
      if (scDiff !== 0) return scDiff;
      return String(a.name || "").length - String(b.name || "").length;
    });
  }

  function createFilterableSourcePicker(opts) {
    const MAX_OPTS = 80;
    const allSources = Array.isArray(opts.sources) ? opts.sources : [];
    const labelFn = typeof opts.labelFn === "function" ? opts.labelFn : ((s) => s.source_name || s.source_url);
    let currentUrl = String(opts.selectedUrl || (allSources[0] ? allSources[0].source_url : ""));
    let queryText = "";

    const selectEl = h("select", {
      cls: "legado-select",
      id: opts.id || undefined,
      on: {
        change: (e) => {
          currentUrl = e.target.value;
          if (typeof opts.onSelect === "function") opts.onSelect(currentUrl);
        },
      },
    });
    const hintEl = h("div", { cls: "entity-sub hidden", style: { marginTop: "4px" } });

    const renderOptions = () => {
      const q = queryText.trim().toLowerCase();
      const matched = q
        ? allSources.filter((s) => {
            const hay = (String(s.source_name || "") + " " + String(s.source_group || "") + " " + String(s.source_url || "")).toLowerCase();
            return hay.includes(q);
          })
        : allSources;
      const shown = matched.slice(0, MAX_OPTS);
      if (currentUrl && !shown.some((s) => s.source_url === currentUrl)) {
        const pinned = allSources.find((s) => s.source_url === currentUrl);
        if (pinned) shown.unshift(pinned);
      }
      selectEl.innerHTML = "";
      if (!shown.length) {
        selectEl.append(h("option", { value: "" }, "未匹配到书源"));
      } else {
        shown.forEach((s) => {
          selectEl.append(h("option", { value: s.source_url, selected: s.source_url === currentUrl }, labelFn(s)));
        });
      }
      if (matched.length > MAX_OPTS) {
        hintEl.textContent = "已渲染前 " + MAX_OPTS + " / 共 " + matched.length + " 个书源，输入关键词可快速筛选";
        hintEl.classList.remove("hidden");
      } else if (q && matched.length > 0) {
        hintEl.textContent = "匹配到 " + matched.length + " 个书源";
        hintEl.classList.remove("hidden");
      } else {
        hintEl.classList.add("hidden");
      }
    };

    const children = [];
    if (allSources.length > 30) {
      const searchInp = h("input", {
        cls: "field-input",
        type: "search",
        placeholder: opts.placeholder || ("🔍 搜索筛选书源（共 " + allSources.length + " 个）…"),
        style: { marginBottom: "6px" },
        on: {
          input: (e) => {
            queryText = e.target.value || "";
            renderOptions();
          },
        },
      });
      children.push(searchInp);
    }
    children.push(selectEl, hintEl);
    renderOptions();
    return {
      wrap: h("div", { style: { display: "flex", flexDirection: "column", gap: "2px" } }, ...children),
      select: selectEl,
    };
  }

  function showToast(msg, ms) {
    const box = $("readerToast");
    if (!box) return;
    box.textContent = String(msg || "");
    box.classList.remove("hidden");
    if (L.toastTimer) clearTimeout(L.toastTimer);
    L.toastTimer = setTimeout(() => box.classList.add("hidden"), ms || 2600);
  }

  function openSheet(title, renderFn, extraClass) {
    setOnlineMenuVisible(false);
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

  async function apiGet(url, opts) {
    const o = opts || {};
    const timeoutMs = Number(o.timeoutMs || 25000);
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl && timeoutMs > 0 ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
    try {
      const resp = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        signal: ctrl ? ctrl.signal : undefined,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.ok === false) throw new Error(data.error || ("请求失败 (" + resp.status + ")"));
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error("书源响应超时（>" + Math.round(timeoutMs / 1000) + "s），建议切换其他书源");
      }
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function apiPost(url, payload, opts) {
    const o = opts || {};
    const timeoutMs = Number(o.timeoutMs || 25000);
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl && timeoutMs > 0 ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
    try {
      const resp = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload || {}),
        signal: ctrl ? ctrl.signal : undefined,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.ok === false) throw new Error(data.error || ("请求失败 (" + resp.status + ")"));
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error("书源响应超时（>" + Math.round(timeoutMs / 1000) + "s），建议切换其他书源");
      }
      throw err;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function paletteFor(seed) {
    let hash = 0;
    const str = String(seed || "");
    for (let i = 0; i < str.length; i++) hash = ((hash << 5) - hash + str.charCodeAt(i)) | 0;
    return PALETTES[Math.abs(hash) % PALETTES.length];
  }

  function makeTypoCover(title, tagText, footText, seed) {
    const [c1, c2] = paletteFor(seed || title);
    const wrap = h("div", { cls: "book-cover-typo" },
      h("div", { cls: "book-cover-tag" }, tagText || "网文书源"),
      h("div", { cls: "book-cover-name" }, title || "未命名"),
      h("div", { cls: "book-cover-foot" }, footText || "")
    );
    wrap.style.setProperty("--cover-a", c1);
    wrap.style.setProperty("--cover-b", c2);
    return wrap;
  }

  function proxyCoverUrl(coverUrl, sourceUrl) {
    const u = String(coverUrl || "").trim();
    if (!u) return "";
    if (u.startsWith("/") || u.startsWith("data:")) return u;
    if (/^https?:\/\//i.test(u)) {
      return "/api/reader/image_proxy?url=" + encodeURIComponent(u) + (sourceUrl ? "&source_url=" + encodeURIComponent(sourceUrl) : "");
    }
    return "";
  }

  function normBook(b) {
    const x = b || {};
    const bookId = String(x.book_id || x.id || x.novel_id || "").trim();
    const name = String(x.name || x.title || x.book_name || "").trim() || bookId || "未命名";
    const groupName = String(x.group_name || x.group || "默认").trim() || "默认";
    const origin = String(x.origin || x.source_url || "local").trim() || "local";
    const originName = String(x.origin_name || x.source_name || "").trim();
    return {
      raw: x,
      book_id: bookId,
      name,
      author: String(x.author || "").trim(),
      kind: String(x.kind || "").trim(),
      intro: String(x.intro || "").trim(),
      group_name: groupName,
      origin,
      origin_name: originName || (origin === "local" ? "本地" : origin),
      book_url: String(x.book_url || x.bookUrl || "").trim(),
      toc_url: String(x.toc_url || x.tocUrl || "").trim(),
      cover_url: String(x.cover_url || x.coverUrl || "").trim(),
      total_chapters: Number(x.total_chapters || x.chapter_count || x.chapters_count || 0),
      dur_chapter_index: Number(x.dur_chapter_index || 0),
      dur_chapter_title: String(x.dur_chapter_title || "").trim(),
      latest_chapter_title: String(x.latest_chapter_title || x.latest_chapter || "").trim(),
      unread_count: Number(x.unread_count || 0),
      last_read_at: Number(x.last_read_at || 0),
    };
  }

  function normSource(s) {
    const x = s || {};
    const hl = String(x.health_level || "green").toLowerCase();
    return {
      source_url: String(x.source_url || "").trim(),
      source_name: String(x.source_name || "").trim() || String(x.source_url || "").trim(),
      source_group: String(x.source_group || "").trim(),
      enabled: Boolean(x.enabled),
      enabled_explore: Boolean(x.enabled_explore),
      health_level: (hl === "green" || hl === "yellow" || hl === "red") ? hl : "yellow",
      health_note: String(x.health_note || "").trim(),
      weight: Number(x.weight || 0),
      updated_at: Number(x.updated_at || 0),
      login_url: String(x.login_url || "").trim(),
      has_login_url: Boolean(x.has_login_url),
    };
  }

  function healthLabel(level) {
    if (level === "green") return "🟢 正常";
    if (level === "red") return "🔴 不可用";
    return "🟡 需注意";
  }

  async function refreshSources() {
    const res = await apiGet("/api/legado/sources");
    L.sources = (Array.isArray(res.sources) ? res.sources : []).map(normSource).filter((s) => s.source_url);
    L.healthCounts = res.health_counts || { green: 0, yellow: 0, red: 0 };
    if (!L.exploreSourceUrl || !L.sources.some((s) => s.source_url === L.exploreSourceUrl)) {
      const firstExp = L.sources.find((s) => s.enabled && s.enabled_explore) || L.sources.find((s) => s.enabled) || L.sources[0];
      L.exploreSourceUrl = firstExp ? firstExp.source_url : "";
    }
    return L.sources;
  }

  async function refreshShelfBooks() {
    try {
      const res = await apiGet("/api/reader/shelf");
      const list = Array.isArray(res.books) ? res.books : [];
      L.shelfBooks = list.map(normBook).filter((b) => b.book_id);
    } catch (_) {
      L.shelfBooks = [];
    }
    return L.shelfBooks;
  }

  function isNovelsTabActive() {
    if (L.discoverActive) return false;
    const btn = document.querySelector('.shelf-tab[data-shelf-tab="novels"]');
    return Boolean(btn && btn.classList.contains("active"));
  }

  function observeShelfContainers() {
    if (!L.shelfObserver) return;
    const grid = $("shelfGrid");
    const emptyEl = $("shelfEmpty");
    if (grid) L.shelfObserver.observe(grid, { childList: true });
    if (emptyEl) L.shelfObserver.observe(emptyEl, { childList: true });
  }

  function injectOnlineBooksIntoShelf(forceRebuild) {
    if (L.injectingShelf || !isNovelsTabActive()) return;
    const grid = $("shelfGrid");
    const empty = $("shelfEmpty");
    if (!grid || !empty) return;
    const onlineBooks = L.shelfBooks.filter((b) => b.origin !== "local");
    const sig = onlineBooks.map((b) => [b.book_id, b.origin, b.dur_chapter_index, b.total_chapters, b.name].join("|")).join(";;");
    const existingNodes = grid.querySelectorAll(".legado-online-book-wrap");
    if (!forceRebuild && existingNodes.length === onlineBooks.length && grid.dataset.legadoSig === sig) {
      if (onlineBooks.length) {
        grid.classList.remove("hidden");
        empty.classList.add("hidden");
      }
      return;
    }
    L.injectingShelf = true;
    if (L.shelfObserver) {
      L.shelfObserver.disconnect();
      L.shelfObserver.takeRecords();
    }
    try {
      grid.querySelectorAll(".legado-online-book-wrap, .legado-online-bar").forEach((el) => el.remove());
      grid.dataset.legadoSig = sig;
      if (!onlineBooks.length) return;
      grid.classList.remove("hidden");
      empty.classList.add("hidden");
      const checkAllBtn = h("button", {
        cls: "legado-btn-sm",
        type: "button",
        on: {
          click: async () => {
            checkAllBtn.disabled = true;
            checkAllBtn.textContent = "查更新中…";
            try {
              const res = await apiPost("/api/reader/shelf/check_updates", {});
              await refreshShelfBooks();
              injectOnlineBooksIntoShelf(true);
              const n = Array.isArray(res.updated_books) ? res.updated_books.length : 0;
              showToast(n > 0 ? ("检查完成：" + n + " 本书有新章节！") : ("已检查 " + (res.checked || onlineBooks.length) + " 本，均为最新"));
            } catch (err) {
              showToast("检查更新失败：" + err.message, 3200);
            } finally {
              checkAllBtn.disabled = false;
              checkAllBtn.textContent = "↻ 查全部更新";
            }
          },
        },
      }, "↻ 查全部更新");
      grid.append(h("div", { cls: "legado-online-bar" },
        h("span", null, "🌐 在线书源书籍 · " + onlineBooks.length + " 本"),
        checkAllBtn
      ));
      onlineBooks.forEach((bk) => {
        const cover = h("div", { cls: "book-cover" });
        const proxied = proxyCoverUrl(bk.cover_url, bk.origin);
        const totalTxt = bk.total_chapters > 0 ? ("共 " + bk.total_chapters + " 章") : (bk.author || "在线书源");
        const curNum = bk.dur_chapter_index + 1;
        const badgeText = bk.total_chapters > 0 ? ("第 " + curNum + " 章") : "网文";
        if (proxied) {
          cover.append(h("img", {
            cls: "legado-cover-img",
            src: proxied,
            alt: bk.name,
            loading: "lazy",
            on: {
              error: () => {
                clearEl(cover);
                cover.append(makeTypoCover(bk.name, bk.origin_name, totalTxt, bk.book_id), h("span", { cls: "book-badge" }, badgeText), h("span", { cls: "book-badge-origin" }, bk.origin_name));
              },
            },
          }));
        } else {
          cover.append(makeTypoCover(bk.name, bk.origin_name, totalTxt, bk.book_id));
        }
        cover.append(
          h("span", { cls: "book-badge" }, badgeText),
          h("span", { cls: "book-badge-origin" }, bk.origin_name)
        );
        if (bk.unread_count > 0) {
          cover.append(h("span", { cls: "legado-unread-pill" }, "+" + bk.unread_count + "新"));
        }
        const subText = bk.dur_chapter_title
          ? ("读至：" + bk.dur_chapter_title)
          : (bk.total_chapters > 0 ? ("第 " + curNum + " / " + bk.total_chapters + " 章") : (bk.author || "点击开始阅读"));
        const cardBtn = h("button", {
          cls: "book-card",
          type: "button",
          data: { legadoAction: "open-online-book", bookId: bk.book_id },
        },
          cover,
          h("div", { cls: "book-meta" },
            h("div", { cls: "book-title" }, bk.name),
            h("div", { cls: "book-sub" }, subText),
            h("div", { cls: "book-time" }, (bk.author ? bk.author + " · " : "") + bk.group_name)
          )
        );
        const moreBtn = h("button", {
          cls: "book-more-btn",
          type: "button",
          title: "管理网文书籍（换源/查更新/移除）",
          "aria-label": "管理网文书籍",
          data: { legadoAction: "manage-online-book", bookId: bk.book_id },
        }, "⋯");
        grid.append(h("div", { cls: "book-card-wrap legado-online-book-wrap", data: { bookKey: "online:" + bk.book_id, shelfCat: "online" } }, cardBtn, moreBtn));
      });
      if (window.__AGY_READER_GROUPS && typeof window.__AGY_READER_GROUPS.applyShelfFilter === "function") {
        window.__AGY_READER_GROUPS.applyShelfFilter();
      }
    } finally {
      L.injectingShelf = false;
      window.__AGY_LEGADO_GET_SHELF_BOOKS = () => (Array.isArray(L.shelfBooks) ? L.shelfBooks.slice() : []);
      if (L.shelfObserver) {
        L.shelfObserver.takeRecords();
        observeShelfContainers();
      }
    }
  }

  async function uploadOnlineCoverFile(bk, file) {
    if (!bk || !file) return;
    if (file.size > 5 * 1024 * 1024) { showToast("封面图片不能超过 5MB", 3200); return; }
    showToast("正在上传自定义封面…", 3000);
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result || ""));
        fr.onerror = () => reject(new Error("读取本地图片失败"));
        fr.readAsDataURL(file);
      });
      await apiPost("/api/reader/book/cover", { book_id: bk.book_id, data_base64: dataUrl });
      await refreshShelfBooks();
      injectOnlineBooksIntoShelf(true);
      openManageOnlineBookSheet(bk.book_id);
      showToast("自定义封面已更新");
    } catch (err) {
      showToast("封面上传失败：" + err.message, 3400);
    }
  }

  function openSearchOnlineCoverSheet(bk) {
    if (!bk) return;
    let engine = "magius";
    let subSource = "pixiv";
    let page = 1;
    let nextPage = 2;
    openSheet("🔍 搜图选封面 · " + bk.name, (body) => {
      const qInp = h("input", { cls: "field-input", type: "search", placeholder: "输入书名、角色或日/英文标签…", value: bk.name });
      const engRow = h("div", { cls: "pill-group" });
      const subRow = h("div", { cls: "pill-group" });
      const statusEl = h("div", { cls: "entity-sub" }, "默认使用 Pixiv/Magius 精搜引擎，也可切到综合图源。");
      const grid = h("div", { cls: "cover-cand-grid" });

      const syncBars = () => {
        engRow.querySelectorAll(".pill-opt").forEach((b) => b.classList.toggle("active", b.dataset.eng === engine));
        subRow.classList.toggle("hidden", engine !== "magius");
        subRow.querySelectorAll(".pill-opt").forEach((b) => b.classList.toggle("active", b.dataset.sub === subSource));
      };

      async function runSearch(resetPage) {
        const q = qInp.value.trim();
        if (!q) { showToast("请输入搜图关键词"); return; }
        if (resetPage) { page = engine === "magius" ? 1 : 0; nextPage = page + 1; }
        else { page = engine === "magius" ? nextPage : page + 1; }
        statusEl.textContent = "正在通过 " + (engine === "magius" ? ("Magius · " + subSource) : "综合图源") + " 搜图…";
        clearEl(grid);
        try {
          const res = engine === "magius"
            ? await apiPost("/api/media/magius_search", { query: q, kind: "sprite", source: subSource, order: "popular_d", mode: "safe", page, chunk_pages: 2, limit: 18, auto_map_jp: true })
            : await apiPost("/api/media/search_candidates", { kind: "sprite", query: q, name: q, limit: 15, page, search_mode: "name" });
          if (engine === "magius" && res.next_page) nextPage = Number(res.next_page);
          const cands = Array.isArray(res.candidates) ? res.candidates : [];
          if (!cands.length) { statusEl.textContent = "未搜到候选图，可切换引擎/子源或换个关键词试试。"; return; }
          const note = res.mapped_note ? (" · " + res.mapped_note) : "";
          statusEl.textContent = "找到 " + cands.length + " 张候选图" + note + "，点击直接设为本书封面：";
          cands.forEach((c) => {
            const imgUrl = String(c.url || "").trim();
            const thumb = String(c.thumb_url || imgUrl).trim();
            const fbUrl = String(c.fallback_url || thumb || imgUrl).trim();
            if (!imgUrl) return;
            const proxySrc = "/api/media/proxy?url=" + encodeURIComponent(thumb) + (fbUrl !== thumb ? "&fallback=" + encodeURIComponent(fbUrl) : "");
            const badge = c.bookmark_count ? ("♥ " + c.bookmark_count) : (c.source_name || "搜图");
            const card = h("button", {
              cls: "cover-cand-card", type: "button", title: c.title || badge,
              on: {
                click: async () => {
                  card.disabled = true;
                  showToast("正在拉取并保存封面…", 4000);
                  try {
                    await apiPost("/api/reader/book/cover", { book_id: bk.book_id, image_url: imgUrl, fallback_url: fbUrl });
                    await refreshShelfBooks();
                    injectOnlineBooksIntoShelf(true);
                    openManageOnlineBookSheet(bk.book_id);
                    showToast("已设为本书自定义封面");
                  } catch (err) {
                    card.disabled = false;
                    showToast("设置封面失败：" + err.message, 3500);
                  }
                },
              },
            }, h("img", { src: proxySrc, alt: c.title || "候选封面", loading: "lazy", on: { error: () => card.remove() } }), h("span", { cls: "cover-cand-src" }, badge));
            grid.append(card);
          });
        } catch (err) {
          statusEl.textContent = "搜图失败：" + err.message;
        }
      }

      [{ id: "magius", label: "🎨 Pixiv / Magius" }, { id: "general", label: "🌐 综合图源" }].forEach((it) => {
        engRow.append(h("button", { cls: "pill-opt", type: "button", data: { eng: it.id }, on: { click: () => { engine = it.id; syncBars(); runSearch(true); } } }, it.label));
      });
      [{ id: "pixiv", label: "Pixiv" }, { id: "yandere", label: "Yande" }, { id: "danbooru", label: "Danbooru" }, { id: "gelbooru", label: "Gelbooru" }].forEach((it) => {
        subRow.append(h("button", { cls: "pill-opt", type: "button", data: { sub: it.id }, on: { click: () => { subSource = it.id; syncBars(); runSearch(true); } } }, it.label));
      });
      syncBars();
      qInp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); runSearch(true); } });
      body.append(
        engRow, subRow,
        h("div", { cls: "cover-search-bar" },
          qInp,
          h("button", { cls: "pill-opt active", type: "button", on: { click: () => runSearch(true) } }, "搜图"),
          h("button", { cls: "pill-opt", type: "button", on: { click: () => runSearch(false) } }, "换一批")
        ),
        statusEl, grid,
        h("button", { cls: "btn-outline", type: "button", on: { click: () => openManageOnlineBookSheet(bk.book_id) } }, "← 返回书籍管理")
      );
      runSearch(true);
    });
  }

  function openManageOnlineBookSheet(bookId) {
    const bk = L.shelfBooks.find((x) => x.book_id === bookId);
    if (!bk) return;
    openSheet("📖 管理书源书籍", (body) => {
      const proxiedCover = proxyCoverUrl(bk.cover_url, bk.origin);
      const isCustomCover = String(bk.cover_url || "").startsWith("/api/reader/book/cover");
      const fileInp = h("input", {
        type: "file",
        accept: "image/*",
        style: { display: "none" },
        on: {
          change: (e) => {
            const f = e.target.files && e.target.files[0];
            e.target.value = "";
            if (f) uploadOnlineCoverFile(bk, f);
          },
        },
      });
      const thumb = h("div", { cls: "cover-preview-thumb" }, proxiedCover ? h("img", { src: proxiedCover, alt: bk.name }) : "默认封面");
      const searchCoverBtn = h("button", { cls: "pill-opt active", type: "button", on: { click: () => openSearchOnlineCoverSheet(bk) } }, "🔍 搜图选封面");
      const uploadCoverBtn = h("button", { cls: "pill-opt", type: "button", on: { click: () => fileInp.click() } }, "🖼️ 本地上传");
      const clearCoverBtn = isCustomCover ? h("button", {
        cls: "pill-opt",
        type: "button",
        on: {
          click: async () => {
            try {
              await apiPost("/api/reader/book/cover", { book_id: bk.book_id, clear: true });
              await refreshShelfBooks();
              injectOnlineBooksIntoShelf(true);
              openManageOnlineBookSheet(bk.book_id);
              showToast("已恢复原书源封面");
            } catch (err) {
              showToast("恢复失败：" + err.message, 3200);
            }
          },
        },
      }, "恢复默认") : null;

      const grpInput = h("input", { cls: "field-input", type: "text", value: bk.group_name || "默认", placeholder: "输入分组名（如 追更 / 玄幻）" });
      const pinChk = h("input", { type: "checkbox", checked: Boolean(bk.is_pinned) });
      const updChk = h("input", { type: "checkbox", checked: bk.can_update !== false });
      const saveMetaBtn = h("button", {
        cls: "legado-btn-sm primary",
        type: "button",
        on: {
          click: async () => {
            saveMetaBtn.disabled = true;
            try {
              await apiPost("/api/reader/shelf/update", {
                book_id: bk.book_id,
                group_name: grpInput.value.trim() || "默认",
                is_pinned: pinChk.checked ? 1 : 0,
                can_update: updChk.checked ? 1 : 0,
              });
              await refreshShelfBooks();
              injectOnlineBooksIntoShelf(true);
              showToast("已保存书籍分组与设置");
            } catch (err) {
              showToast("保存失败：" + err.message, 3000);
            } finally {
              saveMetaBtn.disabled = false;
            }
          },
        },
      }, "保存设置");

      const rg = window.__AGY_READER_GROUPS;
      const customGroups = rg ? rg.getGroups("novels") : [];
      const curCustomGid = rg ? rg.getAssignment("novels", "online:" + bk.book_id) : "";
      const customGrpSel = rg ? h("select", {
        cls: "field-input",
        on: {
          change: async () => {
            try {
              await rg.mutate("assign_items", { view_id: "novels", item_ids: ["online:" + bk.book_id], group_id: customGrpSel.value || "" });
              rg.applyShelfFilter();
              showToast(customGrpSel.value ? "已移入自定义书架分组" : "已恢复默认分类");
            } catch (err) {
              showToast("移动失败：" + err.message, 3200);
            }
          },
        },
      },
      h("option", { value: "", selected: !curCustomGid }, "默认（在线书源）"),
      customGroups.map((g) => h("option", { value: g.id, selected: curCustomGid === g.id }, (g.icon || "📁") + " " + g.label))) : null;

      body.append(
        fileInp,
        h("div", { cls: "entity-item" },
          h("div", { cls: "entity-head" }, h("span", null, bk.name), h("span", { cls: "legado-badge accent" }, bk.origin_name)),
          h("div", { cls: "entity-sub" }, (bk.author ? "作者：" + bk.author + " · " : "") + "分组：" + bk.group_name + (bk.total_chapters ? " · 共 " + bk.total_chapters + " 章" : ""))
        ),
        h("div", { cls: "set-row" },
          h("div", { cls: "set-label" }, "自定义书籍封面（支持本地上传或搜图）"),
          h("div", { cls: "cover-preview-row" }, thumb, h("div", { cls: "pill-group" }, searchCoverBtn, uploadCoverBtn, clearCoverBtn))
        ),
        customGrpSel ? h("div", { cls: "legado-card-box" },
          h("label", { cls: "field-label" }, "统一书架自定义分组（与本地书/PC同步）", customGrpSel)
        ) : null,
        h("div", { cls: "legado-card-box" },
          h("label", { cls: "field-label" }, "书架分组", grpInput),
          h("label", { cls: "legado-switch-row" }, h("span", null, "📌 置顶本书"), pinChk),
          h("label", { cls: "legado-switch-row" }, h("span", null, "🔔 允许自动检查更新"), updChk),
          h("div", { cls: "legado-row-inline" }, saveMetaBtn)
        ),
        h("div", { cls: "pill-group" },
          h("button", {
            cls: "btn-primary", type: "button",
            on: { click: () => { closeSheet(); openOnlineBook(bk.book_id, bk.dur_chapter_index); } },
          }, "📖 继续阅读"),
          h("button", {
            cls: "btn-outline", type: "button",
            on: { click: () => openSwitchSourceSheet(bk) },
          }, "🔄 切换书源"),
          h("button", {
            cls: "btn-outline", type: "button",
            on: {
              click: () => {
                if (window.ReaderToolsUI && window.ReaderToolsUI.openCacheBatchSheet) {
                  window.ReaderToolsUI.openCacheBatchSheet(bk, bk.dur_chapter_index || 0);
                }
              },
            },
          }, "💾 批量离线缓存"),
          h("button", {
            cls: "btn-outline", type: "button",
            on: {
              click: () => {
                if (window.ReaderToolsUI && window.ReaderToolsUI.openBookmarksSheet) {
                  window.ReaderToolsUI.openBookmarksSheet(bk);
                }
              },
            },
          }, "🔖 书签"),
          h("button", {
            cls: "btn-outline", type: "button",
            on: {
              click: async () => {
                showToast("正在检查目录更新…", 3000);
                try {
                  const res = await apiPost("/api/reader/shelf/check_updates", { book_ids: [bk.book_id] });
                  await refreshShelfBooks();
                  injectOnlineBooksIntoShelf(true);
                  const hit = Array.isArray(res.updated_books) && res.updated_books[0];
                  showToast(hit ? ("发现 " + hit.added + " 章更新！") : "当前已是最新章节");
                  closeSheet();
                } catch (err) {
                  showToast("检查更新失败：" + err.message, 3200);
                }
              },
            },
          }, "✨ 检查更新"),
          h("a", {
            cls: "btn-outline",
            href: "/api/reader/export_txt?book_id=" + encodeURIComponent(bk.book_id),
            download: bk.name + ".txt",
          }, "📤 导出已缓存 TXT")
        ),
        h("button", {
          cls: "btn-danger", type: "button",
          on: {
            click: async () => {
              if (!window.confirm("确定将《" + bk.name + "》移出书架？")) return;
              try {
                await apiPost("/api/reader/shelf/delete", { book_id: bk.book_id });
                await refreshShelfBooks();
                closeSheet();
                injectOnlineBooksIntoShelf(true);
                const novelsBtn = document.querySelector('.shelf-tab[data-shelf-tab="novels"]');
                if (novelsBtn && !L.shelfBooks.some((x) => x.origin !== "local")) novelsBtn.click();
                showToast("已移出书架");
              } catch (err) {
                showToast("移出失败：" + err.message, 3200);
              }
            },
          },
        }, "🗑️ 从书架移除")
      );
    });
  }

  /* ── Sources Manager Sheet (List / 4-way Import / 5-Entry Debugger) ───────── */

  function countJsonSourcesPreview(rawText) {
    try {
      const cleaned = String(rawText == null ? "" : rawText).replace(/^\uFEFF/, "");
      const parsed = JSON.parse(cleaned);
      if (Array.isArray(parsed)) return parsed.filter((x) => x && typeof x === "object").length;
      if (parsed && typeof parsed === "object") return 1;
      return 0;
    } catch (_) {
      return -1;
    }
  }

  function renderImportReportCard(report) {
    if (!report) return null;
    const c = report.counts || {};
    return h("div", { cls: "legado-import-summary", id: "legadoImportSummary" },
      h("div", { cls: "entity-head" },
        h("span", null, "✅ 导入结果"),
        h("span", { cls: "legado-badge accent" }, "新增 " + Number(report.imported || 0) + " · 更新 " + Number(report.updated || 0) + " · 跳过 " + Number(report.skipped || 0))
      ),
      h("div", { cls: "legado-stat-chips" },
        h("span", { cls: "legado-badge green" }, "🟢 绿 " + Number(c.green || 0)),
        h("span", { cls: "legado-badge yellow" }, "🟡 黄 " + Number(c.yellow || 0)),
        h("span", { cls: "legado-badge red" }, "🔴 红 " + Number(c.red || 0))
      )
    );
  }

  async function openSourceCookieSheet(src, opts) {
    const options = opts || {};
    let existing = "";
    let resolvedLoginUrl = String(src.login_url || "").trim();
    let hasExplicitLogin = Boolean(src.has_login_url);
    let sourceUserAgent = "";
    try {
      const res = await apiGet("/api/legado/sources/cookie?source_url=" + encodeURIComponent(src.source_url));
      existing = String(res.cookie || "");
      if (res.login_url) resolvedLoginUrl = String(res.login_url).trim();
      if (res.has_explicit_login_url !== undefined) hasExplicitLogin = Boolean(res.has_explicit_login_url);
      if (res.user_agent) sourceUserAgent = String(res.user_agent).trim();
    } catch (_) {}
    if (!resolvedLoginUrl) {
      const cleaned = String(src.source_url || "").split("#")[0].trim();
      if (/^https?:\/\//i.test(cleaned)) resolvedLoginUrl = cleaned;
      else if (cleaned && cleaned.includes(".") && !cleaned.includes(" ")) resolvedLoginUrl = "https://" + cleaned;
    }
    const canNativeLogin = Boolean(
      window.AgyAndroid && typeof window.AgyAndroid.openSourceLoginWebView === "function"
    );

    openSheet("🍪 配置书源 Cookie", (body) => {
      const ta = h("textarea", {
        cls: "legado-textarea",
        id: "legadoCookieTextarea",
        placeholder: "粘贴从浏览器复制的 Cookie 字符串（如 sessionid=xxx; token=yyy）…",
        value: existing,
      });

      const persistCookie = async (cookieVal, targetUrlOverride, closeAfter) => {
        const cleanVal = String(cookieVal || "").trim();
        await apiPost("/api/legado/sources/cookie", {
          source_url: src.source_url,
          target_url: String(targetUrlOverride || src.source_url).trim() || src.source_url,
          cookie: cleanVal,
        });
        if (cleanVal) {
          const pairs = cleanVal.split(";").map((x) => x.trim()).filter((x) => x.includes("=")).length;
          showToast("✅ Cookie 已保存并自动注入该书源（" + (pairs ? (pairs + " 项") : "生效中") + "）", 3000);
        } else {
          showToast("已清除该书源 Cookie");
        }
        if (typeof options.onSaved === "function") {
          options.onSaved(cleanVal);
          return;
        }
        if (closeAfter) {
          if (options.fromReaderSheet) closeSheet();
          else openSourcesSheet("list");
        }
      };

      const saveBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        id: "legadoCookieSaveBtn",
        on: {
          click: async () => {
            saveBtn.disabled = true;
            try {
              await persistCookie(ta.value.trim(), src.source_url, true);
            } catch (err) {
              saveBtn.disabled = false;
              showToast("保存 Cookie 失败：" + err.message, 3200);
            }
          },
        },
      }, "💾 保存 Cookie");
      const clearBtn = h("button", {
        cls: "btn-outline",
        type: "button",
        on: {
          click: async () => {
            ta.value = "";
            try {
              await apiPost("/api/legado/sources/cookie", { source_url: src.source_url, cookie: "" });
              showToast("已清除 Cookie");
            } catch (err) {
              showToast("清除失败：" + err.message, 3000);
            }
          },
        },
      }, "清空");
      const backBtn = h("button", {
        cls: "btn-outline",
        type: "button",
        on: {
          click: () => {
            if (options.fromReaderSheet) closeSheet();
            else openSourcesSheet("list");
          },
        },
      }, options.fromReaderSheet ? "关闭" : "← 返回书源列表");

      let nativeLoginBlock = null;
      if (canNativeLogin) {
        const loginUrlInput = h("input", {
          cls: "field-input",
          type: "url",
          id: "legadoNativeLoginUrlInput",
          value: resolvedLoginUrl,
          placeholder: "输入登录页或书源主页 URL（https://…）",
        });
        const nativeLoginBtn = h("button", {
          cls: "btn-primary",
          type: "button",
          id: "legadoNativeLoginBtn",
          on: {
            click: () => {
              const target = String(loginUrlInput.value || "").trim();
              if (!/^https?:\/\//i.test(target)) {
                showToast("请先填写有效的 http:// 或 https:// 登录网址", 3000);
                return;
              }
              nativeLoginBtn.disabled = true;
              nativeLoginBtn.textContent = "⏳ 等待登录返回…";
              window.__agyNativeLoginCookieResult = async (res) => {
                nativeLoginBtn.disabled = false;
                nativeLoginBtn.textContent = "🌐 去登录并自动提取";
                if (!res || res.cancelled) return;
                if (!res.ok) {
                  showToast("登录提取失败：" + String(res.error || "未知错误"), 3400);
                  return;
                }
                const extracted = String(res.cookie || "").trim();
                if (!extracted) {
                  showToast("未检测到 Cookie，请确认已在页面完成登录或验证后再点「提取并返回」", 3800);
                  return;
                }
                ta.value = extracted;
                try {
                  await persistCookie(extracted, res.url || target, false);
                } catch (err) {
                  showToast("已抓取 Cookie 到文本框，但自动保存失败：" + err.message, 3600);
                }
              };
              const launched = window.AgyAndroid.openSourceLoginWebView(
                target,
                String(src.source_url || ""),
                String(src.source_name || "书源登录"),
                sourceUserAgent
              );
              if (!launched) {
                nativeLoginBtn.disabled = false;
                nativeLoginBtn.textContent = "🌐 去登录并自动提取";
                showToast("无法打开内置登录浏览器，请检查网址格式", 3200);
              }
            },
          },
        }, "🌐 去登录并自动提取");
        nativeLoginBlock = h("div", { cls: "legado-login-box" },
          h("div", { cls: "legado-login-box-title" }, hasExplicitLogin ? "📱 Android 一键登录过盾（已识别书源登录页）" : "📱 Android 内置浏览器登录 / 过人机验证"),
          h("div", { cls: "entity-sub" }, "点击下方按钮将弹出内置浏览器；登完账号或过完验证后，点右上角「✓ 提取并返回」即可自动抓下 Cookie 并保存。"),
          loginUrlInput,
          h("div", { cls: "legado-row-inline" }, nativeLoginBtn)
        );
      }

      body.append(...[
        h("div", { cls: "entity-item" },
          h("div", { cls: "entity-head" },
            h("span", null, src.source_name || src.source_url),
            src.health_level ? h("span", { cls: "legado-badge " + src.health_level }, healthLabel(src.health_level)) : null
          ),
          h("div", { cls: "entity-sub" }, src.source_url)
        ),
        nativeLoginBlock,
        h("div", { cls: "entity-sub" },
          canNativeLogin
            ? "也可在下方手动查看/微调 Cookie（仅保存于本机 SQLite，按书源严格隔离）："
            : "提示：Windows 网页端受浏览器同源策略限制，请从浏览器开发者工具复制 Cookie 粘贴到下方（Android 客户端支持内置浏览器一键登录自动提取）；仅存本机且按书源隔离。"
        ),
        ta,
        h("div", { cls: "legado-row-inline" }, saveBtn, clearBtn, backBtn)
      ].filter(Boolean));
    });
  }

  async function openSourcesSheet(initialSubTab, preselectSourceUrl) {
    let subTab = initialSubTab || "list"; // "list" | "import" | "debug"
    let filterQuery = "";
    let filterHealth = "all";
    let filterEnabled = "all"; // "all" | "enabled" | "disabled"
    let batchMode = false;
    const selectedUrls = new Set();
    let checkingAlive = false;
    let displayLimit = 50;
    let debugSourceUrl = preselectSourceUrl || "";
    let debugQuery = "";
    let debugResult = null;
    let debugRunning = false;

    try { await refreshSources(); } catch (err) { showToast("加载书源失败：" + err.message, 3200); }
    if (!debugSourceUrl && L.sources.length) debugSourceUrl = L.sources[0].source_url;

    openSheet("📡 Legado 书源管理", (body) => {
      const renderInner = () => {
        clearEl(body);
        const hc = L.healthCounts || {};
        const topRow = h("div", { cls: "legado-row-between" },
          h("div", { cls: "legado-mode-tabs" },
            ...[
              { id: "list", label: "书源列表 (" + L.sources.length + ")" },
              { id: "import", label: "导入书源" },
              { id: "debug", label: "单步调试" },
            ].map((t) => h("button", {
              cls: "legado-mode-tab" + (subTab === t.id ? " active" : ""),
              type: "button",
              data: { legadoSubtab: t.id },
              on: { click: () => { subTab = t.id; renderInner(); } },
            }, t.label))
          ),
          h("div", { cls: "legado-row-inline" },
            h("a", {
              cls: "legado-btn-sm",
              href: "/api/legado/sources/export",
              download: "legado_sources.json",
              title: "导出全部书源 JSON",
            }, "📤 导出")
          )
        );
        body.append(topRow);

        if (subTab === "list") {
          const statsBar = h("div", { cls: "legado-row-between" },
            h("div", { cls: "legado-stat-chips" },
              ...["all", "green", "yellow", "red"].map((lv) => {
                const label = lv === "all" ? ("全部 " + L.sources.length) : (lv === "green" ? ("🟢 " + (hc.green || 0)) : lv === "yellow" ? ("🟡 " + (hc.yellow || 0)) : ("🔴 " + (hc.red || 0)));
                return h("button", {
                  cls: "legado-cat-pill" + (filterHealth === lv ? " active" : ""),
                  type: "button",
                  on: { click: () => { filterHealth = lv; renderInner(); } },
                }, label);
              })
            ),
            h("button", {
              cls: "legado-btn-sm",
              type: "button",
              data: { legadoAction: "seed-demo-btn" },
              on: {
                click: async () => {
                  try {
                    const res = await apiPost("/api/legado/sources/seed_demo", { force: true });
                    await refreshSources();
                    L.lastImportReport = {
                      imported: res.imported || 0,
                      updated: res.updated || 0,
                      skipped: 0,
                      counts: L.healthCounts,
                    };
                    if (L.discoverActive) renderDiscoverPane();
                    renderInner();
                    showToast("已恢复内置示例源（新增 " + (res.imported || 0) + " / 更新 " + (res.updated || 0) + "）");
                  } catch (err) {
                    showToast("恢复示例源失败：" + err.message, 3200);
                  }
                },
              },
            }, "✨ 恢复示例源")
          );

          const runOptimize = async (opts, okPrefix) => {
            try {
              const res = await apiPost("/api/legado/sources/optimize", opts);
              await refreshSources();
              if (L.discoverActive) renderDiscoverPane();
              renderInner();
              const parts = [];
              if (res.upgraded_to_green) parts.push("升级绿灯 " + res.upgraded_to_green);
              if (res.upgraded_from_red) parts.push("复活红灯 " + res.upgraded_from_red);
              if (res.disabled_red) parts.push("禁用红灯 " + res.disabled_red);
              if (res.deleted_non_text) parts.push("清理非文本 " + res.deleted_non_text);
              showToast((okPrefix || "优化完成") + (parts.length ? "：" + parts.join(" · ") : "（已是最佳状态）"), 3600);
            } catch (err) {
              showToast("优化失败：" + err.message, 3200);
            }
          };

          const runBatch = async (payload, okMsg) => {
            try {
              const res = await apiPost("/api/legado/sources/batch", payload);
              selectedUrls.clear();
              await refreshSources();
              if (L.discoverActive) renderDiscoverPane();
              renderInner();
              showToast((okMsg || "批量操作完成") + "（影响 " + (res.affected || 0) + " 条，剩余 " + (res.remaining || 0) + " 条）", 3200);
            } catch (err) {
              showToast("批量操作失败：" + err.message, 3200);
            }
          };

          const getFilteredItems = () => {
            const q = filterQuery.trim().toLowerCase();
            return L.sources.filter((s) => {
              if (filterHealth !== "all" && s.health_level !== filterHealth) return false;
              if (filterEnabled === "enabled" && !s.enabled) return false;
              if (filterEnabled === "disabled" && s.enabled) return false;
              if (q && !(s.source_name + " " + s.source_group + " " + s.source_url).toLowerCase().includes(q)) return false;
              return true;
            });
          };

          const aliveBtn = h("button", {
            cls: "legado-btn-sm",
            type: "button",
            disabled: checkingAlive || !L.sources.length,
            data: { legadoAction: "check-alive-sources" },
            on: {
              click: async () => {
                const disableDead = window.confirm("并发实测前 60 个启用书源的真实搜书连通性。\n\n点击【确定】：保留活源并自动禁用本次搜不到结果的死源；\n点击【取消】：仅测活并给活源提权，不禁用任何源。");
                checkingAlive = true;
                renderInner();
                try {
                  const res = await apiPost("/api/legado/sources/check_alive", {
                    limit: 60,
                    disable_dead: disableDead,
                  });
                  await refreshSources();
                  if (L.discoverActive) renderDiscoverPane();
                  showToast("实测完成：测 " + (res.tested || 0) + " 个，活源 " + (res.alive_count || 0) + " 个" + (res.disabled_dead ? ("，已禁用死源 " + res.disabled_dead) : ""), 4200);
                } catch (err) {
                  showToast("测活失败：" + err.message, 3200);
                } finally {
                  checkingAlive = false;
                  renderInner();
                }
              },
            },
          }, checkingAlive ? "⏳ 测活中…" : "🩺 实测活源");

          const optBar = h("div", { cls: "legado-opt-bar" },
            h("button", {
              cls: "legado-btn-sm " + (batchMode ? "primary" : ""),
              type: "button",
              id: "legadoBatchToggleBtn",
              on: { click: () => { batchMode = !batchMode; if (!batchMode) selectedUrls.clear(); renderInner(); } },
            }, batchMode ? "✓ 退出批量" : "☑️ 批量编辑"),
            h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              data: { legadoAction: "optimize-sources" },
              on: { click: () => runOptimize({ reinspect: true, disable_red: true, reenable_upgraded: true }, "✨ 书源体检优化完成") },
            }, "✨ 体检优化"),
            aliveBtn,
            h("button", {
              cls: "legado-btn-sm",
              type: "button",
              on: { click: () => runOptimize({ reinspect: false, disable_red: true }, "🚫 已禁用不兼容红灯源") },
            }, "🚫 禁红灯"),
            h("button", {
              cls: "legado-btn-sm danger",
              type: "button",
              id: "legadoClearAllSourcesBtn",
              disabled: !L.sources.length,
              on: {
                click: () => {
                  if (!window.confirm("⚠️ 确定清空全部 " + L.sources.length + " 条书源？\n（书架书籍不会删除，之后可重新导入或恢复示例源）")) return;
                  runBatch({ action: "delete", scope: "all" }, "🗑️ 已清空全部书源");
                },
              },
            }, "🗑️ 清空全部")
          );

          let batchBar = null;
          if (batchMode) {
            const curItems = getFilteredItems();
            const selCount = selectedUrls.size;
            const filterPayload = () => ({
              scope: "filter",
              health: filterHealth === "all" ? "" : filterHealth,
              enabled_filter: filterEnabled === "all" ? "" : (filterEnabled === "enabled"),
              q: filterQuery.trim(),
            });
            batchBar = h("div", { cls: "legado-batch-bar", id: "legadoBatchBar" },
              h("div", { cls: "legado-row-between" },
                h("span", { cls: "set-label" }, "已选 " + selCount + " 条 · 当前筛选共 " + curItems.length + " 条"),
                h("div", { cls: "legado-row-inline" },
                  h("button", {
                    cls: "legado-btn-sm", type: "button",
                    on: { click: () => { curItems.slice(0, displayLimit).forEach((s) => selectedUrls.add(s.source_url)); renderInner(); } },
                  }, "全选本页"),
                  h("button", {
                    cls: "legado-btn-sm", type: "button",
                    on: { click: () => { selectedUrls.clear(); renderInner(); } },
                  }, "取消全选")
                )
              ),
              h("div", { cls: "legado-opt-bar" },
                h("button", {
                  cls: "legado-btn-sm ok", type: "button", disabled: !selCount,
                  on: { click: () => runBatch({ action: "enable", source_urls: Array.from(selectedUrls) }, "✓ 已批量启用") },
                }, "启用选中"),
                h("button", {
                  cls: "legado-btn-sm", type: "button", disabled: !selCount,
                  on: { click: () => runBatch({ action: "disable", source_urls: Array.from(selectedUrls) }, "○ 已批量禁用") },
                }, "禁用选中"),
                h("button", {
                  cls: "legado-btn-sm", type: "button", disabled: !selCount,
                  on: {
                    click: () => {
                      const g = window.prompt("输入新的分组名称（留空则清除分组）：", "");
                      if (g === null) return;
                      runBatch({ action: "set_group", source_urls: Array.from(selectedUrls), new_group: g.trim() }, "🏷️ 已批量修改分组");
                    },
                  },
                }, "改分组"),
                h("button", {
                  cls: "legado-btn-sm danger", type: "button", disabled: !selCount,
                  on: {
                    click: () => {
                      if (!window.confirm("确定删除选中的 " + selCount + " 条书源？")) return;
                      runBatch({ action: "delete", source_urls: Array.from(selectedUrls) }, "🗑️ 已删除选中书源");
                    },
                  },
                }, "删选中(" + selCount + ")"),
                h("button", {
                  cls: "legado-btn-sm danger", type: "button", disabled: !curItems.length,
                  on: {
                    click: () => {
                      if (!window.confirm("确定删除当前筛选命中的全部 " + curItems.length + " 条书源？")) return;
                      runBatch(Object.assign({ action: "delete" }, filterPayload()), "🗑️ 已删除筛选结果");
                    },
                  },
                }, "删筛选全部(" + curItems.length + ")"),
                h("button", {
                  cls: "legado-btn-sm danger", type: "button",
                  on: {
                    click: () => {
                      if (!window.confirm("确定删除全部已禁用书源？")) return;
                      runBatch({ action: "delete", scope: "disabled" }, "🧹 已删全部禁用源");
                    },
                  },
                }, "删全部禁用")
              )
            );
          }

          const stateFilterBar = h("div", { cls: "legado-row-inline" },
            ...[
              { id: "all", label: "全部状态" },
              { id: "enabled", label: "仅已启用" },
              { id: "disabled", label: "仅已禁用" },
            ].map((st) => h("button", {
              cls: "legado-cat-pill" + (filterEnabled === st.id ? " active" : ""),
              type: "button",
              on: { click: () => { filterEnabled = st.id; displayLimit = 50; renderInner(); } },
            }, st.label))
          );

          const qInput = h("input", {
            cls: "field-input",
            type: "search",
            placeholder: "按书源名称、分组或域名筛选…",
            value: filterQuery,
            on: { input: (e) => { filterQuery = e.target.value; displayLimit = 50; drawList(); } },
          });
          const listWrap = h("div", { cls: "legado-source-list", id: "legadoSourceList" });

          const drawList = () => {
            clearEl(listWrap);
            const items = getFilteredItems();
            if (!items.length) {
              listWrap.append(h("div", { cls: "entity-sub" }, L.sources.length ? "当前筛选条件下没有匹配的书源。" : "暂无书源，点击上方「导入书源」或「恢复示例源」开始找书。"));
              return;
            }
            const visible = items.slice(0, displayLimit);
            visible.forEach((src) => {
              const chk = batchMode ? h("input", {
                type: "checkbox",
                cls: "legado-batch-chk",
                checked: selectedUrls.has(src.source_url),
                on: {
                  change: (e) => {
                    if (e.target.checked) selectedUrls.add(src.source_url);
                    else selectedUrls.delete(src.source_url);
                    renderInner();
                  },
                },
              }) : null;
              const toggleBtn = h("button", {
                cls: "legado-btn-sm " + (src.enabled ? "ok" : ""),
                type: "button",
                data: { legadoToggleUrl: src.source_url },
                on: {
                  click: async () => {
                    toggleBtn.disabled = true;
                    try {
                      await apiPost("/api/legado/sources/update", {
                        source_url: src.source_url,
                        enabled: !src.enabled,
                      });
                      await refreshSources();
                      if (L.discoverActive) renderDiscoverPane();
                      renderInner();
                      showToast((!src.enabled ? "已启用：" : "已禁用：") + src.source_name);
                    } catch (err) {
                      toggleBtn.disabled = false;
                      showToast("更新失败：" + err.message, 3200);
                    }
                  },
                },
              }, src.enabled ? "✓ 已启用" : "○ 已禁用");

              const cookieBtn = h("button", {
                cls: "legado-btn-sm" + ((src.has_login_url || (src.health_note || "").includes("Cookie")) ? " primary" : ""),
                type: "button",
                on: { click: () => openSourceCookieSheet(src) },
              }, src.has_login_url ? "🌐 登录/Cookie" : "🍪 Cookie");

              const debugBtn = h("button", {
                cls: "legado-btn-sm",
                type: "button",
                data: { legadoDebugUrl: src.source_url },
                on: {
                  click: () => {
                    debugSourceUrl = src.source_url;
                    debugResult = null;
                    subTab = "debug";
                    renderInner();
                  },
                },
              }, "🧪 调试");

              const delBtn = h("button", {
                cls: "legado-btn-sm danger",
                type: "button",
                data: { legadoDeleteUrl: src.source_url },
                on: {
                  click: async () => {
                    if (!window.confirm("确定删除书源「" + src.source_name + "」？")) return;
                    delBtn.disabled = true;
                    try {
                      await apiPost("/api/legado/sources/delete", { source_url: src.source_url });
                      await refreshSources();
                      if (L.discoverActive) renderDiscoverPane();
                      renderInner();
                      showToast("已删除书源：" + src.source_name);
                    } catch (err) {
                      delBtn.disabled = false;
                      showToast("删除失败：" + err.message, 3200);
                    }
                  },
                },
              }, "删除");

              listWrap.append(h("div", { cls: "legado-source-row" + (src.enabled ? "" : " disabled") + (selectedUrls.has(src.source_url) ? " selected" : ""), data: { sourceUrl: src.source_url } },
                h("div", { cls: "legado-source-head" },
                  h("span", { cls: "legado-row-inline" }, chk, h("span", { cls: "legado-source-name", title: src.source_name }, src.source_name)),
                  h("span", { cls: "legado-badge " + src.health_level }, healthLabel(src.health_level))
                ),
                h("div", { cls: "legado-source-url", title: src.source_url }, (src.source_group ? "[" + src.source_group + "] " : "") + src.source_url),
                src.health_note ? h("div", { cls: "legado-source-note" }, src.health_note) : null,
                h("div", { cls: "legado-row-inline" }, toggleBtn, cookieBtn, debugBtn, delBtn)
              ));
            });

            if (items.length > visible.length) {
              listWrap.append(
                h("div", { cls: "legado-pager-note" }, "已显示 " + visible.length + " / " + items.length + " 条书源"),
                h("button", {
                  cls: "btn-outline",
                  type: "button",
                  on: { click: () => { displayLimit += 80; drawList(); } },
                }, "加载更多 (+80)")
              );
            }
          };

          body.append(...[statsBar, optBar, batchBar, stateFilterBar, qInput, listWrap].filter(Boolean));
          drawList();
          return;
        }

        if (subTab === "import") {
          if (L.lastImportReport) body.append(renderImportReportCard(L.lastImportReport));

          const doImportPayload = async (payload, okMsg) => {
            const res = await apiPost("/api/legado/sources/import", payload);
            L.lastImportReport = {
              imported: res.imported || 0,
              updated: res.updated || 0,
              skipped: res.skipped || 0,
              counts: res.counts || { green: 0, yellow: 0, red: 0 },
            };
            await refreshSources();
            if (L.discoverActive) renderDiscoverPane();
            renderInner();
            showToast(okMsg || ("导入完成：新增 " + (res.imported || 0) + " / 更新 " + (res.updated || 0)));
          };

          // 1. Paste JSON
          const pasteArea = h("textarea", {
            cls: "legado-textarea",
            id: "legadoPasteJsonInput",
            placeholder: '粘贴 Legado 3.0 书源 JSON（支持单个对象或 [...] 数组）…',
          });
          const pasteBtn = h("button", {
            cls: "btn-primary",
            type: "button",
            id: "legadoPasteImportBtn",
            on: {
              click: async () => {
                const rawText = pasteArea.value.trim();
                if (!rawText) { showToast("请先粘贴书源 JSON 内容"); return; }
                pasteBtn.disabled = true;
                try {
                  await doImportPayload({ raw_text: rawText });
                  pasteArea.value = "";
                } catch (err) {
                  showToast("导入失败：" + err.message, 3400);
                } finally {
                  pasteBtn.disabled = false;
                }
              },
            },
          }, "📥 导入粘贴的 JSON");

          // 2. Local File Upload (.json / .txt)
          const fileInput = $("legadoSourceFileInput");
          const filePreviewWrap = h("div", { cls: "set-row" });
          const renderFilePreview = () => {
            clearEl(filePreviewWrap);
            if (!L.pendingFileName) {
              filePreviewWrap.append(h("div", { cls: "entity-sub" }, "支持标准 Legado 导出的 .json / .txt 书源文件，选择后自动预览条数。"));
              return;
            }
            const countTxt = L.pendingFileCount >= 0 ? ("解析到 " + L.pendingFileCount + " 条书源") : "JSON 格式有误，请检查文件内容";
            const confirmFileBtn = h("button", {
              cls: "btn-primary",
              type: "button",
              id: "legadoFileImportBtn",
              disabled: L.pendingFileCount <= 0,
              on: {
                click: async () => {
                  const rawText = String(L.pendingFileText || "").trim();
                  if (!rawText) { showToast("文件内容为空，请重新选择文件"); return; }
                  confirmFileBtn.disabled = true;
                  try {
                    await doImportPayload({ raw_text: rawText }, "文件书源导入完成");
                    L.pendingFileText = "";
                    L.pendingFileName = "";
                    L.pendingFileCount = 0;
                  } catch (err) {
                    showToast("文件导入失败：" + err.message, 3400);
                  } finally {
                    confirmFileBtn.disabled = false;
                  }
                },
              },
            }, "确认导入该文件");
            filePreviewWrap.append(
              h("div", { cls: "legado-file-preview", id: "legadoFilePreviewBox" },
                h("strong", null, "已选文件：" + L.pendingFileName),
                h("span", null, countTxt)
              ),
              confirmFileBtn
            );
          };
          if (fileInput) {
            fileInput.onchange = async (e) => {
              const file = e.target.files && e.target.files[0];
              e.target.value = "";
              if (!file) return;
              try {
                const txt = await file.text();
                L.pendingFileName = file.name;
                L.pendingFileText = txt;
                L.pendingFileCount = countJsonSourcesPreview(txt);
                renderFilePreview();
              } catch (err) {
                showToast("读取本地文件失败：" + err.message, 3200);
              }
            };
          }
          renderFilePreview();

          const pickFileBtn = h("button", {
            cls: "btn-outline",
            type: "button",
            id: "legadoPickFileBtn",
            on: { click: () => { if (fileInput) fileInput.click(); } },
          }, "📂 选择本地 .json / .txt 书源文件");

          // 3. Remote URL Import (supports http(s):// as well as legado:// / yuedu:// deep-links)
          const urlInput = h("input", {
            cls: "field-input",
            id: "legadoRemoteUrlInput",
            type: "text",
            placeholder: "https://... 或粘贴 legado://import/bookSource?src=...",
          });
          const urlBtn = h("button", {
            cls: "btn-outline",
            type: "button",
            id: "legadoUrlImportBtn",
            on: {
              click: async () => {
                const u = urlInput.value.trim();
                if (!u) { showToast("请输入书源远程 URL 或 legado:// 导入链接"); return; }
                if (!/^(?:https?|legado|yuedu):\/\//i.test(u)) { showToast("链接需以 http://、https:// 或 legado:// 开头"); return; }
                urlBtn.disabled = true;
                urlBtn.textContent = "拉取中…";
                try {
                  await doImportPayload({ url: u }, "远程书源导入完成");
                  urlInput.value = "";
                } catch (err) {
                  showToast("远程导入失败：" + err.message, 3400);
                } finally {
                  urlBtn.disabled = false;
                  urlBtn.textContent = "🌐 从 URL 拉取导入";
                }
              },
            },
          }, "🌐 从 URL 拉取导入");

          // 4. Seed Demo Sources
          const demoBtn = h("button", {
            cls: "btn-outline",
            type: "button",
            id: "legadoSeedDemoBtn",
            on: {
              click: async () => {
                demoBtn.disabled = true;
                try {
                  const res = await apiPost("/api/legado/sources/seed_demo", { force: true });
                  await refreshSources();
                  L.lastImportReport = {
                    imported: res.imported || 0,
                    updated: res.updated || 0,
                    skipped: 0,
                    counts: L.healthCounts,
                  };
                  if (L.discoverActive) renderDiscoverPane();
                  renderInner();
                  showToast("已恢复内置示例源（新增 " + (res.imported || 0) + " / 更新 " + (res.updated || 0) + "）");
                } catch (err) {
                  showToast("恢复内置示例源失败：" + err.message, 3200);
                } finally {
                  demoBtn.disabled = false;
                }
              },
            },
          }, "✨ 一键恢复内置示例源");

          body.append(
            h("div", { cls: "legado-card" }, h("div", { cls: "set-label" }, "① 粘贴书源 JSON"), pasteArea, pasteBtn),
            h("div", { cls: "legado-card" }, h("div", { cls: "set-label" }, "② 上传本地书源文件"), pickFileBtn, filePreviewWrap),
            h("div", { cls: "legado-card" }, h("div", { cls: "set-label" }, "③ 远程 URL 导入"), urlInput, urlBtn),
            h("div", { cls: "legado-card" },
              h("div", { cls: "set-label" }, "④ 内置公版示例源（零配置可立即体验）"),
              h("div", { cls: "entity-sub" }, "内置 2 个公版/开源示例书源，恢复后即可测试搜书、发现与单步调试。"),
              demoBtn
            )
          );
          return;
        }

        // Sub-tab 3: 5-Entry Step Debugger
        const debugPicker = createFilterableSourcePicker({
          id: "legadoDebugSourceSelect",
          sources: L.sources,
          selectedUrl: debugSourceUrl,
          labelFn: (s) => s.source_name + " (" + s.health_level + ")",
          placeholder: "🔍 搜索书源名 / 分组 / 网址（共 " + L.sources.length + " 个）…",
          onSelect: (val) => { debugSourceUrl = val; },
        });
        const srcSelect = debugPicker.select;
        const qInp = h("input", {
          cls: "field-input",
          id: "legadoDebugQueryInput",
          type: "text",
          value: debugQuery,
          placeholder: "关键词 / 分类::URL / https://详情 / ++目录 / --正文",
          on: { input: (e) => { debugQuery = e.target.value; } },
        });
        const runBtn = h("button", {
          cls: "btn-primary",
          type: "button",
          id: "legadoDebugRunBtn",
          disabled: debugRunning || !L.sources.length,
          on: {
            click: async () => {
              const su = srcSelect.value || debugSourceUrl;
              const q = qInp.value.trim();
              if (!su) { showToast("请先选择一个书源"); return; }
              if (!q) { showToast("请输入调试关键词或入口指令"); return; }
              debugRunning = true;
              debugQuery = q;
              renderInner();
              try {
                const res = await apiPost("/api/legado/debug", { source_url: su, query: q });
                debugResult = res.result || res;
              } catch (err) {
                debugResult = { ok: false, error: err.message, steps: [] };
                showToast("调试请求失败：" + err.message, 3200);
              } finally {
                debugRunning = false;
                renderInner();
              }
            },
          },
        }, debugRunning ? "调试中…" : "▶ 开始 5 入口单步调试");

        const presets = h("div", { cls: "legado-row-inline" },
          ...[
            { label: "搜书示例", val: "Pride" },
            { label: "发现示例", val: "分类::/explore" },
            { label: "详情URL", val: "https://example.com/book/1" },
            { label: "++目录", val: "++https://example.com/toc/1" },
            { label: "--正文", val: "--https://example.com/ch/1" },
          ].map((ex) => h("button", {
            cls: "legado-cat-pill",
            type: "button",
            on: { click: () => { debugQuery = ex.val; qInp.value = ex.val; } },
          }, ex.label))
        );

        body.append(
          h("div", { cls: "legado-card" },
            h("div", { cls: "set-label" }, "目标书源（严格按 source_url 调用）"),
            L.sources.length ? debugPicker.wrap : h("div", { cls: "entity-sub" }, "当前没有书源，请先导入或恢复内置示例源。"),
            h("div", { cls: "set-label" }, "5 入口语法：关键词 / 名称::发现URL / https://详情URL / ++目录URL / --正文URL"),
            qInp,
            presets,
            runBtn
          )
        );

        if (debugResult) {
          const steps = Array.isArray(debugResult.steps) ? debugResult.steps : [];
          const logBox = h("div", { cls: "legado-source-list", id: "legadoDebugOutput" },
            h("div", { cls: "legado-row-between" },
              h("span", { cls: "set-label" }, "调试结果 · 入口：" + (debugResult.entry_type || "—") + " · 总耗时 " + Number(debugResult.total_ms || 0) + "ms"),
              h("span", { cls: "legado-badge " + (debugResult.ok ? "green" : "red") }, debugResult.ok ? "✓ 通过" : "✕ 存在错误")
            ),
            debugResult.error ? h("div", { cls: "legado-source-note" }, String(debugResult.error)) : null
          );
          steps.forEach((st) => {
            const sampleText = st.sample === undefined || st.sample === null
              ? ""
              : (typeof st.sample === "string" ? st.sample : JSON.stringify(st.sample, null, 2));
            logBox.append(h("div", { cls: "legado-debug-step" + (st.ok ? "" : " fail") },
              h("div", { cls: "legado-row-between" },
                h("strong", null, "[" + (st.stage || "step") + "] " + (st.summary || "")),
                h("span", { cls: "legado-badge " + (st.ok ? "green" : "red") }, (st.ok ? "OK" : "FAIL") + " · " + Number(st.elapsed_ms || 0) + "ms")
              ),
              st.error ? h("div", { cls: "legado-source-note" }, String(st.error)) : null,
              sampleText ? h("pre", { cls: "legado-debug-pre" }, sampleText.slice(0, 600)) : null
            ));
          });
          body.append(logBox);
        }
      };

      renderInner();
    }, "legado-sheet-wide");
  }

  /* ── Discover Tab (Aggregate Search / Explore Categories / Book Detail / Add) ─ */

  function findShelfBook(origin, bookUrl, name) {
    return L.shelfBooks.find((b) => {
      if (bookUrl && b.book_url && b.book_url === bookUrl && (!origin || b.origin === origin)) return true;
      return origin && b.origin === origin && name && b.name === name;
    }) || null;
  }

  function isBookInShelf(origin, bookUrl, name) {
    return Boolean(findShelfBook(origin, bookUrl, name));
  }

  async function promoteTempBookToShelf(bookId, bookName) {
    if (!bookId) return false;
    await apiPost("/api/reader/shelf/update", { book_id: bookId, promote_to_shelf: true });
    if (L.tempOnlineBookId === bookId) L.tempOnlineBookId = "";
    await refreshShelfBooks();
    injectOnlineBooksIntoShelf(true);
    if (L.discoverActive) renderDiscoverPane();
    showToast("已将《" + (bookName || "书籍") + "》加入书架");
    return true;
  }

  function abortActiveSearchStream() {
    if (L.searchAbort) {
      try { L.searchAbort.abort(); } catch (_) {}
      L.searchAbort = null;
    }
  }

  function pauseBackgroundSearch() {
    if (L.searching || L.searchAbort) {
      L.searchRunToken++;
      L.searching = false;
      L.searchPaused = true;
      abortActiveSearchStream();
    }
  }

  async function streamSseSearch(payload, onEvent, signal) {
    const resp = await fetch("/api/legado/search_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
      signal,
    });
    if (!resp.ok) {
      const txt = await resp.text().catch(() => "");
      throw new Error(txt || ("HTTP " + resp.status));
    }
    if (!resp.body || typeof resp.body.getReader !== "function") {
      // Fallback for older WebViews without ReadableStream
      const res = await apiPost("/api/legado/search", payload);
      if (onEvent) onEvent({ type: "done", ...res, fallback_books: res.books || [] });
      return;
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buf = "";
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) !== -1) {
          const frame = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const lines = frame.split("\n");
          for (const line of lines) {
            const t = line.trim();
            if (!t.startsWith("data:")) continue;
            const raw = t.slice(5).trim();
            if (!raw || raw === "[DONE]") continue;
            try {
              const ev = JSON.parse(raw);
              if (onEvent) onEvent(ev);
            } catch (_) {}
          }
        }
      }
    } finally {
      try { reader.releaseLock(); } catch (_) {}
    }
  }

  async function startOnlineReadWithFallback(bookMeta, candidateSources, opts) {
    pauseBackgroundSearch();
    const options = opts || {};
    const name = String(bookMeta.name || bookMeta.title || "未命名").trim();
    const author = String(bookMeta.author || "").trim();
    const kind = String(bookMeta.kind || "").trim();
    const intro = String(bookMeta.intro || "").trim();

    // Deduplicate candidate sources while preserving user-selected source first,
    // then diversify remaining candidates across distinct domains so mirror duplicates don't waste retries.
    const seen = new Set();
    const rawCandidates = [];
    (Array.isArray(candidateSources) ? candidateSources : []).forEach((s) => {
      if (!s) return;
      const su = String(s.source_url || s.origin || "").trim();
      const bu = String(s.book_url || s.bookUrl || "").trim();
      if (!su || !bu) return;
      const key = su + "::" + bu;
      if (seen.has(key)) return;
      seen.add(key);
      rawCandidates.push({
        source_url: su,
        source_name: String(s.source_name || s.originName || s.origin_name || su).trim(),
        book_url: bu,
        toc_url: String(s.toc_url || s.tocUrl || "").trim(),
        cover_url: String(s.cover_url || s.coverUrl || bookMeta.cover_url || bookMeta.coverUrl || "").trim(),
        kind: String(s.kind || bookMeta.kind || "").trim(),
        latest_chapter: String(s.latest_chapter || s.lastChapter || s.latestChapter || "").trim(),
        source_weight: Number(s.source_weight || 0),
        source_host: String(s.source_host || extractUrlHost(bu) || extractUrlHost(su)).toLowerCase(),
        rawIdx: s.rawIdx,
      });
    });
    const candidates = diversifyCandidateSources(rawCandidates);

    if (!candidates.length) {
      showToast("缺少可用书源信息，无法在线阅读", 3000);
      return false;
    }

    // If the user's first selected source is already in shelf, open it directly at saved progress
    const firstExisting = findShelfBook(candidates[0].source_url, candidates[0].book_url, name);
    if (firstExisting && firstExisting.book_id) {
      await openOnlineBook(firstExisting.book_id, Number(firstExisting.dur_chapter_index || 0), { preloadedBook: firstExisting });
      return true;
    }

    const maxTry = Math.min(candidates.length, 8);
    const triedErrors = [];

    for (let i = 0; i < maxTry; i++) {
      const cand = candidates[i];
      if (i === 0) {
        showToast("正在连接「" + cand.source_name + "」进入在线阅读…", 2200);
      } else {
        showToast("前一个书源不可用，自动尝试备用源（" + (i + 1) + "/" + maxTry + "）：" + cand.source_name, 2600);
      }

      // If this fallback candidate is already on shelf, open it directly
      const existing = findShelfBook(cand.source_url, cand.book_url, name);
      if (existing && existing.book_id) {
        try {
          const ch = await fetchOnlineChapterCached(existing.book_id, Number(existing.dur_chapter_index || 0), {
            includeToc: true,
            refresh: false,
            prefetch: true,
            timeoutMs: 18000,
          });
          if (ch && ch.ok !== false && String(ch.content || "").trim()) {
            if (typeof options.onSourcePicked === "function") options.onSourcePicked(cand);
            await openOnlineBook(existing.book_id, Number(ch.index || 0), { preloadedBook: existing, silent: true });
            return true;
          }
          triedErrors.push(cand.source_name + "：章节正文为空");
        } catch (err) {
          triedErrors.push(cand.source_name + "：" + (err.message || "章节加载失败"));
        }
        continue;
      }

      let tempBookId = "";
      try {
        // Create a temporary online-read record (temp_online=true) that NEVER appears on the bookshelf
        const addRes = await apiPost("/api/reader/shelf/add", {
          name,
          author,
          origin: cand.source_url,
          origin_name: cand.source_name,
          book_url: cand.book_url,
          toc_url: cand.toc_url,
          cover_url: cand.cover_url,
          kind: cand.kind || kind,
          intro,
          group_name: "默认",
          fetch_toc: true,
          temp_online: true,
          fast_start: true,
        }, { timeoutMs: 18000 });
        const saved = normBook(addRes.book || cand);
        tempBookId = saved.book_id || "";
        const tocCount = Number(addRes.toc_count || saved.total_chapters || 0);
        if (!tempBookId || tocCount <= 0) {
          const tocReason = String(addRes.toc_error || "").trim();
          triedErrors.push(cand.source_name + "：" + (tocReason ? ("目录获取失败（" + tocReason + "）") : "未解析到章节目录"));
          if (tempBookId && addRes.temp_online !== false) {
            await apiPost("/api/reader/shelf/delete", { book_id: tempBookId }, { timeoutMs: 6000 }).catch(() => {});
          }
          continue;
        }
        const ch = await fetchOnlineChapterCached(tempBookId, 0, {
          includeToc: true,
          refresh: false,
          prefetch: true,
          timeoutMs: 18000,
        });
        if (!ch || ch.ok === false || !String(ch.content || "").trim()) {
          triedErrors.push(cand.source_name + "：首章正文为空（可能需要登录/过盾或书源规则失效）");
          clearBookMemCache(tempBookId);
          if (addRes.temp_online !== false) {
            await apiPost("/api/reader/shelf/delete", { book_id: tempBookId }).catch(() => {});
          }
          continue;
        }
        if (addRes.temp_online !== false) {
          L.tempOnlineBookId = tempBookId;
        }
        if (typeof options.onSourcePicked === "function") options.onSourcePicked(cand);
        if (i > 0) {
          showToast("已自动切换至可用书源「" + cand.source_name + "」开始在线阅读", 2800);
        }
        await openOnlineBook(tempBookId, Number(ch.index || 0), { preloadedBook: saved, silent: true });
        return true;
      } catch (err) {
        triedErrors.push(cand.source_name + "：" + (err.message || "加载失败"));
        if (tempBookId) {
          clearBookMemCache(tempBookId);
          await apiPost("/api/reader/shelf/delete", { book_id: tempBookId }).catch(() => {});
        }
      }
    }

    // All candidate sources failed — bookshelf stays completely clean!
    showToast("当前候选书源均不可用，未加入书架", 3400);
    openSheet("⚠️ 暂无法直接在线阅读 · " + name, (body) => {
      const primaryCand = candidates[0];
      body.append(
        h("div", { cls: "legado-callout warn" }, "已自动尝试 " + maxTry + " 个候选书源，均未能成功拉取目录或首章正文（放心，本书未加入你的书架）。"),
        h("div", { cls: "entity-sub", style: { marginTop: "8px", whiteSpace: "pre-line" } }, triedErrors.slice(0, 8).join("\n")),
        h("div", { cls: "legado-row-inline", style: { marginTop: "12px", flexWrap: "wrap", gap: "8px" } },
          h("button", {
            cls: "legado-btn-sm primary",
            type: "button",
            on: {
              click: async () => {
                try {
                  const seed = candidates[0];
                  const seedRes = await apiPost("/api/reader/shelf/add", {
                    name,
                    author,
                    origin: seed.source_url,
                    origin_name: seed.source_name,
                    book_url: seed.book_url,
                    toc_url: seed.toc_url,
                    cover_url: seed.cover_url,
                    kind,
                    intro,
                    group_name: "默认",
                    fetch_toc: false,
                    temp_online: true,
                  });
                  const tmpBk = normBook(seedRes.book || seed);
                  if (seedRes.temp_online !== false && tmpBk.book_id) {
                    L.tempOnlineBookId = tmpBk.book_id;
                  }
                  openSwitchSourceSheet(tmpBk, { autoOpenAfterSwitch: true });
                } catch (e2) {
                  showToast("打开全库换源失败：" + e2.message, 3000);
                }
              },
            },
          }, "🔄 搜索其他可用书源在线阅读"),
          primaryCand ? h("button", {
            cls: "legado-btn-sm",
            type: "button",
            on: {
              click: () => openSourceCookieSheet(
                { source_url: primaryCand.source_url, source_name: primaryCand.source_name },
                {
                  fromReaderSheet: true,
                  onSaved: () => {
                    closeSheet();
                    startOnlineReadWithFallback(bookMeta, candidates, opts);
                  },
                }
              ),
            },
          }, "🌐 登录 / 配 Cookie 重试") : null,
          h("button", { cls: "legado-btn-sm", type: "button", on: { click: () => closeSheet() } }, "关闭")
        )
      );
    });
    return false;
  }

  async function addBookToShelf(item, opts) {
    const options = opts || {};
    const name = String(item.name || item.title || "").trim();
    const origin = String(item.source_url || item.origin || "").trim();
    const bookUrl = String(item.book_url || item.bookUrl || "").trim();
    if (!name || !origin || !bookUrl) {
      showToast("缺少书名、书源或书籍地址，无法加入书架", 3000);
      return null;
    }
    const res = await apiPost("/api/reader/shelf/add", {
      name,
      author: String(item.author || "").trim(),
      origin,
      origin_name: String(item.source_name || item.origin_name || origin).trim(),
      book_url: bookUrl,
      toc_url: String(item.toc_url || item.tocUrl || "").trim(),
      cover_url: String(item.cover_url || item.coverUrl || "").trim(),
      kind: String(item.kind || "").trim(),
      intro: String(item.intro || "").trim(),
      group_name: String(item.group_name || item.group || "默认").trim() || "默认",
      fetch_toc: options.fetchToc !== false,
    });
    await refreshShelfBooks();
    injectOnlineBooksIntoShelf();
    if (L.discoverActive) renderDiscoverPane();
    const saved = normBook(res.book || item);
    if (!options.silentToast) showToast("已将《" + saved.name + "》加入书架" + (res.toc_count ? ("（共 " + res.toc_count + " 章）") : ""));
    return saved;
  }

  async function openBookDetailSheet(item, sourceUrl, sourceName) {
    const su = String(sourceUrl || item.source_url || item.origin || "").trim();
    const bu = String(item.book_url || item.bookUrl || "").trim();
    const baseName = String(item.name || item.title || "书籍详情").trim();
    if (!su || !bu) { showToast("缺少书源或书籍 URL"); return; }

    openSheet("📖 " + baseName, (body) => {
      body.append(h("div", { cls: "entity-sub" }, "正在拉取书籍详情与目录…"));
    }, "legado-sheet-wide");

    try {
      const res = await apiPost("/api/legado/book_info", { source_url: su, book_url: bu, fetch_toc: true });
      const info = res.book_info || {};
      const chapters = Array.isArray(res.chapters) ? res.chapters : [];
      const merged = {
        name: String(info.name || item.name || item.title || "未命名").trim(),
        author: String(info.author || item.author || "").trim(),
        kind: String(info.kind || item.kind || "").trim(),
        intro: String(info.intro || item.intro || "").trim(),
        cover_url: String(info.cover_url || info.coverUrl || item.cover_url || item.coverUrl || "").trim(),
        toc_url: String(info.toc_url || info.tocUrl || bu).trim(),
        book_url: bu,
        source_url: su,
        source_name: String(sourceName || item.source_name || su).trim(),
      };
      const already = isBookInShelf(su, bu, merged.name);
      const body = $("sheetBody");
      const titleEl = $("sheetTitle");
      if (!body) return;
      if (titleEl) titleEl.textContent = "📖 " + merged.name;
      clearEl(body);

      const coverBox = h("div", { cls: "legado-detail-cover" });
      const proxied = proxyCoverUrl(merged.cover_url, su);
      if (proxied) {
        coverBox.append(h("img", {
          cls: "legado-cover-img",
          src: proxied,
          alt: merged.name,
          on: { error: () => { clearEl(coverBox); coverBox.append(makeTypoCover(merged.name, merged.source_name, chapters.length + " 章", bu)); } },
        }));
      } else {
        coverBox.append(makeTypoCover(merged.name, merged.source_name, chapters.length + " 章", bu));
      }

      const addBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        id: "legadoDetailAddBtn",
        on: {
          click: async () => {
            addBtn.disabled = true;
            addBtn.textContent = "加入中…";
            try {
              await addBookToShelf(merged, { fetchToc: true });
              addBtn.textContent = "✓ 已在书架";
            } catch (err) {
              addBtn.disabled = false;
              addBtn.textContent = "+ 加入书架";
              showToast("加入书架失败：" + err.message, 3200);
            }
          },
        },
      }, already ? "✓ 更新书架信息" : "+ 加入书架");

      const readNowBtn = h("button", {
        cls: "btn-outline",
        type: "button",
        id: "legadoDetailReadBtn",
        on: {
          click: async () => {
            readNowBtn.disabled = true;
            try {
              const candList = Array.isArray(item.sources) && item.sources.length ? item.sources : [merged];
              const ok = await startOnlineReadWithFallback(merged, candList);
              if (ok) closeSheet();
            } finally {
              readNowBtn.disabled = false;
            }
          },
        },
      }, "📖 在线阅读");

      body.append(
        h("div", { cls: "legado-detail-head" },
          coverBox,
          h("div", { cls: "legado-book-info" },
            h("div", { cls: "legado-book-title" }, merged.name),
            h("div", { cls: "legado-book-meta" },
              merged.author ? h("span", null, "作者：" + merged.author) : null,
              merged.kind ? h("span", { cls: "legado-badge" }, merged.kind) : null,
              h("span", { cls: "legado-badge accent" }, merged.source_name)
            ),
            h("div", { cls: "entity-sub" }, "已解析目录：共 " + chapters.length + " 章")
          )
        ),
        h("div", { cls: "legado-row-inline" }, addBtn, readNowBtn),
        merged.intro ? h("div", { cls: "legado-card" }, h("div", { cls: "set-label" }, "内容简介"), h("div", { cls: "legado-detail-intro" }, merged.intro)) : null
      );

      if (chapters.length) {
        const previewList = h("div", { cls: "toc-list" });
        chapters.slice(0, 20).forEach((ch, idx) => {
          previewList.append(h("div", { cls: "toc-item" },
            h("span", null, String(ch.title || ch.name || ("第 " + (idx + 1) + " 章"))),
            h("span", { cls: "toc-item-badge" }, "#" + (idx + 1))
          ));
        });
        body.append(h("div", { cls: "set-label" }, "目录预览（前 " + Math.min(20, chapters.length) + " 章）"), previewList);
      }
    } catch (err) {
      const body = $("sheetBody");
      if (body) {
        clearEl(body);
        const backups = Array.isArray(item.sources)
          ? item.sources.filter((s) => s && (String(s.source_url || "") !== su || String(s.book_url || "") !== bu))
          : [];
        const nextBackup = backups[0] || null;
        body.append(
          h("div", { cls: "legado-source-note" }, "拉取书籍详情失败：" + err.message),
          h("div", { cls: "legado-row-inline", style: { marginTop: "10px", flexWrap: "wrap", gap: "8px" } },
            nextBackup ? h("button", {
              cls: "btn-primary",
              type: "button",
              on: {
                click: () => openBookDetailSheet({
                  ...item,
                  book_url: nextBackup.book_url,
                  source_url: nextBackup.source_url,
                  source_name: nextBackup.source_name,
                  sources: backups,
                }, nextBackup.source_url, nextBackup.source_name),
              },
            }, "🔄 换备用源预览（" + (nextBackup.source_name || "备用源") + "）") : null,
            h("button", {
              cls: "btn-outline",
              type: "button",
              on: {
                click: () => openSourceCookieSheet(
                  { source_url: su, source_name: sourceName || item.source_name || su },
                  { fromReaderSheet: true, onSaved: () => openBookDetailSheet(item, su, sourceName) }
                ),
              },
            }, "🌐 登录 / 配 Cookie"),
            h("button", {
              cls: "btn-outline",
              type: "button",
              on: {
                click: async () => {
                  try {
                    await addBookToShelf({ ...item, source_url: su, source_name: sourceName || item.source_name || su }, { fetchToc: false });
                    closeSheet();
                  } catch (e2) { showToast("加入失败：" + e2.message, 3200); }
                },
              },
            }, "仍直接加入书架")
          )
        );
      }
    }
  }

  function renderResultBookCard(book, opts) {
    const isAggregated = Array.isArray(book.sources) && book.sources.length > 0;
    let selectedSrc = isAggregated ? book.sources[0] : {
      source_url: book.source_url || book.origin || (opts && opts.sourceUrl) || "",
      source_name: book.source_name || book.originName || (opts && opts.sourceName) || "",
      book_url: book.book_url || book.bookUrl || "",
      latest_chapter: book.latest_chapter || book.latestChapter || "",
      cover_url: book.cover_url || book.coverUrl || "",
    };
    const name = String(book.name || book.title || "未命名").trim();
    const author = cleanAuthorDisplay(book.author || "") || String(book.author || "").trim();
    const intro = String(book.intro || "").trim();
    const isExactMatch = Boolean(L.searchKeyword && normTitleKey(name) === normTitleKey(L.searchKeyword));
    const coverWrap = h("div", { cls: "legado-book-cover" });
    const covUrl = proxyCoverUrl(selectedSrc.cover_url || book.cover_url || book.coverUrl, selectedSrc.source_url);
    if (covUrl) {
      coverWrap.append(h("img", {
        cls: "legado-cover-img",
        src: covUrl,
        alt: name,
        loading: "lazy",
        on: { error: () => { clearEl(coverWrap); coverWrap.append(makeTypoCover(name, selectedSrc.source_name || "书源", author, name)); } },
      }));
    } else {
      coverWrap.append(makeTypoCover(name, selectedSrc.source_name || "书源", author, name));
    }

    const srcSelect = isAggregated && book.sources.length > 1
      ? h("select", {
          cls: "legado-select",
          on: { change: (e) => { const idx = Number(e.target.value || 0); if (book.sources[idx]) selectedSrc = book.sources[idx]; } },
        }, ...book.sources.map((s, idx) => h("option", { value: String(idx) }, (s.source_name || s.source_url) + (s.latest_chapter ? (" · " + s.latest_chapter) : ""))))
      : null;

    const inShelf = isBookInShelf(selectedSrc.source_url, selectedSrc.book_url, name);
    const addBtn = h("button", {
      cls: "legado-btn-sm " + (inShelf ? "ok" : "primary"),
      type: "button",
      on: {
        click: async () => {
          addBtn.disabled = true;
          try {
            const saved = await addBookToShelf({
              name,
              author,
              kind: book.kind || "",
              intro,
              cover_url: selectedSrc.cover_url || book.cover_url || "",
              book_url: selectedSrc.book_url,
              source_url: selectedSrc.source_url,
              source_name: selectedSrc.source_name,
            }, { fetchToc: true });
            if (saved) {
              addBtn.textContent = "✓ 已在书架";
              addBtn.className = "legado-btn-sm ok";
            }
          } catch (err) {
            showToast("加入失败：" + err.message, 3200);
          } finally {
            addBtn.disabled = false;
          }
        },
      },
    }, inShelf ? "✓ 已在书架" : "+ 加入书架");

    const detailBtn = h("button", {
      cls: "legado-btn-sm",
      type: "button",
      on: {
        click: () => openBookDetailSheet({
          name, author, kind: book.kind || "", intro,
          cover_url: selectedSrc.cover_url || book.cover_url || "",
          book_url: selectedSrc.book_url,
          source_url: selectedSrc.source_url,
          source_name: selectedSrc.source_name,
          sources: isAggregated ? [selectedSrc, ...book.sources.filter((s) => s !== selectedSrc)] : [selectedSrc],
        }, selectedSrc.source_url, selectedSrc.source_name),
      },
    }, "详情预览");

    const onlineReadBtn = h("button", {
      cls: "legado-btn-sm",
      type: "button",
      on: {
        click: async () => {
          onlineReadBtn.disabled = true;
          const prevLabel = onlineReadBtn.textContent;
          onlineReadBtn.textContent = "加载中…";
          try {
            const orderedSources = isAggregated
              ? [selectedSrc, ...book.sources.filter((s) => s !== selectedSrc)]
              : [selectedSrc];
            await startOnlineReadWithFallback(
              { name, author, kind: book.kind || "", intro, cover_url: selectedSrc.cover_url || book.cover_url || "" },
              orderedSources,
              {
                onSourcePicked: (picked) => {
                  if (!isAggregated || !picked) return;
                  const matchIdx = book.sources.findIndex(
                    (s) => String(s.source_url || "") === picked.source_url && String(s.book_url || "") === picked.book_url
                  );
                  if (matchIdx >= 0) {
                    selectedSrc = book.sources[matchIdx];
                    if (srcSelect) srcSelect.value = String(matchIdx);
                  }
                },
              }
            );
          } finally {
            onlineReadBtn.disabled = false;
            onlineReadBtn.textContent = prevLabel;
          }
        },
      },
    }, "📖 在线阅读");

    return h("div", { cls: "legado-book-item" },
      coverWrap,
      h("div", { cls: "legado-book-info" },
        h("div", { cls: "legado-book-title-row" },
          h("div", { cls: "legado-book-title", title: name }, name),
          h("div", { cls: "legado-row-inline", style: { flexShrink: "0" } },
            isExactMatch ? h("span", { cls: "legado-badge exact" }, "🎯 完全匹配") : null,
            isAggregated ? h("span", { cls: "legado-badge accent" }, book.sources.length + " 源") : (selectedSrc.source_name ? h("span", { cls: "legado-badge" }, selectedSrc.source_name) : null)
          )
        ),
        h("div", { cls: "legado-book-meta" },
          author ? h("span", null, author) : null,
          (selectedSrc.latest_chapter || book.latest_chapter) ? h("span", null, "最新：" + (selectedSrc.latest_chapter || book.latest_chapter)) : null
        ),
        intro ? h("div", { cls: "legado-book-intro" }, intro) : null,
        srcSelect,
        h("div", { cls: "legado-book-actions" }, onlineReadBtn, detailBtn, addBtn)
      )
    );
  }

  async function runAggregateSearch(keyword, opts) {
    const options = opts || {};
    const q = String(keyword || "").trim();
    if (!q) { showToast("请输入书名或作者关键词"); return; }
    const append = Boolean(options.append);
    abortActiveSearchStream();
    const runToken = ++L.searchRunToken;
    L.searchKeyword = q;
    L.discoverMode = "search";
    L.searching = true;
    L.searchPaused = false;
    if (!append) { L.searchBooks = []; L.searchMeta = null; L.searchExactOnly = false; }
    const byKey = new Map();
    L.searchBooks.forEach((b) => {
      const k = normTitleKey(b.name) + "::" + normAuthorKey(b.author);
      byKey.set(k, b);
    });
    let offset = append && L.searchMeta ? Number(L.searchMeta.next_offset || 0) : 0;
    let scannedTotal = append && L.searchMeta ? Number(L.searchMeta.scanned || 0) : 0;
    let hitTotal = append && L.searchMeta ? Number(L.searchMeta.hit_sources || 0) : 0;
    let lastRenderAt = 0;
    let renderTimer = null;
    const scheduleRender = (force) => {
      const now = Date.now();
      if (force || now - lastRenderAt >= 120) {
        if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
        lastRenderAt = now;
        if (runToken === L.searchRunToken && L.discoverActive) renderDiscoverPane();
      } else if (!renderTimer) {
        renderTimer = setTimeout(() => {
          renderTimer = null;
          lastRenderAt = Date.now();
          if (runToken === L.searchRunToken && L.discoverActive) renderDiscoverPane();
        }, 120);
      }
    };
    const mergeBatchBooks = (batch) => {
      if (!Array.isArray(batch) || !batch.length) return false;
      batch.forEach((b) => {
        const cleanAuth = cleanAuthorDisplay(b.author || "") || String(b.author || "").trim();
        b.author = cleanAuth;
        const k = normTitleKey(b.name) + "::" + normAuthorKey(cleanAuth);
        const existing = byKey.get(k);
        if (!existing) {
          byKey.set(k, b);
          L.searchBooks.push(b);
        } else {
          if (!existing.cover_url && b.cover_url) existing.cover_url = b.cover_url;
          if (!existing.intro && b.intro) existing.intro = b.intro;
          if (!existing.latest_chapter && b.latest_chapter) existing.latest_chapter = b.latest_chapter;
          const existSources = Array.isArray(existing.sources) ? existing.sources : [];
          const seenPair = new Set(existSources.map((s) => (s.source_url || "") + "::" + (s.book_url || "")));
          const newSources = Array.isArray(b.sources) ? b.sources : [];
          newSources.forEach((s) => {
            if (!s || !s.book_url) return;
            const pair = (s.source_url || "") + "::" + (s.book_url || "");
            if (!seenPair.has(pair)) { seenPair.add(pair); existSources.push(s); }
          });
          existSources.sort((a, c) => (Number(c.source_weight || 0) - Number(a.source_weight || 0)) || ((c.latest_chapter ? 1 : 0) - (a.latest_chapter ? 1 : 0)));
          existing.sources = existSources;
          existing.source_count = Math.max(Number(existing.source_count || 1), existSources.length);
        }
      });
      sortSearchBooksByRelevance(L.searchBooks, q);
      return true;
    };
    renderDiscoverPane();
    try {
      const isAndroidClient = Boolean(window.AgyAndroid);
      while (runToken === L.searchRunToken && L.discoverActive && !L.searchPaused) {
        const isFirstBatch = offset === 0;
        const payload = {
          keyword: q,
          aggregate: true,
          page: 1,
          source_offset: offset,
          max_sources: isFirstBatch ? 40 : (isAndroidClient ? 80 : 100),
          max_workers: isAndroidClient ? 18 : (isFirstBatch ? 28 : 32),
          per_source_timeout: isFirstBatch ? 3.8 : 4.2,
        };
        if (L.searchGroup) payload.group = L.searchGroup;
        const ac = new AbortController();
        L.searchAbort = ac;
        let batchDone = null;
        let totalEnabled = L.searchMeta ? Number(L.searchMeta.total_enabled || 0) : 0;
        let scannedInBatch = 0;
        let hitsInBatch = 0;
        await streamSseSearch(payload, (ev) => {
          if (runToken !== L.searchRunToken || !L.discoverActive || L.searchPaused) return;
          if (ev.type === "start") {
            totalEnabled = Number(ev.total_enabled_sources || totalEnabled || 0);
            L.searchMeta = {
              scanned: scannedTotal,
              hit_sources: hitTotal,
              total_enabled: totalEnabled,
              next_offset: Number(ev.next_offset || offset),
              has_more: Boolean(ev.has_more_sources),
            };
            scheduleRender(true);
          } else if (ev.type === "result") {
            scannedInBatch = Number(ev.checked || scannedInBatch + 1);
            if (ev.hit) hitsInBatch++;
            const gotBooks = mergeBatchBooks(ev.books);
            L.searchMeta = {
              scanned: scannedTotal + scannedInBatch,
              hit_sources: hitTotal + hitsInBatch,
              total_enabled: totalEnabled || (scannedTotal + scannedInBatch),
              next_offset: offset + scannedInBatch,
              has_more: true,
            };
            scheduleRender(gotBooks);
          } else if (ev.type === "done") {
            if (Array.isArray(ev.fallback_books)) mergeBatchBooks(ev.fallback_books);
            batchDone = ev;
          }
        }, ac.signal);
        if (L.searchAbort === ac) L.searchAbort = null;
        if (runToken !== L.searchRunToken || !L.discoverActive || L.searchPaused) break;
        const scannedNow = Number((batchDone && batchDone.scanned_sources) || scannedInBatch || 0);
        scannedTotal += scannedNow;
        hitTotal += Number((batchDone && batchDone.hit_sources_count) != null ? batchDone.hit_sources_count : hitsInBatch);
        const nextOff = Number((batchDone && batchDone.next_offset) || (offset + scannedNow));
        const hasMore = Boolean(batchDone && batchDone.has_more_sources) && scannedNow > 0 && nextOff > offset;
        L.searchMeta = {
          scanned: scannedTotal,
          hit_sources: hitTotal,
          total_enabled: Number((batchDone && batchDone.total_enabled_sources) || totalEnabled || scannedTotal),
          next_offset: nextOff,
          has_more: hasMore,
        };
        offset = nextOff;
        scheduleRender(true);
        if (!hasMore) break;
      }
      if (runToken === L.searchRunToken && !L.searchBooks.length && !L.searchPaused) {
        showToast("已扫完书源，未搜到匹配结果，可尝试换个关键词或检查书源", 3200);
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        // user stopped or re-searched
      } else if (runToken === L.searchRunToken) {
        if (!L.searchBooks.length) L.searchBooks = [];
        showToast("搜书失败：" + err.message, 3400);
      }
    } finally {
      if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
      if (runToken === L.searchRunToken) {
        L.searchAbort = null;
        L.searching = false;
        renderDiscoverPane();
      }
    }
  }

  async function loadExploreCategories(sourceUrl) {
    const su = String(sourceUrl || "").trim();
    L.exploreSourceUrl = su;
    L.exploreCategories = [];
    L.exploreSelectedUrl = "";
    L.exploreBooks = [];
    L.explorePage = 1;
    if (!su) { renderDiscoverPane(); return; }
    L.exploreLoading = true;
    renderDiscoverPane();
    try {
      const res = await apiGet("/api/legado/explore/categories?source_url=" + encodeURIComponent(su));
      const cats = Array.isArray(res.categories) ? res.categories : [];
      L.exploreCategories = cats.filter((c) => c && (c.url || c.explore_url));
      if (L.exploreCategories.length) {
        const firstUrl = L.exploreCategories[0].url || L.exploreCategories[0].explore_url;
        L.exploreLoading = false;
        await loadExploreBooks(su, firstUrl, 1);
        return;
      }
    } catch (err) {
      showToast("加载发现分类失败：" + err.message, 3200);
    }
    L.exploreLoading = false;
    renderDiscoverPane();
  }

  async function loadExploreBooks(sourceUrl, exploreUrl, page) {
    const su = String(sourceUrl || L.exploreSourceUrl || "").trim();
    const eu = String(exploreUrl || "").trim();
    if (!su || !eu) return;
    L.exploreSelectedUrl = eu;
    L.explorePage = Math.max(1, Number(page || 1));
    L.exploreLoading = true;
    renderDiscoverPane();
    try {
      const res = await apiGet(
        "/api/legado/explore/books?source_url=" + encodeURIComponent(su) +
        "&explore_url=" + encodeURIComponent(eu) +
        "&page=" + encodeURIComponent(String(L.explorePage))
      );
      L.exploreBooks = Array.isArray(res.books) ? res.books : [];
    } catch (err) {
      L.exploreBooks = [];
      showToast("加载发现书单失败：" + err.message, 3200);
    } finally {
      L.exploreLoading = false;
      renderDiscoverPane();
    }
  }

  function renderDiscoverPane() {
    const pane = $("legadoDiscoverPane");
    if (!pane) return;
    clearEl(pane);

    const enabledCount = L.sources.filter((s) => s.enabled).length;
    const searchInput = h("input", {
      cls: "field-input",
      id: "legadoSearchInput",
      type: "search",
      placeholder: "全网书源聚合搜书（书名 / 作者）…",
      value: L.searchKeyword,
      on: {
        input: (e) => { L.searchKeyword = e.target.value; },
        keydown: (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); runAggregateSearch(searchInput.value); } },
      },
    });
    const searchBtn = h("button", {
      cls: "btn-primary",
      type: "button",
      id: "legadoSearchBtn",
      disabled: L.searching,
      on: { click: () => runAggregateSearch(searchInput.value) },
    }, L.searching ? "搜索中…" : "搜索");

    const modeTabs = h("div", { cls: "legado-mode-tabs" },
      h("button", {
        cls: "legado-mode-tab" + (L.discoverMode === "search" ? " active" : ""),
        type: "button",
        on: { click: () => { L.discoverMode = "search"; renderDiscoverPane(); } },
      }, "🔍 聚合搜书"),
      h("button", {
        cls: "legado-mode-tab" + (L.discoverMode === "explore" ? " active" : ""),
        type: "button",
        on: {
          click: () => {
            L.discoverMode = "explore";
            if (L.exploreSourceUrl && !L.exploreCategories.length && !L.exploreLoading) {
              loadExploreCategories(L.exploreSourceUrl);
            } else {
              renderDiscoverPane();
            }
          },
        },
      }, "🧭 发现分类")
    );

    pane.append(
      h("div", { cls: "legado-card" },
        h("div", { cls: "legado-search-bar" }, searchInput, searchBtn),
        h("div", { cls: "legado-row-between" },
          modeTabs,
          h("div", { cls: "legado-row-inline" },
            h("span", { cls: "legado-badge" }, "已启用 " + enabledCount + "/" + L.sources.length + " 源"),
            h("button", {
              cls: "legado-btn-sm",
              type: "button",
              on: { click: () => openSourcesSheet("list") },
            }, "📡 管理书源")
          )
        )
      )
    );

    if (L.discoverMode === "search") {
      const meta = L.searchMeta;
      const groups = Array.from(new Set(L.sources.filter((s) => s.enabled && s.source_group).map((s) => s.source_group.split(/[,，;；]/)[0].trim()).filter(Boolean))).slice(0, 24);
      if (groups.length > 1) {
        const grpSel = h("select", {
          cls: "legado-select",
          on: { change: (e) => { L.searchGroup = e.target.value; } },
        },
          h("option", { value: "", selected: !L.searchGroup }, "全部分组书源（高权活源优先）"),
          ...groups.map((g) => h("option", { value: g, selected: L.searchGroup === g }, "仅搜分组：" + g))
        );
        pane.append(h("div", { cls: "legado-row-between", style: { marginBottom: "8px" } }, grpSel));
      }
      if (L.searching && !L.searchBooks.length) {
        const progTxt = meta
          ? ("⏳ 正在自动扫描全部书源：已扫 " + meta.scanned + "/" + meta.total_enabled + " 个启用源，请稍候…")
          : ("⏳ 正在并发搜索全部已启用书源（共 " + enabledCount + " 个，每批 80 源自动连续加载）…");
        pane.append(h("div", { cls: "legado-card" },
          h("div", { cls: "legado-row-between" },
            h("div", { cls: "entity-sub" }, progTxt),
            h("button", {
              cls: "legado-btn-sm danger",
              type: "button",
              on: { click: () => { pauseBackgroundSearch(); renderDiscoverPane(); } },
            }, "⏹ 停止")
          )
        ));
        return;
      }
      if (meta) {
        const statusTxt = L.searching
          ? ("⏳ 自动加载中：已扫 " + meta.scanned + "/" + meta.total_enabled + " 源 · 命中 " + meta.hit_sources + " 源 · 共 " + L.searchBooks.length + " 本")
          : (meta.has_more
              ? ("已暂停：已扫 " + meta.scanned + "/" + meta.total_enabled + " 源 · 命中 " + meta.hit_sources + " 源 · 共 " + L.searchBooks.length + " 本")
              : ("✓ 已扫完全部 " + meta.total_enabled + " 个启用源 · 命中 " + meta.hit_sources + " 源 · 共 " + L.searchBooks.length + " 本"));
        const actBtn = L.searching
          ? h("button", {
              cls: "legado-btn-sm danger",
              type: "button",
              on: { click: () => { pauseBackgroundSearch(); renderDiscoverPane(); } },
            }, "⏹ 停止加载")
          : (meta.has_more ? h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: { click: () => runAggregateSearch(L.searchKeyword, { append: true }) },
            }, "▶ 继续加载剩余") : null);
        pane.append(h("div", { cls: "legado-row-between", style: { marginBottom: "8px" } },
          h("span", { cls: "entity-sub" }, statusTxt),
          actBtn
        ));
      }
      if (!L.searchBooks.length) {
        pane.append(h("div", { cls: "shelf-empty" },
          h("div", { cls: "shelf-empty-title" }, L.searchKeyword ? ("未找到「" + L.searchKeyword + "」相关结果") : "发现好书 · 聚合找书 🔍"),
          h("div", { cls: "shelf-empty-desc" }, L.sources.length ? "输入书名或作者即可并发聚合搜索（高权活源优先）；如果大书源包里死源太多，建议先在「📡 书源」点「🩺 实测活源」或清理失效源。" : "当前还没有导入书源，点击下方按钮可导入 Legado 3.0 书源或恢复内置示例源。"),
          h("div", { cls: "shelf-empty-actions" },
            meta && meta.has_more ? h("button", { cls: "btn-primary", type: "button", on: { click: () => runAggregateSearch(L.searchKeyword, { append: true }) } }, "🔍 继续搜下一批书源") : h("button", { cls: "btn-primary", type: "button", on: { click: () => openSourcesSheet("import") } }, "📥 导入书源"),
            h("button", { cls: "btn-outline", type: "button", on: { click: () => openSourcesSheet("list") } }, "🩺 测活/管理书源")
          )
        ));
        return;
      }
      const exactMatches = L.searchKeyword
        ? L.searchBooks.filter((b) => normTitleKey(b.name) === normTitleKey(L.searchKeyword))
        : [];
      const shownBooks = (L.searchExactOnly && exactMatches.length) ? exactMatches : L.searchBooks;
      if (exactMatches.length && L.searchBooks.length > exactMatches.length) {
        pane.append(h("div", { cls: "legado-row-inline", style: { marginBottom: "8px" } },
          h("button", {
            cls: "legado-cat-pill" + (!L.searchExactOnly ? " active" : ""),
            type: "button",
            on: { click: () => { L.searchExactOnly = false; renderDiscoverPane(); } },
          }, "全部结果 (" + L.searchBooks.length + ")"),
          h("button", {
            cls: "legado-cat-pill" + (L.searchExactOnly ? " active" : ""),
            type: "button",
            id: "legadoExactOnlyBtn",
            on: { click: () => { L.searchExactOnly = true; renderDiscoverPane(); } },
          }, "🎯 仅看完全匹配 (" + exactMatches.length + ")")
        ));
      }
      const list = h("div", { cls: "legado-book-list", id: "legadoSearchResults" });
      shownBooks.forEach((b) => list.append(renderResultBookCard(b)));
      pane.append(list);
      if (meta && meta.has_more && !L.searching) {
        pane.append(h("div", { cls: "legado-pager-bar" },
          h("button", {
            cls: "btn-outline",
            type: "button",
            on: { click: () => runAggregateSearch(L.searchKeyword, { append: true }) },
          }, "▶ 继续加载剩余书源（已扫 " + meta.scanned + "/" + meta.total_enabled + "）")
        ));
      }
      return;
    }

    // Explore mode
    const exploreCard = h("div", { cls: "legado-card" });
    if (!L.sources.length) {
      exploreCard.append(
        h("div", { cls: "entity-sub" }, "暂无可用书源，请先导入书源或恢复内置示例源。"),
        h("button", { cls: "btn-primary", type: "button", on: { click: () => openSourcesSheet("import") } }, "📥 去导入书源")
      );
      pane.append(exploreCard);
      return;
    }

    const explorePicker = createFilterableSourcePicker({
      id: "legadoExploreSourceSelect",
      sources: L.sources,
      selectedUrl: L.exploreSourceUrl,
      labelFn: (s) => s.source_name + (s.source_group ? " · " + s.source_group : ""),
      placeholder: "🔍 筛选发现书源（共 " + L.sources.length + " 个）…",
      onSelect: (val) => { if (val) loadExploreCategories(val); },
    });
    exploreCard.append(
      h("div", { cls: "legado-row-between" },
        h("span", { cls: "set-label" }, "选择书源"),
        h("button", { cls: "legado-btn-sm", type: "button", on: { click: () => loadExploreCategories(L.exploreSourceUrl) } }, "↻ 刷新分类")
      ),
      explorePicker.wrap
    );

    if (L.exploreCategories.length) {
      const pills = h("div", { cls: "legado-cat-pills" });
      L.exploreCategories.forEach((c) => {
        const u = c.url || c.explore_url || "";
        pills.append(h("button", {
          cls: "legado-cat-pill" + (u === L.exploreSelectedUrl ? " active" : ""),
          type: "button",
          on: { click: () => loadExploreBooks(L.exploreSourceUrl, u, 1) },
        }, String(c.title || c.name || "分类")));
      });
      exploreCard.append(pills);
    } else if (!L.exploreLoading) {
      exploreCard.append(h("div", { cls: "entity-sub" }, "该书源未配置发现分类，可切换其他书源或使用聚合搜书。"));
    }
    pane.append(exploreCard);

    if (L.exploreLoading) {
      pane.append(h("div", { cls: "legado-card" }, h("div", { cls: "entity-sub" }, "正在加载发现书单…")));
      return;
    }
    if (L.exploreBooks.length) {
      const curSrc = L.sources.find((s) => s.source_url === L.exploreSourceUrl);
      const list = h("div", { cls: "legado-book-list", id: "legadoExploreResults" });
      L.exploreBooks.forEach((b) => list.append(renderResultBookCard(b, {
        sourceUrl: L.exploreSourceUrl,
        sourceName: curSrc ? curSrc.source_name : L.exploreSourceUrl,
      })));
      pane.append(
        list,
        h("div", { cls: "legado-pager-bar" },
          h("button", { cls: "legado-btn-sm", type: "button", disabled: L.explorePage <= 1, on: { click: () => loadExploreBooks(L.exploreSourceUrl, L.exploreSelectedUrl, L.explorePage - 1) } }, "← 上一页"),
          h("span", { cls: "entity-sub" }, "第 " + L.explorePage + " 页"),
          h("button", { cls: "legado-btn-sm", type: "button", on: { click: () => loadExploreBooks(L.exploreSourceUrl, L.exploreSelectedUrl, L.explorePage + 1) } }, "下一页 →")
        )
      );
    }
  }

  /* ── Online Book Reader & Source Switching ────────────────────────────────── */

  function isOnlineReading() {
    const rv = $("readerView");
    return Boolean(L.onlineBook && rv && !rv.classList.contains("hidden") && rv.dataset.legadoOnline === "1");
  }

  function closeOnlineMore() {
    L.onlineMoreOpen = false;
    const pop = $("morePopover");
    if (pop) { pop.classList.add("hidden"); pop.setAttribute("aria-hidden", "true"); }
  }

  function setOnlineMenuVisible(flag) {
    if (!isOnlineReading()) return;
    L.onlineMenuVisible = Boolean(flag);
    window.__agyOnlineMenuVisible = L.onlineMenuVisible;
    if (!L.onlineMenuVisible) closeOnlineMore();
    ["readerTopBar", "readerBottomBar"].forEach((id) => {
      const el = $(id);
      if (el) {
        el.classList.toggle("visible", L.onlineMenuVisible);
        el.setAttribute("aria-hidden", String(!L.onlineMenuVisible));
      }
    });
    if (typeof window.__agySyncNativeBars === "function") window.__agySyncNativeBars();
    if (L.onlineMenuVisible) renderOnlineBottomBar();
  }

  function getSavedPageMode() {
    if (window.__agyReaderPrefs && typeof window.__agyReaderPrefs.getPageMode === "function") {
      return window.__agyReaderPrefs.getPageMode();
    }
    try {
      const p = JSON.parse(localStorage.getItem("agy_reader_prefs_v1") || "null");
      if (p && ["scroll", "slide", "cover", "none"].includes(p.pageMode)) return p.pageMode;
    } catch (_) {}
    return "scroll";
  }

  function savePageModePref(mode) {
    if (window.__agyReaderPrefs && typeof window.__agyReaderPrefs.setPageMode === "function") {
      window.__agyReaderPrefs.setPageMode(mode);
      return;
    }
    try {
      const p = JSON.parse(localStorage.getItem("agy_reader_prefs_v1") || "{}") || {};
      p.pageMode = mode;
      localStorage.setItem("agy_reader_prefs_v1", JSON.stringify(p));
    } catch (_) {}
  }

  function injectOnlinePageModeIntoSettings() {
    if (!isOnlineReading() || !window.ReaderPager) return;
    setTimeout(() => {
      const body = $("sheetBody");
      if (!body || body.querySelector("[data-online-pagemode-row]")) return;
      const curMode = getSavedPageMode();
      const modes = [
        { id: "scroll", label: "上下滚动" },
        { id: "slide", label: "左右平移" },
        { id: "cover", label: "左右覆盖" },
        { id: "none", label: "无动画" },
      ];
      const grp = h("div", { cls: "seg-group" });
      modes.forEach((m) => {
        const b = h("button", {
          cls: "seg-btn" + (curMode === m.id ? " active" : ""),
          type: "button",
          on: {
            click: () => {
              savePageModePref(m.id);
              grp.querySelectorAll(".seg-btn").forEach((x) => x.classList.remove("active"));
              b.classList.add("active");
              window.ReaderPager.setActive(true);
              window.ReaderPager.setMode(m.id);
              if (m.id !== "scroll") {
                requestAnimationFrame(() => window.ReaderPager.layout("first"));
              }
            },
          },
        }, m.label);
        grp.append(b);
      });
      body.append(h("div", { cls: "setting-row", data: { onlinePagemodeRow: "1" } },
        h("div", { cls: "setting-label" }, "翻页模式"),
        grp
      ));
    }, 20);
  }

  function getOnlineScrollRatio() {
    if (window.ReaderPager && window.ReaderPager.isPaged()) {
      return Number(window.ReaderPager.getRatio() || 0);
    }
    const y = window.scrollY || document.documentElement.scrollTop || (document.body ? document.body.scrollTop : 0) || 0;
    const maxS = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    if (maxS <= 10) return 0;
    return Math.min(1, Math.max(0, y / maxS));
  }

  function flushOnlineReadingStats(finishedDelta) {
    if (!L.onlineBook) return;
    const now = Date.now();
    const sec = L.readStartAt ? Math.max(0, Math.min(3600, Math.round((now - L.readStartAt) / 1000))) : 0;
    L.readStartAt = now;
    const chars = finishedDelta && L.onlineChapter ? String(L.onlineChapter.content || "").length : 0;
    if (sec < 3 && !finishedDelta) return;
    apiPost("/api/reader/stats/record", {
      book_id: L.onlineBook.book_id,
      read_seconds: sec,
      chars_read: chars,
      chapters_finished: finishedDelta ? 1 : 0,
    }).catch(() => {});
  }

  function clearBookMemCache(bookId) {
    if (!bookId) {
      L.chapterMemCache.clear();
      L.chapterInFlight.clear();
      L.onlineTocBookId = "";
      return;
    }
    const prefix = String(bookId) + "#";
    Array.from(L.chapterMemCache.keys()).forEach((k) => { if (k.startsWith(prefix)) L.chapterMemCache.delete(k); });
    Array.from(L.chapterInFlight.keys()).forEach((k) => { if (k.startsWith(prefix)) L.chapterInFlight.delete(k); });
    if (L.onlineTocBookId === bookId) { L.onlineTocBookId = ""; L.onlineToc = []; }
  }

  function putChapterMemCache(bookId, idx, data) {
    if (!bookId || data === null || data === undefined) return;
    const key = String(bookId) + "#" + String(idx);
    L.chapterMemCache.delete(key);
    L.chapterMemCache.set(key, data);
    while (L.chapterMemCache.size > 36) {
      const oldest = L.chapterMemCache.keys().next().value;
      if (oldest === undefined) break;
      L.chapterMemCache.delete(oldest);
    }
  }

  function fetchOnlineChapterCached(bookId, idx, opts) {
    const o = opts || {};
    const safeIdx = Math.max(0, Number(idx || 0));
    const key = String(bookId) + "#" + String(safeIdx);
    const needToc = Boolean(o.includeToc) && L.onlineTocBookId !== bookId;
    if (!o.refresh && !needToc && L.chapterMemCache.has(key)) {
      return Promise.resolve(L.chapterMemCache.get(key));
    }
    if (!o.refresh && !needToc && L.chapterInFlight.has(key)) {
      return L.chapterInFlight.get(key);
    }
    const qs = "?book_id=" + encodeURIComponent(bookId) +
      "&index=" + encodeURIComponent(String(safeIdx)) +
      (needToc ? "&include_toc=1" : "") +
      (o.refresh ? "&refresh=1" : "") +
      (o.prefetch ? "&prefetch=1" : "");
    const p = apiGet("/api/reader/chapter" + qs, { timeoutMs: Number(o.timeoutMs || 16000) }).then((ch) => {
      if (ch && ch.ok !== false) {
        if (Array.isArray(ch.toc) && ch.toc.length) {
          L.onlineToc = ch.toc;
          L.onlineTocBookId = bookId;
        }
        // Store a slim copy without redundant full TOC array in per-chapter memory cache
        const slim = Object.assign({}, ch);
        delete slim.toc;
        putChapterMemCache(bookId, safeIdx, slim);
      }
      return ch;
    }).finally(() => {
      if (L.chapterInFlight.get(key) === p) L.chapterInFlight.delete(key);
    });
    if (!o.refresh && !needToc) L.chapterInFlight.set(key, p);
    return p;
  }

  function preloadNextOnlineChapter(bookId, nextIndex, totalChapters) {
    if (!bookId || nextIndex === null || nextIndex === undefined) return;
    const start = Math.max(0, Number(nextIndex));
    const total = Number(totalChapters || L.onlineToc.length || 0);
    const maxCount = 3;
    const indices = [];
    for (let i = 0; i < maxCount; i++) {
      const idx = start + i;
      if (total > 0 && idx >= total) break;
      const key = String(bookId) + "#" + String(idx);
      if (!L.chapterMemCache.has(key) && !L.chapterInFlight.has(key)) {
        indices.push(idx);
      }
    }
    if (!indices.length) return;
    // Prefetch N+1 immediately, then N+2 / N+3 slightly staggered so UI stays silky smooth
    indices.forEach((idx, pos) => {
      const run = () => {
        if (!isOnlineReading() || !L.onlineBook || L.onlineBook.book_id !== bookId) return;
        fetchOnlineChapterCached(bookId, idx, { includeToc: false, prefetch: pos === 0 }).catch(() => {});
      };
      if (pos === 0) run();
      else setTimeout(run, pos * 220);
    });
  }

  async function saveOnlineProgressNow() {
    if (!isOnlineReading() || !L.onlineBook || !L.onlineChapter) return;
    if (L.onlineSaveTimer) { clearTimeout(L.onlineSaveTimer); L.onlineSaveTimer = null; }
    try {
      await apiPost("/api/reader/progress", {
        book_id: L.onlineBook.book_id,
        chapter_index: Number(L.onlineChapter.index || 0),
        scroll_ratio: getOnlineScrollRatio(),
        chapter_title: String(L.onlineChapter.title || ""),
      });
    } catch (_) {}
  }

  function scheduleOnlineProgressSave() {
    if (!isOnlineReading()) return;
    if (L.onlineSaveTimer) clearTimeout(L.onlineSaveTimer);
    L.onlineSaveTimer = setTimeout(saveOnlineProgressNow, 1200);
  }

  function renderOnlineBottomBar() {
    const bar = $("readerBottomBar");
    if (!bar || !L.onlineBook || !L.onlineChapter) return;
    clearEl(bar);
    const ch = L.onlineChapter;
    const total = Math.max(1, Number(ch.total_chapters || L.onlineToc.length || 1));
    const curIdx = Math.max(0, Number(ch.index || 0));
    const hasPrev = ch.prev_index !== null && ch.prev_index !== undefined;
    const hasNext = ch.next_index !== null && ch.next_index !== undefined;

    const prevTitle = h("span", { cls: "chapter-scrub-preview-title" }, ch.title || ("第 " + (curIdx + 1) + " 章"));
    const prevPct = h("span", { cls: "chapter-scrub-preview-pct" }, Math.round(((curIdx + 1) / total) * 100) + "%");
    const scrub = h("input", {
      cls: "chapter-scrub-range",
      type: "range",
      min: "0",
      max: String(Math.max(0, total - 1)),
      step: "1",
      value: String(curIdx),
      on: {
        input: (e) => {
          const idx = Math.max(0, Math.min(total - 1, Number(e.target.value || 0)));
          const item = L.onlineToc[idx];
          prevTitle.textContent = (item && item.title) || ("第 " + (idx + 1) + " 章");
          prevPct.textContent = Math.round(((idx + 1) / total) * 100) + "%";
        },
        change: (e) => {
          const idx = Math.max(0, Math.min(total - 1, Number(e.target.value || 0)));
          if (idx !== curIdx) openOnlineBook(L.onlineBook.book_id, idx);
        },
      },
    });

    bar.append(
      h("div", { cls: "chapter-scrub-wrap" },
        h("div", { cls: "chapter-scrub-preview" }, prevTitle, prevPct),
        h("div", { cls: "chapter-scrub-row" },
          h("button", { cls: "scrub-step-btn", type: "button", disabled: !hasPrev, on: { click: () => { if (hasPrev) openOnlineBook(L.onlineBook.book_id, ch.prev_index); } } }, "上一章"),
          scrub,
          h("button", { cls: "scrub-step-btn", type: "button", disabled: !hasNext, on: { click: () => { if (hasNext) openOnlineBook(L.onlineBook.book_id, ch.next_index); } } }, "下一章")
        )
      ),
      h("div", { cls: "float-bottom-nav" },
        h("button", { cls: "float-nav-btn", type: "button", data: { legadoAction: "online-toc" } }, h("span", { cls: "float-nav-ico" }, "📑"), h("span", null, "目录")),
        h("button", { cls: "float-nav-btn", type: "button", data: { action: "toggle-tts" } }, h("span", { cls: "float-nav-ico" }, "🎧"), h("span", null, "听书")),
        h("button", { cls: "float-nav-btn", type: "button", data: { legadoAction: "open-switch-source" } }, h("span", { cls: "float-nav-ico" }, "🔄"), h("span", null, "换源")),
        h("button", { cls: "float-nav-btn", type: "button", data: { action: "toggle-day-night" } }, h("span", { cls: "float-nav-ico" }, "🌙"), h("span", null, "明暗")),
        h("button", { cls: "float-nav-btn", type: "button", data: { action: "open-settings" } }, h("span", { cls: "float-nav-ico" }, "Aa"), h("span", null, "设置"))
      )
    );
  }

  function renderOnlineChapter() {
    const bk = L.onlineBook;
    const ch = L.onlineChapter;
    if (!bk || !ch) return;
    const total = Math.max(1, Number(ch.total_chapters || L.onlineToc.length || 1));
    const idx1 = Number(ch.index || 0) + 1;
    const pct = Math.min(100, Math.max(1, Math.round((idx1 / total) * 100)));
    const title = ch.title || ("第 " + idx1 + " 章");

    if ($("stripBookTitle")) $("stripBookTitle").textContent = bk.name + " · " + title;
    if ($("stripChapterMeta")) $("stripChapterMeta").textContent = idx1 + "/" + total + " · " + pct + "%";
    if ($("readerTitle")) $("readerTitle").textContent = title;
    if ($("readerSub")) $("readerSub").textContent = bk.name + " · " + bk.origin_name + " · " + pct + "%";

    const article = $("readerArticle");
    if (article) {
      clearEl(article);
      article.append(h("h1", { cls: "chapter-heading" }, title));
      const paras = String(ch.content || "").replace(/\r\n/g, "\n").split("\n").map((s) => s.trim()).filter(Boolean);
      const normTitle = title.replace(/\s+/g, "");
      if (paras.length > 1 && paras[0].replace(/\s+/g, "") === normTitle) paras.shift();
      if (!paras.length) article.append(h("p", { cls: "novel-para" }, "（本章暂无正文内容，可尝试点击右上角 🔄 切换书源）"));
      else paras.forEach((line) => article.append(h("p", { cls: "novel-para" }, line)));
      const isTempOnline = Boolean(L.tempOnlineBookId && bk.book_id === L.tempOnlineBookId);
      const makePromoteBtn = () => {
        if (!isTempOnline) return null;
        const btn = h("button", {
          cls: "btn-outline",
          type: "button",
          on: {
            click: async () => {
              btn.disabled = true;
              try {
                await promoteTempBookToShelf(bk.book_id, bk.name);
                btn.textContent = "✓ 已加入书架";
              } catch (err) {
                btn.disabled = false;
                showToast("加入书架失败：" + err.message, 3000);
              }
            },
          },
        }, "+ 加入书架");
        return btn;
      };
      article.append(
        h("div", { cls: "paged-chapter-end-cta", data: { chapterEndCta: "1" } },
          h("div", { cls: "paged-cta-hint" }, "— 本章完 · " + title + " —"),
          h("div", { cls: "paged-cta-actions" },
            h("button", {
              cls: "btn-primary",
              type: "button",
              data: { toolsAction: "open-isekai-setup", chapterIndex: String(Number(ch.index || 0)), chapterTitle: title },
            }, "✨ 从本章一键穿团"),
            makePromoteBtn(),
            h("button", {
              cls: "btn-outline",
              type: "button",
              data: { legadoAction: "open-switch-source" },
            }, "🔄 切换书源")
          )
        )
      );
    }

    const nav = $("novelFooterNav");
    if (nav) {
      clearEl(nav);
      const hasPrev = ch.prev_index !== null && ch.prev_index !== undefined;
      const hasNext = ch.next_index !== null && ch.next_index !== undefined;
      const isTempOnlineNav = Boolean(L.tempOnlineBookId && bk.book_id === L.tempOnlineBookId);
      const promoteNavBtn = isTempOnlineNav ? h("button", {
        cls: "btn-outline",
        type: "button",
        on: {
          click: async () => {
            promoteNavBtn.disabled = true;
            try {
              await promoteTempBookToShelf(bk.book_id, bk.name);
              promoteNavBtn.textContent = "✓ 已加入书架";
            } catch (err) {
              promoteNavBtn.disabled = false;
              showToast("加入书架失败：" + err.message, 3000);
            }
          },
        },
      }, "+ 将本书加入书架") : null;
      nav.append(...[
        h("div", { cls: "novel-pager-row" },
          h("button", { cls: "btn-outline", type: "button", disabled: !hasPrev, on: { click: () => { if (hasPrev) openOnlineBook(bk.book_id, ch.prev_index); } } }, "← 上一章"),
          h("button", { cls: "btn-outline", type: "button", disabled: !hasNext, on: { click: () => { if (hasNext) openOnlineBook(bk.book_id, ch.next_index); } } }, "下一章 →")
        ),
        h("button", {
          cls: "btn-primary",
          type: "button",
          data: { toolsAction: "open-isekai-setup", chapterIndex: String(Number(ch.index || 0)), chapterTitle: title },
        }, "✨ 从本章一键穿团"),
        promoteNavBtn,
        h("button", { cls: "btn-outline", type: "button", data: { legadoAction: "open-switch-source" } }, "🔄 切换书源（当前：" + bk.origin_name + "）"),
      ].filter(Boolean));
      nav.classList.remove("hidden");
    }
    if ($("novelStatusStrip")) $("novelStatusStrip").classList.remove("hidden");
  }

  async function openOnlineBook(bookId, chapterIndex, opts) {
    pauseBackgroundSearch();
    const options = opts || {};
    if (!bookId) return;
    if (isOnlineReading() && L.onlineBook && L.onlineBook.book_id === bookId && L.onlineChapter) {
      flushOnlineReadingStats(true);
    }
    if (window.ReaderTTS && !options.autoContinueTts) window.ReaderTTS.stop(false);
    const seq = ++L.onlineReqSeq;
    let bk = options.preloadedBook || L.shelfBooks.find((x) => x.book_id === bookId);
    if (!bk) {
      try {
        const bRes = await apiGet("/api/reader/book?book_id=" + encodeURIComponent(bookId));
        bk = normBook(bRes.book);
      } catch (err) {
        showToast("加载书籍信息失败：" + err.message, 3200);
        return;
      }
    }
    const targetIdx = chapterIndex !== undefined && chapterIndex !== null ? Number(chapterIndex) : Number(bk.dur_chapter_index || 0);
    const cacheKey = String(bookId) + "#" + String(Math.max(0, targetIdx));
    const memHit = !options.refresh && L.onlineTocBookId === bookId && L.chapterMemCache.has(cacheKey);
    if (options.closeSheetNow) closeSheet();
    if (!memHit && isOnlineReading() && L.onlineBook && L.onlineBook.book_id === bookId) {
      // Seamless immediate visual transition when jumping from TOC/scrubber to an uncached chapter
      setOnlineMenuVisible(false);
      const tocEntry = (L.onlineToc || []).find((c) => Number(c.chapter_index) === targetIdx);
      const pendingTitle = (tocEntry && tocEntry.title) || ("第 " + (targetIdx + 1) + " 章");
      if ($("readerTitle")) $("readerTitle").textContent = pendingTitle;
      if ($("stripBookTitle")) $("stripBookTitle").textContent = bk.name + " · " + pendingTitle;
      const showPagerHead = !(window.__agyReaderPrefs && typeof window.__agyReaderPrefs.getPagerHeaderBar === "function" && !window.__agyReaderPrefs.getPagerHeaderBar());
      if (showPagerHead && $("pagerHeadTitle")) $("pagerHeadTitle").textContent = pendingTitle;
      if ($("pagerFootTitle")) $("pagerFootTitle").textContent = showPagerHead ? (bk.name || pendingTitle) : pendingTitle;
      const art = $("readerArticle");
      if (art) {
        clearEl(art);
        art.append(
          h("h1", { cls: "chapter-heading" }, pendingTitle),
          h("p", { cls: "novel-para", style: { opacity: "0.6" } }, "正在高速拉取本章正文，请稍候…（建议开启「一键缓存全文」实现全书目录 0ms 秒跳）")
        );
        if (window.ReaderPager && window.ReaderPager.isPaged()) {
          requestAnimationFrame(() => window.ReaderPager.layout("first"));
        }
      }
    } else if (!options.silent && !memHit) {
      showToast("正在加载章节…", 1600);
    }
    try {
      const ch = await fetchOnlineChapterCached(bookId, targetIdx, {
        includeToc: L.onlineTocBookId !== bookId || Boolean(options.refresh),
        refresh: Boolean(options.refresh),
        prefetch: true,
      });
      if (seq !== L.onlineReqSeq) return;
      L.onlineBook = bk;
      L.onlineChapter = ch;
      L.appendedChapterIdx = Number(ch.index || 0);
      L.infiniteScrollBusy = false;
      if (Array.isArray(ch.toc)) {
        L.onlineToc = ch.toc;
        L.onlineTocBookId = bookId;
      } else if (Array.isArray(L.onlineToc)) {
        const hitToc = L.onlineToc.find((c) => Number(c.chapter_index) === Number(ch.index || 0));
        if (hitToc) hitToc.cached = true;
      }
      L.readStartAt = Date.now();
      if (L.statsTimer) clearInterval(L.statsTimer);
      L.statsTimer = setInterval(() => { if (isOnlineReading()) flushOnlineReadingStats(false); }, 60000);

      closeSheet();
      const rv = $("readerView");
      if (rv) {
        rv.dataset.legadoOnline = "1";
        rv.classList.remove("hidden");
      }
      if (typeof window.__agySyncNativeBars === "function") window.__agySyncNativeBars();
      if ($("shelfView")) $("shelfView").classList.add("hidden");
      if ($("theaterDock")) $("theaterDock").classList.add("hidden");
      if ($("theaterPrefetchBar")) $("theaterPrefetchBar").classList.add("hidden");
      if ($("readerScroll")) $("readerScroll").classList.remove("theater-mode", "dock-expanded");
      if ($("topSwitchSourceBtn")) $("topSwitchSourceBtn").classList.remove("hidden");
      if ($("topSearchBtn")) $("topSearchBtn").classList.add("hidden");
      setOnlineMenuVisible(false);
      renderOnlineChapter();

      if (window.ReaderPager) {
        const mode = getSavedPageMode();
        window.ReaderPager.setActive(true);
        if (mode !== "scroll") {
          const targetPage = options.targetPage === "last" ? "last" : (typeof options.targetPage === "number" ? options.targetPage : "first");
          window.ReaderPager.setMode(mode, targetPage === "last" ? 1 : (typeof targetPage === "number" ? targetPage : 0));
          requestAnimationFrame(() => window.ReaderPager.layout(targetPage));
        } else {
          window.ReaderPager.setMode("scroll", 0);
          window.scrollTo(0, 0);
        }
      } else {
        window.scrollTo(0, 0);
      }

      if (window.ReaderTTS && options.autoContinueTts) {
        window.ReaderTTS.onChapterChanged(true);
      } else if (window.ReaderTTS && window.ReaderTTS.isOpen && window.ReaderTTS.isOpen()) {
        window.ReaderTTS.onChapterChanged(false);
      }

      saveOnlineProgressNow();
      if (ch.next_index !== null && ch.next_index !== undefined) {
        preloadNextOnlineChapter(bk.book_id, ch.next_index, ch.total_chapters);
      }
      if (ch.prev_index !== null && ch.prev_index !== undefined) {
        const prevIdx = Number(ch.prev_index);
        const prevKey = String(bk.book_id) + "#" + String(prevIdx);
        if (!L.chapterMemCache.has(prevKey) && !L.chapterInFlight.has(prevKey)) {
          setTimeout(() => {
            if (isOnlineReading() && L.onlineBook && L.onlineBook.book_id === bk.book_id) {
              fetchOnlineChapterCached(bk.book_id, prevIdx, { includeToc: false, prefetch: false }).catch(() => {});
            }
          }, 500);
        }
      }
    } catch (err) {
      if (seq !== L.onlineReqSeq) return;
      showToast("加载章节失败：" + err.message, 3400);
      openSheet("⚠️ 加载失败 · " + bk.name, (body) => {
        body.append(
          h("div", { cls: "entity-sub" }, "当前书源：" + (bk.origin_name || bk.origin || "未知书源")),
          h("div", { cls: "legado-callout warn" }, "原因：" + (err.message || "章节内容拉取失败") + "。部分书源可能已失效或规则异常，推荐直接一键换源继续阅读。"),
          h("div", { cls: "legado-row-inline", style: { marginTop: "12px", flexWrap: "wrap", gap: "8px" } },
            h("button", {
              cls: "legado-btn-sm primary",
              type: "button",
              on: { click: () => openSwitchSourceSheet(bk, { autoOpenAfterSwitch: true }) },
            }, "🔄 立即换源阅读"),
            h("button", {
              cls: "legado-btn-sm",
              type: "button",
              on: { click: () => { closeSheet(); openOnlineBook(bk.book_id, targetIdx, { refresh: true }); } },
            }, "↻ 重试刷新"),
            (L.tempOnlineBookId && bk.book_id === L.tempOnlineBookId)
              ? h("button", {
                  cls: "legado-btn-sm",
                  type: "button",
                  on: {
                    click: async () => {
                      const tmpId = bk.book_id;
                      L.tempOnlineBookId = "";
                      closeSheet();
                      clearBookMemCache(tmpId);
                      await apiPost("/api/reader/shelf/delete", { book_id: tmpId }).catch(() => {});
                    },
                  },
                }, "关闭")
              : h("button", {
                  cls: "legado-btn-sm danger",
                  type: "button",
                  on: {
                    click: async () => {
                      if (!window.confirm("确定将《" + bk.name + "》移出书架？")) return;
                      try {
                        await apiPost("/api/reader/shelf/delete", { book_id: bk.book_id });
                        closeSheet();
                        clearBookMemCache(bk.book_id);
                        await refreshShelfBooks();
                        injectOnlineBooksIntoShelf(true);
                        showToast("已移出书架");
                      } catch (delErr) {
                        showToast("移出失败：" + delErr.message, 3000);
                      }
                    },
                  },
                }, "🗑️ 移出书架")
          )
        );
      });
    }
  }

  async function appendNextChapterSeamless() {
    if (!isOnlineReading() || !L.onlineBook || !L.onlineChapter || L.infiniteScrollBusy) return;
    if (window.ReaderPager && window.ReaderPager.isPaged()) return;
    const extraPrefs = (window.ReaderToolsUI && window.ReaderToolsUI.getExtraPrefs) ? window.ReaderToolsUI.getExtraPrefs() : {};
    if (!extraPrefs.infiniteScroll) return;
    const ch = L.onlineChapter;
    if (ch.next_index === null || ch.next_index === undefined) return;
    const nextIdx = Number(ch.next_index);
    if (nextIdx <= L.appendedChapterIdx) return;
    L.infiniteScrollBusy = true;
    try {
      const bk = L.onlineBook;
      const nextCh = await fetchOnlineChapterCached(bk.book_id, nextIdx, { includeToc: false, prefetch: true });
      if (!isOnlineReading() || !L.onlineBook || L.onlineBook.book_id !== bk.book_id) return;
      const article = $("readerArticle");
      if (!article) return;
      L.onlineChapter = nextCh;
      L.appendedChapterIdx = nextIdx;
      const total = Math.max(1, Number(nextCh.total_chapters || L.onlineToc.length || 1));
      const idx1 = nextIdx + 1;
      const pct = Math.min(100, Math.max(1, Math.round((idx1 / total) * 100)));
      const title = nextCh.title || ("第 " + idx1 + " 章");
      const prevIdxForEnd = Number(ch.index || 0);
      const prevTitleForEnd = String(ch.title || ("第 " + (prevIdxForEnd + 1) + " 章"));
      article.append(
        h("div", { style: { margin: "14px 0 6px", display: "flex", justifyContent: "center" } },
          h("button", {
            cls: "legado-btn-sm primary",
            type: "button",
            data: { toolsAction: "open-isekai-setup", chapterIndex: String(prevIdxForEnd), chapterTitle: prevTitleForEnd },
          }, "✨ 从「" + prevTitleForEnd + "」一键穿团")
        ),
        h("hr", { cls: "legado-chapter-divider" }),
        h("h1", { cls: "chapter-heading" }, title)
      );
      const paras = String(nextCh.content || "").replace(/\r\n/g, "\n").split("\n").map((s) => s.trim()).filter(Boolean);
      const normTitle = title.replace(/\s+/g, "");
      if (paras.length > 1 && paras[0].replace(/\s+/g, "") === normTitle) paras.shift();
      paras.forEach((line) => article.append(h("p", { cls: "novel-para" }, line)));
      if ($("stripBookTitle")) $("stripBookTitle").textContent = bk.name + " · " + title;
      if ($("stripChapterMeta")) $("stripChapterMeta").textContent = idx1 + "/" + total + " · " + pct + "%";
      if ($("readerTitle")) $("readerTitle").textContent = title;
      if ($("readerSub")) $("readerSub").textContent = bk.name + " · " + bk.origin_name + " · " + pct + "%";
      flushOnlineReadingStats(true);
      saveOnlineProgressNow();
      if (nextCh.next_index !== null && nextCh.next_index !== undefined) {
        preloadNextOnlineChapter(bk.book_id, nextCh.next_index, nextCh.total_chapters);
      }
    } catch (_) {
    } finally {
      L.infiniteScrollBusy = false;
    }
  }

  window.addEventListener("scroll", () => {
    if (!isOnlineReading() || L.infiniteScrollBusy) return;
    const maxS = document.documentElement.scrollHeight - window.innerHeight;
    if (maxS > 120 && (window.scrollY || document.documentElement.scrollTop || 0) >= maxS - 280) {
      appendNextChapterSeamless();
    }
  }, { passive: true });

  async function exitOnlineReader() {
    if (!isOnlineReading()) return;
    const exitingBook = L.onlineBook;
    flushOnlineReadingStats(false);
    if (L.statsTimer) { clearInterval(L.statsTimer); L.statsTimer = null; }
    if (L.preloadCtrl) { try { L.preloadCtrl.abort(); } catch (_) {} L.preloadCtrl = null; }
    L.preloadedKey = "";
    if (window.ReaderTTS) window.ReaderTTS.stop(true);
    if (window.ReaderPager) window.ReaderPager.setActive(false);
    await saveOnlineProgressNow();
    if (exitingBook && L.tempOnlineBookId && exitingBook.book_id === L.tempOnlineBookId) {
      const keep = window.confirm("是否将《" + exitingBook.name + "》加入书架，以便下次继续阅读？\n（点击取消则不加入书架）");
      L.tempOnlineBookId = "";
      if (keep) {
        try {
          await apiPost("/api/reader/shelf/update", { book_id: exitingBook.book_id, promote_to_shelf: true });
          showToast("已将《" + exitingBook.name + "》加入书架");
        } catch (_) {}
      } else {
        try { await apiPost("/api/reader/shelf/delete", { book_id: exitingBook.book_id }); } catch (_) {}
      }
    }
    setOnlineMenuVisible(false);
    closeSheet();
    L.onlineBook = null;
    L.onlineChapter = null;
    L.onlineToc = [];
    const rv = $("readerView");
    if (rv) {
      delete rv.dataset.legadoOnline;
      rv.classList.add("hidden", "paged-active");
      rv.classList.remove("paged-active");
    }
    window.__agyOnlineMenuVisible = false;
    if (typeof window.__agySyncNativeBars === "function") window.__agySyncNativeBars();
    if ($("topSwitchSourceBtn")) $("topSwitchSourceBtn").classList.add("hidden");
    if ($("topSearchBtn")) $("topSearchBtn").classList.remove("hidden");
    if ($("shelfView")) $("shelfView").classList.remove("hidden");
    await refreshShelfBooks();
    injectOnlineBooksIntoShelf(true);
  }

  function openOnlineTocSheet() {
    if (!L.onlineBook) return;
    const bk = L.onlineBook;
    const curIdx = Number((L.onlineChapter && L.onlineChapter.index) || 0);
    const toc = L.onlineToc || [];
    openSheet("📑 目录 · " + bk.name, (body) => {
      let desc = false;
      const search = h("input", { cls: "field-input", type: "search", placeholder: "筛选章节标题…" });
      const orderBtn = h("button", { cls: "toc-order-btn", type: "button" }, "⇅ 正序");
      const tocMetaSpan = h("span", { cls: "entity-sub" }, "共 " + toc.length + " 章 · 来源：" + bk.origin_name);
      const refreshBtn = h("button", {
        cls: "legado-btn-sm",
        type: "button",
        on: {
          click: async () => {
            showToast("正在刷新最新目录…", 2400);
            try {
              const res = await apiGet("/api/reader/toc?book_id=" + encodeURIComponent(bk.book_id) + "&refresh=1");
              const nextToc = Array.isArray(res.chapters) ? res.chapters : L.onlineToc;
              clearBookMemCache(bk.book_id);
              L.onlineToc = nextToc;
              L.onlineTocBookId = bk.book_id;
              bk.total_chapters = L.onlineToc.length;
              tocMetaSpan.textContent = "共 " + L.onlineToc.length + " 章 · 来源：" + bk.origin_name;
              draw(search.value);
              showToast("目录已刷新（共 " + L.onlineToc.length + " 章）");
            } catch (err) {
              showToast("刷新目录失败：" + err.message, 3000);
            }
          },
        },
      }, "↻ 刷新");
      const list = h("div", { cls: "toc-list" });
      let currentFiltered = [];
      let renderedCount = 0;
      const CHUNK_SIZE = 240;

      const makeRow = (ch) => {
        const idx = Number(ch.chapter_index || 0);
        const isCur = idx === curIdx;
        const isCached = Boolean(ch.cached) || L.chapterMemCache.has(String(bk.book_id) + "#" + String(idx));
        return h("button", {
          cls: "toc-item" + (isCur ? " active" : ""),
          type: "button",
          on: {
            click: () => {
              closeSheet();
              openOnlineBook(bk.book_id, idx, { closeSheetNow: true, targetPage: "first" });
            },
          },
        },
          h("span", { cls: "toc-item-title" }, ch.title || ("第 " + (idx + 1) + " 章")),
          h("span", { cls: "toc-item-badge" },
            isCached ? h("span", { cls: "toc-item-cached", title: "已本地缓存，瞬跳秒开" }, "⚡") : null,
            isCur ? "当前" : ("#" + (idx + 1))
          )
        );
      };

      const appendMore = (targetEnd) => {
        if (renderedCount >= currentFiltered.length) return;
        const end = Math.min(currentFiltered.length, targetEnd || (renderedCount + CHUNK_SIZE));
        const frag = document.createDocumentFragment();
        for (let i = renderedCount; i < end; i++) {
          frag.appendChild(makeRow(currentFiltered[i]));
        }
        list.appendChild(frag);
        renderedCount = end;
      };

      const draw = (qRaw) => {
        clearEl(list);
        renderedCount = 0;
        const q = String(qRaw || "").trim().toLowerCase();
        const arr = desc ? L.onlineToc.slice().reverse() : L.onlineToc;
        currentFiltered = q ? arr.filter((c) => String(c.title || "").toLowerCase().includes(q)) : arr;
        if (!currentFiltered.length) {
          list.append(h("div", { cls: "entity-sub" }, "没有匹配的章节"));
          return;
        }
        const curPos = currentFiltered.findIndex((c) => Number(c.chapter_index || 0) === curIdx);
        const initialLimit = curPos >= 0 ? Math.max(CHUNK_SIZE, curPos + 80) : CHUNK_SIZE;
        appendMore(initialLimit);
      };

      list.addEventListener("scroll", () => {
        if (renderedCount < currentFiltered.length && list.scrollTop + list.clientHeight >= list.scrollHeight - 260) {
          appendMore(renderedCount + CHUNK_SIZE);
        }
      }, { passive: true });
      orderBtn.addEventListener("click", () => { desc = !desc; orderBtn.textContent = desc ? "⇅ 倒序" : "⇅ 正序"; draw(search.value); });
      search.addEventListener("input", (e) => draw(e.target.value));
      body.append(
        h("div", { cls: "legado-row-between" }, tocMetaSpan, h("div", { cls: "legado-row-inline" }, refreshBtn, orderBtn)),
        search,
        list
      );
      draw("");
      requestAnimationFrame(() => { const act = list.querySelector(".toc-item.active"); if (act) act.scrollIntoView({ block: "center" }); });
    }, "toc-half-sheet");
  }

  function openSwitchSourceSheet(bookObj, opts) {
    const swOpts = opts || {};
    const bk = bookObj || L.onlineBook;
    if (!bk || bk.origin === "local") {
      showToast("本地导入小说暂不支持换源", 2400);
      return;
    }
    openSheet("🔄 切换书源 · " + bk.name, (body) => {
      const qInp = h("input", { cls: "field-input", type: "search", value: bk.name, placeholder: "输入完全匹配的书名搜索候选书源…" });
      const statusEl = h("div", { cls: "entity-sub" }, "正在全库扫描《" + bk.name + "》的完全同名书源…");
      const stopBtn = h("button", { cls: "legado-btn-sm danger hidden", type: "button" }, "⏹ 停止扫描");
      const list = h("div", { cls: "legado-source-list", id: "legadoSwitchList" });
      let swToken = 0;
      let swAbort = null;
      const authorKey = normAuthorKey(bk.author || "");

      const isSheetAlive = () => Boolean(document.body.contains(list) && !$("sheetBackdrop").classList.contains("hidden"));

      const appendCandidate = (cand, targetKey, seenKeys) => {
        const candName = String(cand.name || cand.title || "").trim();
        if (normTitleKey(candName) !== targetKey) return false;
        const su = String(cand.source_url || cand.origin || "").trim();
        const sn = String(cand.source_name || cand.originName || su).trim();
        const bu = String(cand.book_url || cand.bookUrl || "").trim();
        const tu = String(cand.toc_url || cand.tocUrl || bu).trim();
        if (!su || !bu) return false;
        const dedupKey = su + "::" + bu;
        if (seenKeys.has(dedupKey)) return false;
        seenKeys.add(dedupKey);

        const isSame = su === bk.origin && bu === bk.book_url;
        const candAuthor = cleanAuthorDisplay(cand.author || "") || String(cand.author || "").trim();
        const sameAuthor = Boolean(authorKey && candAuthor && normAuthorKey(candAuthor) === authorKey);

        const swBtn = h("button", {
          cls: "legado-btn-sm " + (isSame ? "ok" : "primary"),
          type: "button",
          disabled: isSame,
          on: {
            click: async () => {
              swToken++;
              if (swAbort) { try { swAbort.abort(); } catch (_) {} swAbort = null; }
              stopBtn.classList.add("hidden");
              swBtn.disabled = true;
              swBtn.textContent = "切换中…";
              try {
                const swRes = await apiPost("/api/legado/switch_source", {
                  book_id: bk.book_id,
                  target_source_url: su,
                  target_book_url: bu,
                  target_toc_url: tu,
                  target_kind: String(cand.kind || ""),
                  verify_content: true,
                }, { timeoutMs: 20000 });
                await refreshShelfBooks();
                clearBookMemCache(bk.book_id);
                const updatedBk = normBook(swRes.book || { ...bk, origin: su, origin_name: sn, book_url: bu });
                closeSheet();
                showToast("已切换至「" + sn + "」· 匹配到：" + (swRes.matched_title || ("第 " + (Number(swRes.matched_index || 0) + 1) + " 章")), 3000);
                if ((isOnlineReading() && L.onlineBook && L.onlineBook.book_id === bk.book_id) || swOpts.autoOpenAfterSwitch) {
                  L.onlineBook = updatedBk;
                  await openOnlineBook(updatedBk.book_id, Number(swRes.matched_index || 0), {
                    preloadedBook: updatedBk,
                    refresh: !swRes.prefetched_content,
                  });
                } else {
                  injectOnlineBooksIntoShelf();
                }
              } catch (err) {
                swBtn.disabled = false;
                swBtn.textContent = "切换到此源";
                showToast("换源失败：" + err.message, 3600);
              }
            },
          },
        }, isSame ? "当前书源" : "切换到此源");

        const row = h("div", { cls: "legado-source-row" },
          h("div", { cls: "legado-source-head" },
            h("span", { cls: "legado-source-name" }, candName + " · " + sn + (sameAuthor ? " ✓同作者" : "")),
            swBtn
          ),
          h("div", { cls: "legado-source-url" }, (candAuthor ? "作者：" + candAuthor + " · " : "") + (cand.latest_chapter || cand.latestChapter || bu))
        );
        if (sameAuthor && list.firstChild) list.insertBefore(row, list.firstChild);
        else list.append(row);
        return true;
      };

      const runSearch = async () => {
        if (swAbort) { try { swAbort.abort(); } catch (_) {} swAbort = null; }
        const myToken = ++swToken;
        const kw = qInp.value.trim() || bk.name;
        const targetKey = normTitleKey(kw);
        clearEl(list);
        stopBtn.classList.remove("hidden");
        const seenKeys = new Set();
        let offset = 0;
        let scanned = 0;
        let totalEnabled = 0;
        let matchCount = 0;
        statusEl.textContent = "⏳ 正在流式扫描全部启用书源（仅显示与「" + kw + "」完全同名）…";
        try {
          while (myToken === swToken && isSheetAlive()) {
            const ac = new AbortController();
            swAbort = ac;
            let batchDone = null;
            let checkedInBatch = 0;
            await streamSseSearch({
              keyword: kw,
              exact_name: kw,
              exact_author: bk.author || "",
              aggregate: false,
              page: 1,
              source_offset: offset,
              max_sources: window.AgyAndroid ? 80 : 120,
              max_workers: window.AgyAndroid ? 18 : 32,
              per_source_timeout: 4.0,
            }, (ev) => {
              if (myToken !== swToken || !isSheetAlive()) return;
              if (ev.type === "start") {
                totalEnabled = Number(ev.total_enabled_sources || totalEnabled || 0);
              } else if (ev.type === "result") {
                checkedInBatch = Number(ev.checked || checkedInBatch + 1);
                const rawItems = Array.isArray(ev.books) ? ev.books : [];
                rawItems.forEach((cand) => {
                  if (appendCandidate(cand, targetKey, seenKeys)) matchCount++;
                });
                const curScanned = scanned + checkedInBatch;
                statusEl.textContent = "⏳ 流式扫描中：已扫 " + curScanned + "/" + (totalEnabled || curScanned) + " 源 · 找到 " + matchCount + " 个同名源（可随时直接切换）…";
              } else if (ev.type === "done") {
                if (Array.isArray(ev.fallback_books)) {
                  ev.fallback_books.forEach((cand) => {
                    if (appendCandidate(cand, targetKey, seenKeys)) matchCount++;
                  });
                }
                batchDone = ev;
              }
            }, ac.signal);
            if (swAbort === ac) swAbort = null;
            if (myToken !== swToken || !isSheetAlive()) break;
            const scannedNow = Number((batchDone && batchDone.scanned_sources) || checkedInBatch || 0);
            scanned += scannedNow;
            totalEnabled = Number((batchDone && batchDone.total_enabled_sources) || totalEnabled || scanned);
            const nextOff = Number((batchDone && batchDone.next_offset) || (offset + scannedNow));
            const hasMore = Boolean(batchDone && batchDone.has_more_sources) && scannedNow > 0 && nextOff > offset;
            offset = nextOff;
            if (hasMore) {
              statusEl.textContent = "⏳ 流式扫描中：已扫 " + scanned + "/" + totalEnabled + " 个启用源 · 找到 " + matchCount + " 个完全同名源（可随时直接切换）…";
            } else {
              statusEl.textContent = matchCount
                ? ("✓ 已扫完全部 " + totalEnabled + " 个启用源 · 共找到 " + matchCount + " 个完全同名书源：")
                : ("已扫完全部 " + totalEnabled + " 个启用源，未找到与「" + kw + "」完全同名的其他书源。");
              break;
            }
          }
        } catch (err) {
          if (err && err.name === "AbortError") {
            // user stopped or closed sheet
          } else if (myToken === swToken && isSheetAlive()) {
            statusEl.textContent = "搜源中断（已扫 " + scanned + " 源，找到 " + matchCount + " 个同名源）：" + err.message;
          }
        } finally {
          if (myToken === swToken) {
            swAbort = null;
            stopBtn.classList.add("hidden");
          }
        }
      };

      stopBtn.addEventListener("click", () => {
        swToken++;
        if (swAbort) { try { swAbort.abort(); } catch (_) {} swAbort = null; }
        stopBtn.classList.add("hidden");
        statusEl.textContent = "已手动停止扫描（共显示 " + list.children.length + " 个完全同名源，可点击「重搜」重新全库扫描）。";
      });
      qInp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); runSearch(); } });
      body.append(
        h("div", { cls: "legado-search-bar" }, qInp, h("button", { cls: "legado-btn-sm primary", type: "button", on: { click: runSearch } }, "重搜")),
        h("div", { cls: "legado-row-between", style: { gap: "8px" } }, statusEl, stopBtn),
        list
      );
      runSearch();
    }, "legado-sheet-wide");
  }

  function toggleOnlineMorePopover() {
    const pop = $("morePopover");
    if (!pop || !L.onlineBook) return;
    if (L.onlineMoreOpen) { closeOnlineMore(); return; }
    clearEl(pop);
    const curIdx = Number((L.onlineChapter && L.onlineChapter.index) || 0);
    const cacheSt = (window.ReaderToolsUI && window.ReaderToolsUI.getCacheProgress) ? window.ReaderToolsUI.getCacheProgress(L.onlineBook.book_id) : null;
    const cacheMenuLabel = (cacheSt && cacheSt.running)
      ? ("💾 离线缓存（缓存中 " + cacheSt.pct + "%）")
      : "💾 离线缓存 / 缓存全文";
    [
      { text: "✨ 从本章一键穿团（二步调配）", fn: () => { closeOnlineMore(); if (window.ReaderToolsUI && window.ReaderToolsUI.openTransmigrateSetupSheet) window.ReaderToolsUI.openTransmigrateSetupSheet(); else if (window.ReaderToolsUI) window.ReaderToolsUI.openAiHubSheet("transmigrate"); } },
      { text: "🖼️ 管理本书（自定义封面/分组）", fn: () => { closeOnlineMore(); openManageOnlineBookSheet(L.onlineBook.book_id); } },
      { text: "🔖 书签管理", fn: () => { closeOnlineMore(); if (window.ReaderToolsUI) window.ReaderToolsUI.openBookmarksSheet(L.onlineBook); } },
      { text: cacheMenuLabel, fn: () => { closeOnlineMore(); if (window.ReaderToolsUI) window.ReaderToolsUI.openCacheBatchSheet(L.onlineBook, curIdx); } },
      { text: "🧹 净化替换规则", fn: () => { closeOnlineMore(); if (window.ReaderToolsUI) window.ReaderToolsUI.openToolboxSheet("purify"); } },
      { text: "🔄 切换书源", fn: () => { closeOnlineMore(); openSwitchSourceSheet(L.onlineBook); } },
      { text: "↻ 刷新本章正文", fn: () => { closeOnlineMore(); openOnlineBook(L.onlineBook.book_id, curIdx, { refresh: true }); } },
      { text: "📡 管理全部书源", fn: () => { closeOnlineMore(); openSourcesSheet("list"); } },
      { text: "⚙️ 切回完整控制台", href: "/" },
    ].forEach((it) => {
      if (it.href) pop.append(h("a", { cls: "more-item", href: it.href, role: "menuitem" }, it.text));
      else pop.append(h("button", { cls: "more-item", type: "button", role: "menuitem", on: { click: it.fn } }, it.text));
    });
    L.onlineMoreOpen = true;
    pop.classList.remove("hidden");
    pop.setAttribute("aria-hidden", "false");
  }

  /* ── Tab Switching & Event Wiring ─────────────────────────────────────────── */

  async function enterDiscoverTab() {
    L.discoverActive = true;
    document.querySelectorAll(".shelf-tab").forEach((b) => b.classList.toggle("active", b.dataset.legadoTab === "discover"));
    if ($("shelfImportBtn")) $("shelfImportBtn").classList.add("hidden");
    if ($("shelfGrid")) $("shelfGrid").classList.add("hidden");
    if ($("shelfEmpty")) $("shelfEmpty").classList.add("hidden");
    const pane = $("legadoDiscoverPane");
    if (pane) pane.classList.remove("hidden");
    if (!L.sources.length) {
      try { await refreshSources(); } catch (_) {}
    }
    renderDiscoverPane();
  }

  function leaveDiscoverTab() {
    if (!L.discoverActive) return;
    L.discoverActive = false;
    L.searchRunToken++;
    L.searching = false;
    const discBtn = document.querySelector('.shelf-tab[data-legado-tab="discover"]');
    if (discBtn) discBtn.classList.remove("active");
    const pane = $("legadoDiscoverPane");
    if (pane) pane.classList.add("hidden");
  }

  function bindEvents() {
    // Capture phase: intercept online-reader controls & legado actions cleanly without touching reader.js
    document.addEventListener("click", (e) => {
      const target = e.target;
      if (!target || typeof target.closest !== "function") return;

      const discTab = target.closest("[data-legado-tab='discover']");
      if (discTab) {
        e.preventDefault();
        e.stopPropagation();
        enterDiscoverTab();
        return;
      }

      const origTab = target.closest("[data-shelf-tab]");
      if (origTab) {
        leaveDiscoverTab();
        if (origTab.dataset.shelfTab === "novels") {
          setTimeout(() => { refreshShelfBooks().then(injectOnlineBooksIntoShelf); }, 60);
        }
        return;
      }

      const legAct = target.closest("[data-legado-action]");
      if (legAct) {
        e.preventDefault();
        e.stopPropagation();
        const act = legAct.dataset.legadoAction;
        if (act === "open-sources") openSourcesSheet("list");
        else if (act === "open-online-book") openOnlineBook(legAct.dataset.bookId);
        else if (act === "manage-online-book") openManageOnlineBookSheet(legAct.dataset.bookId);
        else if (act === "open-switch-source") openSwitchSourceSheet(L.onlineBook);
        else if (act === "online-toc") openOnlineTocSheet();
        return;
      }

      if (isOnlineReading()) {
        if (L.onlineMoreOpen && !target.closest("#morePopover") && !target.closest("#topMoreBtn")) {
          closeOnlineMore();
        }
        const origAct = target.closest("[data-action]");
        if (origAct) {
          const a = origAct.dataset.action;
          if (a === "back-shelf") { e.preventDefault(); e.stopPropagation(); exitOnlineReader(); return; }
          if (a === "open-toc") { e.preventDefault(); e.stopPropagation(); openOnlineTocSheet(); return; }
          if (a === "toggle-more") { e.preventDefault(); e.stopPropagation(); toggleOnlineMorePopover(); return; }
          if (a === "open-settings") { injectOnlinePageModeIntoSettings(); return; }
          return; // allow open-settings / toggle-day-night / toggle-tts / close-sheet to reuse reader.js natively
        }
        if (target.closest("#readerScroll") && !target.closest("button,a,input,textarea,select,label")) {
          const sel = window.getSelection ? String(window.getSelection()).trim() : "";
          if (sel) return;
          e.stopPropagation();
          if (L.onlineMenuVisible) { setOnlineMenuVisible(false); return; }
          if (window.ReaderPager) {
            const zone = window.ReaderPager.handleTap(e.clientX);
            if (zone === "center") setOnlineMenuVisible(true);
            return;
          }
          const w = Math.max(1, window.innerWidth || 360);
          const rx = e.clientX / w;
          if (rx >= 0.30 && rx <= 0.70) setOnlineMenuVisible(true);
        }
      }
    }, true);

    window.addEventListener("scroll", () => {
      if (isOnlineReading()) {
        if (L.onlineMenuVisible) setOnlineMenuVisible(false);
        scheduleOnlineProgressSave();
      }
    }, { passive: true });

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden" && isOnlineReading()) saveOnlineProgressNow();
    });
    window.addEventListener("pagehide", () => { if (isOnlineReading()) saveOnlineProgressNow(); });

    // Observe #shelfGrid & #shelfEmpty so whenever reader.js re-renders "我的书库", online books merge seamlessly
    if (($("shelfGrid") || $("shelfEmpty")) && typeof MutationObserver === "function") {
      L.shelfObserver = new MutationObserver(() => {
        if (!L.injectingShelf && isNovelsTabActive()) {
          injectOnlineBooksIntoShelf(false);
        }
      });
      observeShelfContainers();
    }
  }

  async function init() {
    bindEvents();
    await Promise.all([refreshSources().catch(() => {}), refreshShelfBooks().catch(() => {})]);
    if (isNovelsTabActive()) injectOnlineBooksIntoShelf(true);
  }

  // Register bridge so ReaderPager, ReaderTTS, and ReaderToolsUI seamlessly support online books
  window.ReaderOnlineBridge = {
    isActive: isOnlineReading,
    exit: exitOnlineReader,
    getContext: () => (L.onlineBook && L.onlineChapter) ? {
      book_id: L.onlineBook.book_id,
      book_name: L.onlineBook.name,
      origin: L.onlineBook.origin,
      origin_name: L.onlineBook.origin_name,
      chapter_index: Number(L.onlineChapter.index || 0),
      chapter_title: String(L.onlineChapter.title || ""),
      total_chapters: Number(L.onlineChapter.total_chapters || L.onlineToc.length || 1),
      content: String(L.onlineChapter.content || ""),
    } : null,
    openChapter: (bookId, idx, opts) => openOnlineBook(bookId, idx, opts),
    pagerHooks: {
      getChapterInfo: () => (L.onlineBook && L.onlineChapter) ? {
        bookTitle: L.onlineBook.name || "",
        chapterTitle: L.onlineChapter.title || ("第 " + (Number(L.onlineChapter.index || 0) + 1) + " 章"),
        chapterIndex: Number(L.onlineChapter.index || 0) + 1,
        totalChapters: Number(L.onlineChapter.total_chapters || L.onlineToc.length || 1),
      } : null,
      isModalOpen: () => (!$("sheetBackdrop").classList.contains("hidden")) || L.onlineMoreOpen,
      closeMenusIfOpen: () => { if (L.onlineMenuVisible) setOnlineMenuVisible(false); if (L.onlineMoreOpen) closeOnlineMore(); },
      onPageChange: () => scheduleOnlineProgressSave(),
      onNextChapter: () => {
        if (!L.onlineBook || !L.onlineChapter) return;
        if (L.onlineChapter.next_index !== null && L.onlineChapter.next_index !== undefined) {
          openOnlineBook(L.onlineBook.book_id, L.onlineChapter.next_index, { targetPage: "first", silent: true });
        } else {
          showToast("已经是最后一章啦");
        }
      },
      onPrevChapter: () => {
        if (!L.onlineBook || !L.onlineChapter) return;
        if (L.onlineChapter.prev_index !== null && L.onlineChapter.prev_index !== undefined) {
          openOnlineBook(L.onlineBook.book_id, L.onlineChapter.prev_index, { targetPage: "last", silent: true });
        } else {
          showToast("已经是第一章啦");
        }
      },
    },
    ttsHooks: {
      getMeta: () => (L.onlineBook && L.onlineChapter) ? {
        bookTitle: L.onlineBook.name,
        chapterTitle: L.onlineChapter.title || "",
      } : null,
      onChapterEnd: () => {
        if (L.onlineBook && L.onlineChapter && L.onlineChapter.next_index !== null && L.onlineChapter.next_index !== undefined) {
          openOnlineBook(L.onlineBook.book_id, L.onlineChapter.next_index, { targetPage: "first", autoContinueTts: true, silent: true });
        } else {
          showToast("本章已朗读完毕");
          if (window.ReaderTTS) window.ReaderTTS.stop(false);
        }
      },
      onPrevChapter: () => {
        if (L.onlineBook && L.onlineChapter && L.onlineChapter.prev_index !== null && L.onlineChapter.prev_index !== undefined) {
          openOnlineBook(L.onlineBook.book_id, L.onlineChapter.prev_index, { targetPage: "first", autoContinueTts: true, silent: true });
        }
      },
    },
  };

  window.ReaderLegado = {
    openSourcesSheet,
    openSourceCookieSheet,
    enterDiscoverTab,
    leaveDiscoverTab,
    isDiscoverActive: () => Boolean(L.discoverActive),
    injectOnlineBooks: injectOnlineBooksIntoShelf,
    openOnlineBook,
    openSwitchSourceSheet,
    refreshSources,
    refreshShelfBooks,
    getShelfBooks: () => L.shelfBooks.slice(),
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
