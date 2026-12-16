/* AGY-Tavern Mobile & Tablet Slide-Over Drawer Controller */
(function () {
  function getEls() {
    return {
      shell: document.getElementById("appShell"),
      sidebar: document.querySelector(".sidebar"),
      inspector: document.getElementById("inspector"),
      scrim: document.getElementById("mobileDrawerScrim"),
      title: document.getElementById("mobileNavTitle"),
      inspBtn: document.getElementById("mobileInspBtn"),
    };
  }

  function close() {
    var els = getEls();
    if (els.sidebar) els.sidebar.classList.remove("mobile-open");
    if (els.inspector) els.inspector.classList.remove("mobile-open");
    if (els.scrim) els.scrim.classList.remove("open");
  }

  function open(side) {
    var els = getEls();
    close();
    if (side === "left" && els.sidebar) {
      els.sidebar.classList.add("mobile-open");
      if (els.scrim) els.scrim.classList.add("open");
    } else if (side === "right" && els.inspector) {
      els.inspector.classList.add("mobile-open");
      if (els.scrim) els.scrim.classList.add("open");
    }
  }

  function toggle(side) {
    var els = getEls();
    var target = side === "left" ? els.sidebar : els.inspector;
    if (!target) return;
    if (target.classList.contains("mobile-open")) {
      close();
    } else {
      open(side);
    }
  }

  function syncUi() {
    var els = getEls();
    if (els.title) {
      var activeBtn = document.querySelector(".nav-btn.active");
      if (activeBtn) {
        els.title.textContent = activeBtn.textContent.trim();
      }
    }
    if (els.inspBtn && els.shell) {
      var noRight = els.shell.classList.contains("no-right");
      els.inspBtn.style.visibility = noRight ? "hidden" : "visible";
      els.inspBtn.style.pointerEvents = noRight ? "none" : "auto";
    }
  }

  window.MobileNav = { open: open, close: close, toggle: toggle, syncUi: syncUi };

  document.addEventListener("DOMContentLoaded", function () {
    var els = getEls();
    if (els.sidebar) {
      els.sidebar.addEventListener("click", function (ev) {
        if (window.innerWidth > 960) return;
        var hit = ev.target.closest(".nav-btn, .session-item, #extCenterEntryBtn, #companionEntryBtn, #mascotToggleSidebarBtn");
        if (hit) {
          setTimeout(function () {
            close();
            syncUi();
          }, 30);
        }
      });
    }
    if (els.shell && typeof MutationObserver !== "undefined") {
      new MutationObserver(syncUi).observe(els.shell, {
        attributes: true,
        attributeFilter: ["class"],
      });
    }
    // Auto-dismiss mobile slide-over drawers whenever any modal opens or a file picker triggers
    if (typeof MutationObserver !== "undefined") {
      new MutationObserver(function (muts) {
        for (var i = 0; i < muts.length; i++) {
          var t = muts[i].target;
          if (
            t &&
            t.classList &&
            t.classList.contains("open") &&
            (t.classList.contains("modal-backdrop") || t.classList.contains("av-modal"))
          ) {
            close();
            break;
          }
        }
      }).observe(document.body, {
        subtree: true,
        attributes: true,
        attributeFilter: ["class"],
      });
    }
    document.addEventListener("change", function (ev) {
      if (ev.target && ev.target.tagName === "INPUT" && ev.target.type === "file") {
        close();
      }
    }, true);
    document.addEventListener("click", function (ev) {
      if (window.innerWidth > 1100) return;
      var el = ev.target;
      if (el && el.tagName === "INPUT" && el.type === "file") {
        close();
      }
    }, true);
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") close();
    });
    syncUi();
  });
})();
