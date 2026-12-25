// AGY-Tavern: API One-Click Novel Distillation UI (zero external dependencies)

let NOVEL_DISTILL_ABORT = null;
let NOVEL_DISTILLING = false;

function stopApiNovelDistill() {
  if (NOVEL_DISTILL_ABORT) {
    NOVEL_DISTILL_ABORT.abort();
    NOVEL_DISTILL_ABORT = null;
  }
}

async function startApiNovelDistill(novelId) {
  if (NOVEL_DISTILLING) return toast("正在蒸馏中，请稍候…");
  const prof = typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null;
  const localFree = typeof isLocalNoKeyProfile === "function" ? isLocalNoKeyProfile(prof) : (prof && prof.id === "ollama_local");
  if (!prof || !prof.model || (!prof.has_key && !localFree)) {
    toast("请先在「🔌 API 接入」配置模型与 API Key");
    switchTab("api");
    return;
  }
  if (prof.is_trial) {
    toast("🎁 公益试玩线路每日限流且限制单次体积，不支持批量蒸馏小说；请去「🔌 API 接入」30 秒领自己的免费 Key，或点「0-Token 秒速直读」！");
    return;
  }

  const startCh = Math.max(1, Number(document.getElementById("nvStart")?.value || 1));
  const endCh = Math.max(startCh, Number(document.getElementById("nvEnd")?.value || startCh));
  const mode = document.getElementById("nvMode")?.value || "create";
  const playerRole = document.getElementById("nvRole")?.value || "";
  const extraNote = document.getElementById("nvNote")?.value || "";

  const box = document.getElementById("nvDistillBox");
  if (!box) return;

  NOVEL_DISTILLING = true;
  NOVEL_DISTILL_ABORT = new AbortController();
  box.style.display = "block";
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
      <strong id="nvDistillTitle">⚡ 正在连接 ${esc(prof.model)} 蒸馏第 ${startCh}～${endCh} 章…</strong>
      <button class="btn sm danger" onclick="stopApiNovelDistill()">⏹ 停止</button>
    </div>
    <div id="nvDistillMeta" style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">正在准备章节切片与提示词…</div>
    <details id="nvThinkDet" style="display:none;margin-top:6px;font-size:11.5px;color:var(--text-muted);">
      <summary id="nvThinkSum" style="cursor:pointer;color:var(--accent);">🧠 模型思考中…</summary>
      <div id="nvThinkBody" style="margin-top:4px;max-height:130px;overflow-y:auto;white-space:pre-wrap;"></div>
    </details>
  `;

  let thinkBuf = "";
  let outChars = 0;

  try {
    let finalResult = null;
    await streamSsePost(
      "/api/llm/novel_distill_stream",
      {
        novel_id: novelId,
        start_ch: startCh,
        end_ch: endCh,
        mode,
        player_role: playerRole,
        extra_note: extraNote,
      },
      ev => {
        const metaEl = document.getElementById("nvDistillMeta");
        if (ev.type === "start") {
          if (metaEl) metaEl.textContent = `已发送《${ev.title}》第 ${ev.start_ch}～${ev.end_ch} 章（约 ${ev.chars} 字）至 ${ev.model}，等待响应…`;
        } else if (ev.type === "thinking") {
          thinkBuf += ev.text || "";
          const det = document.getElementById("nvThinkDet");
          const sum = document.getElementById("nvThinkSum");
          const body = document.getElementById("nvThinkBody");
          if (det) det.style.display = "block";
          if (sum) sum.textContent = `🧠 模型思考中…（${thinkBuf.length} 字，点击展开）`;
          if (body) body.textContent = thinkBuf;
        } else if (ev.type === "delta") {
          outChars = ev.total_chars || (outChars + (ev.text || "").length);
          if (metaEl) metaEl.textContent = `⚡ 正在流式生成结构化四件套 JSON（已接收 ${outChars} 字符）…`;
        } else if (ev.type === "status") {
          if (metaEl) metaEl.textContent = `📦 ${ev.message}`;
        } else if (ev.type === "error") {
          throw new Error(ev.error || "蒸馏失败");
        } else if (ev.type === "done") {
          finalResult = ev.result;
        }
      },
      NOVEL_DISTILL_ABORT.signal
    );

    NOVEL_DISTILLING = false;
    NOVEL_DISTILL_ABORT = null;
    if (typeof refresh === "function") {
      await refresh(true).catch(() => {});
    }

    if (finalResult) {
      const freshBox = document.getElementById("nvDistillBox");
      const msg = finalResult.mode === "append"
        ? `增量追加成功！新增 ${finalResult.added_lore} 条世界书词条、${finalResult.added_acts} 个新剧情幕`
        : `四件套蒸馏完成！已写入世界卡、${finalResult.lore_count} 条世界书、${finalResult.act_count} 幕主线剧本与主角人设`;
      toast(`✅ ${msg}`);
      if (freshBox) {
        freshBox.style.display = "block";
        freshBox.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="color:var(--green);">✅ ${esc(msg)}</strong>
            ${finalResult.scenario_id ? `<button class="btn sm primary" onclick="startScenario('${escJs(finalResult.scenario_id)}')">▶ 立即用这部小说开局</button>` : ""}
          </div>
        `;
      }
    }
  } catch (err) {
    NOVEL_DISTILLING = false;
    NOVEL_DISTILL_ABORT = null;
    const isAbort = err && err.name === "AbortError";
    const metaEl = document.getElementById("nvDistillMeta");
    const titleEl = document.getElementById("nvDistillTitle");
    if (titleEl) titleEl.textContent = isAbort ? "⏹ 已手动停止蒸馏" : "❌ API 蒸馏失败";
    if (metaEl) metaEl.textContent = isAbort ? "你可以调整章节数后重新开始。" : String(err.message || err);
    toast(isAbort ? "已停止蒸馏" : `❌ 蒸馏失败：${err.message || err}`);
  }
}

