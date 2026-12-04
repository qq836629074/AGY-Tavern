/* One-time interactive spotlight onboarding tour for first-time AGY-Tavern users. */

(function () {
  const STORAGE_KEY = "agy_tavern_onboarding_v1";

  let tourActive = false;
  let tourIndex = 0;
  let tourSteps = [];
  let autoChecked = false;
  let resizeBound = false;
  let tourOpenedAt = 0;

  function getLiveData() {
    return typeof DATA !== "undefined" ? DATA : null;
  }

  function hasUserApiKey() {
    const d = getLiveData();
    const cfg = d && d.api_config;
    const profiles = (cfg && cfg.profiles) || [];
    const active = profiles.find(p => p && p.id === cfg.active_profile) || profiles[0];
    if (active && typeof isLocalNoKeyProfile === "function" && isLocalNoKeyProfile(active) && active.model) {
      return true;
    }
    return profiles.some(p => p && p.has_key && p.id !== "ollama_local");
  }

  function isApiModeNow() {
    return typeof isApiMode === "function" && isApiMode();
  }

  function hasSessionsNow() {
    const d = getLiveData();
    return Boolean(d && Array.isArray(d.sessions) && d.sessions.length > 0);
  }

  function isElVisible(el) {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function buildSteps() {
    const apiOn = isApiModeNow();
    const keyReady = hasUserApiKey();
    const hasSess = hasSessionsNow();

    const apiTip = apiOn
      ? (keyReady
        ? `<div class="ob-callout ok">✅ 检测到你已配置好 API Key，引导结束后即可直接选剧本开玩！</div>`
        : `<div class="ob-callout warn">💡 检测到尚未填写 API Key，逛完引导后可一键直达这里填入 DeepSeek / 智谱 / OpenAI / Gemini / Claude 或本地 Ollama。</div>`)
      : `<div class="ob-callout">💡 当前为反重力模式；若想脱离 IDE 直接在网页聊天，切到「⚡ API 直连」并在这里填好 Key 即可。</div>`;

    const finishAction = (apiOn && !keyReady)
      ? { label: "🔌 去配置 API Key", tab: "api" }
      : (!hasSess
        ? { label: "📜 去选剧本开局", tab: "scenarios" }
        : { label: "🎭 开始畅玩", tab: null });

    const steps = [
      {
        id: "welcome",
        selector: null,
        badge: "欢迎使用",
        title: "欢迎来到 AGY-Tavern 本地酒馆 ✨",
        html: `
          <div class="ob-hero">
            <img src="/app_icon.png?v=3" alt="AGY-Tavern" class="ob-hero-icon" />
            <div>
              <div style="font-weight:700;font-size:14px;color:var(--text);">零依赖本地运行 · 开源可扩展的角色扮演工作台</div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:3px;">所有存档、角色卡、世界书与 API 密钥均 100% 保存在你的电脑本地。</div>
            </div>
          </div>
          <div class="ob-pills">
            <span>🎭 流式沉浸剧场</span>
            <span>🧭 4 栏角色图鉴</span>
            <span>🌳 分叉世界树</span>
            <span>📚 小说一键蒸馏</span>
            <span>✨ AI 管家代操</span>
          </div>
          <p class="ob-desc">花 <strong>30 秒</strong> 认识 6 个核心区域，马上就能丝滑开局！你也可以随时点击「跳过」，之后点击左上角 <strong>?</strong> 按钮随时重看。</p>
        `,
        nextLabel: "开始上手引导 →",
      },
      {
        id: "engine",
        selector: ".engine-switch",
        badge: "步骤 1 / 6",
        title: "先选对你的驱动引擎",
        html: `
          <p class="ob-desc">顶部开关可在两种引擎间自由切换，数据完全互通：</p>
          <ul class="ob-list">
            <li><strong>⚡ API 直连（推荐）</strong>：接入你自己的大模型 API Key，直接在网页内享受满血流式回复、内嵌 A/B/C 选项与 AI 管家。</li>
            <li><strong>🌌 反重力模式</strong>：配合 Google Antigravity IDE 使用，网页自动实时同步对话楼层、图鉴与状态。</li>
          </ul>
        `,
      },
      {
        id: "api",
        selector: '.nav-btn[data-tab="api"]',
        badge: "步骤 2 / 6",
        title: "配置你的大模型 API",
        html: `
          <p class="ob-desc">在 <strong>🔌 API 接入</strong> 页面选择一个预设模板（DeepSeek / 智谱 GLM / OpenAI 兼容 / Gemini / Claude / 本地 Ollama），填入 <code>Base URL</code>、<code>API Key</code> 与模型名，点击「⚡ 测试连接」通过后保存即可。</p>
          ${apiTip}
        `,
      },
      {
        id: "start",
        selector: '.nav-btn[data-tab="scenarios"]',
        badge: "步骤 3 / 6",
        title: "挑选剧本或角色卡，一键开局",
        html: `
          <ul class="ob-list">
            <li><strong>📜 剧本库</strong>：内置多部完整主线剧本，带分幕推进、世界钟表与暗处人物池，像桌游导演一样带你入戏。</li>
            <li><strong>🪪 角色卡库</strong>：自由单人或多人拉群互动，完美兼容 SillyTavern V2/V3 角色卡。</li>
          </ul>
          <p class="ob-desc" style="margin-top:6px;">点击任意卡片上的 <strong>▶ 开局</strong> 就能立刻进入剧场！</p>
        `,
      },
      {
        id: "import",
        selector: "#dropzone",
        badge: "步骤 4 / 6",
        title: "拖入角色卡、世界书，甚至整本小说",
        html: `
          <p class="ob-desc">把网上下载的文件直接拖进左下角导入区，系统会自动识别类型：</p>
          <ul class="ob-list">
            <li><strong>.png / .json</strong>：自动导入 SillyTavern 角色卡或世界书（Lorebook）。</li>
            <li><strong>.txt 小说</strong>：自动按章切分并送入 <strong>📚 小说工坊</strong>，选好章节即可一键蒸馏生成「世界卡 + 世界书 + 主线剧本 + 主角人设」四件套！</li>
          </ul>
        `,
      },
      {
        id: "tools",
        selector: '.nav-btn[data-tab="codex"]',
        badge: "步骤 5 / 6",
        title: "图鉴、世界树、规则库与掷骰",
        html: `
          <ul class="ob-list">
            <li><strong>🧭 角色图鉴</strong>：自动收录出场人物，记录 -100~100 正负好感/敌意条、背景技能与共同经历。</li>
            <li><strong>🌳 世界树</strong>：支持任意历史楼层回溯、分叉平行世界线与 SL 读档，图鉴状态也会同步时光倒流。</li>
            <li><strong>📌 规则库 & 🎲 掷骰</strong>：长期文风与防 OOC 准则统一管理；开局后剧场顶部可随时开关后台 d100 掷骰检定。</li>
          </ul>
        `,
      },
      {
        id: "copilot",
        selector: "#copilotFab",
        badge: "步骤 6 / 6",
        title: "最后认识一下：酒馆 AI 管家 ✨",
        html: `
          <p class="ob-desc">在 <strong>⚡ API 直连</strong> 模式下，点击右下角的小助手图标即可呼出 <strong>酒馆 AI 管家</strong>：</p>
          <ul class="ob-list">
            <li>不用自己手填繁琐表单，直接用自然语言吩咐它「写张角色卡 / 补世界书 / 加条文风规则 / 批量调好感 / 查存档」。</li>
            <li>它会自动调用内置工具完成操作并实时刷新界面。</li>
          </ul>
          <div class="ob-callout ok">🎉 引导完成！本教程仅首次自动弹出，以后随时可点左上角 <strong>?</strong> 按钮重新查看。</div>
        `,
        finishAction,
      },
    ];

    return steps;
  }

  function ensureOverlayDom() {
    let root = document.getElementById("onboardingRoot");
    if (root) return root;
    root = document.createElement("div");
    root.id = "onboardingRoot";
    root.className = "ob-root";
    root.innerHTML = `
      <div id="obBackdrop" class="ob-backdrop"></div>
      <div id="obSpotlight" class="ob-spotlight" style="display:none"></div>
      <div id="obCard" class="ob-card" role="dialog" aria-modal="true" aria-labelledby="obTitle">
        <div class="ob-card-head">
          <span id="obBadge" class="ob-badge"></span>
          <button id="obCloseBtn" class="ob-close" type="button" title="跳过引导（Esc）">✕</button>
        </div>
        <h3 id="obTitle" class="ob-title"></h3>
        <div id="obBody" class="ob-body"></div>
        <div class="ob-card-foot">
          <div id="obDots" class="ob-dots"></div>
          <div class="ob-actions">
            <button id="obSkipBtn" class="btn sm" type="button">跳过</button>
            <button id="obPrevBtn" class="btn sm" type="button">上一步</button>
            <button id="obNextBtn" class="btn sm primary" type="button">下一步</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(root);

    document.getElementById("obCloseBtn").addEventListener("click", () => finishOnboarding(true));
    document.getElementById("obSkipBtn").addEventListener("click", () => finishOnboarding(true));
    document.getElementById("obPrevBtn").addEventListener("click", () => {
      if (tourIndex > 0) {
        tourIndex -= 1;
        renderStep();
      }
    });
    document.getElementById("obNextBtn").addEventListener("click", () => {
      const cur = tourSteps[tourIndex];
      if (tourIndex < tourSteps.length - 1) {
        tourIndex += 1;
        renderStep();
      } else {
        const targetTab = cur && cur.finishAction ? cur.finishAction.tab : null;
        finishOnboarding(true);
        if (targetTab && typeof switchTab === "function") {
          switchTab(targetTab);
        }
      }
    });

    if (!resizeBound) {
      resizeBound = true;
      window.addEventListener("resize", () => {
        if (tourActive) positionCurrentStep();
      });
      const sidebar = document.querySelector(".sidebar");
      if (sidebar) {
        sidebar.addEventListener("scroll", () => {
          if (tourActive) positionCurrentStep(true);
        }, { passive: true });
      }
      document.addEventListener("keydown", (e) => {
        if (!tourActive) return;
        if (e.key === "Escape") {
          e.preventDefault();
          finishOnboarding(true);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          document.getElementById("obNextBtn").click();
        } else if (e.key === "Enter") {
          if (Date.now() - tourOpenedAt < 220) return;
          const activeEl = document.activeElement;
          const tag = activeEl ? String(activeEl.tagName || "").toUpperCase() : "";
          if (tag === "BUTTON" || tag === "A" || tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
            return;
          }
          e.preventDefault();
          document.getElementById("obNextBtn").click();
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          if (tourIndex > 0) {
            tourIndex -= 1;
            renderStep();
          }
        }
      });
    }
    return root;
  }

  function getTargetRect(step, skipScroll = false) {
    if (!step || !step.selector) return null;
    const el1 = document.querySelector(step.selector);
    if (!isElVisible(el1)) return null;
    if (!skipScroll) {
      try {
        el1.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      } catch (_) {
        try { el1.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch (__) {}
      }
    }
    const r1 = el1.getBoundingClientRect();
    let left = r1.left;
    let top = r1.top;
    let right = r1.right;
    let bottom = r1.bottom;

    if (step.alsoSelector) {
      const el2 = document.querySelector(step.alsoSelector);
      if (isElVisible(el2)) {
        const r2 = el2.getBoundingClientRect();
        left = Math.min(left, r2.left);
        top = Math.min(top, r2.top);
        right = Math.max(right, r2.right);
        bottom = Math.max(bottom, r2.bottom);
      }
    }
    const pad = 5;
    const vh = window.innerHeight || 800;
    const vw = window.innerWidth || 1280;
    const cLeft = Math.max(4, left - pad);
    const cTop = Math.max(4, top - pad);
    const cRight = Math.min(vw - 4, right + pad);
    const cBottom = Math.min(vh - 4, bottom + pad);
    return {
      left: cLeft,
      top: cTop,
      width: Math.max(24, cRight - cLeft),
      height: Math.max(24, cBottom - cTop),
      right: cRight,
      bottom: cBottom,
    };
  }

  function positionCurrentStep(skipScroll = false) {
    const step = tourSteps[tourIndex];
    const backdrop = document.getElementById("obBackdrop");
    const spot = document.getElementById("obSpotlight");
    const card = document.getElementById("obCard");
    if (!step || !backdrop || !spot || !card) return;

    const vw = window.innerWidth;
    const vh = window.innerHeight;
    if (vw < 200 || vh < 200) return;
    const rect = getTargetRect(step, skipScroll);
    const margin = 16;

    // Measure current layout dimensions without jumping left/top back to (0,0)
    card.style.transform = "none";
    const cw = card.offsetWidth || card.getBoundingClientRect().width || 420;
    const ch = card.offsetHeight || card.getBoundingClientRect().height || 260;

    if (!rect) {
      backdrop.style.display = "block";
      spot.style.display = "none";
      const left = Math.max(margin, Math.round((vw - cw) / 2));
      const top = Math.max(margin, Math.round((vh - ch) / 2));
      card.style.left = `${left}px`;
      card.style.top = `${top}px`;
      return;
    }

    backdrop.style.display = "none";
    spot.style.display = "block";
    spot.style.left = `${Math.round(rect.left)}px`;
    spot.style.top = `${Math.round(rect.top)}px`;
    spot.style.width = `${Math.round(rect.width)}px`;
    spot.style.height = `${Math.round(rect.height)}px`;

    const gap = 16;
    let left;
    let top;

    // Prefer right of sidebar targets; left of right-edge targets (like copilotFab)
    if (rect.right + gap + cw <= vw - margin) {
      left = rect.right + gap;
      top = rect.top + (rect.height - ch) / 2;
    } else if (rect.left - gap - cw >= margin) {
      left = rect.left - gap - cw;
      top = rect.top + (rect.height - ch) / 2;
    } else if (rect.bottom + gap + ch <= vh - margin) {
      left = rect.left + (rect.width - cw) / 2;
      top = rect.bottom + gap;
    } else if (rect.top - gap - ch >= margin) {
      left = rect.left + (rect.width - cw) / 2;
      top = rect.top - gap - ch;
    } else {
      left = (vw - cw) / 2;
      top = (vh - ch) / 2;
    }

    left = Math.min(Math.max(margin, Math.round(left)), Math.max(margin, vw - cw - margin));
    top = Math.min(Math.max(margin, Math.round(top)), Math.max(margin, vh - ch - margin));
    card.style.left = `${left}px`;
    card.style.top = `${top}px`;
  }

  function renderStep() {
    const step = tourSteps[tourIndex];
    if (!step) return;
    document.getElementById("obBadge").textContent = step.badge || "";
    document.getElementById("obTitle").textContent = step.title || "";
    document.getElementById("obBody").innerHTML = step.html || "";

    const dots = document.getElementById("obDots");
    dots.innerHTML = tourSteps.map((_, idx) =>
      `<span class="ob-dot ${idx === tourIndex ? "active" : (idx < tourIndex ? "done" : "")}"></span>`
    ).join("");

    const isFirst = tourIndex === 0;
    const isLast = tourIndex === tourSteps.length - 1;
    document.getElementById("obPrevBtn").style.display = isFirst ? "none" : "inline-flex";
    document.getElementById("obSkipBtn").style.display = isLast ? "none" : "inline-flex";
    const nextBtn = document.getElementById("obNextBtn");
    if (isLast && step.finishAction) {
      nextBtn.textContent = step.finishAction.label;
    } else {
      nextBtn.textContent = step.nextLabel || "下一步 →";
    }

    requestAnimationFrame(() => {
      positionCurrentStep(false);
    });
  }

  function startOnboardingTour(opts = {}) {
    if (!getLiveData()) return;
    if (!opts.force) {
      try {
        if (localStorage.getItem(STORAGE_KEY) === "done") return;
      } catch (_) {}
    }
    tourSteps = buildSteps();
    tourIndex = 0;
    tourActive = true;
    tourOpenedAt = Date.now();
    const root = ensureOverlayDom();
    root.classList.add("open");
    renderStep();
  }

  function finishOnboarding(markDone = true) {
    tourActive = false;
    if (markDone) {
      try {
        localStorage.setItem(STORAGE_KEY, "done");
      } catch (_) {}
    }
    const root = document.getElementById("onboardingRoot");
    if (root) root.classList.remove("open");
  }

  function maybeAutoStartOnboarding() {
    if (autoChecked || tourActive) return;
    autoChecked = true;
    try {
      if (localStorage.getItem(STORAGE_KEY) === "done") return;
    } catch (_) {
      return;
    }
    // Slight delay so layout & sidebar finish initial paint cleanly
    setTimeout(() => {
      if (!tourActive && !document.querySelector(".modal-backdrop.open")) {
        startOnboardingTour({ force: false });
      }
    }, 380);
  }

  function isOnboardingActive() {
    return tourActive;
  }

  window.startOnboardingTour = startOnboardingTour;
  window.finishOnboardingTour = finishOnboarding;
  window.maybeAutoStartOnboarding = maybeAutoStartOnboarding;
  window.isOnboardingActive = isOnboardingActive;
})();
