(function () {
  "use strict";

  const PAGE_MODES = new Set(["scroll", "slide", "cover", "none"]);

  const P = {
    mode: "scroll",
    active: false,
    page: 0,
    totalPages: 1,
    stride: 0,
    colW: 0,
    colGap: 32,
    padX: 16,
    justSwipedAt: 0,
    resizeTimer: null,
    coverEl: null,
    touch: null,
    hooks: null,
    dual: false,
    lastOrientation: "",
    clockTimer: null,
  };

  function formatClockNow() {
    try {
      const d = new Date();
      const hh = String(d.getHours()).padStart(2, "0");
      const mm = String(d.getMinutes()).padStart(2, "0");
      return hh + ":" + mm;
    } catch (_) {
      return "";
    }
  }

  function syncClockTimer(active) {
    if (active) {
      if (!P.clockTimer) {
        P.clockTimer = setInterval(() => {
          if (isPagedMode()) updateFooter();
        }, 30000);
      }
    } else if (P.clockTimer) {
      clearInterval(P.clockTimer);
      P.clockTimer = null;
    }
  }

  function readPref(name, fallback) {
    try {
      const p = window.__agyReaderPrefs;
      if (p && typeof p[name] === "function") return p[name]();
    } catch (_) {}
    return fallback;
  }

  /** Lock screen orientation while reader is active; always restore "auto" when leaving. */
  function applyOrientation(force) {
    const b = window.AgyAndroid;
    if (!b || typeof b.setScreenOrientation !== "function") return;
    const mode = P.active ? String(readPref("getOrientation", "auto") || "auto") : "auto";
    if (!force && mode === P.lastOrientation) return;
    P.lastOrientation = mode;
    try { b.setScreenOrientation(mode); } catch (_) {}
  }

  const $ = (id) => document.getElementById(id);
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  function isPagedMode() {
    return P.active && P.mode !== "scroll";
  }

  function wantPagerHeader() {
    return readPref("getPagerHeaderBar", true) !== false;
  }

  function applyModeClasses() {
    const view = $("readerView");
    const scroll = $("readerScroll");
    const head = $("readerPagerHead");
    const foot = $("readerPagerFoot");
    const strip = $("novelStatusStrip");
    const nav = $("novelFooterNav");
    if (!view || !scroll) return;
    const paged = isPagedMode();
    const showHead = paged && wantPagerHeader();
    view.classList.toggle("paged-active", paged);
    scroll.classList.toggle("paged-mode", paged);
    scroll.classList.toggle("anim-slide", paged && P.mode === "slide");
    scroll.classList.toggle("anim-cover", paged && P.mode === "cover");
    scroll.classList.toggle("anim-none", paged && P.mode === "none");
    if (head) {
      head.classList.toggle("hidden", !showHead);
      head.setAttribute("aria-hidden", String(!showHead));
    }
    if (foot) {
      foot.classList.toggle("hidden", !paged);
      foot.setAttribute("aria-hidden", String(!paged));
    }
    syncClockTimer(showHead);
    if (strip && P.active) strip.classList.toggle("hidden", paged);
    if (nav && P.active) nav.classList.toggle("hidden", paged);
    if (!paged) {
      view.classList.remove("pager-dual");
      P.dual = false;
      const art = $("readerArticle");
      if (art) {
        art.style.transform = "";
        art.style.width = "";
        art.style.height = "";
      }
      scroll.style.removeProperty("--pager-pad-x");
      scroll.style.removeProperty("--pager-col-w");
      scroll.style.removeProperty("--pager-col-gap");
    }
  }

  function updateFooter() {
    if (!isPagedMode() || !P.hooks) return;
    const info = P.hooks.getChapterInfo ? P.hooks.getChapterInfo() : null;
    const chTitle = (info && info.chapterTitle) || "";
    const bookTitle = (info && info.bookTitle) || "";
    const chIndex = Math.max(1, Number((info && info.chapterIndex) || 1));
    const totalCh = Math.max(1, Number((info && info.totalChapters) || 1));
    const pageFrac = P.totalPages <= 1 ? 1 : (P.page + 1) / P.totalPages;
    const bookPct = clamp(Math.round((((chIndex - 1) + pageFrac) / totalCh) * 100), 1, 100);
    const showHead = wantPagerHeader();
    const headTitleEl = $("pagerHeadTitle");
    const headMetaEl = $("pagerHeadMeta");
    if (showHead) {
      if (headTitleEl) headTitleEl.textContent = chTitle || bookTitle;
      if (headMetaEl) headMetaEl.textContent = formatClockNow();
    }
    const titleEl = $("pagerFootTitle");
    const metaEl = $("pagerFootMeta");
    if (titleEl) titleEl.textContent = showHead ? (bookTitle || ("全书进度 " + bookPct + "%")) : (chTitle || bookTitle);
    if (metaEl) metaEl.textContent = "第 " + (P.page + 1) + "/" + P.totalPages + " 页 · " + bookPct + "%";
  }

  function applyTransform(instant) {
    const art = $("readerArticle");
    if (!art || !isPagedMode()) return;
    if (instant) {
      const prev = art.style.transition;
      art.style.transition = "none";
      art.style.transform = "translate3d(" + (-P.page * P.stride) + "px, 0, 0)";
      void art.offsetWidth;
      art.style.transition = prev;
    } else {
      art.style.transform = "translate3d(" + (-P.page * P.stride) + "px, 0, 0)";
    }
  }

  function triggerCoverFlash(direction) {
    if (P.mode !== "cover") return;
    const vp = $("pagedViewport");
    if (!vp) return;
    if (!P.coverEl) {
      P.coverEl = document.createElement("div");
      P.coverEl.className = "pager-cover-flash";
      vp.appendChild(P.coverEl);
    }
    P.coverEl.classList.remove("from-right", "from-left");
    void P.coverEl.offsetWidth;
    P.coverEl.classList.add(direction > 0 ? "from-right" : "from-left");
  }

  function measureAndLayout(targetSpec) {
    applyModeClasses();
    if (!isPagedMode()) return;
    const scroll = $("readerScroll");
    const vp = $("pagedViewport");
    const art = $("readerArticle");
    if (!scroll || !vp || !art) return;

    const rawClientW = vp.clientWidth || window.innerWidth || 360;
    const rawPrevPad = parseFloat(scroll.style.getPropertyValue("--pager-pad-x"));
    const prevPadX = Number.isFinite(rawPrevPad) ? rawPrevPad : 16;
    const cs = window.getComputedStyle ? window.getComputedStyle(vp) : null;
    const scrollCs = window.getComputedStyle ? window.getComputedStyle(scroll) : null;
    const extraL = cs ? Math.max(0, (parseFloat(cs.paddingLeft) || 0) - prevPadX) : 0;
    const extraR = cs ? Math.max(0, (parseFloat(cs.paddingRight) || 0) - prevPadX) : 0;
    const vpW = Math.max(240, Math.floor(rawClientW - extraL - extraR));
    const viewEl = $("readerView");
    const headEl = $("readerPagerHead");
    const footEl = $("readerPagerFoot");
    art.style.height = "";
    const headH = (headEl && !headEl.classList.contains("hidden")) ? Math.ceil(headEl.getBoundingClientRect().height || 0) : 0;
    const footH = (footEl && !footEl.classList.contains("hidden")) ? Math.ceil(footEl.getBoundingClientRect().height || 0) : 0;
    const padY = scrollCs ? ((parseFloat(scrollCs.paddingTop) || 0) + (parseFloat(scrollCs.paddingBottom) || 0)) : 16;
    const totalH = (viewEl && viewEl.clientHeight) || window.innerHeight || 640;
    const availH = Math.max(200, Math.floor(totalH - headH - footH - padY));
    const vpH = Math.max(200, Math.min(Math.floor(vp.clientHeight || availH), availH));
    scroll.style.setProperty("--pager-spine-left", (extraL === extraR) ? "50%" : (((rawClientW - extraL - extraR) / 2 + extraL) + "px"));
    const isWide = vpW > vpH && vpW >= 600;
    const wantDual = readPref("getWideLayout", "single") === "dual" && vpW >= 640 && vpW > vpH * 1.15;
    let padX, colW, colGap, stride, artW;
    if (wantDual) {
      // Two columns per page (left/right pages); stride = two column slots.
      padX = Math.max(20, Math.floor(vpW * 0.04));
      colGap = Math.max(padX + 16, Math.floor(vpW * 0.06));
      colW = Math.max(200, Math.floor((vpW - padX * 2 - colGap) / 2));
      stride = (colW + colGap) * 2;
      artW = colW * 2 + colGap;
    } else {
      const maxReadable = (vpW >= 900 || isWide) ? Math.min(720, vpW - 32) : vpW - 32;
      padX = Math.max(16, Math.floor((vpW - maxReadable) / 2));
      colW = Math.max(200, vpW - padX * 2);
      colGap = padX * 2;
      stride = colW + colGap;
      artW = colW;
    }
    P.dual = wantDual;
    const view = $("readerView");
    if (view) view.classList.toggle("pager-dual", wantDual);

    P.padX = padX;
    P.colW = colW;
    P.colGap = colGap;
    P.stride = stride;

    scroll.style.setProperty("--pager-pad-x", padX + "px");
    scroll.style.setProperty("--pager-col-w", colW + "px");
    scroll.style.setProperty("--pager-col-gap", colGap + "px");

    const prevTrans = art.style.transition;
    art.style.transition = "none";
    art.style.width = artW + "px";
    art.style.height = vpH + "px";
    art.style.transform = "translate3d(0, 0, 0)";
    void art.offsetWidth;

    const rawW = Math.max(colW, art.scrollWidth || colW);
    let pages = Math.max(1, Math.round((rawW + colGap) / stride));
    if (rawW > colW + 4 && pages === 1) pages = Math.ceil((rawW - 2) / stride);

    const lastChild = art.lastElementChild;
    if (lastChild) {
      const artLeft = art.getBoundingClientRect().left;
      const lastRect = lastChild.getBoundingClientRect();
      const relRight = lastRect.right - artLeft;
      if (relRight > 0) {
        const byChild = Math.max(1, Math.floor((relRight - 2) / stride) + 1);
        pages = clamp(byChild, 1, Math.max(pages, byChild));
      }
    }

    P.totalPages = Math.max(1, pages);
    if (targetSpec === "last") {
      P.page = P.totalPages - 1;
    } else if (targetSpec === "first") {
      P.page = 0;
    } else if (typeof targetSpec === "number" && Number.isFinite(targetSpec)) {
      P.page = clamp(Math.round(targetSpec * Math.max(0, P.totalPages - 1)), 0, P.totalPages - 1);
    } else {
      P.page = clamp(P.page, 0, P.totalPages - 1);
    }

    art.style.transform = "translate3d(" + (-P.page * P.stride) + "px, 0, 0)";
    void art.offsetWidth;
    art.style.transition = prevTrans;
    updateFooter();
  }

  function getRatio() {
    if (!isPagedMode()) return 0;
    if (P.totalPages <= 1) return 0;
    return clamp(P.page / (P.totalPages - 1), 0, 1);
  }

  function goToPage(idx, instant, direction) {
    if (!isPagedMode()) return;
    const next = clamp(idx, 0, P.totalPages - 1);
    const dir = direction || (next >= P.page ? 1 : -1);
    P.page = next;
    if (!instant) triggerCoverFlash(dir);
    applyTransform(Boolean(instant));
    updateFooter();
    if (P.hooks && P.hooks.onPageChange) P.hooks.onPageChange(P.page, P.totalPages, getRatio());
  }

  function nextPage() {
    if (!isPagedMode()) return;
    if (P.page < P.totalPages - 1) {
      goToPage(P.page + 1, false, 1);
    } else if (P.hooks && P.hooks.onNextChapter) {
      P.hooks.onNextChapter();
    }
  }

  function prevPage() {
    if (!isPagedMode()) return;
    if (P.page > 0) {
      goToPage(P.page - 1, false, -1);
    } else if (P.hooks && P.hooks.onPrevChapter) {
      P.hooks.onPrevChapter();
    }
  }

  function revealElement(el) {
    if (!el || !isPagedMode()) return false;
    const art = $("readerArticle");
    if (!art || !P.stride) return false;
    const artRect = art.getBoundingClientRect();
    const elRect = el.getBoundingClientRect();
    const unshiftedLeft = (elRect.left - artRect.left);
    const targetPage = clamp(Math.floor((unshiftedLeft + 4) / P.stride), 0, P.totalPages - 1);
    if (targetPage !== P.page) goToPage(targetPage, false, targetPage > P.page ? 1 : -1);
    return true;
  }

  function handleTouchStart(e) {
    if (!isPagedMode() || !e.touches || e.touches.length !== 1) return;
    if (P.hooks && P.hooks.isModalOpen && P.hooks.isModalOpen()) return;
    const t = e.touches[0];
    P.touch = {
      startX: t.clientX,
      startY: t.clientY,
      dx: 0,
      dy: 0,
      locked: false,
      startTime: Date.now(),
    };
  }

  function handleTouchMove(e) {
    if (!P.touch || !isPagedMode() || !e.touches || e.touches.length !== 1) return;
    const sel = window.getSelection ? String(window.getSelection()).trim() : "";
    if (sel) { P.touch = null; return; }
    const t = e.touches[0];
    const dx = t.clientX - P.touch.startX;
    const dy = t.clientY - P.touch.startY;
    P.touch.dx = dx;
    P.touch.dy = dy;

    if (!P.touch.locked) {
      if (Date.now() - P.touch.startTime > 260) {
        P.touch = null;
        return;
      }
      if (Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(dy) * 1.3) {
        P.touch.locked = true;
      } else if (Math.abs(dy) > 14) {
        P.touch = null;
        return;
      }
    }

    if (P.touch.locked && P.mode === "slide") {
      const art = $("readerArticle");
      if (!art) return;
      const atEdge = (P.page === 0 && dx > 0) || (P.page >= P.totalPages - 1 && dx < 0);
      const offset = atEdge ? dx * 0.32 : dx;
      art.style.transition = "none";
      art.style.transform = "translate3d(" + (-P.page * P.stride + offset) + "px, 0, 0)";
    }
  }

  function handleTouchEnd() {
    if (!P.touch) return;
    const st = P.touch;
    P.touch = null;
    if (!isPagedMode()) return;

    const art = $("readerArticle");
    if (art) art.style.transition = "";

    const isHorizontalSwipe = Math.abs(st.dx) > 30 && Math.abs(st.dx) > Math.abs(st.dy) * 1.3;
    if (isHorizontalSwipe) {
      P.justSwipedAt = Date.now();
      if (P.hooks && P.hooks.closeMenusIfOpen) P.hooks.closeMenusIfOpen();
      if (st.dx < 0) nextPage();
      else prevPage();
    } else if (st.locked && P.mode === "slide") {
      applyTransform(false);
    }
  }

  function handleTap(clientX) {
    if (Date.now() - P.justSwipedAt < 360) return "ignored";
    const w = Math.max(1, window.innerWidth || document.documentElement.clientWidth || 360);
    const ratioX = clientX / w;
    if (ratioX >= 0.30 && ratioX <= 0.70) return "center";
    if (isPagedMode()) {
      if (ratioX < 0.30) { prevPage(); return "prev"; }
      nextPage();
      return "next";
    }
    return ratioX < 0.30 ? "left" : "right";
  }

  function bindGlobalEvents() {
    const scroll = $("readerScroll");
    if (scroll) {
      scroll.addEventListener("touchstart", handleTouchStart, { passive: true });
      scroll.addEventListener("touchmove", handleTouchMove, { passive: true });
      scroll.addEventListener("touchend", handleTouchEnd, { passive: true });
      scroll.addEventListener("touchcancel", () => {
        if (P.touch) { P.touch = null; applyTransform(false); }
      }, { passive: true });
    }
    const onResize = () => {
      if (!isPagedMode()) return;
      const keepRatio = getRatio();
      if (P.resizeTimer) clearTimeout(P.resizeTimer);
      P.resizeTimer = setTimeout(() => measureAndLayout(keepRatio), 100);
    };
    window.addEventListener("resize", onResize);
    window.addEventListener("orientationchange", onResize);
    // Leaving reader page (back to /m, workbench, etc.) must restore default orientation.
    window.addEventListener("pagehide", () => {
      const b = window.AgyAndroid;
      if (b && typeof b.setScreenOrientation === "function" && P.lastOrientation && P.lastOrientation !== "auto") {
        try { b.setScreenOrientation("auto"); } catch (_) {}
        P.lastOrientation = "auto";
      }
    });
    window.addEventListener("pageshow", (e) => {
      if (e && e.persisted && P.active) applyOrientation(true);
    });
    if (window.visualViewport && typeof window.visualViewport.addEventListener === "function") {
      window.visualViewport.addEventListener("resize", onResize);
    }
    window.addEventListener("keydown", (e) => {
      if (!isPagedMode()) return;
      if (P.hooks && P.hooks.isModalOpen && P.hooks.isModalOpen()) return;
      const tag = e.target && e.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (e.key === "ArrowRight" || e.key === "PageDown") { e.preventDefault(); nextPage(); }
      else if (e.key === "ArrowLeft" || e.key === "PageUp") { e.preventDefault(); prevPage(); }
    });
  }

  window.ReaderPager = {
    init(hooks) {
      P.hooks = hooks || {};
      bindGlobalEvents();
    },
    setActive(flag) {
      P.active = Boolean(flag);
      applyOrientation(false);
      applyModeClasses();
    },
    applyOrientation() { applyOrientation(true); },
    isDual() { return P.dual; },
    setMode(mode, preserveRatio) {
      const m = PAGE_MODES.has(mode) ? mode : "scroll";
      const ratio = typeof preserveRatio === "number" ? preserveRatio : getRatio();
      P.mode = m;
      applyModeClasses();
      if (isPagedMode()) {
        requestAnimationFrame(() => measureAndLayout(ratio));
      }
    },
    getMode() { return P.mode; },
    isPaged() { return isPagedMode(); },
    layout(targetSpec) {
      measureAndLayout(targetSpec);
    },
    relayoutPreserve() {
      if (!isPagedMode()) return;
      const r = getRatio();
      requestAnimationFrame(() => measureAndLayout(r));
    },
    getRatio,
    getPageInfo() { return { page: P.page, totalPages: P.totalPages }; },
    nextPage,
    prevPage,
    revealElement,
    handleTap,
    updateFooter,
  };
})();