async function startDirectReadWorld(novelId, useLightLlm) {
  if (NOVEL_DISTILLING) return toast("正在处理小说，请稍候…");
  const apiModeOn = typeof isApiMode === "function" && isApiMode();
  const useAgyLight = Boolean(useLightLlm) && !apiModeOn;
  if (useLightLlm && apiModeOn) {
    const prof = typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null;
    const localFree = typeof isLocalNoKeyProfile === "function" ? isLocalNoKeyProfile(prof) : (prof && prof.id === "ollama_local");
    if (!prof || !prof.model || (!prof.has_key && !localFree)) {
      toast("API 模式下 10% 超轻预蒸需要先配置模型与 API Key（也可切回反重力模式一键复制指令，或直接点「0-Token 秒速直读」！）");
      return;
    }
    if (prof.is_trial) {
      toast("🎁 公益试玩线路暂不支持 10% 批量预蒸，推荐直接点「⚡ 0-Token 秒速直读」或去「🔌 API 接入」领自己的免费 Key！");
      return;
    }
  }

  const playerRole = document.getElementById("nvRole")?.value || "";
  const extraNote = document.getElementById("nvNote")?.value || "";
  const targetChars = Number(document.getElementById("nvDrChars")?.value || 12000);
  const box = document.getElementById("nvDistillBox");
  NOVEL_DISTILLING = true;
  if (box) {
    box.style.display = "block";
    box.innerHTML = `<strong>${useAgyLight ? "🌌 正在切幕并生成「反重力 10% 超轻预蒸」精炼指令…" : (useLightLlm ? "✨ 正在执行 10% 超轻预蒸（仅提炼防 OOC 总纲与伏笔红线）…" : "🚀 正在纯 Python 毫秒切幕并构建 0-Token 极速直读世界线…")}</strong>`;
  }
  try {
    const res = await api("/api/novel/direct_read_create", {
      novel_id: novelId,
      target_chars_per_act: targetChars,
      player_role: playerRole,
      extra_note: extraNote,
      use_light_llm: Boolean(useLightLlm && apiModeOn),
      build_agy_prompt: useAgyLight,
    });
    NOVEL_DISTILLING = false;
    if (useAgyLight && res.agy_prompt && typeof _copyText === "function") {
      await _copyText(res.agy_prompt).catch(() => {});
    }
    if (typeof refresh === "function") await refresh(true).catch(() => {});
    if (useAgyLight && res.agy_prompt) {
      window._LAST_DR_AGY_PROMPT = res.agy_prompt;
      const msg = `已生成完整五件套骨架（导演卡 + 总纲世界书 + ${res.acts_count}幕剧本 + 主角人设 + 专属文风）并复制「🌌 反重力 10% 超轻预蒸指令」到剪贴板！去对话窗口 Ctrl+V 回车即可 1 轮精修完毕！`;
      toast(`📋 ${msg}`, 6000);
      const freshBox = document.getElementById("nvDistillBox");
      if (freshBox) {
        freshBox.style.display = "block";
        freshBox.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="color:var(--green);">📋 ${esc(msg)}</strong>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button class="btn sm" onclick="if(window._LAST_DR_AGY_PROMPT && typeof _copyText==='function'){_copyText(window._LAST_DR_AGY_PROMPT);toast('已重新复制反重力 10% 预蒸指令');}">📋 重新复制指令</button>
              ${res.scenario_id ? `<button class="btn sm primary" onclick="startScenario('${escJs(res.scenario_id)}')">▶ 先直接开玩</button>` : ""}
            </div>
          </div>
        `;
      }
      return;
    }
    const modeTag = res.mode === "light_llm" ? "10% 超轻预蒸 + 90% 边跑边蒸" : "0-Token 纯直读边跑边蒸";
    const cov = res.coverage || {};
    const readyCh = Number(cov.ready_chapters || res.chapters_count || 0);
    const totalCh = Number(cov.total_chapters || readyCh || 0);
    const actsN = Number(cov.act_count || res.acts_count || 0);
    const covLabel = `已就绪 ${readyCh} 章 / 全书 ${totalCh} 章 · 覆盖至第 ${actsN} 幕`;
    const msg = `极速直读五件套就绪（${modeTag}）：${covLabel}，已自动生成专属主角人设与原著文风预设！`;
    toast(`⚡ ${msg}`, 5000);
    const freshBox = document.getElementById("nvDistillBox");
    if (freshBox) {
      freshBox.style.display = "block";
      freshBox.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <strong style="color:var(--green);">⚡ ${esc(msg)}</strong>
          ${res.scenario_id ? `<button class="btn sm primary" onclick="startScenario('${escJs(res.scenario_id)}')">▶ 立即极速直读开局</button>` : ""}
        </div>
      `;
    }
  } catch (err) {
    NOVEL_DISTILLING = false;
    toast(`❌ 极速直读建局失败：${err.message || err}`);
    if (box) box.innerHTML = `<strong style="color:var(--red);">❌ 极速直读建局失败：${esc(err.message || err)}</strong>`;
  }
}

async function archiveEarlyFloorsDossier() {
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const sess = _d && _d.active_session;
  if (!sess) return toast("当前没有激活会话");
  const total = (sess.messages || []).length;
  const keepDefault = total > 80 ? 40 : 24;
  const rawKeep = prompt(
    `🗜️ 压缩旧剧情（当前会话共 ${total} 楼）\n将旧对话提炼进长期记忆以省 Token，不删除原记录。\n\n请输入希望在下方保持直显的最近楼层数（最少可填 1，建议保留 6 楼以上保证文风连贯；点「取消」不会做任何改动）：`,
    String(keepDefault)
  );
  if (rawKeep === null) return;
  const parsedKeep = Number(rawKeep);
  const keepRecent = Number.isFinite(parsedKeep) && parsedKeep >= 1 ? Math.floor(parsedKeep) : keepDefault;
  try {
    const res = await api("/api/session/archive_dossier", {
      session_id: sess.id,
      keep_recent: keepRecent,
    });
    toast(`🗜️ 已压缩 ${res.label}（共 ${res.archived_count} 楼）进长期记忆回忆录，省 Token 且保留原记录！`, 4800);
    if (typeof refresh === "function") await refresh(true);
  } catch (err) {
    toast(`压缩旧剧情提示：${err.message || err}`);
  }
}

let MICRO_DISTILLING = false;
const _AUTO_MICRO_TRIED = new Set();
const _PREFETCH_TRIGGERED = new Set();

const _PREFETCH_UI = {
  sessionId: "",
  pollTimer: null,
  inFlight: false,
  status: null,
  config: null,
};

function _getDefaultPrefetchConfig() {
  return {
    enabled: true,
    auto_micro_distill_on_enter: true,
    lookahead_steps: 1,
    workshop_initial_acts: 3,
    cooldown_sec_on_rate_limit: 30,
  };
}

function _isPrefetchConfigReady() {
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const fromData = _d && _d.config && _d.config.distill_prefetch;
  const fromStatus = _PREFETCH_UI.status && _PREFETCH_UI.status.config;
  return Boolean(
    (fromData && typeof fromData === "object")
    || (_PREFETCH_UI.config && typeof _PREFETCH_UI.config === "object")
    || (fromStatus && typeof fromStatus === "object")
  );
}

function _clearAutoDistillCachesOnConfigChange(prevCfg, nextCfg) {
  if (!prevCfg || !nextCfg) return;
  if (
    Boolean(prevCfg.enabled) !== Boolean(nextCfg.enabled)
    || (prevCfg.auto_micro_distill_on_enter !== false) !== (nextCfg.auto_micro_distill_on_enter !== false)
  ) {
    _AUTO_MICRO_TRIED.clear();
    _PREFETCH_TRIGGERED.clear();
  }
}

function _getEffectivePrefetchConfig() {
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const fromData = _d && _d.config && _d.config.distill_prefetch;
  const fromStatus = _PREFETCH_UI.status && _PREFETCH_UI.status.config;
  return Object.assign(
    _getDefaultPrefetchConfig(),
    fromData && typeof fromData === "object" ? fromData : {},
    fromStatus && typeof fromStatus === "object" ? fromStatus : {},
    _PREFETCH_UI.config && typeof _PREFETCH_UI.config === "object" ? _PREFETCH_UI.config : {}
  );
}

function isNovelDirectReadSession(sess) {
  if (!sess || typeof sess !== "object") return false;
  const sc = sess.scenario;
  if (!sc || !Array.isArray(sc.acts) || !sc.acts.length) return false;
  return Boolean(sc.direct_read_mode);
}

function _isSessionAllFutureActsDistilled(sess) {
  if (!isNovelDirectReadSession(sess)) return false;
  const sc = sess.scenario;
  if (sc.has_more_acts) return false;
  const acts = sc.acts;
  let curIdx = acts.findIndex(a => a && a.status === "active");
  if (curIdx < 0) curIdx = 0;
  const later = acts.slice(curIdx + 1).filter(a => a && typeof a === "object");
  return later.every(a => Boolean(a.micro_distilled));
}

function stopPrefetchStatusPoll() {
  if (_PREFETCH_UI.pollTimer) {
    clearTimeout(_PREFETCH_UI.pollTimer);
    _PREFETCH_UI.pollTimer = null;
  }
}

function getPrefetchPillSummary(statusObj, cfgObj) {
  const cfg = Object.assign(_getDefaultPrefetchConfig(), cfgObj || {});
  const enabled = statusObj && typeof statusObj.enabled === "boolean"
    ? statusObj.enabled
    : Boolean(cfg.enabled);
  const items = statusObj && Array.isArray(statusObj.items) ? statusObj.items : [];
  const cachedCount = statusObj && Number.isFinite(Number(statusObj.cached_count))
    ? Number(statusObj.cached_count)
    : items.filter(it => it && it.status === "ready").length;
  const totalActs = statusObj && Number.isFinite(Number(statusObj.total_acts))
    ? Number(statusObj.total_acts)
    : 0;
  const cfgSummary = `提前 ${cfg.lookahead_steps} 幕 · 首蒸 ${cfg.workshop_initial_acts} 幕 · 冷却 ${cfg.cooldown_sec_on_rate_limit}s`;
  const cacheSummary = totalActs > 0
    ? `已缓存 ${cachedCount}/${totalActs} 幕`
    : `已缓存 ${cachedCount} 幕`;

  let text = "⚡ 预蒸待机";
  let stateCls = "pf-idle";
  let running = false;
  let extraNote = "";

  if (!enabled) {
    text = "💤 预蒸已关";
    stateCls = "pf-off";
    extraNote = "总开关已关闭，纯直读不消耗后台 Token";
  } else {
    const runItem = items.find(it => it && it.status === "running");
    const failItem = items.find(it => it && it.status === "failed");
    const cdItem = items.find(it => it && it.status === "cooldown");
    const readyItem = items.find(it => it && it.status === "ready");
    if (runItem) {
      const actNum = Number(runItem.act_idx) + 1;
      text = `⏳ 预蒸中（第 ${actNum} 幕）`;
      stateCls = "pf-running";
      running = true;
      extraNote = `正在后台预蒸：${runItem.title || ("第 " + actNum + " 幕")}`;
    } else if (failItem) {
      text = "⚠️ 预蒸失败";
      stateCls = "pf-failed";
      extraNote = failItem.error ? `失败原因：${failItem.error}` : "可点击打开设置重试";
    } else if (cdItem) {
      text = "⚠️ 预蒸失败";
      stateCls = "pf-failed";
      extraNote = `触发限流冷却中（约 ${Math.ceil(Number(cdItem.retry_after || 0))} 秒后恢复）`;
    } else if (readyItem) {
      text = "⚡ 下幕已就绪";
      stateCls = "pf-ready";
      extraNote = `下一幕已就绪：${readyItem.title || ("第 " + (Number(readyItem.act_idx) + 1) + " 幕")}`;
    } else {
      text = items.length ? "⚡ 下幕待预蒸" : "⚡ 下幕已就绪";
      stateCls = items.length ? "pf-idle" : "pf-ready";
      extraNote = items.length ? "点击可调整设置或立即预蒸下一幕" : "当前已在末幕或全部后续幕已就绪";
    }
  }

  const applicable = !(statusObj && statusObj.applicable === false);
  const allDistilled = Boolean(statusObj && statusObj.all_distilled);
  const hidden = !applicable || allDistilled;

  const title = [
    `后台预蒸馏：${text}`,
    `${cacheSummary}｜配置：${cfgSummary}`,
    extraNote,
    "点击展开预蒸馏开关与详细设置",
  ].filter(Boolean).join("\n");

  return { text, stateCls, title, running, enabled, applicable, allDistilled, hidden, cachedCount, totalActs, cfg };
}

function _applyPrefetchPillDom() {
  const pills = document.querySelectorAll('[data-prefetch-pill="1"]');
  if (!pills.length) return;
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const sess = _d && _d.active_session;
  const info = getPrefetchPillSummary(_PREFETCH_UI.status, _getEffectivePrefetchConfig());
  const hidePill = !isNovelDirectReadSession(sess) || _isSessionAllFutureActsDistilled(sess) || info.hidden;
  pills.forEach(el => {
    if (hidePill) {
      el.style.display = "none";
      return;
    }
    el.style.display = "";
    el.textContent = info.text;
    el.title = info.title;
    el.classList.remove("pf-off", "pf-running", "pf-ready", "pf-failed", "pf-idle");
    el.classList.add(info.stateCls);
  });
}

function renderPrefetchPillHtml(sess) {
  if (!isNovelDirectReadSession(sess) || _isSessionAllFutureActsDistilled(sess)) return "";
  const st = (_PREFETCH_UI.sessionId === sess.id) ? _PREFETCH_UI.status : null;
  const info = getPrefetchPillSummary(st, _getEffectivePrefetchConfig());
  if (info.hidden) return "";
  return `<button type="button" class="btn sm prefetch-pill ${info.stateCls}" data-prefetch-pill="1" title="${esc(info.title)}" onclick="openPrefetchConfigModal()">${esc(info.text)}</button>`;
}

async function syncPrefetchStatusForSession(sessionId, forceFetch = false) {
  const sid = String(sessionId || "").trim();
  if (!sid) {
    _PREFETCH_UI.sessionId = "";
    _PREFETCH_UI.status = null;
    stopPrefetchStatusPoll();
    return null;
  }
  const switched = _PREFETCH_UI.sessionId !== sid;
  if (switched) {
    _PREFETCH_UI.sessionId = sid;
    _PREFETCH_UI.status = null;
    stopPrefetchStatusPoll();
  }
  if (_PREFETCH_UI.inFlight && !forceFetch) return _PREFETCH_UI.status;
  _PREFETCH_UI.inFlight = true;
  try {
    const res = await fetch(`/api/novel/prefetch_status?session_id=${encodeURIComponent(sid)}`, { cache: "no-store" });
    if (!res.ok) return _PREFETCH_UI.status;
    const data = await res.json();
    if (_PREFETCH_UI.sessionId !== sid) return null;
    _PREFETCH_UI.status = data;
    if (data && data.config && typeof data.config === "object") {
      _PREFETCH_UI.config = Object.assign(_getDefaultPrefetchConfig(), data.config);
      const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
      if (_d && _d.config) _d.config.distill_prefetch = Object.assign({}, _PREFETCH_UI.config);
    }
    _applyPrefetchPillDom();
    const info = getPrefetchPillSummary(data, _getEffectivePrefetchConfig());
    stopPrefetchStatusPoll();
    if (!info.hidden && info.running && _PREFETCH_UI.sessionId === sid) {
      _PREFETCH_UI.pollTimer = setTimeout(() => {
        syncPrefetchStatusForSession(sid, true).catch(() => {});
      }, 3500);
    }
    return data;
  } catch (_) {
    return _PREFETCH_UI.status;
  } finally {
    _PREFETCH_UI.inFlight = false;
  }
}

function triggerActPrefetchSilent(sessionId, actIdx = null) {
  if (!sessionId) return Promise.resolve(null);
  const payload = { session_id: sessionId };
  if (actIdx !== null && actIdx !== undefined) payload.act_idx = Number(actIdx);
  return fetch("/api/novel/prefetch_trigger", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  })
    .then(r => r.json().catch(() => null))
    .then(data => {
      if (_PREFETCH_UI.sessionId === sessionId || !data || data.ok) {
        syncPrefetchStatusForSession(sessionId, true).catch(() => {});
      }
      return data;
    })
    .catch(() => null);
}

