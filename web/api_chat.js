/* AGY-Tavern Direct LLM API Frontend Module (Full Streaming Chat & Provider Manager)
 * Strictly active only when engine_mode === "api"; Antigravity mode remains 100% untouched.
 */

let API_STREAMING = false;
let API_ABORT_CTRL = null;
let API_USER_STOPPED = false;
let API_ACTIVE_SESSION_ID = "";
let API_ACTIVE_TASK_ID = "";
let API_STREAM_STATE = null; // { userText, text, thinking, thinkAutoClosed, diceCheck, model, asSwipe }
let API_FAILED_DRAFT = "";
let API_AUTO_SCROLL = true;
let _API_SCROLL_BOUND = false;
let _API_RAF_ID = null;
let _API_DIRTY_KINDS = new Set();
let API_LAST_CACHE_INFO = null; // { prompt_tokens, cached_tokens, pct }
let API_LENGTH_MODE = (typeof localStorage !== "undefined" && localStorage.getItem("agy_length_mode")) || "";
let API_RESCUED_DRAFT = null; // { text, file, error }
let API_ERROR_BANNER = null; // { title, summary, raw, actionType, retryText, retryAsSwipe }
let MULTI_AI_PANEL_OPEN = false;
const _EXTRACTOR_WATCHERS = new Set();
const FIRST_REPLY_TIP_KEY = "agy_first_reply_tip_dismissed_v1";

function cleanApiKey(raw) {
  return String(raw || "")
    .replace(/[\u200B-\u200D\uFEFF\u00A0\r\n\t]/g, "")
    .trim()
    .replace(/^["'“”‘’]+|["'“”‘’]+$/g, "")
    .trim();
}

function checkApiKeySoftWarning(rawKey, baseUrl, provider) {
  const k = cleanApiKey(rawKey);
  if (!k) return "";
  const url = String(baseUrl || "").toLowerCase();
  const prov = String(provider || "openai_compat").toLowerCase();
  const isOfficialSk = url.includes("api.deepseek.com") || url.includes("api.openai.com");
  if (isOfficialSk && !k.startsWith("sk-")) {
    return "💡 格式提醒：DeepSeek / OpenAI 官方 Key 通常以 sk- 开头，请检查是否漏复制前缀（若为自定义中转可忽略）。";
  }
  if (prov === "gemini" && k.startsWith("sk-")) {
    return "💡 格式提醒：Google Gemini 原生 Key 通常以 AIza 开头，sk- 一般属于 OpenAI 兼容渠道。";
  }
  return "";
}

function diagnoseApiError(errMsg) {
  const raw = String(errMsg || "").trim();
  const low = raw.toLowerCase();
  if (/\b401\b/.test(low) || /invalid[_\s-]*api[_\s-]*key|authentication|unauthorized|incorrect api key/i.test(raw)) {
    return {
      code: "401",
      title: "API Key 认证失败（HTTP 401）",
      summary: "请检查 API Key 是否完整（如是否漏掉 sk- 前缀、混入空格）或选错了对应的服务商。",
      actionType: "config",
    };
  }
  if (/\b402\b/.test(low) || /insufficient[\s_]*balance|insufficient[\s_]*quota|余额不足/i.test(raw)) {
    return {
      code: "402",
      title: "账号余额不足（HTTP 402）",
      summary: "当前服务商账号余额已耗尽，请前往对应控制台充值，或切换至「智谱 GLM / 硅基流动」免费模型继续游玩。",
      actionType: "config",
    };
  }
  if (/\b429\b/.test(low) || /rate[\s_]*limit|too many requests|限流/i.test(raw)) {
    return {
      code: "429",
      title: "接口限流 / 并发受限（HTTP 429）",
      summary: "当前请求过于频繁或免费渠道触发限流，请稍等几秒后点「安全重试」。",
      actionType: "retry",
    };
  }
  if (/errno\s*110|timed?\s*out|超时|connection\s*reset|failed to fetch|networkerror|无法连接|aborted/i.test(raw)) {
    return {
      code: "timeout",
      title: "网络连接超时 / 断连",
      summary: "常见于直连海外接口未开启代理，或手机切后台/切网断连。你的输入草稿已自动保留，可安全重试。",
      actionType: "retry",
    };
  }
  if (/json\s*解析|jsondecode|expecting\s*(?:value|property\s+name|['",:])|unterminated string|invalid\s+json|failed\s+to\s+parse\s+json|json.*截断/i.test(raw)) {
    return {
      code: "json",
      title: "JSON 解析失败（输出疑似截断）",
      summary: "常见于思考模型 CoT 思考过程占满了 max_tokens。建议在高级参数调大「最大输出 Tokens」，或将蒸馏/提取角色切为非思考模型。",
      actionType: "config",
    };
  }
  if (/\b403\b/.test(low)) {
    return {
      code: "403",
      title: "接口拒绝访问（HTTP 403）",
      summary: "常见于地区限制/未开代理，或当前 Key 未开通对应模型权限。",
      actionType: "config",
    };
  }
  if (/\b404\b/.test(low) || /model[\s_]*not[\s_]*found/i.test(raw)) {
    return {
      code: "404",
      title: "模型或接口地址不存在（HTTP 404）",
      summary: "请检查 Base URL 是否漏写/多写 /v1，或点「🔍 拉取模型」重新选择模型名称。",
      actionType: "config",
    };
  }
  return {
    code: "other",
    title: "API 调用出错",
    summary: raw || "请求未完成，输入草稿已自动保留，可稍后重试或检查 API 配置。",
    actionType: "config",
  };
}

function dismissApiErrorBanner() {
  API_ERROR_BANNER = null;
  if (typeof renderActionDock === "function") renderActionDock();
}

function retryLastFailedApiTurn() {
  const b = API_ERROR_BANNER;
  API_ERROR_BANNER = null;
  if (typeof renderActionDock === "function") renderActionDock();
  if (b && b.retryAsSwipe) {
    sendApiMessage("", true);
  } else if (b && b.retryText) {
    sendApiMessage(b.retryText, false);
  } else {
    sendApiMessage();
  }
}

function dismissFirstReplyTip() {
  try { localStorage.setItem(FIRST_REPLY_TIP_KEY, "1"); } catch {}
  if (typeof renderActionDock === "function") renderActionDock();
}

function onApiKeyInputSanitize(el) {
  if (!el) return;
  const cleaned = cleanApiKey(el.value);
  if (cleaned !== el.value) el.value = cleaned;
  onApiKeyFormatCheck();
}

function onApiKeyFormatCheck() {
  const keyEl = document.getElementById("apKey");
  const urlEl = document.getElementById("apBaseUrl");
  const provEl = document.getElementById("apProvider");
  const hintEl = document.getElementById("apKeyFormatHint");
  if (!keyEl || !hintEl) return;
  const warn = checkApiKeySoftWarning(keyEl.value, urlEl ? urlEl.value : "", provEl ? provEl.value : "");
  if (warn) {
    hintEl.textContent = warn;
    hintEl.style.display = "block";
  } else {
    hintEl.textContent = "";
    hintEl.style.display = "none";
  }
}

window.cleanApiKey = cleanApiKey;
window.checkApiKeySoftWarning = checkApiKeySoftWarning;
window.diagnoseApiError = diagnoseApiError;
window.dismissApiErrorBanner = dismissApiErrorBanner;
window.retryLastFailedApiTurn = retryLastFailedApiTurn;
window.dismissFirstReplyTip = dismissFirstReplyTip;
window.onApiKeyInputSanitize = onApiKeyInputSanitize;
window.onApiKeyFormatCheck = onApiKeyFormatCheck;

let API_TUNE_OPEN = false;

function toggleApiTunePopover(ev) {
  if (ev) ev.stopPropagation();
  API_TUNE_OPEN = !API_TUNE_OPEN;
  const pop = document.getElementById("apiTunePopover");
  if (pop) pop.classList.toggle("open", API_TUNE_OPEN);
  else if (typeof renderActionDock === "function") renderActionDock();
}

function closeApiTunePopover() {
  if (!API_TUNE_OPEN) return;
  API_TUNE_OPEN = false;
  const pop = document.getElementById("apiTunePopover");
  if (pop) pop.classList.remove("open");
}

if (!window._API_TUNE_DOC_BOUND) {
  window._API_TUNE_DOC_BOUND = true;
  document.addEventListener("click", e => {
    if (!API_TUNE_OPEN) return;
    if (e.target && e.target.closest && e.target.closest(".api-tune-wrap")) return;
    closeApiTunePopover();
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && API_TUNE_OPEN) closeApiTunePopover();
  });
}

function setApiLengthMode(val) {
  API_LENGTH_MODE = String(val || "").trim();
  try { localStorage.setItem("agy_length_mode", API_LENGTH_MODE); } catch {}
  if (typeof renderActionDock === "function") renderActionDock();
}

function copyRescuedDraft() {
  if (!API_RESCUED_DRAFT || !API_RESCUED_DRAFT.text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(API_RESCUED_DRAFT.text).then(() => toast("已复制抢救到的正文！")).catch(() => toast("复制失败，请手动全选文本框"));
  }
}

function dismissRescuedDraft() {
  API_RESCUED_DRAFT = null;
  if (typeof renderActionDock === "function") renderActionDock();
}

async function selectAuxApiProfile(pid) {
  try {
    await api("/api/llm/profile/aux", { id: pid || "" });
    toast(pid ? "已指定辅助任务独立模型（摘要与兜底选项更省钱）" : "辅助任务已恢复跟随当前主力模型");
    await refresh(true);
  } catch (e) {
    toast("设置辅助模型失败：" + (e.message || e));
  }
}

async function sendApiTurn(text) {
  return sendApiMessage(text, false);
}

function isLocalNoKeyProfile(prof) {
  if (!prof) return false;
  if (prof.is_trial || prof.id === "agy_free_trial") return true;
  if (prof.id === "ollama_local" || prof.provider === "koboldcpp") return true;
  const u = String(prof.base_url || "").toLowerCase();
  return u.includes("127.0.0.1") || u.includes("localhost") || u.includes("[::1]");
}

async function activateCommunityTrialProfile(customUrl) {
  const cfg = DATA?.api_config || {};
  const existing = (cfg.profiles || []).find(p => p.id === "agy_free_trial" || p.is_trial);
  let targetUrl = String(customUrl || "").trim();
  if (!targetUrl && existing && existing.base_url) targetUrl = existing.base_url;
  if (!targetUrl && cfg.trial_proxy_base_url) targetUrl = cfg.trial_proxy_base_url;
  if (!targetUrl) {
    return toast("请先填入已部署的公益代理地址（如 https://xxx.workers.dev/v1）");
  }
  if (!/^https?:\/\//i.test(targetUrl)) {
    return toast("公益代理地址必须以 https:// 或 http:// 开头");
  }
  targetUrl = targetUrl.replace(/\/+$/, "");
  if (!targetUrl.endsWith("/v1") && !targetUrl.endsWith("/chat/completions")) {
    targetUrl += "/v1";
  }
  try {
    await api("/api/llm/profile/save", {
      id: "agy_free_trial",
      name: "🎁 公益免费体验线（免填 Key · 每日限流）",
      provider: "openai_compat",
      base_url: targetUrl,
      api_key: "agy-free-trial",
      model: "agy-free-trial",
      temperature: 0.85,
      max_tokens: 2048,
      context_turns: 8,
      timeout: 90,
      enable_meta_sync: true,
      is_trial: true,
      activate: true,
    });
    if ((DATA?.api_config?.engine_mode || "") !== "api") {
      await api("/api/llm/mode", { mode: "api" });
    }
    toast("🎁 已切换到公益免费体验线（免填 Key），回剧场大厅即可直接开聊！");
    await refresh(true);
  } catch (e) {
    toast("接入公益体验线失败：" + (e?.message || e));
  }
}

function openFreeKeyPresetModal(kind) {
  const presets = {
    zhipu_free: {
      id: "zhipu_free_flash",
      name: "智谱 GLM 免费版（个人免费 Key）",
      provider: "openai_compat",
      base_url: "https://open.bigmodel.cn/api/paas/v4",
      model: "glm-4-flash",
      temperature: 0.85,
      max_tokens: 4096,
      context_turns: 16,
      hint: "前往 open.bigmodel.cn 注册即可 0 元免费领 Key，glm-4-flash 免费额度充足~",
    },
    siliconflow_free: {
      id: "siliconflow_free",
      name: "硅基流动免费模型（个人免费 Key）",
      provider: "openai_compat",
      base_url: "https://api.siliconflow.cn/v1",
      model: "Qwen/Qwen2.5-7B-Instruct",
      temperature: 0.85,
      max_tokens: 4096,
      context_turns: 16,
      hint: "前往 cloud.siliconflow.cn 注册即可 0 元免费领 Key，7B/9B 系列免费可用~",
    },
    gemini_free: {
      id: "gemini_native",
      name: "Google Gemini 原生（免费层 Key）",
      provider: "gemini",
      base_url: "https://generativelanguage.googleapis.com/v1beta",
      model: "gemini-2.5-flash",
      temperature: 0.85,
      max_tokens: 6144,
      context_turns: 20,
      hint: "前往 aistudio.google.com 免费生成 Gemini API Key，粘贴到下方即可~",
    },
  };
  const pre = presets[kind];
  if (!pre) return;
  openApiProfileModal(null);
  document.getElementById("apTitle").textContent = "🎁 零元免费 Key 模板：" + pre.name;
  document.getElementById("apId").value = pre.id;
  document.getElementById("apName").value = pre.name;
  document.getElementById("apProvider").value = pre.provider;
  document.getElementById("apBaseUrl").value = pre.base_url;
  document.getElementById("apModel").value = pre.model;
  document.getElementById("apTemp").value = String(pre.temperature);
  document.getElementById("apMaxTokens").value = String(pre.max_tokens);
  document.getElementById("apCtxTurns").value = String(pre.context_turns);
  document.getElementById("apKey").placeholder = "粘贴你免费领取的 API Key 即可保存激活";
  const out = document.getElementById("apTestOut");
  if (out) out.textContent = "💡 " + pre.hint;
}

/** Shared SSE POST stream reader reused by stage chat, AI Copilot, and novel distillation. */
async function streamSsePost(url, payload, onEvent, signal = undefined, onResponse = undefined) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
    signal,
  });
  if (typeof onResponse === "function") {
    try { onResponse(res); } catch {}
  }
  if (!res.ok) {
    let errMsg = `请求失败 (${res.status})`;
    try {
      const j = await res.json();
      if (j && j.error) errMsg = j.error;
    } catch {}
    const httpErr = new Error(errMsg);
    httpErr.isServerError = true;
    throw httpErr;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buf = "";
  const emitBlock = rawEv => {
    const line = rawEv.split(/\r?\n/).find(l => l.startsWith("data:"));
    if (!line) return;
    let ev = null;
    try {
      ev = JSON.parse(line.slice(5).trim());
    } catch {
      return;
    }
    if (ev && onEvent) onEvent(ev);
  };
  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      buf += decoder.decode();
      if (buf.trim()) emitBlock(buf);
      break;
    }
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split(/\r?\n\r?\n/);
    buf = parts.pop() || "";
    for (const rawEv of parts) emitBlock(rawEv);
  }
}

