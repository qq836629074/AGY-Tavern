/* AGY-Tavern 30-Second Interactive 3-Step Onboarding Wizard & Empty-Stage Starter Checklist.
 * Preserves localStorage key `agy_tavern_onboarding_v1` and public API compatibility.
 */

(function () {
  const STORAGE_KEY = "agy_tavern_onboarding_v1";

  const QUICK_API_PRESETS = {
    zhipu_free: {
      id: "zhipu_free_flash",
      shortName: "智谱 GLM",
      name: "智谱 GLM 免费版（个人免费 Key）",
      tierBadge: "🆓 0 元免费试玩",
      tierCls: "free",
      provider: "openai_compat",
      base_url: "https://open.bigmodel.cn/api/paas/v4",
      model: "glm-4-flash",
      temperature: 0.85,
      max_tokens: 4096,
      context_turns: 16,
      signupUrl: "https://open.bigmodel.cn/",
      signupLabel: "open.bigmodel.cn",
      hint: "注册即可 0 元免费领 Key，glm-4-flash 免费额度充足，适合纯试水开玩～",
    },
    siliconflow_free: {
      id: "siliconflow_free",
      shortName: "硅基流动",
      name: "硅基流动免费模型（个人免费 Key）",
      tierBadge: "🆓 0 元免费试玩",
      tierCls: "free",
      provider: "openai_compat",
      base_url: "https://api.siliconflow.cn/v1",
      model: "Qwen/Qwen2.5-7B-Instruct",
      temperature: 0.85,
      max_tokens: 4096,
      context_turns: 16,
      signupUrl: "https://cloud.siliconflow.cn/",
      signupLabel: "cloud.siliconflow.cn",
      hint: "注册即可 0 元免费领 Key，7B/9B 系列免费可用，稳定零门槛～",
    },
    deepseek: {
      id: "deepseek_official",
      shortName: "DeepSeek 官方",
      name: "DeepSeek 官方",
      tierBadge: "⚡ 高性价比主力 · 需充值",
      tierCls: "paid",
      provider: "openai_compat",
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      temperature: 0.85,
      max_tokens: 4096,
      context_turns: 24,
      signupUrl: "https://platform.deepseek.com/",
      signupLabel: "platform.deepseek.com",
      hint: "文笔与长线记忆主力首选（需先充值几元余额，Key 以 sk- 开头）～",
      expectSkPrefix: true,
    },
    gemini_free: {
      id: "gemini_native",
      shortName: "Google Gemini",
      name: "Google Gemini 原生（免费层 Key）",
      tierBadge: "🆓 免费层 · 需海外网络",
      tierCls: "free",
      provider: "gemini",
      base_url: "https://generativelanguage.googleapis.com/v1beta",
      model: "gemini-2.5-flash",
      temperature: 0.85,
      max_tokens: 6144,
      context_turns: 20,
      signupUrl: "https://aistudio.google.com/apikey",
      signupLabel: "aistudio.google.com",
      hint: "前往 Google AI Studio 免费生成 API Key（AIza...，国内需开启代理）～",
    },
  };

  function _cleanKey(raw) {
    if (typeof window.cleanApiKey === "function") return window.cleanApiKey(raw);
    return String(raw || "")
      .replace(/[\u200B-\u200D\uFEFF\u00A0\r\n\t]/g, "")
      .trim()
      .replace(/^["'“”‘’]+|["'“”‘’]+$/g, "")
      .trim();
  }

  function _checkObKeyHint(rawKey, presetKey) {
    const k = _cleanKey(rawKey);
    const pr = QUICK_API_PRESETS[presetKey] || QUICK_API_PRESETS.zhipu_free;
    if (!k) return "";
    if (pr && pr.expectSkPrefix && !k.startsWith("sk-")) {
      return "💡 提示：DeepSeek 官方 Key 通常以 sk- 开头，请确认未漏复制前缀（如用自定义中转站请点「前往完整 API 页面」）。";
    }
    if (presetKey === "gemini_free" && k.startsWith("sk-")) {
      return "💡 提示：Google Gemini 原生 Key 通常以 AIza 开头，sk- 一般属于 OpenAI/DeepSeek/中转站哦。";
    }
    return "";
  }

  let tourActive = false;
  let tourMode = "wizard"; // "wizard" | "spotlight"
  let tourIndex = 0;
  let tourSteps = [];
  let autoChecked = false;
  let keyBound = false;
  let resizeBound = false;
  let tourOpenedAt = 0;
  let selectedPresetKey = "zhipu_free";
  let quickApiStatus = { kind: "", text: "" };
  let quickApiBusy = false;

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function _escJs(s) {
    if (typeof escJs === "function") return escJs(String(s == null ? "" : s));
    return _esc(
      String(s == null ? "" : s)
        .replace(/\\/g, "\\\\")
        .replace(/'/g, "\\'")
        .replace(/"/g, '\\"')
        .replace(/\r/g, "\\r")
        .replace(/\n/g, "\\n")
    );
  }

  function getLiveData() {
    if (typeof DATA !== "undefined" && DATA) return DATA;
    return window.DATA || null;
  }

  function isApiModeNow() {
    return typeof isApiMode === "function" && isApiMode();
  }

  function getActiveApiProfile() {
    const d = getLiveData();
    const cfg = d && d.api_config;
    const profiles = (cfg && cfg.profiles) || [];
    if (!profiles.length) return null;
    return profiles.find(p => p && p.id === cfg.active_profile) || profiles[0] || null;
  }

  function hasReadyApi() {
    const d = getLiveData();
    const cfg = d && d.api_config;
    const profiles = (cfg && cfg.profiles) || [];
    const active = getActiveApiProfile();
    if (active && typeof isLocalNoKeyProfile === "function" && isLocalNoKeyProfile(active) && active.model) {
      return true;
    }
    return profiles.some(p => p && p.has_key && p.id !== "ollama_local");
  }

  function isAiReadyNow() {
    if (!isApiModeNow()) return true; // Antigravity direct mode
    return hasReadyApi();
  }

  function hasSessionsNow() {
    const d = getLiveData();
    return Boolean(d && Array.isArray(d.sessions) && d.sessions.length > 0);
  }

  function getFeaturedScenarios(limit = 3) {
    const d = getLiveData();
    const arr = (d && Array.isArray(d.scenarios)) ? d.scenarios : [];
    if (arr.length <= limit) return arr.slice(0, limit);
    // Deduplicate by world prefix so newcomers see diverse genres (not 3 acts of the same IP)
    const picked = [];
    const seenWorlds = new Set();
    for (const sc of arr) {
      const wKey = String(sc.world || sc.id || "").split(/[·•\-]/)[0].trim();
      if (wKey && seenWorlds.has(wKey)) continue;
      if (wKey) seenWorlds.add(wKey);
      picked.push(sc);
      if (picked.length >= limit) return picked;
    }
    for (const sc of arr) {
      if (!picked.includes(sc)) picked.push(sc);
      if (picked.length >= limit) break;
    }
    return picked;
  }

  function isMobileLayout() {
    if (typeof window === "undefined") return false;
    if (window.innerWidth <= 960) return true;
    const ua = (typeof navigator !== "undefined" && navigator.userAgent) ? String(navigator.userAgent) : "";
    return /Android|iPhone|iPad|Mobile/i.test(ua);
  }

  function isElVisible(el) {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function buildWizardSteps() {
    const apiOn = isApiModeNow();
    const keyReady = hasReadyApi();
    const activeProf = getActiveApiProfile();
    const scenarios = getFeaturedScenarios(3);
    const hasSess = hasSessionsNow();
    const preset = QUICK_API_PRESETS[selectedPresetKey] || QUICK_API_PRESETS.zhipu_free;

    const errActionBtns = quickApiStatus.kind === "err"
      ? `<div class="ob-quick-actions" style="margin-top:8px;">
          <button class="btn sm primary" type="button" onclick="obQuickSaveApi()" ${quickApiBusy ? "disabled" : ""}>🔄 重试连接</button>
          <button class="btn sm" type="button" onclick="obJumpToTab('api')">🔧 前往完整 API 页面</button>
        </div>`
      : "";
    const statusHtml = quickApiStatus.text
      ? `<div class="ob-callout ${quickApiStatus.kind === "ok" ? "ok" : (quickApiStatus.kind === "err" ? "warn" : "")}"><div>${_esc(quickApiStatus.text)}</div>${errActionBtns}</div>`
      : "";

    const presetCardsHtml = `
      <div class="ob-preset-cards">
        ${Object.entries(QUICK_API_PRESETS).map(([pk, pv]) => `
          <button type="button" class="ob-preset-card ${selectedPresetKey === pk ? "active" : ""}" onclick="obSelectQuickPreset('${_escJs(pk)}')">
            <span class="ob-preset-name">${_esc(pv.shortName)}</span>
            <span class="ob-preset-tier ${pv.tierCls === "free" ? "is-free" : "is-paid"}">${_esc(pv.tierBadge)}</span>
          </button>
        `).join("")}
      </div>
    `;
    const hintLinkHtml = preset.signupUrl
      ? `前往 <a href="${_esc(preset.signupUrl)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);text-decoration:underline;">${_esc(preset.signupLabel || preset.signupUrl)}</a> — ${_esc(preset.hint)}`
      : _esc(preset.hint);

    const quickFormHtml = `
      ${presetCardsHtml}
      <div class="ob-quick-row" style="margin-top:8px;">
        <input id="obQuickKeyInput" class="ob-input" type="password" autocomplete="off" placeholder="${preset.expectSkPrefix ? "粘贴以 sk- 开头的 API Key（自动清除首尾空格）" : "粘贴 API Key（自动清除首尾空格与换行）"}" oninput="obUpdateQuickKeyHint()" onblur="obSanitizeQuickKeyInput(this)" />
      </div>
      <div id="obQuickKeyFormatHint" class="api-key-format-hint" style="display:none;"></div>
      <div class="ob-quick-hint">${hintLinkHtml}</div>
    `;

    let step1Body = "";
    if (!apiOn) {
      step1Body = `
        <div class="ob-callout ok">
          ✅ 当前已启用 <strong>🌌 反重力模式</strong>（免填 Key，直接在 Antigravity 对话里驱动酒馆即可开玩）。
        </div>
        <div class="ob-quick-api" style="margin-top:10px;">
          <div class="ob-quick-title">想在网页 / 手机里直接打字聊天？10 秒快配 API Key：</div>
          ${quickFormHtml}
          <div class="ob-quick-actions">
            <button id="obQuickSaveBtn" class="btn sm primary" type="button" onclick="obQuickSaveApi()" ${quickApiBusy ? "disabled" : ""}>${quickApiBusy ? "⏳ 保存并测试中…" : "⚡ 保存并测试连接"}</button>
            <button class="btn sm" type="button" onclick="obJumpToTab('api')">前往完整 API 页面</button>
          </div>
          ${statusHtml}
        </div>
      `;
    } else if (keyReady) {
      const label = (activeProf && (activeProf.name || activeProf.model)) || "默认 API 方案";
      step1Body = `
        <div class="ob-callout ok">
          ✅ <strong>AI 大脑已就绪！</strong> 当前激活：<code>${_esc(label)}</code>，可直接进入下一步挑世界开玩。
        </div>
        ${statusHtml}
        <div class="ob-quick-actions" style="margin-top:12px;">
          <button class="btn sm" type="button" onclick="obJumpToTab('api')">🔌 查看 / 切换其他模型</button>
          <button class="btn sm" type="button" onclick="obSwitchToAgy()">🌌 切回反重力模式</button>
        </div>
      `;
    } else {
      step1Body = `
        <div class="ob-callout warn">
          💡 还没填 AI 密钥哦！纯试水推荐先选 <strong>🆓 0 元免费试玩</strong> 渠道，<strong>10 秒完成接入</strong>（密钥仅存在你本机）。
        </div>
        <div class="ob-quick-api" style="margin-top:10px;">
          ${quickFormHtml}
          <div class="ob-quick-actions">
            <button id="obQuickSaveBtn" class="btn sm primary" type="button" onclick="obQuickSaveApi()" ${quickApiBusy ? "disabled" : ""}>${quickApiBusy ? "⏳ 保存并测试中…" : "⚡ 保存并测试连接"}</button>
            <button class="btn sm" type="button" onclick="obSwitchToAgy()">🌌 我在用 Antigravity 直驱</button>
            <button class="btn sm" type="button" onclick="obJumpToTab('api')">中转站 / 完整 API 页</button>
          </div>
          ${statusHtml}
        </div>
      `;
    }

    const scMiniHtml = scenarios.length
      ? `<div class="ob-sc-mini-list">${scenarios.map((sc, idx) => `
          <div class="ob-sc-mini-item">
            <div class="ob-sc-mini-text">
              <strong>${idx === 0 ? "🌟 " : ""}${_esc(sc.name || sc.id)} <span class="tag green" style="font-size:10px;padding:1px 5px;margin-left:4px;">新手推荐 · 平价模型友好</span></strong>
              <span>${_esc((sc.summary || sc.world || "内置剧本").slice(0, 40))}</span>
            </div>
            <button class="btn sm primary" type="button" onclick="obStartScenario('${_escJs(sc.id)}')">▶ 选开局</button>
          </div>
        `).join("")}</div>`
      : `<div class="ob-callout">暂无内置剧本，可先去「🎨 创意工坊」一键安装一个～</div>`;

    const finishAction = (apiOn && !keyReady)
      ? { label: "🔌 去完善 AI 接口", tab: "api" }
      : (!hasSess && scenarios.length
        ? { label: "📜 去剧本库开玩", tab: "scenarios" }
        : { label: "🎭 开始畅玩", tab: null });

    return [
      {
        id: "connect_ai",
        shortLabel: "1 连 AI",
        badge: "第 1 / 3 步 · 约 10 秒",
        title: "先给酒馆连上「AI 大脑」",
        html: step1Body,
      },
      {
        id: "pick_world",
        shortLabel: "2 选世界",
        badge: "第 2 / 3 步 · 3 种爽玩入口",
        title: "挑一个想玩的世界",
        html: `
          <div class="ob-path-grid">
            <div class="ob-path-card">
              <div class="ob-path-head">🎨 逛创意工坊</div>
              <p>一键安装社区精选剧本、角色卡与世界书，零脚本纯数据。</p>
              <button class="btn sm primary" type="button" onclick="obJumpToTab('workshop')">去创意工坊逛逛</button>
            </div>
            <div class="ob-path-card">
              <div class="ob-path-head">📖 极简阅读 · 看书穿书</div>
              <p>导入本地 <code>.txt/.epub</code> 或搜在线书源，随时从任意章穿书开团。</p>
              <div class="ob-path-btns">
                <button class="btn sm" type="button" onclick="obJumpToTab('novels')">去小说工坊</button>
                <a class="btn sm" href="/m" onclick="finishOnboardingTour(true)">打开极简阅读版</a>
              </div>
            </div>
          </div>
          <div class="ob-sc-section">
            <div class="ob-quick-title">📜 或立刻开一局内置剧本：</div>
            ${scMiniHtml}
          </div>
        `,
      },
      {
        id: "ready_tips",
        shortLabel: "3 开玩",
        badge: "第 3 / 3 步 · 立即开玩",
        title: "记住 3 个神技，直接挑一部开演 ✨",
        html: `
          <div class="ob-tips-grid">
            <div class="ob-tip-card">
              <div class="ob-tip-ico">🎮</div>
              <div>
                <strong>Galgame 舞台 & 听书语音</strong>
                <p>剧场顶栏一键切立绘视觉舞台；剧情与小说都支持语音朗读。</p>
              </div>
            </div>
            <div class="ob-tip-card">
              <div class="ob-tip-ico">🌳</div>
              <div>
                <strong>世界树随时悔棋分叉</strong>
                <p>选错分支或想看另一条结局？随时回溯任意楼层，绝不坏档。</p>
              </div>
            </div>
            <div class="ob-tip-card">
              <div class="ob-tip-ico">🤖</div>
              <div>
                <strong>AI 管家 & 本地存档保护</strong>
                <p>右下角悬浮球可帮忙捏卡/找图；所有存档存本机，更新永不丢失。</p>
              </div>
            </div>
          </div>
          <div class="ob-sc-section" style="margin-top:10px;">
            <div class="ob-quick-title">🌟 新手推荐 · 平价模型友好（点「▶ 选开局」直接进开局配置）：</div>
            ${scMiniHtml}
          </div>
        `,
        finishAction,
      },
    ];
  }

  function buildSpotlightSteps() {
    const apiOn = isApiModeNow();
    const keyReady = hasReadyApi();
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

    return [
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
  }

  function getTargetRect(step, skipScroll = false) {
    if (!step) return null;
    const mobile = isMobileLayout();
    const sel = mobile ? (step.mobileSelector || null) : (step.selector || null);
    if (!sel) return null;
    const el1 = document.querySelector(sel);
    if (!isElVisible(el1)) return null;
    const rCheck = el1.getBoundingClientRect();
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
    if (tourMode !== "spotlight") return;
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

  function ensureOverlayDom() {
    let root = document.getElementById("onboardingRoot");
    if (root) return root;
    root = document.createElement("div");
    root.id = "onboardingRoot";
    root.className = "ob-root";
    root.innerHTML = `
      <div id="obBackdrop" class="ob-backdrop"></div>
      <div id="obSpotlight" class="ob-spotlight" style="display:none"></div>
      <div id="obCard" class="ob-card ob-card-wizard" role="dialog" aria-modal="true" aria-labelledby="obTitle">
        <div class="ob-card-head">
          <span id="obBadge" class="ob-badge"></span>
          <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
            <button id="obModeSwitchBtn" class="btn sm" type="button" style="white-space:nowrap;"></button>
            <button id="obCloseBtn" class="ob-close" type="button" title="跳过引导（Esc）">✕</button>
          </div>
        </div>
        <div id="obStepper" class="ob-stepper"></div>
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

    document.getElementById("obBackdrop").addEventListener("click", () => finishOnboarding(true));
    document.getElementById("obCloseBtn").addEventListener("click", () => finishOnboarding(true));
    document.getElementById("obSkipBtn").addEventListener("click", () => finishOnboarding(true));
    document.getElementById("obModeSwitchBtn").addEventListener("click", () => {
      tourMode = tourMode === "wizard" ? "spotlight" : "wizard";
      tourIndex = 0;
      renderStep();
    });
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
        if (tourActive && tourMode === "spotlight") positionCurrentStep(true);
      });
      const sidebar = document.querySelector(".sidebar");
      if (sidebar) {
        sidebar.addEventListener("scroll", () => {
          if (tourActive && tourMode === "spotlight") positionCurrentStep(true);
        }, { passive: true });
      }
    }

    if (!keyBound) {
      keyBound = true;
      document.addEventListener("keydown", (e) => {
        if (!tourActive) return;
        if (e.key === "Escape") {
          e.preventDefault();
          finishOnboarding(true);
          return;
        }
        const activeEl = document.activeElement;
        const tag = activeEl ? String(activeEl.tagName || "").toUpperCase() : "";
        const inField = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
        if (e.key === "ArrowRight" && !inField) {
          e.preventDefault();
          document.getElementById("obNextBtn").click();
        } else if (e.key === "ArrowLeft" && !inField) {
          e.preventDefault();
          if (tourIndex > 0) {
            tourIndex -= 1;
            renderStep();
          }
        } else if (e.key === "Enter" && !inField && tag !== "BUTTON" && tag !== "A") {
          if (Date.now() - tourOpenedAt < 220) return;
          e.preventDefault();
          document.getElementById("obNextBtn").click();
        }
      });
    }
    return root;
  }

  function renderStep() {
    if (isMobileLayout() && window.MobileNav && typeof window.MobileNav.close === "function") {
      window.MobileNav.close();
    }
    const isWizard = tourMode === "wizard";
    tourSteps = isWizard ? buildWizardSteps() : buildSpotlightSteps();
    if (tourIndex >= tourSteps.length) tourIndex = tourSteps.length - 1;
    if (tourIndex < 0) tourIndex = 0;
    const step = tourSteps[tourIndex] || tourSteps[0];
    if (!step) return;

    const card = document.getElementById("obCard");
    const spot = document.getElementById("obSpotlight");
    const backdrop = document.getElementById("obBackdrop");
    const stepper = document.getElementById("obStepper");
    const modeBtn = document.getElementById("obModeSwitchBtn");

    if (card) {
      card.classList.toggle("ob-card-wizard", isWizard);
      if (isWizard) {
        card.style.left = "";
        card.style.top = "";
        card.style.transform = "";
      }
    }
    if (isWizard) {
      if (spot) spot.style.display = "none";
      if (backdrop) backdrop.style.display = "block";
    }
    if (stepper) {
      stepper.style.display = isWizard ? "" : "none";
      if (isWizard) {
        stepper.innerHTML = tourSteps.map((st, idx) =>
          `<button type="button" class="ob-step-tab ${idx === tourIndex ? "active" : (idx < tourIndex ? "done" : "")}" onclick="obGoStep(${idx})">${_esc(st.shortLabel || (idx + 1))}</button>`
        ).join("");
      }
    }
    if (modeBtn) {
      modeBtn.textContent = isWizard ? "🧭 5 步界面导览" : "⚡ 30 秒快速上手";
    }

    document.getElementById("obBadge").textContent = step.badge || "";
    document.getElementById("obTitle").textContent = step.title || "";
    document.getElementById("obBody").innerHTML = step.html || "";

    const dots = document.getElementById("obDots");
    if (dots) {
      dots.innerHTML = tourSteps.map((_, idx) =>
        `<span class="ob-dot ${idx === tourIndex ? "active" : (idx < tourIndex ? "done" : "")}"></span>`
      ).join("");
    }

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

    if (!isWizard) {
      requestAnimationFrame(() => {
        positionCurrentStep(false);
      });
    }
  }

  function obGoStep(idx) {
    const n = Number(idx);
    if (!Number.isFinite(n)) return;
    const maxIdx = Math.max(0, tourSteps.length - 1);
    tourIndex = Math.max(0, Math.min(maxIdx, Math.floor(n)));
    renderStep();
  }

  function obSelectQuickPreset(key) {
    selectedPresetKey = QUICK_API_PRESETS[key] ? key : "zhipu_free";
    const prevKey = ((document.getElementById("obQuickKeyInput") || {}).value || "");
    quickApiStatus = { kind: "", text: "" };
    renderStep();
    const inp = document.getElementById("obQuickKeyInput");
    if (inp && prevKey) {
      inp.value = _cleanKey(prevKey);
      obUpdateQuickKeyHint();
    }
  }

  function obSanitizeQuickKeyInput(el) {
    if (!el) return;
    const cleaned = _cleanKey(el.value);
    if (cleaned !== el.value) el.value = cleaned;
    obUpdateQuickKeyHint();
  }

  function obUpdateQuickKeyHint() {
    const inp = document.getElementById("obQuickKeyInput");
    const box = document.getElementById("obQuickKeyFormatHint");
    if (!inp || !box) return;
    const hint = _checkObKeyHint(inp.value, selectedPresetKey);
    if (hint) {
      box.textContent = hint;
      box.style.display = "block";
    } else {
      box.textContent = "";
      box.style.display = "none";
    }
  }

  async function obQuickSaveApi() {
    if (quickApiBusy) return;
    const inp = document.getElementById("obQuickKeyInput");
    const apiKey = inp ? _cleanKey(inp.value) : "";
    if (inp && inp.value !== apiKey) inp.value = apiKey;
    if (!apiKey) {
      quickApiStatus = { kind: "err", text: "请先粘贴你的 API Key 再点保存测试哦～" };
      renderStep();
      return;
    }
    const preset = QUICK_API_PRESETS[selectedPresetKey] || QUICK_API_PRESETS.zhipu_free;
    quickApiBusy = true;
    quickApiStatus = { kind: "", text: "正在保存配置并测试连通性…" };
    renderStep();
    try {
      await api("/api/llm/profile/save", {
        id: preset.id,
        name: preset.name,
        provider: preset.provider,
        base_url: preset.base_url,
        api_key: apiKey,
        model: preset.model,
        temperature: preset.temperature,
        max_tokens: preset.max_tokens,
        context_turns: preset.context_turns,
        enable_meta_sync: true,
        activate: true,
      });
      await api("/api/llm/mode", { mode: "api" });
      const testRes = await api("/api/llm/test", { id: preset.id });
      if (typeof refresh === "function") await refresh(true);
      quickApiStatus = {
        kind: "ok",
        text: `✅ 连接成功！（${(testRes && testRes.model) || preset.model}）已自动激活，快去下一步挑世界吧！`,
      };
      if (typeof toast === "function") toast("⚡ AI 接口已连上并测试通过！");
    } catch (e) {
      const rawErr = (e && e.message) || String(e || "");
      const diag = typeof window.diagnoseApiError === "function" ? window.diagnoseApiError(rawErr) : null;
      quickApiStatus = {
        kind: "err",
        actionType: diag ? diag.actionType : "config",
        text: diag
          ? `❌ ${diag.title}：${diag.summary}`
          : `❌ 连接未通过：${rawErr}（请核对 Key 是否正确，或点「前往完整 API 页面」微调）`,
      };
    } finally {
      quickApiBusy = false;
      renderStep();
    }
  }

  async function obSwitchToAgy() {
    try {
      if (typeof setEngineMode === "function") {
        await setEngineMode("antigravity");
      } else {
        await api("/api/llm/mode", { mode: "antigravity" });
        if (typeof refresh === "function") await refresh(true);
      }
      quickApiStatus = { kind: "ok", text: "🌌 已切换到反重力模式，可直接进入下一步！" };
      renderStep();
    } catch (e) {
      quickApiStatus = { kind: "err", text: "切换失败：" + ((e && e.message) || e) };
      renderStep();
    }
  }

  function obJumpToTab(tab) {
    finishOnboarding(true);
    if (tab && typeof switchTab === "function") switchTab(tab);
  }

  function obStartScenario(scenarioId) {
    finishOnboarding(true);
    if (scenarioId && typeof startScenario === "function") {
      startScenario(scenarioId);
    } else if (typeof switchTab === "function") {
      switchTab("scenarios");
    }
  }

  function renderOnboardingStarterCard() {
    const d = getLiveData() || {};
    const apiOn = isApiModeNow();
    const aiReady = isAiReadyNow();
    const activeProf = getActiveApiProfile();
    const scList = Array.isArray(d.scenarios) ? d.scenarios : [];
    const novelCount = Array.isArray(d.novels) ? d.novels.length : 0;
    const featured = scList.slice(0, 3);

    const aiStatusText = !apiOn
      ? "当前为反重力模式（免填 Key）"
      : (aiReady
        ? `已激活：${(activeProf && (activeProf.name || activeProf.model)) || "API 方案"}`
        : "尚未填写 API Key（点左侧 10 秒快配）");

    return `
      <div class="ob-starter-card">
        <div class="ob-starter-head">
          <div>
            <h2>🌱 30 秒快速开玩清单</h2>
            <p>还没有正在进行的剧场喔～跟着 3 步走，马上进入你的第一局互动剧情！</p>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn sm" type="button" onclick="if(typeof startOnboardingTour==='function') startOnboardingTour({force:true,mode:'wizard',step:0})">❓ 打开 3 步向导</button>
            <button class="btn sm" type="button" onclick="if(typeof startOnboardingTour==='function') startOnboardingTour({force:true,mode:'spotlight',step:0})">🧭 5 步界面导览</button>
          </div>
        </div>
        <div class="ob-starter-steps">
          <div class="ob-starter-row ${aiReady ? "is-done" : ""}">
            <div class="ob-starter-num">${aiReady ? "✓" : "1"}</div>
            <div class="ob-starter-main">
              <div class="ob-starter-title">连上 AI 大脑 <span class="ob-starter-badge ${aiReady ? "ok" : "warn"}">${aiReady ? "已就绪" : "待完成"}</span></div>
              <div class="ob-starter-sub">${_esc(aiStatusText)}</div>
            </div>
            <div class="ob-starter-btns">
              ${!aiReady ? `<button class="btn sm primary" type="button" onclick="startOnboardingTour({force:true,step:0})">⚡ 10 秒快配 Key</button>` : ""}
              <button class="btn sm" type="button" onclick="switchTab('api')">🔌 API 接入</button>
            </div>
          </div>
          <div class="ob-starter-row ${scList.length || novelCount ? "is-done" : ""}">
            <div class="ob-starter-num">${scList.length || novelCount ? "✓" : "2"}</div>
            <div class="ob-starter-main">
              <div class="ob-starter-title">准备剧本或小说 <span class="ob-starter-badge ${scList.length || novelCount ? "ok" : ""}">剧本 ${scList.length} · 小说 ${novelCount}</span></div>
              <div class="ob-starter-sub">去创意工坊一键装精品剧本，或在阅读器导入本地小说随时穿书。</div>
            </div>
            <div class="ob-starter-btns">
              <button class="btn sm" type="button" onclick="switchTab('workshop')">🎨 创意工坊</button>
              <button class="btn sm" type="button" onclick="switchTab('novels')">📚 小说工坊</button>
              <a class="btn sm" href="/m">📖 极简阅读版</a>
            </div>
          </div>
          <div class="ob-starter-row">
            <div class="ob-starter-num">3</div>
            <div class="ob-starter-main">
              <div class="ob-starter-title">选一部开演</div>
              <div class="ob-starter-sub">${featured.length ? "点右侧剧本可直接开局，也可以去角色卡库挑单人角色聊天。" : "先去剧本库或角色卡库新建/安装一个吧～"}</div>
              ${featured.length ? `<div class="ob-starter-chips">${featured.map(sc => `<button class="btn sm" type="button" onclick="startScenario('${_escJs(sc.id)}')">▶ ${_esc((sc.name || sc.id).slice(0, 14))}</button>`).join("")}</div>` : ""}
            </div>
            <div class="ob-starter-btns">
              <button class="btn sm primary" type="button" onclick="switchTab('scenarios')">📜 全部剧本</button>
              <button class="btn sm" type="button" onclick="switchTab('characters')">🪪 角色卡库</button>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  function startOnboardingTour(opts = {}) {
    if (!getLiveData()) return;
    if (!opts.force) {
      try {
        if (localStorage.getItem(STORAGE_KEY) === "done") return;
      } catch (_) {}
    }
    tourMode = opts.mode === "spotlight" ? "spotlight" : "wizard";
    quickApiStatus = { kind: "", text: "" };
    quickApiBusy = false;
    tourSteps = tourMode === "spotlight" ? buildSpotlightSteps() : buildWizardSteps();
    const startStep = Number(opts.step);
    tourIndex = Number.isFinite(startStep) ? Math.max(0, Math.min(tourSteps.length - 1, Math.floor(startStep))) : 0;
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
  window.startSpotlightTour = (opts = {}) => startOnboardingTour({ ...opts, mode: "spotlight" });
  window.finishOnboardingTour = finishOnboarding;
  window.maybeAutoStartOnboarding = maybeAutoStartOnboarding;
  window.isOnboardingActive = isOnboardingActive;
  window.renderOnboardingStarterCard = renderOnboardingStarterCard;
  window.obGoStep = obGoStep;
  window.obSelectQuickPreset = obSelectQuickPreset;
  window.obSanitizeQuickKeyInput = obSanitizeQuickKeyInput;
  window.obUpdateQuickKeyHint = obUpdateQuickKeyHint;
  window.obQuickSaveApi = obQuickSaveApi;
  window.obSwitchToAgy = obSwitchToAgy;
  window.obJumpToTab = obJumpToTab;
  window.obStartScenario = obStartScenario;
})();
