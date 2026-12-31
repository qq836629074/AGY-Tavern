/* AGY-Tavern /m Minimalist Reader — Quick AI / API Setup Bottom Sheet (pure DOM builders) */
(function () {
  "use strict";

  const QUICK_PRESETS = [
    { label: "🆓 智谱免费", name: "智谱 GLM 免费版（0元试玩）", provider: "openai_compat", base_url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash" },
    { label: "🆓 硅基免费", name: "硅基流动免费模型（0元试玩）", provider: "openai_compat", base_url: "https://api.siliconflow.cn/v1", model: "Qwen/Qwen2.5-7B-Instruct" },
    { label: "⚡ DeepSeek(需充值)", name: "DeepSeek 官方", provider: "openai_compat", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    { label: "🆓 Gemini", name: "Google Gemini", provider: "gemini", base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-2.5-flash" },
    { label: "OpenAI/中转", name: "OpenAI 兼容", provider: "openai_compat", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
    { label: "Ollama本机", name: "本地 Ollama", provider: "openai_compat", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
  ];

  function cleanApiKey(raw) {
    return String(raw || "")
      .replace(/[\u200B-\u200D\uFEFF\u00A0\r\n\t]/g, "")
      .trim()
      .replace(/^["'“”‘’]+|["'“”‘’]+$/g, "")
      .trim();
  }

  function checkSoftKeyHint(rawKey, baseUrl, provider) {
    const k = cleanApiKey(rawKey);
    if (!k) return "";
    const u = String(baseUrl || "").toLowerCase();
    const prov = String(provider || "openai_compat").toLowerCase();
    if ((u.includes("api.deepseek.com") || u.includes("api.openai.com")) && !k.startsWith("sk-")) {
      return "💡 格式提醒：DeepSeek / OpenAI 官方 Key 通常以 sk- 开头（若为自定义中转站可忽略）。";
    }
    if (prov === "gemini" && k.startsWith("sk-")) {
      return "💡 格式提醒：Gemini 原生 Key 通常以 AIza 开头，sk- 一般属于 OpenAI/DeepSeek/中转站。";
    }
    return "";
  }

  function diagnoseReaderApiError(errMsg) {
    const raw = String(errMsg || "").trim();
    const low = raw.toLowerCase();
    if (/\b401\b/.test(low) || /invalid[_\s-]*api[_\s-]*key|authentication|unauthorized/i.test(raw)) {
      return "API Key 认证失败（401）：请检查 Key 是否漏掉 sk- 前缀、多余空格或选错服务商";
    }
    if (/\b402\b/.test(low) || /insufficient[\s_]*balance|insufficient[\s_]*quota|余额不足/i.test(raw)) {
      return "账号余额不足（402）：请前往对应控制台充值，或切到智谱/硅基流动免费模型";
    }
    if (/\b429\b/.test(low) || /rate[\s_]*limit|too many requests|限流/i.test(raw)) {
      return "接口限流（429）：请稍等几秒后重试";
    }
    if (/errno\s*110|timed?\s*out|超时|failed to fetch|networkerror|无法连接|aborted/i.test(raw)) {
      return "网络连接超时/断连（常见于海外接口未开代理或切后台断网；草稿已保留，可安全重试）";
    }
    if (/json\s*解析|jsondecode|expecting\s*(?:value|property\s+name|['",:])|unterminated string|invalid\s+json|failed\s+to\s+parse\s+json/i.test(raw)) {
      return "JSON 解析失败（输出疑似截断，建议调大 max_tokens 或切换非思考模型）";
    }
    return raw || "接口调用失败";
  }

  const PROVIDERS = [
    ["openai_compat", "OpenAI 兼容（DeepSeek / 智谱 / 中转 / Ollama）"],
    ["gemini", "Google Gemini 原生"],
    ["anthropic", "Claude / Anthropic 原生"],
    ["koboldcpp", "KoboldCpp (本地)"],
  ];

  function isLocalNoKey(p) {
    if (!p) return false;
    const u = String(p.base_url || "").toLowerCase();
    return Boolean(p.is_trial) || p.provider === "koboldcpp" || /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$)/.test(u);
  }

  function hasReadyEngine(live) {
    if (!live || typeof live !== "object") return false;
    const cfg = live.api_config || {};
    const mode = cfg.engine_mode === "api" ? "api" : "antigravity";
    if (mode === "antigravity" && live.agy_cli && live.agy_cli.effective_direct && !live.agy_cli.lan_restricted) {
      return true;
    }
    const profiles = Array.isArray(cfg.profiles) ? cfg.profiles : [];
    const active = profiles.find((x) => x && x.id === cfg.active_profile) || profiles[0];
    return Boolean(active && active.model && (active.has_key || isLocalNoKey(active)));
  }

  function open(ctx) {
    const { h, clearEl, openSheet, closeSheet, showToast, apiPost, refreshLiveState, onUpdated, getLive } = ctx;
    openSheet("⚡ 接入与切换 AI 模型", (body) => {
      const live = getLive() || {};
      const cfg = live.api_config || {};
      const profiles = Array.isArray(cfg.profiles) ? cfg.profiles : [];
      const curMode = cfg.engine_mode === "api" ? "api" : "antigravity";
      const lanBlocked = Boolean(live.agy_cli && live.agy_cli.lan_restricted);
      const activeProf = profiles.find((p) => p && p.id === cfg.active_profile) || profiles[0] || null;

      let editId = activeProf ? activeProf.id : "";
      let editOrigUrl = "";
      let editName = activeProf ? (activeProf.name || "") : "自定义 API";
      let curHasKey = Boolean(activeProf && activeProf.has_key);
      let curReasoningEffort = activeProf ? String(activeProf.reasoning_effort || "") : "";
      const normUrl = (u) => String(u || "").trim().replace(/\/+$/, "").toLowerCase();

      // 1. Engine mode switcher
      const modeGroup = h("div", { cls: "pill-group" });
      const switchMode = async (mode, label) => {
        try {
          await apiPost("/api/llm/mode", { mode });
          await refreshLiveState();
          if (typeof onUpdated === "function") onUpdated();
          showToast("已切换为 " + label);
          closeSheet();
        } catch (err) {
          showToast("切换失败：" + err.message);
        }
      };
      modeGroup.append(
        h("button", { cls: "pill-opt" + (curMode === "api" ? " active" : ""), type: "button", on: { click: () => switchMode("api", "API 直连") } }, "⚡ API 直连"),
        h("button", { cls: "pill-opt" + (curMode === "antigravity" ? " active" : ""), type: "button", disabled: lanBlocked, on: { click: () => switchMode("antigravity", "AGY CLI") } }, lanBlocked ? "🌌 AGY CLI（伴侣受限）" : "🌌 AGY CLI")
      );

      // Form controls
      const provSel = h("select", { cls: "field-input" });
      PROVIDERS.forEach(([val, lbl]) => provSel.append(h("option", { value: val }, lbl)));
      const urlInp = h("input", { cls: "field-input", type: "url", placeholder: "https://api.deepseek.com/v1", autocomplete: "off" });
      const keyInp = h("input", { cls: "field-input", type: "password", placeholder: "sk-...（本地 Ollama 可留空，自动清首尾空格）", autocomplete: "off" });
      const keyHintEl = h("div", { cls: "entity-sub", style: { color: "var(--gold, #eab96d)", display: "none", marginTop: "4px" } });
      const syncKeyHint = () => {
        const msg = checkSoftKeyHint(keyInp.value, urlInp.value, provSel.value);
        keyHintEl.textContent = msg;
        keyHintEl.style.display = msg ? "block" : "none";
      };
      keyInp.addEventListener("blur", () => {
        const c = cleanApiKey(keyInp.value);
        if (c !== keyInp.value) keyInp.value = c;
        syncKeyHint();
      });
      keyInp.addEventListener("input", syncKeyHint);
      provSel.addEventListener("change", syncKeyHint);
      const modelInp = h("input", { cls: "field-input", type: "text", placeholder: "例如 deepseek-chat / glm-4-flash", autocomplete: "off" });
      const modelChips = h("div", { cls: "pill-group" });
      const statusBox = h("div", { cls: "entity-sub" }, "填好接口地址、密钥和模型后即可原地测通并开团。");

      const fillForm = (p, isNew) => {
        editId = isNew ? "" : (p && p.id ? String(p.id) : "");
        editOrigUrl = isNew ? "" : normUrl(p && p.base_url);
        editName = (p && p.name) || "自定义 API";
        curHasKey = Boolean(!isNew && p && p.has_key);
        curReasoningEffort = isNew ? "" : String((p && p.reasoning_effort) || "");
        provSel.value = (p && p.provider) || "openai_compat";
        urlInp.value = (p && p.base_url) || "";
        modelInp.value = (p && p.model) || "";
        keyInp.value = "";
        keyInp.placeholder = curHasKey ? "已保存密钥（留空保持原密钥，输入可覆盖）" : "sk-...（本地 Ollama 可留空）";
        clearEl(modelChips);
      };

      // 2. Existing profiles quick select
      const profGroup = h("div", { cls: "pill-group" });
      const syncProfActive = () => {
        profGroup.querySelectorAll(".pill-opt").forEach((b) => {
          b.classList.toggle("active", b.dataset.profId === (editId || "__new__"));
        });
      };
      profiles.forEach((p) => {
        const mark = (p.has_key || isLocalNoKey(p)) ? "✓ " : "";
        const btn = h("button", {
          cls: "pill-opt",
          type: "button",
          data: { profId: String(p.id) },
          on: {
            click: () => {
              fillForm(p, false);
              syncProfActive();
              statusBox.textContent = "已选中方案「" + (p.name || p.id) + "」，可直接点保存启用或修改参数。";
            },
          },
        }, mark + (p.name || p.model || p.id));
        profGroup.append(btn);
      });
      profGroup.append(h("button", {
        cls: "pill-opt",
        type: "button",
        data: { profId: "__new__" },
        on: {
          click: () => {
            fillForm(QUICK_PRESETS[0], true);
            syncProfActive();
            statusBox.textContent = "新建方案：可点下方常用服务商一键预填地址与模型。";
          },
        },
      }, "＋ 新建方案"));

      // Guard against leaking saved profile API key when user manually edits Base URL
      urlInp.addEventListener("input", () => {
        if (editId && normUrl(urlInp.value) !== editOrigUrl) {
          editId = "";
          editOrigUrl = "";
          curHasKey = false;
          keyInp.placeholder = "sk-...（本地 Ollama 可留空）";
          clearEl(modelChips);
          syncProfActive();
        }
      });

      // 3. Quick provider presets
      const presetGroup = h("div", { cls: "pill-group" });
      QUICK_PRESETS.forEach((pr) => {
        presetGroup.append(h("button", {
          cls: "pill-opt",
          type: "button",
          on: {
            click: () => {
              const curUrl = normUrl(urlInp.value);
              const nextUrl = normUrl(pr.base_url);
              if (curUrl !== nextUrl) {
                editId = "";
                editOrigUrl = "";
                curHasKey = false;
                keyInp.value = "";
                keyInp.placeholder = "sk-...（本地 Ollama 可留空）";
                clearEl(modelChips);
                syncProfActive();
              }
              editName = pr.name;
              provSel.value = pr.provider;
              urlInp.value = pr.base_url;
              modelInp.value = pr.model;
              statusBox.textContent = "已预填 " + pr.label + "，填入你的 API Key 即可测通保存。";
            },
          },
        }, pr.label));
      });

      const collectPayload = () => {
        const cleanedKey = cleanApiKey(keyInp.value);
        if (cleanedKey !== keyInp.value) keyInp.value = cleanedKey;
        const pl = {
          id: editId || undefined,
          name: editName || modelInp.value.trim() || "极简快速配置",
          provider: provSel.value || "openai_compat",
          base_url: urlInp.value.trim(),
          api_key: cleanedKey,
          model: modelInp.value.trim(),
          activate: true,
        };
        if (curReasoningEffort) pl.reasoning_effort = curReasoningEffort;
        return pl;
      };

      const fetchModelsBtn = h("button", {
        cls: "btn-outline",
        type: "button",
        on: {
          click: async () => {
            const pl = collectPayload();
            if (!pl.base_url) { statusBox.textContent = "请先填写 Base URL 再拉取模型。"; return; }
            fetchModelsBtn.disabled = true;
            statusBox.textContent = "正在拉取可用模型列表…";
            try {
              const res = await apiPost("/api/llm/models", pl);
              const list = Array.isArray(res.models) ? res.models : [];
              clearEl(modelChips);
              if (!list.length) {
                statusBox.textContent = "接口未返回模型列表，请直接手动输入模型名。";
              } else {
                list.slice(0, 12).forEach((m) => {
                  modelChips.append(h("button", {
                    cls: "pill-opt",
                    type: "button",
                    on: { click: () => { modelInp.value = m; statusBox.textContent = "已填入模型：" + m; } },
                  }, m));
                });
                statusBox.textContent = "已拉取 " + list.length + " 个模型（点下方胶囊快速填入）。";
              }
            } catch (err) {
              statusBox.textContent = "❌ 拉取失败：" + diagnoseReaderApiError(err.message);
            } finally {
              fetchModelsBtn.disabled = false;
            }
          },
        },
      }, "🔍 拉取");

      const testBtn = h("button", {
        cls: "btn-outline",
        type: "button",
        on: {
          click: async () => {
            const pl = collectPayload();
            if (!pl.base_url || !pl.model) { statusBox.textContent = "请先填写 Base URL 和模型名。"; return; }
            testBtn.disabled = true;
            statusBox.textContent = "正在测试 API 连通性…";
            try {
              const res = await apiPost("/api/llm/test", pl);
              statusBox.textContent = "✅ 连通成功（" + (res.model || pl.model) + "）：" + String(res.reply || "OK").slice(0, 40);
            } catch (err) {
              statusBox.textContent = "❌ 连通失败：" + diagnoseReaderApiError(err.message);
            } finally {
              testBtn.disabled = false;
            }
          },
        },
      }, "🔍 测试连通");

      const saveBtn = h("button", {
        cls: "btn-primary",
        type: "button",
        on: {
          click: async () => {
            const pl = collectPayload();
            if (!pl.base_url || !pl.model) { showToast("请填写 Base URL 和模型名称"); return; }
            saveBtn.disabled = true;
            try {
              await apiPost("/api/llm/profile/save", pl);
              await apiPost("/api/llm/mode", { mode: "api" });
              await refreshLiveState();
              if (typeof onUpdated === "function") onUpdated();
              closeSheet();
              showToast("✅ 已保存并启用 " + pl.model);
            } catch (err) {
              statusBox.textContent = "保存失败：" + err.message;
            } finally {
              saveBtn.disabled = false;
            }
          },
        },
      }, "💾 保存并启用");

      if (activeProf) fillForm(activeProf, false);
      else fillForm(QUICK_PRESETS[0], true);
      syncProfActive();

      body.append(
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "驱动引擎"), modeGroup),
        profiles.length ? h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "切换已有方案（或新建）"), profGroup) : null,
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "常用服务商一键预填"), presetGroup),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "协议类型"), provSel),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "Base URL"), urlInp),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "API Key（仅存本机）"), keyInp, keyHintEl),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "模型名称"), h("div", { cls: "cover-search-bar" }, modelInp, fetchModelsBtn), modelChips),
        statusBox,
        h("div", { cls: "novel-pager-row" }, testBtn, saveBtn),
        h("a", { cls: "entity-sub", href: "/?tab=api", style: { textAlign: "center", textDecoration: "underline", paddingTop: "2px" } }, "需要辅助模型、费率统计或思考深度精调？前往完整版 API 设置 →")
      );
    });
  }

  // v0.7.5 Background Pre-Distillation Status Pill & Settings Sheet for /m Theater
  const _PF = { sessionId: "", pollTimer: null, inFlight: false, status: null, config: null };
  const _PF_DEF = () => ({ enabled: true, auto_micro_distill_on_enter: true, lookahead_steps: 1, workshop_initial_acts: 3, cooldown_sec_on_rate_limit: 30 });

  function _pfCfg(live) {
    const fromLive = live && live.config && live.config.distill_prefetch;
    const fromStatus = _PF.status && _PF.status.config;
    return Object.assign(
      _PF_DEF(),
      fromLive && typeof fromLive === "object" ? fromLive : {},
      fromStatus && typeof fromStatus === "object" ? fromStatus : {},
      _PF.config && typeof _PF.config === "object" ? _PF.config : {}
    );
  }

  function isDirectReadSession(sess) {
    if (!sess || typeof sess !== "object") return false;
    const sc = sess.scenario;
    return Boolean(sc && Array.isArray(sc.acts) && sc.acts.length && sc.direct_read_mode);
  }

  function _isAllFutureActsDistilled(sess) {
    if (!isDirectReadSession(sess)) return false;
    const sc = sess.scenario;
    if (sc.has_more_acts) return false;
    const acts = sc.acts;
    let curIdx = acts.findIndex((a) => a && a.status === "active");
    if (curIdx < 0) curIdx = 0;
    const later = acts.slice(curIdx + 1).filter((a) => a && typeof a === "object");
    return later.every((a) => Boolean(a.micro_distilled));
  }

  function stopPoll() {
    if (_PF.pollTimer) { clearTimeout(_PF.pollTimer); _PF.pollTimer = null; }
  }

  function computeSummary(statusObj, cfgObj) {
    const cfg = Object.assign(_PF_DEF(), cfgObj || {});
    const enabled = statusObj && typeof statusObj.enabled === "boolean" ? statusObj.enabled : Boolean(cfg.enabled);
    const items = statusObj && Array.isArray(statusObj.items) ? statusObj.items : [];
    const cachedCount = statusObj && Number.isFinite(Number(statusObj.cached_count))
      ? Number(statusObj.cached_count) : items.filter((it) => it && it.status === "ready").length;
    const totalActs = statusObj && Number.isFinite(Number(statusObj.total_acts)) ? Number(statusObj.total_acts) : 0;
    const cfgSummary = "提前 " + cfg.lookahead_steps + " 幕 · 首蒸 " + cfg.workshop_initial_acts + " 幕 · 冷却 " + cfg.cooldown_sec_on_rate_limit + "s";
    const cacheSummary = totalActs > 0 ? ("已缓存 " + cachedCount + "/" + totalActs + " 幕") : ("已缓存 " + cachedCount + " 幕");
    let text = "⚡ 预蒸待机", stateCls = "pf-idle", running = false, extraNote = "";
    if (!enabled) {
      text = "💤 预蒸已关"; stateCls = "pf-off"; extraNote = "总开关已关闭，纯直读不消耗后台 Token";
    } else {
      const runItem = items.find((it) => it && it.status === "running");
      const failItem = items.find((it) => it && it.status === "failed");
      const cdItem = items.find((it) => it && it.status === "cooldown");
      const readyItem = items.find((it) => it && it.status === "ready");
      if (runItem) {
        const actNum = Number(runItem.act_idx) + 1;
        text = "⏳ 预蒸中（第 " + actNum + " 幕）"; stateCls = "pf-running"; running = true;
        extraNote = "正在后台预蒸：" + (runItem.title || ("第 " + actNum + " 幕"));
      } else if (failItem) {
        text = "⚠️ 预蒸失败"; stateCls = "pf-failed"; extraNote = failItem.error ? ("失败原因：" + failItem.error) : "点击可重试";
      } else if (cdItem) {
        text = "⚠️ 预蒸失败"; stateCls = "pf-failed"; extraNote = "限流冷却中（约 " + Math.ceil(Number(cdItem.retry_after || 0)) + " 秒）";
      } else if (readyItem) {
        text = "⚡ 下幕已就绪"; stateCls = "pf-ready"; extraNote = "下一幕已就绪：" + (readyItem.title || ("第 " + (Number(readyItem.act_idx) + 1) + " 幕"));
      } else {
        text = items.length ? "⚡ 下幕待预蒸" : "⚡ 下幕已就绪"; stateCls = items.length ? "pf-idle" : "pf-ready";
      }
    }
    const applicable = !(statusObj && statusObj.applicable === false);
    const allDistilled = Boolean(statusObj && statusObj.all_distilled);
    const hidden = !applicable || allDistilled;
    const title = ["后台预蒸馏：" + text, cacheSummary + "｜配置：" + cfgSummary, extraNote, "点击打开预蒸馏开关与设置"].filter(Boolean).join("\n");
    return { text, stateCls, title, running, enabled, applicable, allDistilled, hidden, cachedCount, totalActs, cfg };
  }

  function renderBar(ctx) {
    const bar = document.getElementById("theaterPrefetchBar");
    const pill = document.getElementById("theaterPrefetchPill");
    const actEl = document.getElementById("theaterPrefetchAct");
    if (!bar || !pill) return;
    const live = ctx.getLive ? ctx.getLive() : null;
    const sess = live && live.active_session;
    if (ctx.getView() !== "theater" || !isDirectReadSession(sess) || _isAllFutureActsDistilled(sess)) {
      bar.classList.add("hidden"); stopPoll(); return;
    }
    const info = computeSummary(_PF.sessionId === sess.id ? _PF.status : null, _pfCfg(live));
    if (info.hidden) {
      bar.classList.add("hidden"); stopPoll(); return;
    }
    const activeAct = (sess.scenario.acts || []).find((a) => a && a.status === "active");
    if (actEl) actEl.textContent = activeAct ? ("📖 " + (activeAct.title || "当前幕")) : "📖 小说直读";
    pill.textContent = info.text; pill.title = info.title;
    pill.classList.remove("pf-off", "pf-running", "pf-ready", "pf-failed", "pf-idle");
    pill.classList.add(info.stateCls);
    bar.classList.remove("hidden");
  }

  async function syncStatus(ctx, sessionId, forceFetch) {
    const sid = String(sessionId || "").trim();
    if (!sid || ctx.getView() !== "theater") { stopPoll(); return null; }
    if (_PF.sessionId !== sid) { _PF.sessionId = sid; _PF.status = null; stopPoll(); }
    if (_PF.inFlight && !forceFetch) return _PF.status;
    _PF.inFlight = true;
    try {
      const data = await ctx.apiGet("/api/novel/prefetch_status?session_id=" + encodeURIComponent(sid));
      if (_PF.sessionId !== sid || ctx.getView() !== "theater") return null;
      _PF.status = data;
      const live = ctx.getLive ? ctx.getLive() : null;
      if (data && data.config && typeof data.config === "object") {
        _PF.config = Object.assign(_PF_DEF(), data.config);
        if (live && live.config) live.config.distill_prefetch = Object.assign({}, _PF.config);
      }
      renderBar(ctx);
      const info = computeSummary(data, _pfCfg(live));
      stopPoll();
      if (!info.hidden && info.running && ctx.getView() === "theater" && _PF.sessionId === sid) {
        _PF.pollTimer = setTimeout(() => { syncStatus(ctx, sid, true).catch(() => {}); }, 3500);
      }
      return data;
    } catch (_) {
      return _PF.status;
    } finally {
      _PF.inFlight = false;
    }
  }

  async function triggerSilent(ctx, sessionId, actIdx) {
    if (!sessionId) return null;
    const payload = { session_id: sessionId };
    if (actIdx !== null && actIdx !== undefined) payload.act_idx = Number(actIdx);
    try {
      const data = await ctx.apiPost("/api/novel/prefetch_trigger", payload);
      await syncStatus(ctx, sessionId, true);
      return data;
    } catch (_) { return null; }
  }

  async function openPrefetchSheet(ctx) {
    const { h, openSheet, closeSheet, showToast, apiGet, apiPost, getLive } = ctx;
    const live = getLive ? getLive() : null;
    const sess = live && live.active_session;
    let cfg = _pfCfg(live);
    try {
      const res = await apiGet("/api/novel/prefetch_config");
      const remote = (res && res.distill_prefetch) ? res.distill_prefetch : res;
      if (remote && typeof remote === "object") {
        cfg = Object.assign(_PF_DEF(), remote);
        _PF.config = cfg;
        if (live && live.config) live.config.distill_prefetch = Object.assign({}, cfg);
      }
    } catch (_) {}
    const info = computeSummary(_PF.status, cfg);
    openSheet("⚡ 后台预蒸馏设置", (body) => {
      const enabledChk = h("input", { type: "checkbox", checked: Boolean(cfg.enabled) });
      const autoEnterChk = h("input", { type: "checkbox", checked: cfg.auto_micro_distill_on_enter !== false });
      const lookInput = h("input", { type: "number", min: "1", max: "3", step: "1", value: String(cfg.lookahead_steps) });
      const initInput = h("input", { type: "number", min: "1", max: "5", step: "1", value: String(cfg.workshop_initial_acts) });
      const cdInput = h("input", { type: "number", min: "10", max: "300", step: "5", value: String(cfg.cooldown_sec_on_rate_limit) });
      const summaryEl = h("div", { cls: "pf-sheet-hint" },
        "当前状态：" + info.text + " · " + (info.totalActs > 0 ? ("已缓存 " + info.cachedCount + "/" + info.totalActs + " 幕") : ("已缓存 " + info.cachedCount + " 幕"))
      );
      const saveBtn = h("button", {
        cls: "btn-primary", type: "button", on: {
          click: async () => {
            const enabled = Boolean(enabledChk.checked);
            const autoEnter = Boolean(autoEnterChk.checked);
            const lookahead = parseInt(lookInput.value, 10);
            const initialActs = parseInt(initInput.value, 10);
            const cooldown = parseInt(cdInput.value, 10);
            if (!Number.isFinite(lookahead) || lookahead < 1 || lookahead > 3) { showToast("提前预蒸幕数需在 1～3 之间"); return; }
            if (!Number.isFinite(initialActs) || initialActs < 1 || initialActs > 5) { showToast("首蒸幕数需在 1～5 之间"); return; }
            if (!Number.isFinite(cooldown) || cooldown < 10 || cooldown > 300) { showToast("限流冷却秒数需在 10～300 之间"); return; }
            saveBtn.disabled = true;
            try {
              const res = await apiPost("/api/novel/prefetch_config", {
                enabled, auto_micro_distill_on_enter: autoEnter, lookahead_steps: lookahead, workshop_initial_acts: initialActs, cooldown_sec_on_rate_limit: cooldown,
              });
              const saved = Object.assign(_PF_DEF(), (res && res.distill_prefetch) ? res.distill_prefetch : res);
              _PF.config = saved;
              if (live && live.config) live.config.distill_prefetch = Object.assign({}, saved);
              if (!enabled) { stopPoll(); if (_PF.status) _PF.status.enabled = false; }
              if (sess && sess.id) await syncStatus(ctx, sess.id, true);
              else renderBar(ctx);
              closeSheet();
              showToast(enabled ? "预蒸馏设置已保存" : "已关闭后台自动预蒸馏");
            } catch (err) {
              showToast("保存失败：" + err.message);
            } finally { saveBtn.disabled = false; }
          },
        },
      }, "保存设置");
      const trigBtn = h("button", {
        cls: "btn-outline", type: "button", on: {
          click: async () => {
            if (!sess || !sess.id) { showToast("当前没有活跃的小说直读会话"); return; }
            if (!_pfCfg(getLive ? getLive() : null).enabled) { showToast("总开关已关闭，请先开启并点击保存设置"); return; }
            trigBtn.disabled = true;
            try {
              const res = await triggerSilent(ctx, sess.id);
              const latest = computeSummary(_PF.status, _pfCfg(getLive ? getLive() : null));
              summaryEl.textContent = "当前状态：" + latest.text + " · " + (latest.totalActs > 0 ? ("已缓存 " + latest.cachedCount + "/" + latest.totalActs + " 幕") : ("已缓存 " + latest.cachedCount + " 幕"));
              if (res && Array.isArray(res.items) && res.items.some((it) => it && it.status === "running")) showToast("已触发后台预蒸馏下一幕");
              else if (res && Array.isArray(res.items) && res.items.length && res.items.every((it) => it && it.status === "ready")) showToast("下一幕已就绪");
              else showToast("已刷新预蒸馏状态");
            } finally { trigBtn.disabled = false; }
          },
        },
      }, "立即预蒸下一幕");
      body.append(h("div", { cls: "pf-sheet-card" },
        summaryEl,
        h("label", { cls: "pf-sheet-toggle" }, enabledChk, h("div", null,
          h("div", { cls: "set-label", style: { color: "var(--text-strong)" } }, "启用后台自动预蒸馏"),
          h("div", { cls: "pf-sheet-hint" }, "关闭后切回纯直读，不再后台消耗 Token")
        )),
        h("label", { cls: "pf-sheet-toggle" }, autoEnterChk, h("div", null,
          h("div", { cls: "set-label", style: { color: "var(--text-strong)" } }, "进入新的一幕时自动蒸一次本幕"),
          h("div", { cls: "pf-sheet-hint" }, "关闭后换幕时严格跳过微蒸馏，仅保留手动触发")
        )),
        h("div", { cls: "pf-sheet-grid" },
          h("div", { cls: "pf-sheet-field" }, h("label", { cls: "set-label" }, "提前预蒸幕数 (1～3)"), lookInput, h("div", { cls: "pf-sheet-hint" }, "提前后台蒸馏未来几幕")),
          h("div", { cls: "pf-sheet-field" }, h("label", { cls: "set-label" }, "首蒸幕数 (1～5)"), initInput, h("div", { cls: "pf-sheet-hint" }, "新开书首次预蒸幕数"))
        ),
        h("div", { cls: "pf-sheet-field" }, h("label", { cls: "set-label" }, "限流退避冷却秒数 (10～300)"), cdInput, h("div", { cls: "pf-sheet-hint" }, "触发 429 限流后静默等待秒数")),
        h("div", { cls: "pf-sheet-actions" }, trigBtn, saveBtn)
      ));
    });
  }

  window.ReaderPrefetch = { isDirectReadSession, stopPoll, renderBar, syncStatus, triggerSilent, openSheet: openPrefetchSheet };
  window.ReaderApiSheet = { open, hasReadyEngine, cleanApiKey, diagnoseError: diagnoseReaderApiError };
})();