function _bindApiScrollListener() {
  if (_API_SCROLL_BOUND) return;
  const vb = document.getElementById("viewBody");
  if (!vb) return;
  _API_SCROLL_BOUND = true;
  vb.addEventListener("wheel", e => {
    if (API_STREAMING && e.deltaY < 0) API_AUTO_SCROLL = false;
  }, { passive: true });
  vb.addEventListener("touchstart", () => {
    if (API_STREAMING) API_AUTO_SCROLL = false;
  }, { passive: true });
  vb.addEventListener("scroll", () => {
    if (!API_STREAMING) return;
    const dist = vb.scrollHeight - vb.scrollTop - vb.clientHeight;
    if (dist > 45) API_AUTO_SCROLL = false;
    else if (dist <= 20) API_AUTO_SCROLL = true;
  }, { passive: true });
}

function isApiMode() {
  return Boolean(DATA && DATA.api_config && DATA.api_config.engine_mode === "api");
}

function getActiveApiProfile() {
  const cfg = DATA && DATA.api_config;
  if (!cfg || !(cfg.profiles || []).length) return null;
  return cfg.profiles.find(p => p.id === cfg.active_profile) || cfg.profiles[0];
}

function getRoleApiProfile(role) {
  const active = getActiveApiProfile();
  const cfg = DATA && DATA.api_config;
  if (!cfg) return active;
  const rr = cfg.resolved_roles && cfg.resolved_roles[role];
  if (!rr) return active;
  const pid = rr.effective_profile_id || rr.profile_id || "";
  const profiles = Array.isArray(cfg.profiles) ? cfg.profiles : [];
  const matched = pid ? (profiles.find(p => p.id === pid) || null) : null;
  if (matched) {
    return {
      ...matched,
      id: rr.effective_profile_id || matched.id,
      name: rr.effective_name || matched.name,
      model: rr.effective_model || matched.model,
      has_key: rr.has_key != null ? Boolean(rr.has_key) : Boolean(matched.has_key),
      _role_resolved: rr,
    };
  }
  if (rr.effective_model || pid) {
    return {
      ...(active || {}),
      id: pid || (active && active.id) || "",
      name: rr.effective_name || (active && active.name) || "",
      model: rr.effective_model || (active && active.model) || "",
      has_key: rr.has_key != null ? Boolean(rr.has_key) : Boolean(active && active.has_key),
      _role_resolved: rr,
    };
  }
  return active;
}

async function saveAiRolesPatch(patch) {
  try {
    const cfg = (DATA && DATA.api_config) || {};
    const curRoles = cfg.ai_roles || {};
    const nextRoles = { ...curRoles };
    if (patch && typeof patch === "object") {
      for (const [role, val] of Object.entries(patch)) {
        if (!val || typeof val !== "object") continue;
        nextRoles[role] = { ...(curRoles[role] || {}), ...val };
      }
    }
    const res = await api("/api/llm/roles", { ai_roles: nextRoles });
    if (DATA) {
      if (res && res.config && typeof res.config === "object") {
        DATA.api_config = res.config;
      } else {
        DATA.api_config = DATA.api_config || {};
        DATA.api_config.ai_roles = (res && res.ai_roles) || nextRoles;
        if (res && res.resolved_roles) DATA.api_config.resolved_roles = res.resolved_roles;
      }
    }
    if (typeof renderApiSettings === "function" && typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB === "api") {
      renderApiSettings();
    }
    if (typeof renderCopilotMessages === "function") {
      renderCopilotMessages();
    }
    toast("已保存多 AI 角色分工配置");
  } catch (e) {
    toast("保存多 AI 分工失败：" + (e.message || e));
    if (typeof renderApiSettings === "function" && typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB === "api") {
      renderApiSettings();
    }
  }
}

function watchExtractorTask(taskId) {
  const tid = String(taskId || "").trim();
  if (!tid || _EXTRACTOR_WATCHERS.has(tid)) return;
  _EXTRACTOR_WATCHERS.add(tid);
  const startedAt = Date.now();
  const MAX_WAIT_MS = 45000;
  const POLL_MS = 1200;

  const finishWatch = () => {
    _EXTRACTOR_WATCHERS.delete(tid);
    if (typeof refreshState === "function") {
      Promise.resolve(refreshState()).catch(() => {});
    } else if (typeof refresh === "function") {
      Promise.resolve(refresh(true)).catch(() => {});
    }
  };

  const pollOnce = () => {
    if (Date.now() - startedAt >= MAX_WAIT_MS) {
      finishWatch();
      return;
    }
    fetch(`/api/task/status?events=0&task_id=${encodeURIComponent(tid)}`, { cache: "no-store" })
      .then(r => r.json())
      .then(st => {
        if (!st || !st.found || (st.status && st.status !== "running")) {
          finishWatch();
          return;
        }
        setTimeout(pollOnce, POLL_MS);
      })
      .catch(() => {
        if (Date.now() - startedAt >= MAX_WAIT_MS) {
          finishWatch();
        } else {
          setTimeout(pollOnce, POLL_MS);
        }
      });
  };

  setTimeout(pollOnce, POLL_MS);
}

async function retryTurnExtraction(nodeId) {
  const sess = DATA && DATA.active_session;
  if (!sess || !sess.id) return toast("当前没有激活的剧场会话");
  const nid = String(nodeId || "").trim();
  if (!nid) return toast("缺少消息节点 ID，无法补提取");
  try {
    toast("📋 正在重新启动后台场记提取…");
    const res = await api("/api/llm/extract_retry", {
      session_id: sess.id,
      node_id: nid,
    });
    if (res && res.task_id) {
      watchExtractorTask(res.task_id);
    }
    if (typeof refreshState === "function") {
      await refreshState();
    } else if (typeof refresh === "function") {
      await refresh(true);
    }
  } catch (e) {
    toast("补提取启动失败：" + (e.message || e));
  }
}

function isDeepSeekProfile(prof) {
  if (!prof) return false;
  const u = String(prof.base_url || "").toLowerCase();
  return u.includes("api.deepseek.com") || u.includes("://deepseek.com");
}

