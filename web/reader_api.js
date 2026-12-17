/* AGY-Tavern /m Minimalist Reader — Quick AI / API Setup Bottom Sheet (pure DOM builders) */
(function () {
  "use strict";

  const QUICK_PRESETS = [
    { label: "DeepSeek", name: "DeepSeek", provider: "openai_compat", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    { label: "智谱免费", name: "智谱 GLM 免费版", provider: "openai_compat", base_url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash" },
    { label: "Gemini", name: "Google Gemini", provider: "gemini", base_url: "https://generativelanguage.googleapis.com/v1beta", model: "gemini-2.5-flash" },
    { label: "OpenAI/中转", name: "OpenAI 兼容", provider: "openai_compat", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
    { label: "Ollama本机", name: "本地 Ollama", provider: "openai_compat", base_url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
  ];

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
      const keyInp = h("input", { cls: "field-input", type: "password", placeholder: "sk-...（本地 Ollama 可留空）", autocomplete: "off" });
      const modelInp = h("input", { cls: "field-input", type: "text", placeholder: "例如 deepseek-chat / glm-4-flash", autocomplete: "off" });
      const modelChips = h("div", { cls: "pill-group" });
      const statusBox = h("div", { cls: "entity-sub" }, "填好接口地址、密钥和模型后即可原地测通并开团。");

      const fillForm = (p, isNew) => {
        editId = isNew ? "" : (p && p.id ? String(p.id) : "");
        editOrigUrl = isNew ? "" : normUrl(p && p.base_url);
        editName = (p && p.name) || "自定义 API";
        curHasKey = Boolean(!isNew && p && p.has_key);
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

      const collectPayload = () => ({
        id: editId || undefined,
        name: editName || modelInp.value.trim() || "极简快速配置",
        provider: provSel.value || "openai_compat",
        base_url: urlInp.value.trim(),
        api_key: keyInp.value.trim(),
        model: modelInp.value.trim(),
        activate: true,
      });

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
              statusBox.textContent = "拉取失败：" + err.message;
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
              statusBox.textContent = "❌ 连通失败：" + err.message;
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
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "API Key（仅存本机）"), keyInp),
        h("div", { cls: "set-row" }, h("div", { cls: "set-label" }, "模型名称"), h("div", { cls: "cover-search-bar" }, modelInp, fetchModelsBtn), modelChips),
        statusBox,
        h("div", { cls: "novel-pager-row" }, testBtn, saveBtn),
        h("a", { cls: "entity-sub", href: "/?tab=api", style: { textAlign: "center", textDecoration: "underline", paddingTop: "2px" } }, "需要辅助模型、费率统计或思考深度精调？前往完整版 API 设置 →")
      );
    });
  }

  window.ReaderApiSheet = { open, hasReadyEngine };
})();
