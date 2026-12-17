(function () {
  "use strict";

  const THEME_KEY = "agy_tavern_theme_v1";
  const PREFS_KEY = "agy_reader_prefs_v1";
  const GUIDE_KEY = "agy_reader_guide_v1";
  const THEMES = [
    { id: "midnight", label: "🌌 午夜" }, { id: "dusk", label: "🌆 暮灰" },
    { id: "parchment", label: "📜 羊皮纸" }, { id: "daylight", label: "☀️ 日间" }, { id: "matcha", label: "🌿 抹茶" },
  ];
  const COVER_PALETTES = [
    ["#3e366b", "#1d1836"], ["#2f4c68", "#162536"], ["#5a3b52", "#2a1927"],
    ["#2d574c", "#152b25"], ["#634a2e", "#2e2114"], ["#3e4666", "#1d2236"],
  ];

  const S = {
    view: "shelf", shelfTab: "theaters", live: null, progressMap: {}, metaMap: {},
    coverTargetNovelId: "", novel: null, novelReqSeq: 0, tocCache: {}, menuVisible: false,
    streaming: false, abortCtrl: null, toastTimer: null, saveTimer: null, lastScrollY: 0, isComposing: false,
    prefs: { fontSize: 18, customFontSize: false, lineHeight: 1.75, fontFamily: "sans", moyu: false },
  };
  const defaultFontSize = () => (window.matchMedia && window.matchMedia("(min-width: 900px) and (hover: hover)").matches ? 17 : 18);

  const $ = (id) => document.getElementById(id);
  const clampNum = (v, lo, hi, fb) => (Number.isFinite(Number(v)) ? Math.min(hi, Math.max(lo, Number(v))) : fb);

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
  function showToast(msg, ms) {
    const box = $("readerToast");
    if (!box) return;
    box.textContent = String(msg || "");
    box.classList.remove("hidden");
    if (S.toastTimer) clearTimeout(S.toastTimer);
    S.toastTimer = setTimeout(() => box.classList.add("hidden"), ms || 2400);
  }

  function loadPrefs() {
    S.prefs.fontSize = defaultFontSize();
    try {
      const p = JSON.parse(localStorage.getItem(PREFS_KEY) || "null");
      if (p && typeof p === "object") {
        S.prefs.customFontSize = Boolean(p.customFontSize);
        if (S.prefs.customFontSize) S.prefs.fontSize = clampNum(p.fontSize, 14, 24, S.prefs.fontSize);
        S.prefs.lineHeight = clampNum(p.lineHeight, 1.5, 2.2, 1.75);
        S.prefs.fontFamily = p.fontFamily === "serif" ? "serif" : "sans";
        S.prefs.moyu = Boolean(p.moyu);
      }
    } catch (_) {}
    applyPrefs();
  }

  function applyPrefs() {
    const root = document.documentElement;
    if (S.prefs.customFontSize) root.style.setProperty("--reader-font-size", S.prefs.fontSize + "px");
    else root.style.removeProperty("--reader-font-size");
    root.style.setProperty("--reader-line-height", String(S.prefs.lineHeight));
    if (S.prefs.fontFamily === "serif") root.dataset.readerFont = "serif";
    else delete root.dataset.readerFont;
    if (S.prefs.moyu) root.dataset.moyu = "1";
    else delete root.dataset.moyu;
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(S.prefs)); } catch (_) {}
  }

  function getCurrentTheme() {
    try {
      const t = localStorage.getItem(THEME_KEY);
      if (t && THEMES.some((x) => x.id === t)) return t;
    } catch (_) {}
    return "midnight";
  }

  function setTheme(themeId) {
    if (!THEMES.some((x) => x.id === themeId)) return;
    if (themeId === "midnight") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = themeId;
    try { localStorage.setItem(THEME_KEY, themeId); } catch (_) {}
  }

  function paletteFor(seed) {
    let hash = 0;
    const str = String(seed || "");
    for (let i = 0; i < str.length; i++) hash = ((hash << 5) - hash + str.charCodeAt(i)) | 0;
    return COVER_PALETTES[Math.abs(hash) % COVER_PALETTES.length];
  }

  function formatRelTime(iso) {
    if (!iso) return "";
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts)) return String(iso).slice(0, 10);
    const diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return "刚刚";
    if (diff < 3600) return Math.floor(diff / 60) + " 分钟前";
    if (diff < 86400) return Math.floor(diff / 3600) + " 小时前";
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + " 天前";
    return String(iso).slice(0, 10);
  }

  async function apiGet(url) {
    const resp = await fetch(url, { credentials: "same-origin", cache: "no-store" });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || "请求失败 (" + resp.status + ")");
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
    if (!resp.ok) throw new Error(data.error || "请求失败 (" + resp.status + ")");
    return data;
  }

  async function refreshLiveState() { S.live = await apiGet("/api/live"); return S.live; }
  async function refreshProgressMap() { try { S.progressMap = (await apiGet("/api/novel/progress")).progress || {}; } catch (_) { S.progressMap = {}; } return S.progressMap; }
  async function refreshMetaMap() { try { S.metaMap = (await apiGet("/api/novel/reader_meta")).meta || {}; } catch (_) { S.metaMap = {}; } return S.metaMap; }
  function getNovelDisplayTitle(novelId, fallbackTitle) { const m = S.metaMap[novelId]; return (m && m.custom_title) || fallbackTitle || novelId || ""; }
  function scrollPageTo(y) {
    const top = Math.max(0, Math.round(Number(y) || 0));
    try { window.scrollTo({ top, left: 0, behavior: "auto" }); } catch (_) { window.scrollTo(0, top); }
    document.documentElement.scrollTop = top;
    if (document.body) document.body.scrollTop = top;
  }

  async function persistNovelProgress(novelId, chapterIndex, scrollRatio) {
    if (!novelId) return;
    const ratio = clampNum(scrollRatio, 0, 1, 0);
    S.progressMap[novelId] = { chapter_index: chapterIndex, scroll_ratio: ratio, updated_at: new Date().toISOString() };
    try {
      await apiPost("/api/novel/progress", { novel_id: novelId, chapter_index: chapterIndex, scroll_ratio: ratio });
    } catch (_) {}
  }

  function makeTypoCover(title, tagText, footText, seed) {
    const [c1, c2] = paletteFor(seed || title);
    const wrap = h("div", { cls: "book-cover-typo" },
      h("div", { cls: "book-cover-tag" }, tagText),
      h("div", { cls: "book-cover-name" }, title),
      h("div", { cls: "book-cover-foot" }, footText)
    );
    wrap.style.setProperty("--cover-a", c1);
    wrap.style.setProperty("--cover-b", c2);
    return wrap;
  }

  function renderShelf() {
    S.view = "shelf";
    closeSheet();
    setMenuVisible(false);
    $("shelfView").classList.remove("hidden");
    $("readerView").classList.add("hidden");
    $("shelfImportBtn").classList.toggle("hidden", S.shelfTab !== "novels");
    syncApiBadge();
    document.querySelectorAll(".shelf-tab").forEach((b) => b.classList.toggle("active", b.dataset.shelfTab === S.shelfTab));

    const grid = $("shelfGrid");
    const empty = $("shelfEmpty");
    clearEl(grid);
    clearEl(empty);
    const live = S.live || {};

    if (S.shelfTab === "theaters") {
      const sessions = Array.isArray(live.sessions) ? live.sessions : [];
      if (!sessions.length) {
        grid.classList.add("hidden"); empty.classList.remove("hidden");
        empty.append(
          h("div", { cls: "shelf-empty-title" }, "欢迎来到 AGY-Tavern 极简书架 ✨"),
          h("div", { cls: "guide-steps" },
            h("div", { cls: "guide-step" }, h("strong", null, "① 10 秒原地接入 AI 模型"), "点上方「⚡ 接 AI」即可直接填入 DeepSeek / 智谱免费 / Gemini 等 API Key 并测通，也支持切到完整版精调。"),
            h("div", { cls: "guide-step" }, h("strong", null, "② 导入小说，随时穿书当主角"), "切到「我的书库」导入 .txt / .epub / .docx，看书免费，任意章节末尾可一键「穿书开团」。"),
            h("div", { cls: "guide-step" }, h("strong", null, "③ 电脑与手机自动同步进度"), "所有存档和看书章节自动同步，随时轻点正文呼出排版、目录与摸鱼开关。")
          ),
          h("div", { cls: "shelf-empty-actions" },
            h("button", { cls: "btn-primary", type: "button", data: { action: "open-api" } }, "⚡ 接入 AI 模型"),
            h("button", { cls: "btn-outline", type: "button", data: { shelfTab: "novels" } }, "📚 去书库看小说"),
            h("a", { cls: "btn-outline", href: "/" }, "⚙️ 完整控制台")
          )
        );
        return;
      }
      grid.classList.remove("hidden");
      empty.classList.add("hidden");
      sessions.forEach((sess) => {
        const cleanTitle = String(sess.display_title || sess.char_label || sess.id).replace(/^📜\s*/, "");
        const cover = h("div", { cls: "book-cover" });
        if (sess.avatar) {
          cover.append(h("img", {
            src: sess.avatar, alt: cleanTitle, loading: "lazy",
            on: { error: () => { clearEl(cover); cover.append(makeTypoCover(cleanTitle, "互动剧场", "第 " + (sess.floor || 0) + " 楼", sess.id), h("span", { cls: "book-badge" }, "F" + (sess.floor || 0))); } },
          }));
        } else {
          cover.append(makeTypoCover(cleanTitle, "互动剧场", "第 " + (sess.floor || 0) + " 楼", sess.id));
        }
        cover.append(h("span", { cls: "book-badge" }, "F" + (sess.floor || 0)));
        grid.append(h("button", { cls: "book-card", type: "button", data: { action: "open-session", sessionId: sess.id } },
          cover,
          h("div", { cls: "book-meta" },
            h("div", { cls: "book-title" }, cleanTitle),
            h("div", { cls: "book-sub" }, sess.act_title || ("当前第 " + (sess.floor || 0) + " 楼")),
            h("div", { cls: "book-time" }, formatRelTime(sess.updated_at) || "点击继续游玩")
          )
        ));
      });
      return;
    }

    const novels = Array.isArray(live.novels) ? live.novels : [];
    if (!novels.length) {
      grid.classList.add("hidden"); empty.classList.remove("hidden");
      empty.append(
        h("div", { cls: "shelf-empty-title" }, "书库还是空的 📚"),
        h("div", { cls: "shelf-empty-desc" }, "支持导入本地 .txt / .epub / .docx / .md / .html 小说，纯看原著零消耗，任意章节末尾都能一键穿书开团。"),
        h("div", { cls: "shelf-empty-actions" },
          h("button", { cls: "btn-primary", type: "button", data: { action: "trigger-import" } }, "+ 导入本地小说"),
          h("button", { cls: "btn-outline", type: "button", data: { action: "open-guide" } }, "❓ 查看上手指南")
        )
      );
      return;
    }
    grid.classList.remove("hidden");
    empty.classList.add("hidden");
    novels.forEach((nv) => {
      const nid = nv.id || nv.novel_id;
      const prog = S.progressMap[nid];
      const meta = S.metaMap[nid] || {};
      const dispTitle = getNovelDisplayTitle(nid, nv.title || nid);
      const totalCh = Number(nv.chapter_count || nv.chapters_count || nv.total_chapters || (Array.isArray(nv.chapters) ? nv.chapters.length : 0));
      const lastCh = prog && prog.chapter_index ? Number(prog.chapter_index) : 0;
      const cover = h("div", { cls: "book-cover" });
      if (meta.cover_url) {
        cover.append(h("img", {
          src: meta.cover_url, alt: dispTitle, loading: "lazy",
          on: { error: () => { clearEl(cover); cover.append(makeTypoCover(dispTitle, "本地书库", "共 " + totalCh + " 章", nid), lastCh > 0 ? h("span", { cls: "book-badge" }, "第 " + lastCh + " 章") : null); } },
        }));
      } else {
        cover.append(makeTypoCover(dispTitle, "本地书库", "共 " + totalCh + " 章", nid));
      }
      if (lastCh > 0) cover.append(h("span", { cls: "book-badge" }, "第 " + lastCh + " 章"));
      const cardBtn = h("button", { cls: "book-card", type: "button", data: { action: "open-novel", novelId: nid } },
        cover,
        h("div", { cls: "book-meta" },
          h("div", { cls: "book-title" }, dispTitle),
          h("div", { cls: "book-sub" }, lastCh > 0 ? ("上次读到第 " + lastCh + " / " + totalCh + " 章") : ("共 " + totalCh + " 章 · 尚未开读")),
          h("div", { cls: "book-time" }, prog && prog.updated_at ? formatRelTime(prog.updated_at) : "点击开始阅读")
        )
      );
      const moreBtn = h("button", { cls: "book-more-btn", type: "button", title: "管理书籍（封面/重命名/删除）", "aria-label": "管理书籍", data: { action: "manage-novel", novelId: nid } }, "⋯");
      grid.append(h("div", { cls: "book-card-wrap" }, cardBtn, moreBtn));
    });
  }

  async function handleImportNovelFile(file) {
    if (!file) return;
    showToast("正在导入《" + file.name + "》…", 4000);
    try {
      const resp = await fetch("/api/import/novel?filename=" + encodeURIComponent(file.name), {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/octet-stream" }, body: file,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || "导入失败");
      await refreshLiveState();
      S.shelfTab = "novels";
      renderShelf();
      showToast("已导入《" + ((data.novel && data.novel.title) || file.name) + "》");
    } catch (err) {
      showToast("导入失败：" + err.message, 3500);
    }
  }

  function setMenuVisible(flag) {
    S.menuVisible = Boolean(flag);
    ["readerTopBar", "readerBottomBar"].forEach((id) => { $(id).classList.toggle("visible", S.menuVisible); $(id).setAttribute("aria-hidden", String(!S.menuVisible)); });
  }
  function openSheet(title, renderFn) {
    setMenuVisible(false);
    $("sheetTitle").textContent = title;
    const body = $("sheetBody");
    clearEl(body);
    if (typeof renderFn === "function") renderFn(body);
    $("sheetBackdrop").classList.remove("hidden");
  }
  const closeSheet = () => $("sheetBackdrop").classList.add("hidden");
  function getScrollRatio() {
    const y = window.scrollY || document.documentElement.scrollTop || (document.body ? document.body.scrollTop : 0) || 0;
    const maxS = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    return maxS <= 10 ? 0 : clampNum(y / maxS, 0, 1, 0);
  }

  async function handleUploadCoverFile(file) {
    const nid = S.coverTargetNovelId;
    if (!file || !nid) return;
    if (file.size > 5 * 1024 * 1024) { showToast("封面图片不能超过 5MB", 3200); return; }
    showToast("正在上传封面…", 3000);
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result || ""));
        fr.onerror = () => reject(new Error("读取本地图片失败"));
        fr.readAsDataURL(file);
      });
      const data = await apiPost("/api/novel/reader_cover", { novel_id: nid, data_base64: dataUrl });
      S.metaMap = data.meta || (await refreshMetaMap());
      if (S.view === "shelf") renderShelf();
      openManageNovelSheet(nid);
      showToast("封面已更新（仅极简书库显示）");
    } catch (err) {
      showToast("封面上传失败：" + err.message, 3500);
    }
  }

  function openSearchCoverSheet(novelId, origTitle) {
    let engine = "magius";
    let subSource = "pixiv";
    let page = 1;
    let nextPage = 2;
    openSheet("🔍 搜图选封面", (body) => {
      const qInp = h("input", { cls: "field-input", type: "search", placeholder: "输入书名、角色或日/英文标签…", value: getNovelDisplayTitle(novelId, origTitle) });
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
          statusEl.textContent = "找到 " + cands.length + " 张候选图" + note + "，点击直接设为封面：";
          cands.forEach((c) => {
            const imgUrl = String(c.url || "").trim();
            const thumb = String(c.thumb_url || imgUrl).trim();
            const fbUrl = String(c.fallback_url || thumb || imgUrl).trim();
            if (!imgUrl) return;
            const proxySrc = "/api/media/proxy?url=" + encodeURIComponent(thumb) + (fbUrl !== thumb ? "&fallback=" + encodeURIComponent(fbUrl) : "");
            const badge = c.bookmark_count ? ("♥ " + c.bookmark_count) : (c.source_name || "搜图");
            const card = h("button", {
              cls: "cover-cand-card", type: "button", title: c.title || badge,
              on: { click: async () => {
                card.disabled = true;
                showToast("正在拉取并保存封面…", 4000);
                try {
                  const r = await apiPost("/api/novel/reader_cover", { novel_id: novelId, image_url: imgUrl, fallback_url: fbUrl });
                  S.metaMap = r.meta || (await refreshMetaMap());
                  if (S.view === "shelf") renderShelf();
                  openManageNovelSheet(novelId);
                  showToast("封面已设为极简书库封面");
                } catch (err) { card.disabled = false; showToast("设置封面失败：" + err.message, 3500); }
              } },
            }, h("img", { src: proxySrc, alt: c.title || "候选封面", loading: "lazy", on: { error: () => card.remove() } }), h("span", { cls: "cover-cand-src" }, badge));
            grid.append(card);
          });
        } catch (err) { statusEl.textContent = "搜图失败：" + err.message; }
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
        h("button", { cls: "btn-outline", type: "button", on: { click: () => openManageNovelSheet(novelId) } }, "← 返回书籍管理")
      );
      runSearch(true);
    });
  }

  function openManageNovelSheet(novelId) {
    const nv = ((S.live && Array.isArray(S.live.novels)) ? S.live.novels : []).find((x) => (x.id || x.novel_id) === novelId);
    if (!nv) return;
    const origTitle = nv.title || novelId;
    const meta = S.metaMap[novelId] || {};
    openSheet("📖 管理书籍", (body) => {
      const thumb = h("div", { cls: "cover-preview-thumb" }, meta.cover_url ? h("img", { src: meta.cover_url, alt: origTitle }) : "默认封面");
      const upBtn = h("button", { cls: "pill-opt", type: "button", on: { click: () => { S.coverTargetNovelId = novelId; $("coverFileInput").click(); } } }, "🖼️ 本地上传");
      const searchBtn = h("button", { cls: "pill-opt active", type: "button", on: { click: () => openSearchCoverSheet(novelId, origTitle) } }, "🔍 搜图选封面");
      const clrBtn = meta.cover_url ? h("button", {
        cls: "pill-opt", type: "button",
        on: { click: async () => { try { const r = await apiPost("/api/novel/reader_meta", { novel_id: novelId, clear_cover: true }); S.metaMap = r.meta || {}; if (S.view === "shelf") renderShelf(); openManageNovelSheet(novelId); showToast("已恢复默认封面"); } catch (e) { showToast("操作失败：" + e.message); } } },
      }, "恢复默认") : null;
      const nameInp = h("input", { cls: "field-input", type: "text", maxLength: 80, placeholder: origTitle, value: meta.custom_title || "" });
      const saveNameBtn = h("button", {
        cls: "btn-primary", type: "button",
        on: { click: async () => { try { const r = await apiPost("/api/novel/reader_meta", { novel_id: novelId, custom_title: nameInp.value.trim() }); S.metaMap = r.meta || {}; if (S.view === "shelf") renderShelf(); else if (S.view === "novel") updateNovelStatusStrip(); closeSheet(); showToast(nameInp.value.trim() ? "书库显示名已更新" : "已恢复原著书名"); } catch (e) { showToast("保存失败：" + e.message); } } },
      }, "保存书库显示名");
      const delBtn = h("button", {
        cls: "btn-danger", type: "button",
        on: { click: async () => {
          if (!window.confirm("确定删除《" + getNovelDisplayTitle(novelId, origTitle) + "》？\n将同步从「小说工坊」中永久删除该本地小说文件。")) return;
          try { await apiPost("/api/novel/delete", { novel_id: novelId }); delete S.tocCache[novelId]; await Promise.all([refreshLiveState(), refreshProgressMap(), refreshMetaMap()]); closeSheet(); renderShelf(); showToast("已同步删除该小说"); }
          catch (e) { showToast("删除失败：" + e.message, 3500); }
        } },
      }, "🗑️ 删除小说（与小说工坊同步）");
      body.append(
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "极简书库封面（不影响完整版小说工坊）"), h("div", { cls: "cover-preview-row" }, thumb, h("div", { cls: "pill-group" }, searchBtn, upBtn, clrBtn))),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "极简书库重命名（留空恢复原著名：" + origTitle + "）"), nameInp, saveNameBtn),
        h("div", { cls: "set-row" }, h("div", { cls: "entity-sub" }, "说明：封面与重命名仅作用于极简阅读前端；新增与删除与小说工坊实时同步。"), delBtn)
      );
    });
  }

  function scheduleSaveNovelProgress() {
    if (S.view !== "novel" || !S.novel) return;
    if (S.saveTimer) clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(() => { if (S.view === "novel" && S.novel) persistNovelProgress(S.novel.novel_id, S.novel.index, getScrollRatio()); }, 1200);
  }
  function flushNovelProgressNow() {
    if (S.saveTimer) { clearTimeout(S.saveTimer); S.saveTimer = null; }
    if (S.view === "novel" && S.novel) return persistNovelProgress(S.novel.novel_id, S.novel.index, getScrollRatio());
    return Promise.resolve();
  }

  function renderReaderBottomBar() {
    const bar = $("readerBottomBar");
    clearEl(bar);
    const items = S.view === "novel"
      ? [{ ico: "📑", text: "目录", action: "open-toc" }, { ico: "✨", text: "穿书开团", action: "open-isekai" }, { ico: "Aa", text: "排版", action: "open-settings" }, { ico: "📚", text: "书架", action: "back-shelf" }]
      : [{ ico: "🧭", text: "人物状态", action: "open-status" }, { ico: "Aa", text: "排版", action: "open-settings" }, { ico: "⚡", text: "引擎", action: "open-engine" }, { ico: "📚", text: "书架", action: "back-shelf" }];
    items.forEach((it) => bar.append(h("button", { cls: "float-nav-btn", type: "button", data: { action: it.action } }, h("span", { cls: "float-nav-ico" }, it.ico), h("span", null, it.text))));
  }

  async function openNovel(novelId, chapterIndex, restoreScroll) {
    if (!novelId) return;
    if (S.saveTimer) { clearTimeout(S.saveTimer); S.saveTimer = null; }
    const reqSeq = ++S.novelReqSeq;
    if (document.activeElement && typeof document.activeElement.blur === "function") document.activeElement.blur();
    const prog = S.progressMap[novelId];
    const targetIdx = chapterIndex || (prog && prog.chapter_index) || 1;
    const qs = "?novel_id=" + encodeURIComponent(novelId) + "&index=" + encodeURIComponent(String(targetIdx)) + (S.tocCache[novelId] ? "" : "&include_toc=1");
    showToast("正在加载章节…", 1800);
    try {
      const data = await apiGet("/api/novel/chapter" + qs);
      if (reqSeq !== S.novelReqSeq) return;
      if (Array.isArray(data.toc)) S.tocCache[novelId] = data.toc;
      S.novel = data; S.view = "novel";
      closeSheet(); setMenuVisible(false);
      $("shelfView").classList.add("hidden"); $("readerView").classList.remove("hidden");
      $("novelStatusStrip").classList.remove("hidden"); $("novelFooterNav").classList.remove("hidden");
      $("theaterDock").classList.add("hidden");
      $("readerScroll").classList.remove("theater-mode", "dock-expanded");
      renderReaderBottomBar(); renderNovelChapter();
      const ratio = restoreScroll && prog && prog.chapter_index === data.index ? Number(prog.scroll_ratio || 0) : 0;
      const applyScroll = () => {
        if (ratio > 0.01) scrollPageTo(Math.round(Math.max(0, document.documentElement.scrollHeight - window.innerHeight) * ratio));
        else scrollPageTo(0);
        updateNovelStatusStrip();
      };
      applyScroll();
      requestAnimationFrame(() => requestAnimationFrame(applyScroll));
      persistNovelProgress(data.novel_id, data.index, ratio);
    } catch (err) {
      if (reqSeq === S.novelReqSeq) showToast("加载章节失败：" + err.message, 3200);
    }
  }

  function updateNovelStatusStrip() {
    if (S.view !== "novel" || !S.novel) return;
    const dispTitle = getNovelDisplayTitle(S.novel.novel_id, S.novel.title);
    const total = Math.max(1, Number(S.novel.total_chapters || 1));
    const pct = Math.min(100, Math.max(1, Math.round((Number(S.novel.index || 1) / total) * 100)));
    $("stripBookTitle").textContent = dispTitle + " · " + S.novel.chapter_title;
    $("stripChapterMeta").textContent = S.novel.index + "/" + total + " · " + pct + "%";
    $("readerTitle").textContent = dispTitle;
    $("readerSub").textContent = S.novel.chapter_title;
  }

  function renderNovelChapter() {
    const nv = S.novel;
    if (!nv) return;
    updateNovelStatusStrip();
    const article = $("readerArticle");
    clearEl(article);
    article.append(h("h1", { cls: "chapter-heading" }, nv.chapter_title));
    const paras = String(nv.content || "").replace(/\r\n/g, "\n").split("\n").map((s) => s.trim()).filter(Boolean);
    const normTitle = String(nv.chapter_title || "").replace(/\s+/g, "");
    if (paras.length > 1 && paras[0].replace(/\s+/g, "") === normTitle) paras.shift();
    if (!paras.length) article.append(h("p", { cls: "novel-para" }, "（本章暂无正文内容）"));
    else paras.forEach((line) => article.append(h("p", { cls: "novel-para" }, line)));

    const nav = $("novelFooterNav");
    clearEl(nav);
    const hasPrev = nv.prev_index !== null && nv.prev_index !== undefined;
    const hasNext = nv.next_index !== null && nv.next_index !== undefined;
    nav.append(
      h("div", { cls: "novel-pager-row" },
        h("button", { cls: "btn-outline", type: "button", disabled: !hasPrev, data: hasPrev ? { action: "goto-chapter", chapterIndex: String(nv.prev_index) } : null }, "← 上一章"),
        h("button", { cls: "btn-outline", type: "button", disabled: !hasNext, data: hasNext ? { action: "goto-chapter", chapterIndex: String(nv.next_index) } : null }, "下一章 →")
      ),
      h("button", { cls: "btn-primary", type: "button", data: { action: "open-isekai" } }, "✨ 从本章穿书开团")
    );
  }

  async function openTocSheet() {
    if (!S.novel) return;
    const nid = S.novel.novel_id;
    if (!S.tocCache[nid]) {
      try {
        const res = await apiGet("/api/novel/chapter?novel_id=" + encodeURIComponent(nid) + "&index=" + encodeURIComponent(String(S.novel.index)) + "&include_toc=1");
        S.tocCache[nid] = Array.isArray(res.toc) ? res.toc : [];
      } catch (err) {
        showToast("加载目录失败：" + err.message);
        return;
      }
    }
    const toc = S.tocCache[nid] || [];
    openSheet("章节目录（共 " + toc.length + " 章）", (body) => {
      const list = h("div", { cls: "toc-list" });
      const draw = (qRaw) => {
        clearEl(list);
        const q = String(qRaw || "").trim().toLowerCase();
        const filtered = q ? toc.filter((c) => String(c.title).toLowerCase().includes(q) || String(c.index).includes(q)) : toc;
        const limit = q ? 200 : 300;
        filtered.slice(0, limit).forEach((ch) => {
          list.append(h("button", {
            cls: "toc-item" + (ch.index === S.novel.index ? " active" : ""),
            type: "button", data: { action: "goto-chapter", chapterIndex: String(ch.index) },
          }, h("span", null, ch.title), h("span", { cls: "book-time" }, "#" + ch.index)));
        });
        if (!filtered.length) list.append(h("div", { cls: "entity-sub" }, "没有找到匹配的章节"));
        else if (filtered.length > limit) list.append(h("div", { cls: "entity-sub" }, "共 " + filtered.length + " 章匹配，输入更具体关键词可精准定位"));
      };
      const search = h("input", { cls: "field-input", type: "search", placeholder: "搜索章节名或章号…", on: { input: (e) => draw(e.target.value) } });
      body.append(search, list);
      draw("");
      requestAnimationFrame(() => { const act = list.querySelector(".toc-item.active"); if (act) act.scrollIntoView({ block: "center" }); });
    });
  }

  function getDefaultProtagonistName() {
    const live = S.live || {};
    if (live.active_session && live.active_session.persona_name) return live.active_session.persona_name;
    const personas = Array.isArray(live.personas) ? live.personas : [];
    const hit = personas.find((p) => p.id === (live.config && live.config.active_persona)) || personas[0];
    return (hit && hit.name) || "";
  }

  function openIsekaiSheet() {
    if (!S.novel) return;
    const nv = S.novel;
    openSheet("✨ 从本章穿书开团", (body) => {
      const inp = h("input", { cls: "field-input", type: "text", maxLength: 40, placeholder: "留空则自动识别原著主角或默认人设", value: "" });
      const goBtn = h("button", { cls: "btn-primary", type: "button" }, "🚀 立即穿书进入互动剧场");
      goBtn.addEventListener("click", async () => {
        goBtn.disabled = true;
        goBtn.textContent = "正在构建世界线…";
        try {
          const res = await apiPost("/api/novel/direct_read_create", {
            novel_id: nv.novel_id, start_chapter: nv.index, protagonist_name: inp.value.trim(), auto_start: true,
          });
          await refreshLiveState();
          closeSheet();
          showToast("穿书成功！欢迎来到《" + nv.title + "》");
          if (res.session_id) await openSession(res.session_id, true);
          else if (S.live && S.live.active_session) enterTheaterView();
        } catch (err) {
          goBtn.disabled = false;
          goBtn.textContent = "🚀 立即穿书进入互动剧场";
          showToast("穿书失败：" + err.message, 3500);
        }
      });
      body.append(
        h("div", { cls: "entity-sub" }, "将以《" + nv.title + "》的「" + nv.chapter_title + "」（第 " + nv.index + " 章）作为切入点，零消耗极速建档并直接进入互动跑团。"),
        h("div", { cls: "set-row" }, h("label", { cls: "set-label" }, "主角称呼（默认继承当前人设）"), inp),
        goBtn
      );
    });
  }

  function renderSafeInline(parent, text) {
    const str = String(text || "");
    const re = /(\*\*[^*]+\*\*|\*[^*\n]+\*)/g;
    let last = 0;
    let m;
    while ((m = re.exec(str)) !== null) {
      if (m.index > last) parent.append(document.createTextNode(str.slice(last, m.index)));
      const tok = m[0];
      parent.append(tok.startsWith("**") && tok.endsWith("**") ? h("strong", null, tok.slice(2, -2)) : h("em", null, tok.slice(1, -1)));
      last = m.index + tok.length;
    }
    if (last < str.length) parent.append(document.createTextNode(str.slice(last)));
  }

  function renderProseInto(container, rawText) {
    clearEl(container);
    String(rawText || "").replace(/\r\n/g, "\n").split("\n").forEach((raw) => {
      const line = raw.trim();
      if (!line) return;
      if (/^[-*_]{3,}$/.test(line)) { container.append(document.createElement("hr")); return; }
      const p = document.createElement("p");
      renderSafeInline(p, line);
      container.append(p);
    });
  }

  const getActiveEngine = () => ((S.live && S.live.api_config && S.live.api_config.engine_mode) === "api" ? "api" : "antigravity");
  async function openSession(sessionId, skipResume) {
    try { if (!skipResume && sessionId) await apiPost("/api/session/resume", { session_id: sessionId }); await refreshLiveState(); enterTheaterView(); }
    catch (err) { showToast("打开剧场失败：" + err.message, 3200); }
  }

  function enterTheaterView() {
    const sess = S.live && S.live.active_session;
    if (!sess) { showToast("未找到有效剧场存档"); renderShelf(); return; }
    S.view = "theater";
    closeSheet();
    setMenuVisible(false);
    $("shelfView").classList.add("hidden");
    $("readerView").classList.remove("hidden");
    $("novelStatusStrip").classList.add("hidden");
    $("novelFooterNav").classList.add("hidden");
    $("theaterDock").classList.remove("hidden");
    $("readerScroll").classList.add("theater-mode");
    renderReaderBottomBar();
    renderTheaterMessages(true);
  }

  function renderTheaterMessages(scrollBottom) {
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    const cleanTitle = String((sess.scenario && sess.scenario.name) || sess.character_name || sess.id).replace(/^📜\s*/, "");
    const activeAct = sess.scenario && Array.isArray(sess.scenario.acts) ? sess.scenario.acts.find((a) => a && a.status === "active") : null;
    $("readerTitle").textContent = cleanTitle;
    $("readerSub").textContent = (activeAct ? activeAct.title + " · " : "") + "F" + (sess.current_floor || 0) + " · " + (getActiveEngine() === "api" ? "API" : "AGY CLI");

    const article = $("readerArticle");
    clearEl(article);
    if (sess.character_avatar) {
      const fig = h("figure", { cls: "story-illus" });
      fig.append(h("img", { src: sess.character_avatar, alt: cleanTitle, loading: "lazy", on: { error: () => fig.remove() } }));
      article.append(fig);
    }

    const msgs = Array.isArray(sess.messages) ? sess.messages : [];
    let lastAiIdx = -1;
    for (let i = msgs.length - 1; i >= 0; i--) { if (msgs[i].role === "assistant") { lastAiIdx = i; break; } }

    let lastDivider = "";
    msgs.forEach((m, idx) => {
      if (m.role === "user") {
        article.append(h("div", { cls: "turn-user" }, h("div", { cls: "turn-user-label" }, "▸ 你的行动"), h("div", null, m.content || "")));
        return;
      }
      const divTitle = m.title && m.title !== "F" + m.floor ? "第 " + m.floor + " 节 · " + m.title : "";
      if (divTitle && divTitle !== lastDivider) { article.append(h("div", { cls: "scene-divider" }, divTitle)); lastDivider = divTitle; }
      const proseBox = h("div", { cls: "turn-ai-body" });
      renderProseInto(proseBox, m.content || "");
      const wrap = h("section", { cls: "turn-ai" }, proseBox);

      if (idx === lastAiIdx && !S.streaming) {
        const tools = h("div", { cls: "turn-tools" });
        const sc = Number(m.swipe_count || 1);
        const si = Number(m.swipe_index || 0);
        if (sc > 1) {
          tools.append(
            h("button", { cls: "turn-tool-btn", type: "button", disabled: si <= 0, data: { action: "select-swipe", swipeIndex: String(si - 1) } }, "◀"),
            h("span", { cls: "turn-swipe-meta" }, si + 1 + "/" + sc),
            h("button", { cls: "turn-tool-btn", type: "button", disabled: si >= sc - 1, data: { action: "select-swipe", swipeIndex: String(si + 1) } }, "▶")
          );
        }
        if (Number(m.floor || 0) > 0) {
          tools.append(
            h("button", { cls: "turn-tool-btn", type: "button", data: { action: "regen-turn" } }, "↻ 重写本段"),
            h("button", { cls: "turn-tool-btn", type: "button", data: { action: "rewind-turn", floor: String(Math.max(0, Number(m.floor) - 2)) } }, "↶ 撤回本轮")
          );
        }
        if (tools.childNodes.length) wrap.append(tools);
      }
      article.append(wrap);
    });

    renderQuickChoices(sess.latest_choices || []);
    if (scrollBottom) requestAnimationFrame(() => window.scrollTo(0, document.documentElement.scrollHeight));
  }

  function renderQuickChoices(choices) {
    const row = $("quickChoicesRow");
    clearEl(row);
    const list = Array.isArray(choices) ? choices.filter(Boolean).slice(0, 3) : [];
    if (!list.length || !$("theaterDock").classList.contains("expanded")) { row.classList.add("hidden"); return; }
    row.classList.remove("hidden");
    list.forEach((ch) => row.append(h("button", { cls: "choice-chip", type: "button", data: { action: "pick-choice", choiceText: String(ch) } }, ch)));
  }

  function setDockExpanded(flag) {
    const exp = Boolean(flag);
    $("theaterDock").classList.toggle("expanded", exp);
    $("readerScroll").classList.toggle("dock-expanded", exp && S.view === "theater");
    renderQuickChoices((S.live && S.live.active_session && S.live.active_session.latest_choices) || []);
  }

  function updateSendButton() {
    const btn = $("theaterSendBtn");
    if (!btn) return;
    btn.textContent = S.streaming ? "停止" : "发送";
    btn.classList.toggle("stop", S.streaming);
    btn.dataset.action = S.streaming ? "stop-stream" : "send-turn";
  }

  async function runStreamTurn(userText, asSwipe) {
    if (S.streaming) return;
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    const text = String(userText || "").trim();
    if (!asSwipe && !text) return;

    const eng = getActiveEngine();
    const endpoint = eng === "antigravity" ? "/api/agy_cli/chat_stream" : "/api/llm/chat_stream";
    if (eng === "antigravity" && S.live.agy_cli && S.live.agy_cli.lan_restricted) {
      const inp = $("theaterInput");
      if (!asSwipe && inp && !inp.value.trim()) inp.value = text;
      showToast("当前局域网伴侣未开放 AGY CLI，请先配置或切换为 API 引擎", 3400);
      openApiSheet();
      return;
    }

    S.streaming = true;
    S.abortCtrl = new AbortController();
    updateSendButton();
    setDockExpanded(false);

    const article = $("readerArticle");
    if (!asSwipe) article.append(h("div", { cls: "turn-user" }, h("div", { cls: "turn-user-label" }, "▸ 你的行动"), h("div", null, text)));
    const aiBody = h("div", { cls: "turn-ai-body turn-streaming-cursor" }, asSwipe ? "正在重新演绎本段…" : "正在生成剧情…");
    article.append(h("section", { cls: "turn-ai" }, aiBody));
    window.scrollTo(0, document.documentElement.scrollHeight);

    let accText = "";
    const finishStreaming = () => { S.streaming = false; S.abortCtrl = null; updateSendButton(); };
    try {
      const resp = await fetch(endpoint, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: asSwipe ? "" : text, session_id: sess.id, as_swipe: Boolean(asSwipe) }),
        signal: S.abortCtrl.signal,
      });
      if (!resp.ok || !(resp.headers.get("content-type") || "").toLowerCase().includes("text/event-stream")) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || "请求失败 (" + resp.status + ")");
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buf = "";
      const processChunks = (chunks) => {
        for (const chunk of chunks) {
          const dataLines = chunk.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim());
          if (!dataLines.length) continue;
          let ev = null;
          try { ev = JSON.parse(dataLines.join("\n")); } catch (_) { continue; }
          if (ev && ev.type === "delta" && ev.text) {
            accText += ev.text;
            renderProseInto(aiBody, accText);
            window.scrollTo(0, document.documentElement.scrollHeight);
          } else if (ev && ev.type === "error") {
            throw new Error(ev.error || "流式生成出错");
          }
        }
      };
      while (true) {
        const { value, done } = await reader.read();
        buf += (done ? decoder.decode() : decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
        const parts = buf.split("\n\n");
        buf = done ? "" : (parts.pop() || "");
        processChunks(parts);
        if (done) break;
      }
      await refreshLiveState();
      finishStreaming();
      renderTheaterMessages(true);
    } catch (err) {
      const isAbort = Boolean(err && err.name === "AbortError");
      const msg = (err && err.message) || String(err);
      if (!isAbort && !asSwipe && text && $("theaterInput") && !$("theaterInput").value.trim()) $("theaterInput").value = text;
      showToast(isAbort ? "已停止生成" : ("生成失败：" + msg), 3600);
      await refreshLiveState().catch(() => {});
      finishStreaming();
      renderTheaterMessages(false);
      if (!isAbort && /api\s*key|密钥|未配置|profile/i.test(msg)) openApiSheet();
    } finally {
      if (S.streaming || S.abortCtrl) finishStreaming();
    }
  }

  function openSettingsSheet() {
    openSheet("排版与外观", (body) => {
      const curTheme = getCurrentTheme();
      const tGroup = h("div", { cls: "pill-group" });
      THEMES.forEach((th) => {
        const b = h("button", { cls: "pill-opt" + (th.id === curTheme ? " active" : ""), type: "button" }, th.label);
        b.addEventListener("click", () => { setTheme(th.id); tGroup.querySelectorAll(".pill-opt").forEach((x) => x.classList.remove("active")); b.classList.add("active"); });
        tGroup.append(b);
      });

      const curFs = S.prefs.customFontSize ? S.prefs.fontSize : defaultFontSize();
      const fsVal = h("span", { cls: "range-val" }, curFs + "px");
      const fsRange = h("input", { type: "range", min: "14", max: "24", step: "1", value: String(curFs), on: { input: (e) => { S.prefs.customFontSize = true; S.prefs.fontSize = Number(e.target.value); fsVal.textContent = S.prefs.fontSize + "px"; applyPrefs(); } } });
      const lhVal = h("span", { cls: "range-val" }, S.prefs.lineHeight.toFixed(2));
      const lhRange = h("input", { type: "range", min: "1.5", max: "2.2", step: "0.05", value: String(S.prefs.lineHeight), on: { input: (e) => { S.prefs.lineHeight = Number(e.target.value); lhVal.textContent = S.prefs.lineHeight.toFixed(2); applyPrefs(); } } });

      const ffGroup = h("div", { cls: "pill-group" });
      [{ id: "sans", label: "系统无衬线" }, { id: "serif", label: "衬线宋体" }].forEach((f) => {
        const b = h("button", { cls: "pill-opt" + (S.prefs.fontFamily === f.id ? " active" : ""), type: "button" }, f.label);
        b.addEventListener("click", () => { S.prefs.fontFamily = f.id; applyPrefs(); ffGroup.querySelectorAll(".pill-opt").forEach((x) => x.classList.remove("active")); b.classList.add("active"); });
        ffGroup.append(b);
      });

      const moyuBtn = h("button", { cls: "pill-opt" + (S.prefs.moyu ? " active" : ""), type: "button" }, S.prefs.moyu ? "已开启" : "已关闭");
      moyuBtn.addEventListener("click", () => { S.prefs.moyu = !S.prefs.moyu; applyPrefs(); moyuBtn.classList.toggle("active", S.prefs.moyu); moyuBtn.textContent = S.prefs.moyu ? "已开启" : "已关闭"; });

      body.append(
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "配色主题（与完整版共享）"), tGroup),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "正文字号（14px ~ 24px）"), h("div", { cls: "range-row" }, fsRange, fsVal)),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "段落行距（1.5 ~ 2.2）"), h("div", { cls: "range-row" }, lhRange, lhVal)),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "正文字体"), ffGroup),
        h("div", { cls: "set-row-inline" }, h("div", { cls: "set-label" }, "🐟 纯文字摸鱼模式（隐藏所有插画）"), moyuBtn)
      );
    });
  }

  function openStatusSheet() {
    const sess = S.live && S.live.active_session;
    if (!sess) return;
    openSheet("人物与状态速览", (body) => {
      const st = sess.state || {};
      const grid = h("div", { cls: "stat-grid" });
      [["主角", sess.persona_name || "旅人"], ["时间", st.time || "—"], ["地点", st.location || "—"], ["氛围/心境", st.mood || "—"], ["当前楼层", "F" + (sess.current_floor || 0)], ["分支", sess.active_branch || "main"]].forEach(([k, v]) => {
        grid.append(h("div", { cls: "stat-box" }, h("div", { cls: "stat-k" }, k), h("div", { cls: "stat-v" }, v)));
      });
      body.append(grid);
      if (sess.memory_summary) body.append(h("div", { cls: "entity-item" }, h("div", { cls: "entity-head" }, "📜 剧情记忆摘要"), h("div", { cls: "entity-sub" }, sess.memory_summary)));
      const entities = Array.isArray(sess.entities) ? sess.entities : [];
      if (entities.length) {
        body.append(h("div", { cls: "set-label" }, "已登场人物（" + entities.length + "）"));
        entities.slice(0, 20).forEach((ent) => {
          const rel = ent.relation || ent.role || (ent.affection !== undefined ? "好感 " + ent.affection : "");
          body.append(h("div", { cls: "entity-item" },
            h("div", { cls: "entity-head" }, h("span", null, ent.name || ent.id || "角色"), rel ? h("span", { cls: "book-time" }, String(rel)) : null),
            (ent.summary || ent.description) ? h("div", { cls: "entity-sub" }, ent.summary || ent.description) : null
          ));
        });
      }
    });
  }

  function syncApiBadge() {
    const btn = $("shelfApiBtn");
    if (!btn) return;
    const ready = window.ReaderApiSheet && window.ReaderApiSheet.hasReadyEngine(S.live);
    btn.classList.toggle("accent-pill", !ready);
    btn.textContent = ready ? "⚡ AI" : "⚡ 接 AI";
    const cfg = (S.live && S.live.api_config) || {};
    const prof = (cfg.profiles || []).find((p) => p && p.id === cfg.active_profile);
    btn.title = ready ? ("当前模型：" + (prof && prof.model ? prof.model : "已就绪") + "（点击切换或修改）") : "尚未配置 API Key，点击 10 秒快速接入";
  }

  function openApiSheet() {
    if (!window.ReaderApiSheet || typeof window.ReaderApiSheet.open !== "function") { window.location.href = "/?tab=api"; return; }
    window.ReaderApiSheet.open({
      h, clearEl, openSheet, closeSheet, showToast, apiPost, refreshLiveState, getLive: () => S.live,
      onUpdated: () => { syncApiBadge(); if (S.view === "theater") renderTheaterMessages(false); },
    });
  }

  function openGuideSheet() {
    try { localStorage.setItem(GUIDE_KEY, "1"); } catch (_) {}
    openSheet("✨ 极简阅读与剧场 · 30 秒上手", (body) => {
      body.append(
        h("div", { cls: "guide-steps" },
          h("div", { cls: "guide-step" }, h("strong", null, "⚡ 10 秒原地接入 AI"), "点击书架顶栏「⚡ 接 AI」（或下方按钮），就能直接填入 DeepSeek / 智谱免费 / Gemini 等 API Key 并原地测通，无需反复跳转。"),
          h("div", { cls: "guide-step" }, h("strong", null, "📚 看小说 & 任意章一键穿书"), "在「我的书库」导入本地小说即可舒适阅读，封面上点 ⋯ 可用 Pixiv 搜图换封面；每章末尾点「✨ 从本章穿书开团」直接变成主角开演。"),
          h("div", { cls: "guide-step" }, h("strong", null, "🎭 沉浸剧场 & 完整控制台"), "阅读时轻点正文呼出排版/摸鱼开关；需要逛创意工坊装剧本、世界树分叉或 Galgame 舞台时，点右上角「⚙️ 完整版」直达。")
        ),
        h("div", { cls: "novel-pager-row" },
          h("button", { cls: "btn-primary", type: "button", on: { click: () => { closeSheet(); openApiSheet(); } } }, "⚡ 接入 AI 模型"),
          h("button", { cls: "btn-outline", type: "button", on: { click: () => { closeSheet(); S.shelfTab = "novels"; renderShelf(); $("novelFileInput").click(); } } }, "📥 导入小说")
        ),
        h("button", { cls: "btn-outline", type: "button", on: { click: closeSheet } }, "我知道了，进入书架")
      );
    });
  }

  async function handleAction(target) {
    const action = target.dataset.action;
    if (!action) return;
    if (action === "open-api" || action === "open-engine") { openApiSheet(); return; }
    if (action === "open-guide") { openGuideSheet(); return; }
    if (action === "trigger-import") { $("novelFileInput").click(); return; }
    if (action === "open-session") { await openSession(target.dataset.sessionId, false); return; }
    if (action === "open-novel") { await openNovel(target.dataset.novelId, null, true); return; }
    if (action === "manage-novel") { openManageNovelSheet(target.dataset.novelId); return; }
    if (action === "goto-chapter") { if (S.novel) await openNovel(S.novel.novel_id, Number(target.dataset.chapterIndex || 1), false); return; }
    if (action === "back-shelf") { if (S.abortCtrl) S.abortCtrl.abort(); S.novelReqSeq++; await flushNovelProgressNow(); await Promise.all([refreshLiveState().catch(() => {}), refreshProgressMap().catch(() => {}), refreshMetaMap().catch(() => {})]); renderShelf(); return; }
    if (action === "open-toc") { await openTocSheet(); return; }
    if (action === "open-isekai") { openIsekaiSheet(); return; }
    if (action === "open-settings") { openSettingsSheet(); return; }
    if (action === "open-status") { openStatusSheet(); return; }
    if (action === "close-sheet") { closeSheet(); return; }
    if (action === "pick-choice") { const inp = $("theaterInput"); inp.value = target.dataset.choiceText || ""; inp.focus(); return; }
    if (action === "send-turn") { const inp = $("theaterInput"); const val = inp.value.trim(); if (!val || S.streaming) return; inp.value = ""; await runStreamTurn(val, false); return; }
    if (action === "stop-stream") { if (S.abortCtrl) S.abortCtrl.abort(); return; }
    if (action === "regen-turn") { await runStreamTurn("", true); return; }
    if (action === "select-swipe") { if (S.streaming) return; try { await apiPost("/api/session/swipe", { index: Number(target.dataset.swipeIndex || 0) }); await refreshLiveState(); renderTheaterMessages(false); } catch (err) { showToast("切换版本失败：" + err.message); } return; }
    if (action === "rewind-turn") { if (S.streaming) return; const fl = Number(target.dataset.floor || 0); if (!window.confirm("确定撤回本轮并回到第 " + fl + " 楼？")) return; try { await apiPost("/api/session/rewind", { floor: fl }); await refreshLiveState(); renderTheaterMessages(true); showToast("已撤回本轮"); } catch (err) { showToast("撤回失败：" + err.message); } }
  }

  function bindEvents() {
    document.addEventListener("click", (e) => {
      const tabBtn = e.target.closest("[data-shelf-tab]");
      if (tabBtn) { S.shelfTab = tabBtn.dataset.shelfTab === "novels" ? "novels" : "theaters"; renderShelf(); return; }
      if (e.target === $("sheetBackdrop")) { closeSheet(); return; }
      const actEl = e.target.closest("[data-action]");
      if (actEl) { if (actEl !== $("sheetBackdrop")) handleAction(actEl); return; }
      if (S.view !== "shelf" && e.target.closest("#readerScroll") && !e.target.closest("button,a,input,textarea")) {
        const sel = window.getSelection ? String(window.getSelection()) : "";
        if (!sel) { setMenuVisible(!S.menuVisible); if (S.view === "theater") setDockExpanded(false); }
      }
    });
    $("novelFileInput").addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; e.target.value = ""; if (f) handleImportNovelFile(f); });
    $("coverFileInput").addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; e.target.value = ""; if (f) handleUploadCoverFile(f); });
    const inp = $("theaterInput");
    inp.addEventListener("focus", () => { setMenuVisible(false); setDockExpanded(true); });
    inp.addEventListener("compositionstart", () => { S.isComposing = true; });
    inp.addEventListener("compositionend", () => { S.isComposing = false; });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !S.isComposing && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); const val = inp.value.trim(); if (val && !S.streaming) { inp.value = ""; runStreamTurn(val, false); } } });
    window.addEventListener("scroll", () => { const y = window.scrollY; if (S.view !== "shelf" && S.menuVisible && Math.abs(y - S.lastScrollY) > 24) setMenuVisible(false); S.lastScrollY = y; if (S.view === "novel") scheduleSaveNovelProgress(); }, { passive: true });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushNovelProgressNow(); });
    window.addEventListener("pagehide", flushNovelProgressNow);
    const vv = window.visualViewport;
    if (vv) {
      const syncKb = () => {
        const kb = Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop));
        document.documentElement.style.setProperty("--kb-offset", (kb > 40 ? kb : 0) + "px");
      };
      vv.addEventListener("resize", syncKb);
      vv.addEventListener("scroll", syncKb);
    }
  }

  async function init() {
    loadPrefs(); bindEvents();
    try { await Promise.all([refreshLiveState(), refreshProgressMap(), refreshMetaMap()]); renderShelf(); }
    catch (err) { showToast("初始化失败：" + err.message, 4000); renderShelf(); }
    try { if (!localStorage.getItem(GUIDE_KEY)) openGuideSheet(); } catch (_) {}
  }

  init();
})();