function getDeepSeekPeakStatus(now = new Date()) {
  // DeepSeek official 2026 Beijing Time (UTC+8) schedule:
  // Peak (100%): Mon-Fri 09:00-12:00 & 14:00-18:00 | Off-peak (50%): all other times + weekends/CN holidays
  const bj = new Date(now.getTime() + 8 * 3600 * 1000);
  const dow = bj.getUTCDay(); // 0=Sun .. 6=Sat
  const mins = bj.getUTCHours() * 60 + bj.getUTCMinutes();
  const isWeekday = dow >= 1 && dow <= 5;
  const inMorningPeak = isWeekday && mins >= 540 && mins < 720;   // 09:00-12:00
  const inAfternoonPeak = isWeekday && mins >= 840 && mins < 1080; // 14:00-18:00
  const isPeak = inMorningPeak || inAfternoonPeak;

  let remMins = 0;
  let nextLabel = "";
  if (inMorningPeak) {
    remMins = 720 - mins;
    nextLabel = "闲时";
  } else if (inAfternoonPeak) {
    remMins = 1080 - mins;
    nextLabel = "闲时";
  } else if (isWeekday && mins < 540) {
    remMins = 540 - mins;
    nextLabel = "峰时";
  } else if (isWeekday && mins < 840) {
    remMins = 840 - mins;
    nextLabel = "峰时";
  } else {
    // Weekday >= 18:00 or weekend -> next weekday 09:00
    let daysUntilMonOrNext = 1;
    if (dow === 5) daysUntilMonOrNext = 3;      // Fri evening -> Mon 09:00
    else if (dow === 6) daysUntilMonOrNext = 2; // Sat -> Mon 09:00
    else if (dow === 0) daysUntilMonOrNext = 1; // Sun -> Mon 09:00
    remMins = (daysUntilMonOrNext * 1440 - mins) + 540;
    nextLabel = "峰时";
  }

  const hh = Math.floor(remMins / 60);
  const mm = remMins % 60;
  const cd = hh >= 24 ? `${Math.floor(hh / 24)}天${hh % 24}h` : hh > 0 ? `${hh}h${mm}m` : `${mm}m`;
  const shortLabel = isPeak ? `🔥 峰时 ${cd}` : `🌙 5折 ${cd}`;
  const cls = isPeak ? "gold" : "green";
  const tooltip =
    (isPeak ? `当前处于峰时原价时段，距闲时半价还有 ${cd}\n` : `当前处于闲时 5 折半价时段，距峰时还有 ${cd}\n`) +
    "DeepSeek 官方峰谷计费（北京时间 UTC+8）：\n" +
    "• 峰时（原价）：周一至周五 09:00-12:00、14:00-18:00\n" +
    "• 闲时（半价 5折）：工作日其余全部时段 + 周末全天（法定节假日亦全天闲时）";
  return { isPeak, shortLabel, cls, tooltip };
}

function renderDeepSeekPeakBadge(prof) {
  if (!isDeepSeekProfile(prof)) return "";
  const st = getDeepSeekPeakStatus();
  return `<span class="tag ${st.cls} ds-peak-badge" title="${esc(st.tooltip)}">${esc(st.shortLabel)}</span>`;
}

if (!window._DS_PEAK_TIMER) {
  window._DS_PEAK_TIMER = setInterval(() => {
    const badges = document.querySelectorAll(".ds-peak-badge");
    if (!badges.length) return;
    const st = getDeepSeekPeakStatus();
    badges.forEach(el => {
      el.textContent = st.shortLabel;
      el.title = st.tooltip;
      el.classList.remove("gold", "green");
      el.classList.add(st.cls);
    });
  }, 30000);
}

function _renderInlineMd(rawText) {
  let s = esc(rawText || "");
  s = s.replace(/^&gt;\s?(.*)$/gm, "<blockquote>$1</blockquote>");
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  return s;
}

function _buildSimChatCardHtml(title, rawLines, isTerminal) {
  const sess = (typeof DATA !== "undefined" && DATA) ? DATA.active_session : null;
  const playerNames = new Set(
    [
      sess && sess.persona_name,
      sess && sess.player_profile && sess.player_profile.basic && sess.player_profile.basic.name,
      "我",
      "你",
      "主角",
    ]
      .filter(Boolean)
      .map(x => String(x).trim())
  );

  const bubbles = [];
  for (const rawLine of rawLines) {
    const line = String(rawLine || "").trim();
    if (!line) continue;
    // System notice line like [系统] xxx or —— xxx ——
    const sysMatch = line.match(/^(?:[\[【](?:系统|提示|群公告|PRTS)[\]】]\s*|——\s*)(.+?)(?:\s*——)?$/);
    if (sysMatch) {
      bubbles.push(`<div class="sim-chat-sys">${esc(sysMatch[1].trim())}</div>`);
      continue;
    }
    // Optional timestamp + speaker: message
    const msgMatch = line.match(/^(?:[\[（(](\d{1,2}:\d{2})[\]）)]\s*)?([^:：\n]{1,18})\s*[:：]\s*(.+)$/);
    if (msgMatch) {
      const ts = msgMatch[1] || "";
      const speaker = msgMatch[2].replace(/^\*+|\*+$/g, "").trim();
      const content = msgMatch[3].trim();
      const isSelf = playerNames.has(speaker);
      const initial = speaker.slice(0, 1) || "✦";
      // Stable hue per speaker
      let h = 0;
      for (let i = 0; i < speaker.length; i++) h = (h * 31 + speaker.charCodeAt(i)) % 360;
      const avBg = isSelf ? "var(--accent)" : `hsl(${h}, 52%, 44%)`;
      bubbles.push(`
        <div class="sim-msg ${isSelf ? "self" : "other"}">
          <div class="sim-av" style="background:${avBg};">${esc(initial)}</div>
          <div class="sim-bubble-col">
            <div class="sim-meta"><span>${esc(speaker)}</span>${ts ? `<span>${esc(ts)}</span>` : ""}</div>
            <div class="sim-bubble">${_renderInlineMd(content)}</div>
          </div>
        </div>
      `);
    } else {
      bubbles.push(`<div class="sim-chat-sys">${_renderInlineMd(line)}</div>`);
    }
  }
  if (!bubbles.length) return "";
  const themeCls = isTerminal ? "terminal" : "phone";
  const icon = isTerminal ? "📡" : "📱";
  const isPrts = isTerminal && /prts|罗德岛/i.test(String(title || ""));
  const statusRight = isTerminal ? (isPrts ? "PRTS · ENCRYPTED" : "ENCRYPTED") : "5G · 98%";
  const fallbackTitle = isTerminal ? (isPrts ? "PRTS 战术通讯" : "终端加密通讯") : "群聊消息";
  return `
    <div class="sim-chat-card ${themeCls}">
      <div class="sim-chat-top">
        <span class="sim-chat-title">${icon} ${esc(title || fallbackTitle)}</span>
        <span class="sim-chat-signal">${statusRight}</span>
      </div>
      <div class="sim-chat-body">${bubbles.join("")}</div>
    </div>
  `;
}

function renderRichProse(raw) {
  // XSS-safe rich prose renderer (works in BOTH API & Antigravity modes)
  // Supports simulated Phone / PRTS Terminal group chat cards with zero system_prompt change
  let src = String(raw || "");
  if (!src) return "";
  if (window.StNativeUI && typeof window.StNativeUI.applySafeRegexScripts === "function") {
    src = window.StNativeUI.applySafeRegexScripts(src);
  }

  const eraFolds = [];
  src = src
    .replace(/<(?:StartPageHere|StatusPlaceHolderImpl|StatusBar)\s*\/?>/gi, "")
    .replace(/<content\b[^>]*>([\s\S]*?)<\/content>/gi, "$1")
    .replace(
      /<(VariableInsert|VariableEdit|VariableDelete|VariableThink|UpdateVariable|era_data)\b[^>]*>([\s\S]*?)<\/\1>/gi,
      (_, tag, inner) => {
        const cleanInner = String(inner || "").trim();
        if (!cleanInner) return "";
        const idx = eraFolds.push({ tag, body: cleanInner }) - 1;
        return `\n\u0000ERAFOLD_${idx}\u0000\n`;
      }
    );

  const tokens = [];
  const placeholder = idx => `\u0000SIMCHAT_${idx}\u0000`;

  // 1. Explicit fenced blocks: [群聊: 群名] ... [/群聊] or [PRTS: 频道] ... [/PRTS] or [终端: 频道] ... [/终端]
  let text = src.replace(
    /[\[【]\s*(群聊|手机群聊|微信群|微信|PRTS|PRTS通讯|终端|终端通讯)\s*(?:[:：]\s*([^\]】\n]+))?[\]】]\s*\n([\s\S]*?)\n\s*[\[【]\/\s*(?:群聊|手机群聊|微信群|微信|PRTS|PRTS通讯|终端|终端通讯)\s*[\]】]/gi,
    (_, kind, title, inner) => {
      const isTerm = /prts|终端/i.test(kind);
      const html = _buildSimChatCardHtml((title || kind).trim(), inner.split(/\r?\n/), isTerm);
      if (!html) return _;
      const id = tokens.push(html) - 1;
      return `\n${placeholder(id)}\n`;
    }
  );

  // 2. Natural Chinese novel chat header followed by 2+ "Speaker: content" lines
  const lines = text.split(/\r?\n/);
  const rebuilt = [];
  const headRe = /^(?:\*\*|__)?[\[【]\s*(手机群聊|微信群聊|微信群|群聊|PRTS通讯|PRTS|罗德岛通讯|终端通讯|私聊)\s*[:：]\s*([^\]】\n]+?)[\]】](?:\*\*|__)?\s*$/i;
  const chatLineRe = /^(?:[\[（(]\d{1,2}:\d{2}[\]）)]\s*)?[^:：\n]{1,18}\s*[:：]\s*.+$|^(?:[\[【](?:系统|提示|群公告|PRTS)[\]】]|——)/;

  for (let i = 0; i < lines.length; i++) {
    const hm = lines[i].trim().match(headRe);
    if (hm) {
      const kind = hm[1];
      const title = hm[2].trim();
      const collected = [];
      let j = i + 1;
      while (j < lines.length) {
        const cur = lines[j].trim();
        if (!cur) break;
        if (chatLineRe.test(cur)) {
          collected.push(cur);
          j++;
        } else {
          break;
        }
      }
      if (collected.length >= 2) {
        const isTerm = /prts|罗德岛|终端/i.test(kind);
        const html = _buildSimChatCardHtml(title, collected, isTerm);
        if (html) {
          const id = tokens.push(html) - 1;
          rebuilt.push(placeholder(id));
          i = j - 1;
          continue;
        }
      }
    }
    rebuilt.push(lines[i]);
  }

  let rendered = _renderInlineMd(rebuilt.join("\n"));
  rendered = rendered.replace(/\u0000SIMCHAT_(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] || "");
  if (eraFolds.length) {
    rendered = rendered.replace(/\u0000ERAFOLD_(\d+)\u0000/g, (_, idx) => {
      const item = eraFolds[Number(idx)];
      if (!item) return "";
      return `<details class="copilot-think" style="margin:6px 0;"><summary>⚙️ 已自动折叠 ${esc(item.tag)} 变量脚本（${item.body.length} 字 · 点击查看）</summary><div>${esc(item.body)}</div></details>`;
    });
  }
  return rendered;
}

async function setEngineMode(mode) {
  if (API_STREAMING) {
    toast("请先等待当前生成完成或点击停止生成");
    return;
  }
  await api("/api/llm/mode", { mode });
  toast(mode === "api"
    ? "⚡ 已切换为 API 直连模式：聊天框已解锁完整流式输入与输出！"
    : "🌌 已切回 Antigravity 反重力模式（原版同步工作流）");
  await refresh(true);
}

