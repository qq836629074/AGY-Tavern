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
    const msg = `极速直读五件套就绪（${modeTag}）：全书 ${res.chapters_count} 章已切为 ${res.acts_count} 幕，已自动生成专属主角人设与原著文风预设！`;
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
    `当前会话共 ${total} 楼。\n将把早期未归档楼层浓缩沉淀为「📜 活存档回忆录」卷宗词条（原楼层 100% 保留不删除）。\n\n请输入希望在下方保持直显的最近楼层数：`,
    String(keepDefault)
  );
  if (rawKeep === null) return;
  const keepRecent = Math.max(6, Number(rawKeep) || keepDefault);
  try {
    const res = await api("/api/session/archive_dossier", {
      session_id: sess.id,
      keep_recent: keepRecent,
    });
    toast(`📚 已归档 ${res.label}（共 ${res.archived_count} 楼）进活存档回忆录世界书，长对话更省流更流畅！`, 4800);
    if (typeof refresh === "function") await refresh(true);
  } catch (err) {
    toast(`归档提示：${err.message || err}`);
  }
}

let MICRO_DISTILLING = false;
const _AUTO_MICRO_TRIED = new Set();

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
    const res = await api("/api/novel/micro_distill_act", {
      session_id: sess.id,
      act_id: actId,
      force: Boolean(force),
    });
    MICRO_DISTILLING = false;
    if (res && res.ok && !res.skipped) {
      const ops = res.lore_ops_applied || {};
      const addN = Number(ops.added || 0);
      const updN = Number(ops.updated || 0);
      const loreMsg = (addN || updN) ? `，世界书 +${addN} 新增 / ${updN} 更新` : "";
      toast(`✨ 本幕「${res.act_title || activeAct.title}」微蒸馏完成${loreMsg}（已写入剧本持久化）`, 4200);
      if (typeof refresh === "function") await refresh(true).catch(() => {});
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
  const activeAct = (sc.acts || []).find(a => a && a.status === "active");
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