function _ensurePrefetchConfigModal() {
  let el = document.getElementById("prefetchConfigModal");
  if (el) return el;
  el = document.createElement("div");
  el.id = "prefetchConfigModal";
  el.className = "modal-backdrop prefetch-modal-backdrop";
  el.innerHTML = `
    <div class="modal prefetch-modal-card" role="dialog" aria-modal="true" aria-labelledby="pfModalTitle">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <h2 id="pfModalTitle" style="font-size:15.5px;margin:0;">⚡ 后台预蒸馏设置</h2>
        <button type="button" class="btn sm" onclick="closePrefetchConfigModal()">✕</button>
      </div>
      <div id="pfModalSummary" style="font-size:12px;color:var(--text-muted);line-height:1.5;">正在读取配置…</div>
      <label class="pf-toggle-row">
        <input id="pfCfgEnabled" type="checkbox" />
        <div>
          <div style="font-size:13px;font-weight:600;color:var(--text);">启用后台自动预蒸馏</div>
          <div style="font-size:11.5px;color:var(--text-muted);">关闭后切回纯直读，不再后台消耗 Token</div>
        </div>
      </label>
      <label class="pf-toggle-row">
        <input id="pfCfgAutoEnter" type="checkbox" />
        <div>
          <div style="font-size:13px;font-weight:600;color:var(--text);">进入新的一幕时自动蒸一次本幕</div>
          <div style="font-size:11.5px;color:var(--text-muted);">关闭后切入未蒸馏幕或换幕时不再隐式微蒸馏，仅保留手动触发</div>
        </div>
      </label>
      <div class="pf-fields-grid">
        <div class="form-row">
          <label for="pfCfgLookahead">提前预蒸幕数（1～3）</label>
          <input id="pfCfgLookahead" type="number" min="1" max="3" step="1" value="1" />
          <div class="pf-field-hint">当前幕游玩时，自动提前蒸馏后续几幕</div>
        </div>
        <div class="form-row">
          <label for="pfCfgInitialActs">首蒸幕数（1～5）</label>
          <input id="pfCfgInitialActs" type="number" min="1" max="5" step="1" value="3" />
          <div class="pf-field-hint">新开书 / 创意工坊首次批量预蒸幕数</div>
        </div>
        <div class="form-row" style="grid-column:1 / -1;">
          <label for="pfCfgCooldown">限流退避冷却秒数（10～300）</label>
          <input id="pfCfgCooldown" type="number" min="10" max="300" step="5" value="30" />
          <div class="pf-field-hint">触发 API 429 限流后静默退避等待秒数</div>
        </div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:4px;">
        <button type="button" class="btn sm" id="pfModalTriggerBtn" onclick="triggerNextActPrefetchFromModal()">⚡ 立即预蒸下一幕</button>
        <div style="display:flex;gap:8px;">
          <button type="button" class="btn sm" onclick="closePrefetchConfigModal()">取消</button>
          <button type="button" class="btn sm primary" id="pfModalSaveBtn" onclick="savePrefetchConfigFromModal()">💾 保存设置</button>
        </div>
      </div>
    </div>
  `;
  el.addEventListener("click", ev => {
    if (ev.target === el) closePrefetchConfigModal();
  });
  document.body.appendChild(el);
  return el;
}