async function selectApiProfile(pid) {
  await api("/api/llm/profile/select", { id: pid });
  const p = (DATA?.api_config?.profiles || []).find(x => x.id === pid);
  toast(`已切换 API 方案：${p ? p.name : pid}`);
  await refresh(true);
}

async function setApiReasoningEffort(effort) {
  await api("/api/llm/profile/effort", { reasoning_effort: effort });
  toast(effort ? `🧠 已将思考强度切换为：${effort}` : "🧠 已切回模型默认思考强度");
  await refresh(true);
}

function renderApiActionDock(dock, sess) {
  const cfg = DATA.api_config || { profiles: [] };
  const prof = getActiveApiProfile();
  const curInp = document.getElementById("apiChatInput");
  const sameSess = curInp && curInp.getAttribute("data-draft-sid") === String(sess.id || "");
  let prevDraft = sameSess
    ? (curInp.value || "")
    : (!API_STREAMING && window._agyDraft ? window._agyDraft.load(sess.id) : "");
  if (!prevDraft && API_FAILED_DRAFT) {
    prevDraft = API_FAILED_DRAFT;
    API_FAILED_DRAFT = "";
  }
  const profOpts = (cfg.profiles || [])
    .map(p => `<option value="${esc(p.id)}" ${prof && p.id === prof.id ? "selected" : ""}>⚡ ${esc(p.name)} (${esc(p.model)})</option>`)
    .join("");
  const curEffort = String((prof && prof.reasoning_effort) || "");
  const modelNameStr = String((prof && prof.model) || "");
  const isGlm53 = /^glm-5\.3/i.test(modelNameStr);
  const isDeepSeekModel = /deepseek/i.test(modelNameStr) || String((prof && prof.provider) || "").toLowerCase() === "deepseek";
  const isThinkingLikelyOn = (
    (/reasoner|r1|qwq|thinking/i.test(modelNameStr) && curEffort !== "none")
    || (isDeepSeekModel && curEffort !== "none" && curEffort !== "")
    || (isGlm53 && curEffort !== "none")
  );
  const effortChoices = isGlm53
    ? [
        ["", "🧠 思考:默认(max)"],
        ["low", "🧠 思考:low(轻度)"],
        ["high", "🧠 思考:high(增强)"],
        ["max", "🧠 思考:max(深度)"],
      ]
    : [
        ["", isDeepSeekModel ? "🧠 思考:默认(按模型)" : "🧠 思考:默认"],
        ["none", "🧠 思考:关(none · 省钱)"],
        ["low", "🧠 思考:low(快)"],
        ["medium", "🧠 思考:medium"],
        ["high", "🧠 思考:high"],
        ["max", "🧠 思考:max"],
      ];
  const effectiveEffort = isGlm53 && (curEffort === "medium" ? "high" : curEffort === "none" ? "low" : curEffort);
  const effortOpts = effortChoices
    .map(([val, lbl]) => `<option value="${val}" ${(isGlm53 ? effectiveEffort : curEffort) === val ? "selected" : ""}>${lbl}</option>`)
    .join("");
  const keyWarn = prof && !prof.has_key && !isLocalNoKeyProfile(prof)
    ? `<span class="tag" style="color:var(--gold);border-color:rgba(234,185,109,0.45);cursor:pointer;" onclick="switchTab('api')">⚠️ 填 API Key</span>`
    : (!prof ? `<span class="tag" style="color:var(--gold);cursor:pointer;" onclick="switchTab('api')">⚠️ 配置模型</span>` : "");
  let effCache = (
    API_LAST_CACHE_INFO
    && API_LAST_CACHE_INFO.session_id === sess.id
    && API_LAST_CACHE_INFO.branch === sess.active_branch
    && Number(API_LAST_CACHE_INFO.floor) === Number(sess.current_floor)
  ) ? API_LAST_CACHE_INFO : null;
  if ((!effCache || !(effCache.prompt_tokens > 0)) && sess && Array.isArray(sess.messages)) {
    for (let i = sess.messages.length - 1; i >= 0; i--) {
      const mu = sess.messages[i]?.usage;
      if (mu && Number(mu.prompt_tokens || 0) > 0) {
        const pt = Number(mu.prompt_tokens || 0);
        const ct = Number(mu.cached_tokens || 0);
        const mt = Number(mu.miss_tokens != null ? mu.miss_tokens : Math.max(0, pt - ct));
        effCache = {
          prompt_tokens: pt,
          cached_tokens: ct,
          miss_tokens: mt,
          pct: mu.hit_rate != null ? Number(mu.hit_rate) : Math.min(100, Math.round((ct / pt) * 100)),
        };
        break;
      }
    }
  }
  const cacheBadge = effCache && effCache.prompt_tokens > 0
    ? (effCache.cached_tokens > 0
        ? `<span class="tag green" style="cursor:pointer;" onclick="if(typeof openPromptInspectorModal==='function') openPromptInspectorModal()" title="点击打开上下文与缓存透视镜｜最近一轮输入 ${effCache.prompt_tokens}t：缓存命中 ${effCache.cached_tokens}t，未命中 ${effCache.miss_tokens}t">⚡ 缓存 ${effCache.pct}%</span>`
        : `<span class="tag" style="color:var(--text-muted);cursor:pointer;" onclick="if(typeof openPromptInspectorModal==='function') openPromptInspectorModal()" title="点击打开上下文与缓存透视镜｜本轮冷启动，已写入前缀缓存 ${effCache.prompt_tokens} tokens">🧊 冷启动</span>`)
    : "";

  const lenShortMap = { short: "紧凑", standard: "标准", long: "长篇" };
  const activeEffVal = isGlm53 ? effectiveEffort : curEffort;
  const tuneParts = [];
  if (API_LENGTH_MODE && lenShortMap[API_LENGTH_MODE]) tuneParts.push(lenShortMap[API_LENGTH_MODE]);
  if (activeEffVal) tuneParts.push(activeEffVal);
  const tuneBtnLabel = tuneParts.length ? `🎛 ${tuneParts.join("·")}` : "🎛 调参";
  const tuneBtnActive = tuneParts.length > 0;
  const lenPills = [
    ["", "跟随预设"],
    ["short", "紧凑"],
    ["standard", "标准"],
    ["long", "长篇"],
  ].map(([v, l]) => `<button type="button" class="api-tune-pill${API_LENGTH_MODE === v ? " active" : ""}" onclick="setApiLengthMode('${v}')">${l}</button>`).join("");

  const rescuedHtml = API_RESCUED_DRAFT && API_RESCUED_DRAFT.text ? `
    <div class="rescue-draft-box">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <strong>🛟 上一轮中断，已自动抢救 ${API_RESCUED_DRAFT.text.length} 字正文${API_RESCUED_DRAFT.file ? `（已落盘 ${esc(API_RESCUED_DRAFT.file)}）` : ""}</strong>
        <span style="display:inline-flex;gap:6px;">
          <button type="button" class="btn sm primary" onclick="copyRescuedDraft()">📋 复制正文</button>
          <button type="button" class="btn sm" onclick="dismissRescuedDraft()">✕ 关闭</button>
        </span>
      </div>
      <div class="rescue-draft-pre">${esc(API_RESCUED_DRAFT.text)}</div>
    </div>
  ` : "";

  const qrBarHtml = window.StNativeUI && typeof window.StNativeUI.renderQuickRepliesBarHtml === "function"
    ? window.StNativeUI.renderQuickRepliesBarHtml(API_STREAMING)
    : "";
  const guidedBarHtml = window.StNativeUI && typeof window.StNativeUI.renderGuidedBarHtml === "function"
    ? window.StNativeUI.renderGuidedBarHtml(API_STREAMING)
    : "";
  const guidedActive = window.StNativeUI && typeof window.StNativeUI.hasGuidedText === "function" && window.StNativeUI.hasGuidedText();

  const errBannerHtml = API_ERROR_BANNER ? `
    <div class="api-diag-banner" role="alert">
      <div class="api-diag-main">
        <strong>⚠️ ${esc(API_ERROR_BANNER.title)}</strong>
        <div class="api-diag-desc">${esc(API_ERROR_BANNER.summary)}</div>
        ${API_ERROR_BANNER.raw && API_ERROR_BANNER.raw !== API_ERROR_BANNER.summary ? `<div class="api-diag-raw">${esc(API_ERROR_BANNER.raw.slice(0, 180))}</div>` : ""}
      </div>
      <div class="api-diag-actions">
        ${API_ERROR_BANNER.actionType === "config"
          ? `<button type="button" class="btn sm primary" onclick="dismissApiErrorBanner();switchTab('api')">🔌 去修改配置</button>`
          : ""}
        <button type="button" class="btn sm${API_ERROR_BANNER.actionType === "retry" ? " primary" : ""}" onclick="retryLastFailedApiTurn()">🔄 安全重试</button>
        <button type="button" class="btn sm" onclick="dismissApiErrorBanner()" aria-label="关闭">✕</button>
      </div>
    </div>
  ` : "";

  let showFirstReplyTip = false;
  try {
    showFirstReplyTip = !API_STREAMING
      && !API_ERROR_BANNER
      && Number(sess.current_floor || 0) >= 2
      && !localStorage.getItem(FIRST_REPLY_TIP_KEY);
  } catch {}
  const firstReplyTipHtml = showFirstReplyTip ? `
    <div class="first-reply-tip">
      <span>💡 <strong>新手小贴士：</strong>直接点上方选项或自由输入推进 · 不满意可点楼层 <strong>🎲 重摇</strong> · 右上角顶栏可一键切换 <strong>🎮 Galgame</strong> 视觉小说模式！</span>
      <button type="button" class="btn sm" onclick="dismissFirstReplyTip()" aria-label="知道了">知道了</button>
    </div>
  ` : "";

  dock.innerHTML = `
    <div class="api-composer">
      ${errBannerHtml}
      ${firstReplyTipHtml}
      ${rescuedHtml}
      ${qrBarHtml}
      ${guidedBarHtml}
      <div class="api-composer-box">
        <button type="button" class="btn sm dock-collapse-btn" data-dock-toggle="1" title="收起 / 展开快捷胶囊、模型与工具栏" onclick="window.LayoutUI && window.LayoutUI.toggleDock()">▾</button>
        <textarea id="apiChatInput" data-draft-sid="${esc(sess.id || "")}" rows="2" ${API_STREAMING ? "disabled" : ""} placeholder="输入你的台词、动作或剧情推进（Enter 直接发送，Shift+Enter 换行）..." oninput="if(window._agyDraft)window._agyDraft.save(this.getAttribute('data-draft-sid'),this.value)" onkeydown="handleApiInputKey(event)">${esc(prevDraft)}</textarea>
        ${API_STREAMING
          ? `<button class="btn danger" style="height:44px;padding:0 16px;flex-shrink:0;" onclick="stopApiStream()">⏹ 停止生成</button>`
          : `<button class="btn primary" style="height:44px;padding:0 18px;flex-shrink:0;" onclick="sendApiMessage()">🚀 发送</button>`}
      </div>
      <div class="api-composer-bar api-composer-bar-compact">
        <div class="api-bar-left">
          ${keyWarn}
          ${cacheBadge}
          ${renderDeepSeekPeakBadge(prof)}
          ${sess.dice_enabled ? `<span class="tag accent" title="已开启后台自动掷骰检定">🎲 掷骰:开</span>` : ""}
        </div>
        <div class="api-bar-right">
          <button class="btn sm${guidedActive ? " primary" : ""}" ${API_STREAMING ? "disabled" : ""} title="本轮临时导演指令（用完即焚 · 仅注入尾部动态区，不污染前缀缓存）" onclick="if(window.StNativeUI) window.StNativeUI.toggleGuidedBar()">🎯 临时指令</button>
          <button class="btn sm" ${API_STREAMING ? "disabled" : ""} title="打开轻量上下文与缓存透视镜（只读查看各区块 Token 与触发词条）" onclick="if(typeof openPromptInspectorModal==='function') openPromptInspectorModal()">🔍 透视</button>
          <button class="btn sm" ${API_STREAMING ? "disabled" : ""} title="一键收尾当前闲聊并推动时间/场景向前演进" onclick="sendApiAdvanceScene()">⏩ 推进</button>
          <div class="api-tune-wrap">
            <button type="button" id="apiTuneBtn" class="btn sm${tuneBtnActive ? " primary" : ""}" title="快速调整本轮正文篇幅与模型思考深度" onclick="toggleApiTunePopover(event)">${esc(tuneBtnLabel)}</button>
            <div id="apiTunePopover" class="api-tune-popover${API_TUNE_OPEN ? " open" : ""}" onclick="event.stopPropagation()">
              <div class="api-tune-row">
                <span class="api-tune-lbl">📏 单轮篇幅</span>
                <div class="api-tune-pills">${lenPills}</div>
              </div>
              <div class="api-tune-row">
                <span class="api-tune-lbl">🧠 思考深度</span>
                <select style="width:100%;padding:4px 7px;font-size:12px;" onchange="setApiReasoningEffort(this.value)">${effortOpts}</select>
              </div>
              ${(isDeepSeekModel || isThinkingLikelyOn) ? `<div class="api-tune-tip" style="color:var(--gold);">💡 提示：思考模式按输出 Token 计费，日常对话选 <b>关(none)</b> 更省钱更快${/reasoner/i.test(modelNameStr) ? "（deepseek-reasoner 可切 deepseek-chat 或选关）" : ""}</div>` : ""}
              <div class="api-tune-tip">✨ 仅微调本轮参数，绝不破坏前缀缓存</div>
            </div>
          </div>
          <select class="api-model-sel" title="切换当前对话使用的 API 模型" onchange="selectApiProfile(this.value)">${profOpts}</select>
          <button class="btn sm" title="打开 API 模型、辅助模型与费率设置" onclick="switchTab('api')">🔌 设置</button>
        </div>
      </div>
    </div>
  `;
}

