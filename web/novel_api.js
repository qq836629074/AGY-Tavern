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