function closePrefetchConfigModal() {
  const el = document.getElementById("prefetchConfigModal");
  if (el) el.classList.remove("open");
}

function _fillPrefetchConfigModal(cfg) {
  const c = Object.assign(_getDefaultPrefetchConfig(), cfg || {});
  const en = document.getElementById("pfCfgEnabled");
  const ae = document.getElementById("pfCfgAutoEnter");
  const la = document.getElementById("pfCfgLookahead");
  const ia = document.getElementById("pfCfgInitialActs");
  const cd = document.getElementById("pfCfgCooldown");
  if (en) en.checked = Boolean(c.enabled);
  if (ae) ae.checked = c.auto_micro_distill_on_enter !== false;
  if (la) la.value = String(c.lookahead_steps);
  if (ia) ia.value = String(c.workshop_initial_acts);
  if (cd) cd.value = String(c.cooldown_sec_on_rate_limit);
  const sum = document.getElementById("pfModalSummary");
  if (sum) {
    const info = getPrefetchPillSummary(_PREFETCH_UI.status, c);
    const cacheText = info.totalActs > 0 ? `已缓存 ${info.cachedCount}/${info.totalActs} 幕` : `已缓存 ${info.cachedCount} 幕`;
    sum.textContent = `当前状态：${info.text} · ${cacheText}`;
  }
}