function handleApiInputKey(e) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendApiMessage();
  }
}

function renderStreamingBubblesHtml(sess) {
  if (!API_STREAM_STATE) return "";
  const st = API_STREAM_STATE;
  const userCard = !st.asSwipe ? `
    <article class="msg-card user">
      <div class="msg-head">
        <div class="msg-speaker">
          <div class="avatar">👤</div>
          <span>${esc(sess.persona_name || "旅人")}</span>
          <span class="tag">发送中</span>
        </div>
      </div>
      <div class="msg-body">${esc(st.userText)}</div>
    </article>
  ` : "";

  const avatarHtml = sess.character_avatar
    ? `<img class="avatar" src="${esc(sess.character_avatar)}" />`
    : `<div class="avatar">✦</div>`;
  const engTag = st.engine === "agy_cli"
    ? `<span class="tag accent">🌌 ${esc(st.model || "Antigravity")} 生成中</span>`
    : `<span class="tag green">⚡ ${esc(st.model || "API")} 生成中</span>`;
  const chk = st.diceCheck;
  const checkBadge = chk
    ? `<span class="tag ${esc(chk.color || "gold")}">🎲 ${esc(chk.emoji || "")}${esc(chk.label)} (${chk.total}/${chk.difficulty} · ${esc(chk.stat_name)})</span>`
    : "";
  const dirHtml = _renderDirectorStatusHtml(st.directorStatus);
  const dirWrapHtml = `<div id="apiDirectorStatus" style="display:${dirHtml ? "block" : "none"};margin-bottom:6px;">${dirHtml}</div>`;
  const hasThink = Boolean(st.thinking);
  const thinkHtml = `
    <details id="apiThinkDetails" style="display:${hasThink ? "block" : "none"};margin-bottom:8px;padding:6px 10px;border-radius:8px;background:rgba(155,135,245,0.08);border:1px dashed var(--border);font-size:12px;color:var(--text-muted);">
      <summary id="apiThinkSummary" style="cursor:pointer;color:var(--accent);">🧠 深度思考${st.text ? "已完成" : "中…"}（${(st.thinking || "").length} 字，点击展开查看）</summary>
      <div id="apiThinkText" style="margin-top:6px;white-space:pre-wrap;line-height:1.55;max-height:180px;overflow-y:auto;">${esc(st.thinking || "")}</div>
    </details>
  `;
  const proseHtml = st.text
    ? `${renderRichProse(st.text)}${st.syncingMeta ? "" : '<span class="stream-cursor"></span>'}`
    : `<span style="color:var(--text-muted);">${hasThink ? "思考完成后即将输出正文……" : "正在连接模型并构思剧情……"}</span><span class="stream-cursor"></span>`;
  const liveChoicesHtml = _renderLiveStreamChoicesHtml(st);

  return `
    ${userCard}
    <article class="msg-card assistant streaming" id="apiStreamingCard">
      <div class="msg-head">
        <div class="msg-speaker">
          ${avatarHtml}
          <span>${esc(sess.character_name)}</span>
          ${engTag}
          ${checkBadge}
        </div>
      </div>
      <div class="msg-body" id="apiStreamingBody">
        ${dirWrapHtml}
        ${thinkHtml}
        <div id="apiProseText">${proseHtml}</div>
      </div>
      <div id="apiStreamingChoices">${liveChoicesHtml}</div>
    </article>
  `;
}

function _renderDirectorStatusHtml(ds) {
  if (!ds || !ds.status) return "";
  if (ds.status === "planning") {
    return `<span class="tag accent" style="font-size:11.5px;">🎬 导演构思节拍中…</span>`;
  }
  if (ds.status === "done") {
    const charsTxt = ds.outline_chars ? `（${Number(ds.outline_chars)} 字）` : "";
    return `<span class="tag green" style="font-size:11.5px;">🎬 导演已规划节拍${charsTxt}</span>`;
  }
  if (ds.status === "skipped") {
    const tip = ds.reason ? ` title="${esc(ds.reason)}"` : "";
    return `<span class="tag" style="font-size:11.5px;color:var(--text-muted);"${tip}>🎬 导演已跳过（直出正文）</span>`;
  }
  return "";
}

function _renderLiveStreamChoicesHtml(st) {
  if (!st) return "";
  const doneList = Array.isArray(st.choices) ? st.choices : [];
  const partial = String(st.partialChoice || "").trim();
  if (doneList.length || partial) {
    const doneHtml = doneList
      .map(ch => `<button class="choice-chip" disabled style="opacity:0.9;">⚡ ${esc(String(ch).replace(/\*\*|__/g, "").trim())}</button>`)
      .join("");
    const partHtml = partial
      ? `<button class="choice-chip" disabled style="opacity:0.78;">⚡ ${esc(partial.replace(/\*\*|__/g, "").trim())}<span class="stream-cursor"></span></button>`
      : "";
    const headTxt = st.choicesComplete
      ? "⚡ 行动选项（状态同步收尾中…）"
      : "⚡ 行动选项（正在流式生成…）";
    return `
      <div class="msg-choices">
        <div class="msg-choices-head">${headTxt}</div>
        <div class="choice-row">${doneHtml}${partHtml}</div>
      </div>
    `;
  }
  if (st.syncingMeta) {
    return `<div class="msg-choices"><div class="msg-choices-head" style="color:var(--text-muted);">✨ 正文已就绪，正在弹出行动选项…</div></div>`;
  }
  return "";
}

function _flushStreamingBubbleDom() {
  const st = API_STREAM_STATE;
  if (!st || _API_DIRTY_KINDS.size === 0) return;
  const kinds = Array.from(_API_DIRTY_KINDS);
  _API_DIRTY_KINDS.clear();

  if (kinds.includes("thinking")) {
    const det = document.getElementById("apiThinkDetails");
    const sum = document.getElementById("apiThinkSummary");
    const txt = document.getElementById("apiThinkText");
    if (det && det.style.display === "none") det.style.display = "block";
    if (sum) sum.textContent = `🧠 深度思考中…（${st.thinking.length} 字，点击展开查看）`;
    if (txt) txt.textContent = st.thinking;
  }

  if (kinds.includes("delta")) {
    const proseEl = document.getElementById("apiProseText");
    if (proseEl) {
      proseEl.innerHTML = `${renderRichProse(st.text)}<span class="stream-cursor"></span>`;
    }
    if (st.thinking && !st.thinkAutoClosed) {
      st.thinkAutoClosed = true;
      const sum = document.getElementById("apiThinkSummary");
      if (sum) sum.textContent = `🧠 深度思考已完成（${st.thinking.length} 字，点击展开查看）`;
    }
    if (API_AUTO_SCROLL) {
      const viewBody = document.getElementById("viewBody");
      if (viewBody) viewBody.scrollTop = viewBody.scrollHeight;
    }
  }
}

function _updateStreamingBubbleDom(kind = "delta") {
  const st = API_STREAM_STATE;
  if (!st) return;

  if (kind === "director") {
    const dirEl = document.getElementById("apiDirectorStatus");
    if (dirEl) {
      const html = _renderDirectorStatusHtml(st.directorStatus);
      dirEl.innerHTML = html;
      dirEl.style.display = html ? "block" : "none";
    }
    return;
  }

  if (kind === "meta" || kind === "choices" || kind === "flush") {
    if (_API_RAF_ID !== null) {
      cancelAnimationFrame(_API_RAF_ID);
      _API_RAF_ID = null;
    }
    _flushStreamingBubbleDom();
    if (kind === "meta" || kind === "choices") {
      const proseEl = document.getElementById("apiProseText");
      if (proseEl && st.text) proseEl.innerHTML = renderRichProse(st.text);
      const chEl = document.getElementById("apiStreamingChoices");
      if (chEl) chEl.innerHTML = _renderLiveStreamChoicesHtml(st);
      if (API_AUTO_SCROLL) {
        const viewBody = document.getElementById("viewBody");
        if (viewBody) viewBody.scrollTop = viewBody.scrollHeight;
      }
    }
    return;
  }

  _API_DIRTY_KINDS.add(kind);
  if (_API_RAF_ID === null) {
    _API_RAF_ID = requestAnimationFrame(() => {
      _API_RAF_ID = null;
      _flushStreamingBubbleDom();
    });
  }
}

