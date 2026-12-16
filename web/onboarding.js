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
    if (typeof DATA !== "undefined" && DATA) return DATA;
    return window.DATA || null;
  }

  function isMobileLayout() {
    if (typeof window === "undefined") return false;
    if (window.innerWidth <= 960) return true;
    const ua = (typeof navigator !== "undefined" && navigator.userAgent) ? String(navigator.userAgent) : "";
    return /Android|iPhone|iPad|Mobile/i.test(ua);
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
    const mobile = isMobileLayout();
    const deviceWord = mobile ? "你的手机本地" : "你的电脑本地";

    const apiTip = apiOn
      ? (keyReady
        ? `<div class="ob-callout ok">✅ 你已经配好 AI 接口啦，看完引导直接就能选剧本或让 AI 帮你开局！</div>`
        : `<div class="ob-callout warn">💡 还没填 AI 密钥哦！看完引导点右下角按钮，去「🔌 API 接入」选一个常用模型填上密钥、点「测试连接」通过就能开玩。</div>`)
      : `<div class="ob-callout">💡 当前是反重力模式；如果想直接在界面里自由打字聊天，切到「⚡ API 直连」填上自己的模型密钥即可。</div>`;

    const finishAction = (apiOn && !keyReady)
      ? { label: "🔌 去连上 AI 大脑", tab: "api" }
      : (!hasSess
        ? { label: "📜 去挑个剧本开玩", tab: "scenarios" }
        : { label: "🎭 回到剧场畅玩", tab: null });

    const steps = [
      {
        id: "welcome",
        selector: null,
        mobileSelector: null,
        badge: "欢迎来到酒馆",
        title: "欢迎来到 AGY-Tavern ✨",
        html: `
          <div class="ob-hero">
            <img src="/app_icon.png?v=3" alt="AGY-Tavern" class="ob-hero-icon" />
            <div>
              <div style="font-weight:700;font-size:14px;color:var(--text);">装在${deviceWord}的专属互动剧情剧场</div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:3px;">所有聊天存档、角色和好感记录都存在${deviceWord}，私密又安心。</div>
            </div>
          </div>
          <div class="ob-pills">
            <span>📖 极简阅读穿书</span>
            <span>🎨 创意工坊</span>
            <span>🎮 Galgame 舞台</span>
            <span>🌳 随时回溯分叉</span>
            <span>🧭 人物好感图鉴</span>
          </div>
          <p class="ob-desc">花 <strong>30 秒</strong> 看完这 5 步基础玩法，马上就能丝滑入戏！随时可点「跳过」，以后点菜单里的 <strong>?</strong> 随时重看。</p>
        `,
        nextLabel: "30 秒快速上手 →",
      },
      {
        id: "connect_ai",
        selector: '.nav-btn[data-tab="api"]',
        mobileSelector: "#mobileMenuBtn",
        badge: "第 1 / 5 步",
        title: "第一步：先给酒馆连上「AI 大脑」",
        html: `
          <p class="ob-desc">${mobile ? "点击左上角 <strong>☰ 菜单</strong>，在侧边栏进入 <strong>🔌 API 接入</strong>：" : "在左侧栏点击 <strong>🔌 API 接入</strong>："}</p>
          <ul class="ob-list">
            <li>选一个你常用的大模型（如 DeepSeek、智谱、Gemini、OpenAI 或本地模型），填好密钥点「测试连接」通过并保存。</li>
            <li>如果你是用 Antigravity 一起玩，也可以在顶部把模式切到 <strong>🌌 反重力模式</strong>。</li>
          </ul>
          ${apiTip}
        `,
      },
      {
        id: "how_to_start",
        selector: '.nav-btn[data-tab="scenarios"]',
        mobileSelector: null,
        badge: "第 2 / 5 步",
        title: "第二步：3 种最爽的开局方式",
        html: `
          <ul class="ob-list">
            <li><strong>🎨 逛创意工坊一键装剧本</strong>：进「🎨 创意工坊」直接挑现成精品剧本或角色包一键安装，省心直接开演。</li>
            <li><strong>📖 极简阅读版看书穿书</strong>：点左侧主打的<strong>「📖 极简阅读版」</strong>（手机端默认首页），边看本地小说边随时从任意章一键穿书当主角！</li>
            <li><strong>✨ 一句话让 AI 帮你开局</strong>：进「📜 剧本库」或「🪪 角色卡库」，输入想玩的动漫、游戏或脑洞，点<strong>「🚀 生成并直接开局」</strong>立刻进戏。</li>
          </ul>
        `,
      },
      {
        id: "stage_play",
        selector: '.nav-btn[data-tab="stage"]',
        mobileSelector: null,
        badge: "第 3 / 5 步",
        title: "第三步：在剧场里怎么玩最舒服",
        html: `
          <ul class="ob-list">
            <li><strong>怎么互动</strong>：可以直接点 AI 给的 A/B/C 选项，也能在输入框自由打字；输入框上方还有<strong>快捷短语按钮</strong>（继续推进、细腻心理等），偷懒一键发送超方便。</li>
            <li><strong>想临时改剧情走向？</strong>点输入框下方的 <strong>🎯 临时指令</strong>，写一句悄悄话告诉导演这一轮怎么演，发完自动清空。</li>
            <li><strong>换个视觉体验</strong>：剧场顶栏可随时一键切换 <strong>🎮 Galgame 视觉舞台</strong>（看立绘、背景、听语音），觉得字太小也能点 <strong>🅰️ 字号</strong> 随时调大！</li>
          </ul>
        `,
      },
      {
        id: "tree_and_backup",
        selector: '.nav-btn[data-tab="codex"]',
        mobileSelector: "#mobileInspBtn",
        badge: "第 4 / 5 步",
        title: "第四步：后悔药、好感图鉴与备份",
        html: `
          <ul class="ob-list">
            <li><strong>🌳 随时吃后悔药</strong>：选错选项或想看另一条结局？进「世界树」点任意历史楼层，就能时光倒流或开出一条平行分支。</li>
            <li><strong>🧭 人物图鉴与进度</strong>：一路遇到的角色和好感度都会自动记录下来${mobile ? "，在剧场里点右上角 <strong>🧭</strong> 就能随时翻看当前人物状态和章节进度" : "，右侧状态栏和图鉴页里一目了然"}。</li>
            <li><strong>💾 换设备不怕丢档</strong>：在「⚙️ 人设与设置」里可以一键把全部存档和角色打包备份，换新设备直接恢复！</li>
          </ul>
        `,
      },
      mobile
        ? {
            id: "mobile_tips",
            selector: null,
            mobileSelector: "#mobileMenuBtn",
            badge: "第 5 / 5 步 · 手机小贴士",
            title: "最后一步：手机端这样用最顺手 📱",
            html: `
              <ul class="ob-list">
                <li><strong>📖 极简书架与完整版切换</strong>：手机端默认直达极简阅读书架，随时点右上角 <strong>⚙️ 完整版</strong> 切来配密钥或逛创意工坊，也可在左侧菜单随时切回「📖 极简阅读版」。</li>
                <li><strong>上下拉手全屏看剧</strong>：剧场页正中央的 <strong>▴ 收起顶栏 / ▾ 收起输入栏</strong> 拉手可一键清场；输入栏左侧 <strong>▴</strong> 展开快捷指令与模型。</li>
                <li><strong>🧰 扩展与萌宠召唤</strong>：在左侧菜单底部的「🧰 扩展与联机工具」里可随时开启手机伴侣或召唤可爱浮动萌宠（默认隐藏不挡屏）。</li>
                <li><strong>横屏掌机体验</strong>：开启「🎮 Galgame」后横屏全屏，立绘和台词框比例就像掌机一样舒服！</li>
              </ul>
              <div class="ob-callout ok">🎉 全部掌握啦！以后随时可以打开左上角菜单点 <strong>?</strong> 重看教程。</div>
            `,
            finishAction,
          }
        : {
            id: "copilot",
            selector: "#copilotFab",
            mobileSelector: null,
            badge: "第 5 / 5 步",
            title: "最后认识一下：右下角 AI 小助手 ✨",
            html: `
              <p class="ob-desc">在 <strong>⚡ API 直连</strong> 模式下，点击右下角悬浮球就能随时叫出 <strong>酒馆 AI 小助手</strong>：</p>
              <ul class="ob-list">
                <li>懒得自己手填设定？直接跟它说「帮我做一张某某角色卡」「给这个世界加一条规则」「帮我找张合适的头像/立绘」，它会自动帮你搞定并刷新界面！</li>
                <li>左下角导入区也支持直接把下载好的角色卡、世界书或整本小说文件拖进来自动识别。</li>
              </ul>
              <div class="ob-callout ok">🎉 上手完成！以后随时可以点击左上角 <strong>?</strong> 按钮重新查看这份指南。</div>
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
    if (!step) return null;
    const mobile = isMobileLayout();
    const sel = mobile ? (step.mobileSelector || null) : (step.selector || null);
    if (!sel) return null;
    const el1 = document.querySelector(sel);
    if (!isElVisible(el1)) return null;
    const rCheck = el1.getBoundingClientRect();
    // Skip elements translated off-screen (e.g. collapsed mobile drawers)
    if (rCheck.right <= 2 || rCheck.left >= (window.innerWidth || 1280) - 2) return null;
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
    if (isMobileLayout() && window.MobileNav && typeof window.MobileNav.close === "function") {
      window.MobileNav.close();
    }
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