async function openPrefetchConfigModal() {
  const modal = _ensurePrefetchConfigModal();
  _fillPrefetchConfigModal(_getEffectivePrefetchConfig());
  modal.classList.add("open");
  try {
    const res = await fetch("/api/novel/prefetch_config", { cache: "no-store" });
    if (res.ok) {
      const data = await res.json();
      const cfg = (data && data.distill_prefetch) ? data.distill_prefetch : data;
      _PREFETCH_UI.config = Object.assign(_getDefaultPrefetchConfig(), cfg || {});
      const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
      if (_d && _d.config) _d.config.distill_prefetch = Object.assign({}, _PREFETCH_UI.config);
      _fillPrefetchConfigModal(_PREFETCH_UI.config);
      _applyPrefetchPillDom();
    }
  } catch (_) {}
}

async function savePrefetchConfigFromModal() {
  const btn = document.getElementById("pfModalSaveBtn");
  const enabled = Boolean(document.getElementById("pfCfgEnabled")?.checked);
  const autoEnterEl = document.getElementById("pfCfgAutoEnter");
  const autoEnter = autoEnterEl ? Boolean(autoEnterEl.checked) : true;
  const lookahead = parseInt(document.getElementById("pfCfgLookahead")?.value || "1", 10);
  const initialActs = parseInt(document.getElementById("pfCfgInitialActs")?.value || "3", 10);
  const cooldown = parseInt(document.getElementById("pfCfgCooldown")?.value || "30", 10);
  if (!Number.isFinite(lookahead) || lookahead < 1 || lookahead > 3) {
    return toast("提前预蒸幕数需在 1～3 之间");
  }
  if (!Number.isFinite(initialActs) || initialActs < 1 || initialActs > 5) {
    return toast("首蒸幕数需在 1～5 之间");
  }
  if (!Number.isFinite(cooldown) || cooldown < 10 || cooldown > 300) {
    return toast("限流退避冷却秒数需在 10～300 之间");
  }
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/novel/prefetch_config", {
      enabled,
      auto_micro_distill_on_enter: autoEnter,
      lookahead_steps: lookahead,
      workshop_initial_acts: initialActs,
      cooldown_sec_on_rate_limit: cooldown,
    });
    const cfg = (res && res.distill_prefetch) ? res.distill_prefetch : {
      enabled,
      auto_micro_distill_on_enter: autoEnter,
      lookahead_steps: lookahead,
      workshop_initial_acts: initialActs,
      cooldown_sec_on_rate_limit: cooldown,
    };
    const prevCfg = _getEffectivePrefetchConfig();
    _PREFETCH_UI.config = Object.assign(_getDefaultPrefetchConfig(), cfg);
    _clearAutoDistillCachesOnConfigChange(prevCfg, _PREFETCH_UI.config);
    const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
    if (_d && _d.config) _d.config.distill_prefetch = Object.assign({}, _PREFETCH_UI.config);
    if (!enabled) {
      stopPrefetchStatusPoll();
      if (_PREFETCH_UI.status) _PREFETCH_UI.status.enabled = false;
    }
    const sid = _d && _d.active_session && _d.active_session.id;
    if (sid) await syncPrefetchStatusForSession(sid, true);
    else _applyPrefetchPillDom();
    if (typeof ACTIVE_TAB !== "undefined" && ACTIVE_TAB === "settings" && typeof renderSettings === "function") {
      renderSettings();
    }
    if (typeof _syncTopbarActPopoverIfOpen === "function") {
      _syncTopbarActPopoverIfOpen();
    }
    closePrefetchConfigModal();
    toast(enabled ? "✅ 预蒸馏设置已保存" : "💤 已关闭后台自动预蒸馏");
  } catch (err) {
    toast(`保存失败：${err.message || err}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

window.syncPrefetchConfigFromExternal = function(cfg) {
  const prevCfg = _getEffectivePrefetchConfig();
  const merged = Object.assign(_getDefaultPrefetchConfig(), cfg && typeof cfg === "object" ? cfg : {});
  _PREFETCH_UI.config = merged;
  _clearAutoDistillCachesOnConfigChange(prevCfg, merged);
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  if (_d && _d.config) _d.config.distill_prefetch = Object.assign({}, merged);
  if (!merged.enabled) {
    stopPrefetchStatusPoll();
    if (_PREFETCH_UI.status) _PREFETCH_UI.status.enabled = false;
  }
  _applyPrefetchPillDom();
  if (document.getElementById("prefetchConfigModal")) {
    _fillPrefetchConfigModal(merged);
  }
};

async function triggerNextActPrefetchFromModal() {
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const sess = _d && _d.active_session;
  if (!sess || !sess.id) return toast("当前没有激活的小说直读会话");
  const curCfg = _getEffectivePrefetchConfig();
  if (!curCfg.enabled) {
    toast("后台预蒸馏总开关已关闭，请先勾选开启并点击「保存设置」");
    return;
  }
  const btn = document.getElementById("pfModalTriggerBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await triggerActPrefetchSilent(sess.id);
    await syncPrefetchStatusForSession(sess.id, true);
    _fillPrefetchConfigModal(_getEffectivePrefetchConfig());
    if (res && res.enabled === false) {
      toast("后台预蒸馏总开关已关闭，请先开启并保存");
    } else if (res && Array.isArray(res.items) && res.items.some(it => it && it.status === "running")) {
      toast("⏳ 已触发后台预蒸馏下一幕");
    } else if (res && Array.isArray(res.items) && res.items.length && res.items.every(it => it && it.status === "ready")) {
      toast("⚡ 下一幕已就绪，无需重复预蒸");
    } else {
      toast("已刷新预蒸馏状态");
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _waitForPrefetchTask(taskId, timeoutMs = 120000) {
  return new Promise(resolve => {
    let settled = false;
    let es = null;
    let pollTimer = null;
    const started = Date.now();
    const finish = status => {
      if (settled) return;
      settled = true;
      if (es) {
        try { es.close(); } catch (_) {}
        es = null;
      }
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      resolve(status);
    };
    const pollStatus = () => {
      if (settled) return;
      if (Date.now() - started > timeoutMs) return finish("timeout");
      fetch(`/api/task/status?events=0&task_id=${encodeURIComponent(taskId)}`, { cache: "no-store" })
        .then(r => r.json())
        .then(st => {
          if (settled) return;
          if (!st || !st.found) return finish("missing");
          if (st.status && st.status !== "running") return finish(st.status);
          pollTimer = setTimeout(pollStatus, 900);
        })
        .catch(() => {
          if (!settled) pollTimer = setTimeout(pollStatus, 1400);
        });
    };

    if (typeof EventSource === "function") {
      try {
        es = new EventSource(`/api/task/stream?task_id=${encodeURIComponent(taskId)}`);
        es.onmessage = ev => {
          if (settled) return;
          try {
            const data = JSON.parse(ev.data || "{}");
            if (data.type === "done") return finish("done");
            if (data.type === "error") return finish("error");
          } catch (_) {}
        };
        es.onerror = () => {
          if (es) {
            try { es.close(); } catch (_) {}
            es = null;
          }
          pollStatus();
        };
        return;
      } catch (_) {}
    }
    pollStatus();
  });
}

async function microDistillCurrentAct(force = false, opts = {}) {
  const silent = Boolean(opts && opts.silent);
  if (MICRO_DISTILLING) {
    if (!silent) toast("正在微蒸馏当前幕，请稍候…");
    return null;
  }
  const _d = (typeof DATA !== "undefined" && DATA) ? DATA : window.DATA;
  const sess = _d && _d.active_session;
  const sc = sess && sess.scenario;
  if (!sess || !sc || !Array.isArray(sc.acts)) {
    if (!silent) toast("当前会话未绑定直读剧本");
    return null;
  }
  const activeAct = sc.acts.find(a => a && a.status === "active");
  if (!activeAct) {
    if (!silent) toast("当前没有进行中的幕");
    return null;
  }
  const actId = opts.actId || activeAct.id || "";
  if (typeof getActiveApiProfile === "function") {
    const prof = getActiveApiProfile();
    const localFree = typeof isLocalNoKeyProfile === "function" ? isLocalNoKeyProfile(prof) : (prof && prof.id === "ollama_local");
    if (!prof || !prof.model || (!prof.has_key && !localFree)) {
      if (!silent) toast("单幕微蒸馏需要先在「🔌 API 接入」配置模型（未配置时可继续纯直读游玩）");
      return null;
    }
  }
  MICRO_DISTILLING = true;
  if (!silent) {
    toast(force ? `🔄 正在重新微蒸馏「${activeAct.title}」…` : `✨ 正在微蒸馏「${activeAct.title}」（自适应蝴蝶效应 + 增量沉淀世界书）…`, 4000);
  }
  try {
    let res = await api("/api/novel/micro_distill_act", {
      session_id: sess.id,
      act_id: actId,
      force: Boolean(force),
    });
    MICRO_DISTILLING = false;
    if (res && res.attached && res.task_id) {
      MICRO_DISTILLING = true;
      if (!silent) toast("⏳ 正在接管后台预蒸馏进度…", 3500);
      const taskStatus = await _waitForPrefetchTask(res.task_id);
      if (taskStatus === "done") {
        res = await api("/api/novel/micro_distill_act", {
          session_id: sess.id,
          act_id: actId,
          force: false,
        });
      } else {
        MICRO_DISTILLING = false;
        if (!silent) toast("后台预蒸馏暂未完成，已静默降级为纯直读，可随时重试", 4000);
        return res;
      }
      MICRO_DISTILLING = false;
    }
    if (res && res.ok && !res.skipped) {
      const ops = res.lore_ops_applied || {};
      const addN = Number(ops.added || 0);
      const updN = Number(ops.updated || 0);
      const loreMsg = (addN || updN) ? `，世界书 +${addN} 新增 / ${updN} 更新` : "";
      toast(`✨ 本幕「${res.act_title || activeAct.title}」微蒸馏完成${loreMsg}（已写入剧本持久化）`, 4200);
      if (typeof refresh === "function") await refresh(true).catch(() => {});
      if (sc.direct_read_mode && (sc.source_novel_id || sc.source_novel) && !_isSessionAllFutureActsDistilled(sess)) triggerActPrefetchSilent(sess.id);
    } else if (res && res.fallback && !silent) {
      toast(res.error || "微蒸馏暂未完成，已静默降级为纯直读，可随时重试", 4500);
    }
    return res;
  } catch (err) {
    MICRO_DISTILLING = false;
    if (!silent) toast(`微蒸馏已静默降级：${err.message || err}`);
    return null;
  }
}

function maybeAutoMicroDistill(sess) {
  if (!sess || !sess.scenario || MICRO_DISTILLING) return;
  const sc = sess.scenario;
  if (!sc.direct_read_mode) return;
  if (!_isPrefetchConfigReady()) return;
  const pfCfg = _getEffectivePrefetchConfig();
  const activeAct = (sc.acts || []).find(a => a && a.status === "active");
  if (pfCfg.enabled && activeAct && (sc.source_novel_id || sc.source_novel) && activeAct.micro_distilled && !_isSessionAllFutureActsDistilled(sess)) {
    const _pfKey = `${sess.id}:${activeAct.id || activeAct.title}`;
    if (!_PREFETCH_TRIGGERED.has(_pfKey)) {
      _PREFETCH_TRIGGERED.add(_pfKey);
      triggerActPrefetchSilent(sess.id);
    }
  }
  if (pfCfg.auto_micro_distill_on_enter === false) return;
  if (!activeAct || activeAct.micro_distilled || activeAct.micro_distill_status === "fallback") return;
  const key = `${sess.id}:${activeAct.id || activeAct.title}`;
  if (_AUTO_MICRO_TRIED.has(key)) return;
  if (typeof getActiveApiProfile === "function") {
    const prof = getActiveApiProfile();
    const localFree = typeof isLocalNoKeyProfile === "function" ? isLocalNoKeyProfile(prof) : (prof && prof.id === "ollama_local");
    if (!prof || !prof.model || (!prof.has_key && !localFree)) return;
  }
  _AUTO_MICRO_TRIED.add(key);
  microDistillCurrentAct(false, { silent: true, actId: activeAct.id }).catch(() => {});
}