async function sendApiChoice(idx) {
  const ch = (DATA?.active_session?.latest_choices || [])[idx];
  if (!ch) return;
  await sendApiMessage(ch, false);
}

async function regenerateLastSwipeApi() {
  if (API_STREAMING) return;
  await sendApiMessage("", true);
}

async function sendApiAdvanceScene() {
  if (API_STREAMING) return;
  await sendApiMessage("顺势收尾当前这段对话，推进剧情并切入下一个实质事件或场景。", false);
}

function stopApiStream() {
  API_USER_STOPPED = true;
  const sid = API_ACTIVE_SESSION_ID || (DATA?.active_session?.id || "");
  const tid = API_ACTIVE_TASK_ID || "";
  if (sid || tid) {
    try {
      fetch("/api/chat/cancel", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sid, task_id: tid }),
        keepalive: true,
      }).catch(() => {});
    } catch {}
  }
  if (API_ABORT_CTRL) {
    API_ABORT_CTRL.abort();
    API_ABORT_CTRL = null;
  }
}

async function sendApiMessage(overrideText = null, asSwipe = false) {
  if (API_STREAMING) return;
  const sess = DATA?.active_session;
  if (!sess) return toast("请先在「角色卡库」或「剧本库」开启一局剧场");

  const inp = document.getElementById("apiChatInput");
  const text = overrideText !== null ? String(overrideText).trim() : (inp ? inp.value.trim() : "");
  if (!asSwipe && !text) return toast("请输入要发送的内容");

  const useAgyDirect = !isApiMode() && typeof isAgyDirectActive === "function" && isAgyDirectActive();
  const agyInfo = useAgyDirect ? (DATA?.agy_cli || {}) : null;
  const prof = useAgyDirect ? null : getActiveApiProfile();
  const keyMissing = !useAgyDirect && (!prof || !prof.model || (!prof.has_key && !isLocalNoKeyProfile(prof)));
  if (keyMissing) {
    if (!asSwipe && text) {
      API_FAILED_DRAFT = text;
      if (window._agyDraft) window._agyDraft.save(String(sess.id || ""), text);
    }
    toast("⚡ 还没配置 AI 密钥哦（已保留输入草稿），10 秒快配即可开玩！");
    if (typeof startOnboardingTour === "function") {
      startOnboardingTour({ force: true, mode: "wizard", step: 0 });
    } else {
      switchTab("api");
    }
    return;
  }
  API_ERROR_BANNER = null;

  const sendingSid = String(sess.id || "");
  const floorBeforeSend = Number(sess.current_floor || 0);
  const fromInput = (overrideText === null);
  let turnDone = false;
  let serverErrorThrown = false;
  if (fromInput && !asSwipe && text && window._agyDraft) {
    window._agyDraft.save(sendingSid, text);
  }
  if (inp && fromInput) inp.value = "";
  const guidedInstruction = (window.StNativeUI && typeof window.StNativeUI.consumeGuidedText === "function")
    ? window.StNativeUI.consumeGuidedText()
    : "";
  _bindApiScrollListener();
  API_AUTO_SCROLL = true;
  API_STREAMING = true;
  API_USER_STOPPED = false;
  API_ACTIVE_SESSION_ID = sendingSid;
  API_ACTIVE_TASK_ID = "";
  API_ABORT_CTRL = new AbortController();
  API_STREAM_STATE = {
    userText: text,
    text: "",
    thinking: "",
    thinkAutoClosed: false,
    syncingMeta: false,
    choices: [],
    partialChoice: "",
    choicesComplete: false,
    diceCheck: null,
    directorStatus: null,
    model: useAgyDirect ? (agyInfo.model || "Antigravity") : prof.model,
    engine: useAgyDirect ? "agy_cli" : "api",
    asSwipe: Boolean(asSwipe),
  };

  renderStage();
  renderActionDock();
  const vb = document.getElementById("viewBody");
  if (vb) vb.scrollTop = vb.scrollHeight;

  const streamEndpoint = useAgyDirect ? "/api/agy_cli/chat_stream" : "/api/llm/chat_stream";
  const streamBody = useAgyDirect
    ? {
        message: text,
        as_swipe: Boolean(asSwipe),
        model: agyInfo.model || "",
        effort: agyInfo.effort || "",
        length_mode: API_LENGTH_MODE || "",
        guided_instruction: guidedInstruction,
      }
    : {
        message: text,
        as_swipe: Boolean(asSwipe),
        profile_id: prof.id,
        length_mode: API_LENGTH_MODE || "",
        guided_instruction: guidedInstruction,
      };

  try {
    await streamSsePost(
      streamEndpoint,
      streamBody,
      ev => {
        if (ev.type === "dice") {
          API_STREAM_STATE.diceCheck = ev.check;
          renderStage();
        } else if (ev.type === "director_status") {
          API_STREAM_STATE.directorStatus = {
            status: String(ev.status || ""),
            outline_chars: ev.outline_chars != null ? Number(ev.outline_chars) : 0,
            reason: String(ev.reason || ""),
          };
          _updateStreamingBubbleDom("director");
        } else if (ev.type === "thinking") {
          API_STREAM_STATE.thinking += ev.text || "";
          _updateStreamingBubbleDom("thinking");
        } else if (ev.type === "delta") {
          API_STREAM_STATE.text += ev.text || "";
          _updateStreamingBubbleDom("delta");
        } else if (ev.type === "meta_syncing") {
          API_STREAM_STATE.syncingMeta = true;
          _updateStreamingBubbleDom("meta");
        } else if (ev.type === "choices") {
          API_STREAM_STATE.syncingMeta = true;
          API_STREAM_STATE.choices = Array.isArray(ev.choices) ? ev.choices : [];
          API_STREAM_STATE.partialChoice = String(ev.partial || "");
          API_STREAM_STATE.choicesComplete = Boolean(ev.complete);
          _updateStreamingBubbleDom("choices");
        } else if (ev.type === "error") {
          if (ev.draft_text) {
            API_RESCUED_DRAFT = {
              text: String(ev.draft_text),
              file: String(ev.draft_file || ""),
              error: String(ev.error || ""),
            };
          }
          serverErrorThrown = true;
          const sseErr = new Error(ev.error || "API 生成出错");
          sseErr.isServerError = true;
          throw sseErr;
        } else if (ev.type === "done") {
          turnDone = true;
          window._agyBgGenPending = null;
          if (fromInput && window._agyDraft) window._agyDraft.clear(sendingSid);
          API_RESCUED_DRAFT = null;
          _updateStreamingBubbleDom("flush");
          const u = ev.usage || {};
          const pt = Number(u.prompt_tokens || 0);
          const ct = Number(u.cached_tokens || 0);
          const mt = Number(u.miss_tokens != null ? u.miss_tokens : Math.max(0, pt - ct));
          if (pt > 0) {
            const resObj = ev.result || {};
            API_LAST_CACHE_INFO = {
              session_id: sess.id,
              branch: resObj.branch || sess.active_branch,
              floor: resObj.floor != null ? Number(resObj.floor) : Number(sess.current_floor),
              prompt_tokens: pt,
              cached_tokens: ct,
              miss_tokens: mt,
              pct: Math.min(100, Math.round((ct / pt) * 100)),
            };
          } else {
            API_LAST_CACHE_INFO = null;
          }
          if (ev.extracting && ev.extractor_task_id) {
            watchExtractorTask(ev.extractor_task_id);
          }
        }
      },
      API_ABORT_CTRL.signal,
      res => {
        try {
          const tid = res && res.headers && res.headers.get("X-Task-Id");
          if (tid) API_ACTIVE_TASK_ID = String(tid).trim();
        } catch {}
      }
    );
    if (turnDone && fromInput && window._agyDraft) {
      window._agyDraft.clear(sendingSid);
    } else if (!turnDone && !API_USER_STOPPED) {
      // Stream ended prematurely (e.g. mobile backgrounded) without explicit user stop:
      // keep draft safe and let foreground/background sync poll check if server committed or is still generating.
      window._agyBgGenPending = {
        sessionId: sendingSid,
        floorBefore: floorBeforeSend,
        draft: fromInput && !asSwipe ? text : "",
        asSwipe: Boolean(asSwipe),
        since: Date.now(),
      };
      if (fromInput && !asSwipe && text && window._agyDraft) window._agyDraft.save(sendingSid, text);
      toast("📡 连接已中断，后台仍在继续生成，切回前台将自动同步");
    }
  } catch (err) {
    const gotAnyBody = Boolean(API_STREAM_STATE && String(API_STREAM_STATE.text || "").trim());
    const isExplicitStop = Boolean(API_USER_STOPPED);
    const isServerErr = Boolean(serverErrorThrown || (err && err.isServerError));
    if (isExplicitStop) {
      window._agyBgGenPending = null;
      if (!gotAnyBody && !asSwipe && text) {
        API_FAILED_DRAFT = text;
        if (fromInput && window._agyDraft) window._agyDraft.save(sendingSid, text);
        toast("已停止生成，刚才的输入已放回输入框");
      } else {
        if (fromInput && window._agyDraft) window._agyDraft.clear(sendingSid);
        toast("已停止生成");
      }
    } else if (!isServerErr) {
      // Network drop / tab backgrounded / screen locked -> do NOT discard draft or treat as fatal failure
      window._agyBgGenPending = {
        sessionId: sendingSid,
        floorBefore: floorBeforeSend,
        draft: fromInput && !asSwipe ? text : "",
        asSwipe: Boolean(asSwipe),
        since: Date.now(),
      };
      if (fromInput && !asSwipe && text && window._agyDraft) {
        window._agyDraft.save(sendingSid, text);
      }
      toast("📡 连接因切后台/网络波动中断，后台将继续生成并自动同步");
    } else {
      window._agyBgGenPending = null;
      if (!asSwipe && text) {
        API_FAILED_DRAFT = text;
        if (fromInput && window._agyDraft) window._agyDraft.save(sendingSid, text);
      }
      const errText = String(err?.message || err || "");
      const diag = diagnoseApiError(errText);
      API_ERROR_BANNER = {
        ...diag,
        raw: errText,
        retryText: text,
        retryAsSwipe: Boolean(asSwipe),
      };
      const activeProfNow = getActiveApiProfile();
      if (activeProfNow && activeProfNow.is_trial && /(额度|用完|429|限流|暂停|维护|体积|KB)/i.test(errText)) {
        toast("🎁 公益试玩提示：" + errText + "（可去「🔌 API 接入」30 秒领自己的免费 Key）");
      } else {
        toast(`⚠️ ${diag.title}：${diag.summary}`);
      }
    }
  } finally {
    if (_API_RAF_ID !== null) {
      cancelAnimationFrame(_API_RAF_ID);
      _API_RAF_ID = null;
    }
    _API_DIRTY_KINDS.clear();
    API_STREAMING = false;
    API_USER_STOPPED = false;
    API_ACTIVE_SESSION_ID = "";
    API_ACTIVE_TASK_ID = "";
    API_ABORT_CTRL = null;
    API_STREAM_STATE = null;
    if (window._agyBgGenPending && typeof window.syncAfterForegroundReturn === "function") {
      await window.syncAfterForegroundReturn({ fromDisconnect: true });
    } else {
      await refresh(true);
    }
  }
}

/* ---- API Config Page ---- */
function renderApiSettings() {
  const body = document.getElementById("viewBody");
  const cfg = DATA.api_config || { engine_mode: "antigravity", active_profile: "", profiles: [] };
  const mode = cfg.engine_mode || "antigravity";
  const profiles = cfg.profiles || [];
  const provLabels = {
    openai_compat: "OpenAI 兼容（DeepSeek / 中转 / Ollama / OpenRouter）",
    koboldcpp: "KoboldCpp (本地 :5001)",
    gemini: "Google Gemini 原生 REST",
    anthropic: "Claude / Anthropic 原生",
  };

  body.innerHTML = `
    <div style="display:flex;flex-direction:column;gap:16px;max-width:980px;">
      <div class="panel-box" style="border-color:${mode === "api" ? "rgba(90,210,157,0.48)" : "rgba(155,135,245,0.45)"};">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;">
          <div>
            <div style="font-size:15px;font-weight:700;margin-bottom:4px;">
              ${mode === "api" ? "⚡ 当前运行模式：API 直连满血前端" : "🌌 当前运行模式：Antigravity 反重力协同（默认）"}
            </div>
            <div style="font-size:12.5px;color:var(--text-muted);line-height:1.6;">
              ${mode === "api"
                ? "剧场大厅已解锁满血多行聊天框、SSE 逐字流式长文输出、点击选项直发与一键重生成 Swipe，并自动联动世界书/状态栏/角色图鉴；反重力端原有工作流完全不受影响。"
                : "当前使用 Antigravity 对话框驱动剧情、网页端作为实时状态控制台。随时可一键切至「⚡ API 直连」，让网页端变身独立满血酒馆！"}
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-shrink:0;">
            <button class="btn ${mode === "antigravity" ? "primary" : ""}" onclick="setEngineMode('antigravity')">🌌 反重力模式</button>
            <button class="btn ${mode === "api" ? "primary" : ""}" onclick="setEngineMode('api')">⚡ API 直连模式</button>
          </div>
        </div>
      </div>

      ${(() => {
        const trialProf = profiles.find(p => p.is_trial || p.id === "agy_free_trial");
        const hasBuiltInTrial = Boolean(cfg.trial_proxy_configured || (trialProf && trialProf.base_url));
        const trialAct = Boolean(trialProf && trialProf.id === cfg.active_profile);
        return `
          <div class="panel-box" style="border-color:var(--badge-green-bd);background:var(--bg-card);">
            <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:12px;">
              <div style="flex:1 1 320px;min-width:0;">
                <div style="font-size:14.5px;font-weight:700;margin-bottom:4px;color:var(--text-strong);">
                  🎁 零元免费开玩 · 30 秒领免费 API Key
                </div>
                <div style="font-size:12px;color:var(--text-muted);line-height:1.6;">
                  ${hasBuiltInTrial
                    ? "已就绪免填 Key 的公益限流试玩通道；如需长局无限畅玩或蒸馏小说，推荐下方一键填好官方免费模型模板，粘贴个人免费 Key 即可永久畅玩。"
                    : "不想花钱也能立刻体验满血 API 模式！下方均为官方提供免费额度的正规渠道，点一下自动填好接口与免费模型名，去官网免费领个 Key 粘进去就能直接开聊~"}
                </div>
              </div>
              ${hasBuiltInTrial ? `
                <div style="display:flex;gap:8px;align-items:center;flex-shrink:0;">
                  <button class="btn ${trialAct ? "" : "primary"}" type="button" onclick="activateCommunityTrialProfile()">
                    ${trialAct ? "✅ 公益免费试玩运行中" : "🚀 一键开启公益免费试玩"}
                  </button>
                </div>
              ` : ""}
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);">
              <button class="btn sm" type="button" onclick="openFreeKeyPresetModal('zhipu_free')">⚡ 智谱免费版 (glm-4-flash)</button>
              <button class="btn sm" type="button" onclick="openFreeKeyPresetModal('siliconflow_free')">⚡ 硅基流动免费模型 (Qwen2.5-7B)</button>
              <button class="btn sm" type="button" onclick="openFreeKeyPresetModal('gemini_free')">⚡ Google Gemini 免费层</button>
              <span style="font-size:11.5px;color:var(--text-muted);margin-left:auto;">
                官方领 Key：<a href="https://open.bigmodel.cn/" target="_blank" rel="noopener noreferrer" style="color:var(--accent);">智谱</a> ·
                <a href="https://cloud.siliconflow.cn/" target="_blank" rel="noopener noreferrer" style="color:var(--accent);">硅基流动</a> ·
                <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener noreferrer" style="color:var(--accent);">AI Studio</a>
              </span>
            </div>
            ${!hasBuiltInTrial ? `
              <details style="margin-top:8px;font-size:12px;color:var(--text-muted);">
                <summary style="cursor:pointer;user-select:none;color:var(--text-body);">🔗 已有社区 / 自建 Cloudflare 公益代理地址？点此免 Key 一键接入</summary>
                <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-top:8px;">
                  <input id="trialProxyUrlInput" type="text" placeholder="粘贴公益代理地址，例如 https://xxx.workers.dev/v1" style="flex:1 1 240px;min-width:200px;padding:6px 10px;font-size:12px;" />
                  <button class="btn sm primary" type="button" onclick="activateCommunityTrialProfile(document.getElementById('trialProxyUrlInput')?.value)">🔗 免 Key 接入</button>
                </div>
                <div style="font-size:11px;color:var(--text-dim);margin-top:4px;">自建免费公益代理脚本与 3 分钟部署教程位于 <code>tools/cf_trial_proxy/</code></div>
              </details>
            ` : ""}
          </div>
        `;
      })()}

      <div class="panel-box" style="border-color:rgba(234,185,109,0.42);">
        <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;">
          <div>
            <div style="font-size:14px;font-weight:700;margin-bottom:3px;">💰 辅助任务独立模型（摘要归档 / 兜底选项省流分流）</div>
            <div style="font-size:12px;color:var(--text-muted);line-height:1.55;">
              主力模型专心写正文；长局溢出摘要与兜底选项可交给免费/低价模型（如免费 GLM-4-9B / Flash）执行，长局更省钱！
            </div>
          </div>
          <select style="min-width:240px;max-width:320px;padding:6px 10px;font-size:12.5px;" onchange="selectAuxApiProfile(this.value)">
            <option value="" ${!cfg.aux_profile ? "selected" : ""}>🔗 跟随当前主力模型（默认）</option>
            ${profiles.map(p => `<option value="${esc(p.id)}" ${cfg.aux_profile === p.id ? "selected" : ""}>${esc(p.name)} (${esc(p.model)})</option>`).join("")}
          </select>
        </div>
      </div>

      ${(() => {
        const aiRoles = cfg.ai_roles || {};
        const resolved = cfg.resolved_roles || {};
        const dirRole = aiRoles.director || { enabled: false, mode: "custom", profile_id: "" };
        const extRole = aiRoles.extractor || { enabled: true, mode: "follow_writer", profile_id: "" };
        const copRole = aiRoles.copilot || { enabled: true, mode: "follow_writer", profile_id: "" };
        const activeProf = getActiveApiProfile();
        const writerRes = resolved.writer || null;
        const writerSummary = writerRes && writerRes.effective_model
          ? `${writerRes.effective_name || "当前激活方案"} (${writerRes.effective_model})`
          : (activeProf ? `${activeProf.name} (${activeProf.model})` : "未配置主力模型");
        const roleSelectVal = rc => {
          const pid = rc && rc.mode !== "follow_writer" ? String(rc.profile_id || "") : "";
          return profiles.some(p => p.id === pid) ? pid : "";
        };
        const renderRoleOptions = selId => `
          <option value="" ${!selId ? "selected" : ""}>🔗 跟随写手</option>
          ${profiles.map(p => `<option value="${esc(p.id)}" ${selId === p.id ? "selected" : ""}>${esc(p.name)} (${esc(p.model)})</option>`).join("")}
        `;
        return `
          <details class="panel-box multi-ai-panel" ${MULTI_AI_PANEL_OPEN ? "open" : ""} ontoggle="MULTI_AI_PANEL_OPEN=this.open" style="border-color:rgba(155,135,245,0.38);">
            <summary style="cursor:pointer;font-size:14px;font-weight:700;user-select:none;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;">
              <span>⚙️ 进阶多 AI 分工（可选）</span>
              <span style="font-size:11.5px;font-weight:400;color:var(--text-muted);">开箱仅需 1 个主力 Key · 进阶可独立指派导演 / 场记 / 管家模型</span>
            </summary>
            <div style="display:flex;flex-direction:column;gap:10px;margin-top:12px;padding-top:10px;border-top:1px dashed var(--border);">
              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;">
                <div style="flex:1 1 280px;min-width:0;">
                  <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;cursor:pointer;">
                    <input type="checkbox" ${dirRole.enabled ? "checked" : ""} onchange="saveAiRolesPatch({director:{enabled:this.checked}})" />
                    <span>🎬 导演 AI (director)</span>
                  </label>
                  <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">控场节拍大纲，可选（开启后先规划剧情节拍再交由写手飙戏）</div>
                </div>
                <select style="min-width:220px;max-width:300px;padding:6px 10px;font-size:12.5px;" onchange="saveAiRolesPatch({director:{mode:this.value?'custom':'follow_writer',profile_id:this.value}})">
                  ${renderRoleOptions(roleSelectVal(dirRole))}
                </select>
              </div>

              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;padding-top:8px;border-top:1px dashed var(--border);">
                <div style="flex:1 1 280px;min-width:0;">
                  <div style="font-size:13px;font-weight:600;">✍️ 写手 AI (writer)</div>
                  <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">纯正文飙戏（跟随当前激活的主力 API 方案）</div>
                </div>
                <div class="tag green" style="font-size:12px;padding:4px 10px;">⚡ ${esc(writerSummary)}</div>
              </div>

              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;padding-top:8px;border-top:1px dashed var(--border);">
                <div style="flex:1 1 280px;min-width:0;">
                  <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;cursor:pointer;">
                    <input type="checkbox" ${extRole.enabled !== false ? "checked" : ""} onchange="saveAiRolesPatch({extractor:{enabled:this.checked}})" />
                    <span>📋 状态 / 世界线提取 AI (extractor)</span>
                  </label>
                  <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">低温后台记账、预蒸馏与世界线（推荐使用轻量低价模型）</div>
                </div>
                <select style="min-width:220px;max-width:300px;padding:6px 10px;font-size:12.5px;" onchange="saveAiRolesPatch({extractor:{mode:this.value?'custom':'follow_writer',profile_id:this.value}})">
                  ${renderRoleOptions(roleSelectVal(extRole))}
                </select>
              </div>

              <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;padding-top:8px;border-top:1px dashed var(--border);">
                <div style="flex:1 1 280px;min-width:0;">
                  <div style="font-size:13px;font-weight:600;">🤖 助手 AI (copilot)</div>
                  <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">侧边栏 AI 管家工具调用（支持独立指定擅长工具调用的模型）</div>
                </div>
                <select style="min-width:220px;max-width:300px;padding:6px 10px;font-size:12.5px;" onchange="saveAiRolesPatch({copilot:{mode:this.value?'custom':'follow_writer',profile_id:this.value}})">
                  ${renderRoleOptions(roleSelectVal(copRole))}
                </select>
              </div>
            </div>
          </details>
        `;
      })()}

      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="font-size:14px;margin:0;">🔌 已保存的 API 接入方案（密钥独立保存在 data/api_config.json，绝不写入存档）</h3>
          <button class="btn sm primary" onclick="openApiProfileModal(null)">＋ 新增 API 方案</button>
        </div>
        <div class="card-grid">
          ${profiles.map(p => {
            const isAct = p.id === cfg.active_profile;
            return `
              <div class="api-profile-card ${isAct ? "active" : ""}">
                <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
                  <div>
                    <div style="font-weight:700;font-size:14.5px;">${esc(p.name)} ${isAct ? `<span class="tag green">当前激活</span>` : ""} ${renderDeepSeekPeakBadge(p)}</div>
                    <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">${esc(provLabels[p.provider] || p.provider)}</div>
                  </div>
                </div>
                <div style="font-size:12px;color:var(--text-body);display:flex;flex-direction:column;gap:4px;">
                  <div><span style="color:var(--text-muted);">接口地址：</span><code style="font-size:11.5px;color:var(--text-code);word-break:break-all;">${esc(p.base_url)}</code></div>
                  <div><span style="color:var(--text-muted);">模型名称：</span><strong style="color:var(--text-strong);">${esc(p.model)}</strong></div>
                  <div><span style="color:var(--text-muted);">API Key：</span>${p.is_trial ? `<span class="tag green">🎁 免填 Key · 公益限流</span>` : (p.has_key ? `<span class="tag green">✓ ${esc(p.api_key_masked)}</span>` : `<span class="tag gold">未填写</span>`)}</div>
                  <div style="color:var(--text-muted);font-size:11.5px;">Temp ${p.temperature}${p.min_p != null ? ` · MinP ${p.min_p}` : ""}${p.frequency_penalty != null ? ` · Freq ${p.frequency_penalty}` : ""}${p.presence_penalty != null ? ` · Pres ${p.presence_penalty}` : ""} · MaxTokens ${p.max_tokens} · 上下文 ${p.context_turns} 轮${p.reasoning_effort ? ` · 思考:${esc(p.reasoning_effort)}` : ""} · ${p.enable_meta_sync ? "自动状态同步✓" : "纯文本模式"}</div>
                </div>
                <div style="display:flex;gap:6px;margin-top:auto;padding-top:6px;flex-wrap:wrap;">
                  ${isAct
                    ? `<button class="btn sm" onclick="quickTestApiProfile('${escJs(p.id)}')">⚡ 测试连通</button>`
                    : `<button class="btn sm primary" onclick="selectApiProfile('${escJs(p.id)}')">✓ 设为当前方案</button>`}
                  <button class="btn sm" onclick="openApiProfileModal('${escJs(p.id)}')">✏️ 配置</button>
                  ${profiles.length > 1 ? `<button class="btn sm danger" onclick="deleteApiProfile('${escJs(p.id)}')">✕</button>` : ""}
                </div>
              </div>
            `;
          }).join("")}
        </div>
      </div>
    </div>
  `;
}

function openApiProfileModal(pid) {
  const list = DATA?.api_config?.profiles || [];
  const p = pid ? list.find(x => x.id === pid) : null;
  document.getElementById("apTitle").textContent = p ? `🔌 编辑 API 方案：${p.name}` : "🔌 新增 API 接入方案";
  document.getElementById("apId").value = p ? p.id : "";
  document.getElementById("apName").value = p ? p.name : "";
  document.getElementById("apProvider").value = p ? (p.provider || "openai_compat") : "openai_compat";
  document.getElementById("apBaseUrl").value = p ? (p.base_url || "") : "https://api.openai.com/v1";
  document.getElementById("apKey").value = "";
  document.getElementById("apKey").placeholder = p && p.has_key ? `已保存密钥 (${p.api_key_masked})，留空则保持不变` : "粘贴你的 sk-... 或 API Key";
  document.getElementById("apModel").value = p ? (p.model || "") : "";
  document.getElementById("apTemp").value = p ? String(p.temperature ?? 0.8) : "0.8";
  document.getElementById("apMaxTokens").value = p ? String(p.max_tokens ?? 6144) : "6144";
  document.getElementById("apCtxTurns").value = p ? String(p.context_turns ?? 16) : "16";
  document.getElementById("apEffort").value = p ? String(p.reasoning_effort || "") : "";
  if (document.getElementById("apMinP")) {
    document.getElementById("apMinP").value = p && p.min_p != null ? String(p.min_p) : "";
    document.getElementById("apForceMinP").checked = Boolean(p && p.force_min_p);
    document.getElementById("apFreqPen").value = p && p.frequency_penalty != null ? String(p.frequency_penalty) : "";
    document.getElementById("apPresPen").value = p && p.presence_penalty != null ? String(p.presence_penalty) : "";
  }
  document.getElementById("apMetaSync").checked = p ? Boolean(p.enable_meta_sync ?? true) : true;
  if (document.getElementById("apPriceIn")) {
    document.getElementById("apPriceIn").value = p && Number(p.input_price_per_m || 0) > 0 ? String(p.input_price_per_m) : "";
    document.getElementById("apPriceCached").value = p && Number(p.cached_price_per_m || 0) > 0 ? String(p.cached_price_per_m) : "";
    document.getElementById("apPriceOut").value = p && Number(p.output_price_per_m || 0) > 0 ? String(p.output_price_per_m) : "";
  }
  document.getElementById("apModelList").innerHTML = "";
  document.getElementById("apTestOut").textContent = "";
  const advEl = document.getElementById("apAdvancedDetails");
  if (advEl) advEl.open = false;
  onApiKeyFormatCheck();
  openModal("apiProfileModal");
}

function onApiProviderChange() {
  const prov = document.getElementById("apProvider").value;
  const urlEl = document.getElementById("apBaseUrl");
  const cur = urlEl.value.trim();
  const defaults = {
    openai_compat: "https://api.openai.com/v1",
    koboldcpp: "http://127.0.0.1:5001/v1",
    gemini: "https://generativelanguage.googleapis.com/v1beta",
    anthropic: "https://api.anthropic.com/v1",
  };
  if (!cur || Object.values(defaults).includes(cur)) {
    urlEl.value = defaults[prov] || defaults.openai_compat;
  }
  onApiKeyFormatCheck();
}

function _parseOptionalNum(elId) {
  const el = document.getElementById(elId);
  if (!el) return null;
  const raw = String(el.value || "").trim();
  if (!raw) return null;
  const num = Number(raw);
  return Number.isFinite(num) ? num : null;
}

function _collectApiModalPayload() {
  const keyEl = document.getElementById("apKey");
  const cleanedKey = cleanApiKey(keyEl ? keyEl.value : "");
  if (keyEl && keyEl.value !== cleanedKey) keyEl.value = cleanedKey;
  return {
    id: document.getElementById("apId").value.trim() || undefined,
    name: document.getElementById("apName").value.trim(),
    provider: document.getElementById("apProvider").value,
    base_url: document.getElementById("apBaseUrl").value.trim(),
    api_key: cleanedKey,
    model: document.getElementById("apModel").value.trim(),
    temperature: Number(document.getElementById("apTemp").value || 0.8),
    min_p: _parseOptionalNum("apMinP"),
    force_min_p: Boolean(document.getElementById("apForceMinP")?.checked),
    frequency_penalty: _parseOptionalNum("apFreqPen"),
    presence_penalty: _parseOptionalNum("apPresPen"),
    max_tokens: Number(document.getElementById("apMaxTokens").value || 6144),
    context_turns: Number(document.getElementById("apCtxTurns").value || 16),
    reasoning_effort: document.getElementById("apEffort").value || "",
    enable_meta_sync: document.getElementById("apMetaSync").checked,
    input_price_per_m: Number(document.getElementById("apPriceIn")?.value || 0) || 0,
    cached_price_per_m: Number(document.getElementById("apPriceCached")?.value || 0) || 0,
    output_price_per_m: Number(document.getElementById("apPriceOut")?.value || 0) || 0,
    activate: true,
  };
}

async function submitApiProfileModal() {
  const payload = _collectApiModalPayload();
  if (!payload.name || !payload.base_url || !payload.model) {
    return toast("请填写配置名称、Base URL 和模型名称");
  }
  await api("/api/llm/profile/save", payload);
  closeModal("apiProfileModal");
  toast(`已保存并激活 API 方案：${payload.name}`);
  await refresh(true);
}

async function fetchModelsInModal() {
  const out = document.getElementById("apTestOut");
  out.textContent = "正在拉取可用模型列表……";
  try {
    const res = await api("/api/llm/models", _collectApiModalPayload());
    const models = res.models || [];
    if (!models.length) {
      out.textContent = "未返回模型列表，请手动填写模型名。";
      return;
    }
    const sel = document.getElementById("apModelList");
    sel.innerHTML = `<select style="width:100%;" onchange="if(this.value)document.getElementById('apModel').value=this.value">
      <option value="">—— 拉取到 ${models.length} 个模型，点选填入 ——</option>
      ${models.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join("")}
    </select>`;
    out.textContent = `✓ 成功拉取 ${models.length} 个模型`;
  } catch (e) {
    const d = diagnoseApiError(e && e.message);
    out.textContent = `❌ ${d.title}：${d.summary}`;
  }
}

async function testApiInModal() {
  const out = document.getElementById("apTestOut");
  out.textContent = "正在测试连通性……";
  try {
    const res = await api("/api/llm/test", _collectApiModalPayload());
    out.textContent = `✅ 连接成功（${res.model}）：${res.reply}`;
  } catch (e) {
    const d = diagnoseApiError(e && e.message);
    out.textContent = `❌ ${d.title}：${d.summary}`;
  }
}

async function quickTestApiProfile(pid) {
  toast("正在测试 API 连通性……");
  try {
    const res = await api("/api/llm/test", { id: pid });
    toast(`✅ 连接成功（${res.model}）：${res.reply.slice(0, 30)}`);
  } catch (e) {
    const d = diagnoseApiError(e && e.message);
    toast(`❌ ${d.title}：${d.summary}`);
  }
}

async function deleteApiProfile(pid) {
  if (!confirm("确定删除这个 API 方案吗？")) return;
  await api("/api/llm/profile/delete", { id: pid });
  toast("已删除 API 方案");
  await refresh(true);
}
