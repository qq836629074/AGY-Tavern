// AGY-Tavern: Universal AI Copilot Drawer (like Antigravity console for API mode)

let COPILOT_OPEN = false;
let COPILOT_STREAMING = false;
let COPILOT_ABORT = null;
let COPILOT_HISTORY = []; // [{role:'user'|'assistant', content:string, tools?:[], thinking?:string, attachments?:[]}]
let COPILOT_ATTACHMENTS = []; // [{kind:'image'|'file', name, mime, size, data_url?, content?}]

const COPILOT_TOOL_LABELS = {
  get_overview: "读取酒馆全局概览",
  read_item: "读取详情数据",
  start_session: "开启新剧场存档",
  switch_session: "切换当前存档",
  delete_session: "删除存档",
  update_session_state: "修改当前局状态/设置",
  manage_tree: "操作世界树/SL存档",
  edit_floor: "编辑楼层正文",
  upsert_entity: "新增/更新图鉴角色",
  delete_entity: "移出图鉴角色",
  update_player_profile: "更新玩家档案",
  save_character: "创建/编辑角色卡",
  delete_character: "删除角色卡",
  save_scenario: "创建/编辑剧本",
  delete_scenario: "删除剧本",
  save_lorebook: "创建/保存世界书",
  upsert_lore_entry: "新增/更新世界书词条",
  delete_lore_entry: "删除世界书词条",
  delete_lorebook: "删除世界书",
  save_directive: "新增/更新导演规则",
  delete_directive: "删除导演规则",
  save_persona: "创建/更新主角人设",
  save_preset: "创建/更新文风预设",
  delete_preset: "删除文风预设",
  distill_novel: "API 蒸馏小说章节",
  auto_populate_visuals: "自动搜索立绘与场景配图",
  customize_inspector: "自定义右栏布局与快捷按钮",
};

function isCopilotAgyDirect() {
  const apiOn = typeof isApiMode === "function" && isApiMode();
  if (apiOn) return false;
  const d = (typeof DATA !== "undefined" && DATA) ? DATA : (window.DATA || null);
  return Boolean(d && d.agy_cli && d.agy_cli.effective_direct);
}

function isCopilotAvailable() {
  return (typeof isApiMode === "function" && isApiMode()) || isCopilotAgyDirect();
}

function syncCopilotVisibility() {
  const show = isCopilotAvailable();
  const mobBtn = document.getElementById("mobileCopilotBtn");
  if (mobBtn) mobBtn.style.display = show ? "inline-flex" : "none";
  if (window.MascotPetUI && typeof window.MascotPetUI.sync === "function") {
    window.MascotPetUI.sync(show);
  } else {
    const fab = document.getElementById("copilotFab");
    if (fab) fab.style.display = show ? "inline-flex" : "none";
  }
  if (!show && COPILOT_OPEN) toggleCopilotDrawer(false);
}

function toggleCopilotDrawer(forceState = null) {
  COPILOT_OPEN = forceState === null ? !COPILOT_OPEN : Boolean(forceState);
  const drawer = document.getElementById("copilotDrawer");
  if (!drawer) return;
  drawer.classList.toggle("open", COPILOT_OPEN);
  if (window.MascotPetUI && typeof window.MascotPetUI.onDrawerChange === "function") {
    window.MascotPetUI.onDrawerChange(COPILOT_OPEN);
  }
  if (COPILOT_OPEN) {
    renderCopilotMessages();
    setTimeout(() => document.getElementById("copilotInput")?.focus(), 80);
  }
}

const COPILOT_HISTORY_KEY = "agy_tavern_copilot_history_v1";
const COPILOT_MAX_PERSIST = 40;

function _saveCopilotHistory() {
  try {
    const clean = COPILOT_HISTORY
      .filter(m => m && !m.streaming && (m.content || (m.tools && m.tools.length)))
      .slice(-COPILOT_MAX_PERSIST)
      .map(m => ({
        role: m.role === "user" ? "user" : "assistant",
        content: String(m.content || ""),
        thinking: m.thinking ? String(m.thinking).slice(0, 4000) : "",
        tools: Array.isArray(m.tools) ? m.tools.slice(0, 30) : [],
        attachments: Array.isArray(m.attachments)
          ? m.attachments.map(a => ({ kind: a.kind, name: a.name, mime: a.mime, size: a.size }))
          : [],
      }));
    localStorage.setItem(COPILOT_HISTORY_KEY, JSON.stringify(clean));
  } catch (_) {
    // ignore quota errors
  }
}

function _loadCopilotHistory() {
  try {
    const raw = localStorage.getItem(COPILOT_HISTORY_KEY);
    if (!raw) return;
    const arr = JSON.parse(raw);
    if (Array.isArray(arr)) {
      COPILOT_HISTORY = arr
        .filter(m => m && typeof m === "object" && (m.role === "user" || m.role === "assistant"))
        .slice(-COPILOT_MAX_PERSIST);
    }
  } catch (_) {
    // ignore corrupt storage
  }
}

_loadCopilotHistory();

function clearCopilotChat() {
  if (COPILOT_STREAMING) return;
  COPILOT_HISTORY = [];
  COPILOT_ATTACHMENTS = [];
  try { localStorage.removeItem(COPILOT_HISTORY_KEY); } catch (_) {}
  _renderCopilotAttachBar();
  renderCopilotMessages();
}

function _formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n}B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}KB`;
  return `${(n / (1024 * 1024)).toFixed(1)}MB`;
}

function _isSafeImageDataUrl(url) {
  return typeof url === "string" && /^data:image\/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i.test(url.trim());
}

function _renderCopilotAttachBar() {
  const bar = document.getElementById("copilotAttachBar");
  if (!bar) return;
  if (!COPILOT_ATTACHMENTS.length) {
    bar.style.display = "none";
    bar.innerHTML = "";
    return;
  }
  bar.style.display = "flex";
  bar.innerHTML = COPILOT_ATTACHMENTS.map((a, idx) => {
    const thumb = a.kind === "image" && _isSafeImageDataUrl(a.data_url)
      ? `<img class="copilot-attach-thumb" src="${esc(a.data_url)}" alt="${esc(a.name)}" />`
      : `<span class="copilot-attach-ico">📄</span>`;
    return `
      <div class="copilot-attach-chip" title="${esc(a.name)} (${_formatFileSize(a.size)})">
        ${thumb}
        <span class="copilot-attach-name">${esc(a.name)}</span>
        <button type="button" class="copilot-attach-rm" onclick="removeCopilotAttachment(${idx})" title="移除">✕</button>
      </div>
    `;
  }).join("");
}

function removeCopilotAttachment(idx) {
  if (idx >= 0 && idx < COPILOT_ATTACHMENTS.length) {
    COPILOT_ATTACHMENTS.splice(idx, 1);
    _renderCopilotAttachBar();
  }
}

function _readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result || ""));
    r.onerror = () => reject(new Error("读取图片失败"));
    r.readAsDataURL(file);
  });
}

function _looksLikeBinaryBytes(buf) {
  const bytes = new Uint8Array(buf);
  const sampleLen = Math.min(bytes.length, 4096);
  if (sampleLen === 0) return false;
  let ctrlCount = 0;
  for (let i = 0; i < sampleLen; i++) {
    const b = bytes[i];
    if (b === 0) return true;
    if (b < 32 && b !== 9 && b !== 10 && b !== 13) ctrlCount++;
  }
  return (ctrlCount / sampleLen) > 0.12;
}

async function _readFileAsText(file) {
  const buf = await file.arrayBuffer();
  if (_looksLikeBinaryBytes(buf)) {
    throw new Error("检测到二进制文件（如 PDF/压缩包/可执行文件），请上传纯文本（.txt/.md/.json/.csv）或图片");
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    try {
      return new TextDecoder("gb18030").decode(buf);
    } catch {
      return new TextDecoder("utf-8").decode(buf);
    }
  }
}

async function onCopilotFilesSelected(fileList) {
  if (!fileList || !fileList.length) return;
  const maxFiles = 6;
  const maxSize = 6 * 1024 * 1024;
  const maxTotalBytes = 16 * 1024 * 1024; // Keeps JSON+base64 safely below backend 25 MB limit
  const blockedBinaryExt = /\.(pdf|zip|rar|7z|gz|tar|exe|dll|msi|dmg|docx?|xlsx?|pptx?|mp3|mp4|wav|avi|mkv|sqlite|db)$/i;
  let curTotalBytes = COPILOT_ATTACHMENTS.reduce((sum, a) => sum + Number(a.size || 0), 0);

  for (const file of Array.from(fileList)) {
    if (COPILOT_ATTACHMENTS.length >= maxFiles) {
      toast(`单次最多附加 ${maxFiles} 个文件/图片`);
      break;
    }
    if (file.size > maxSize) {
      toast(`文件过大（超过 6MB）：${file.name}`);
      continue;
    }
    if (curTotalBytes + (file.size || 0) > maxTotalBytes) {
      toast(`附件总大小不能超过 16MB（已跳过：${file.name}）`);
      continue;
    }
    const isImg = /^image\/(png|jpeg|jpg|webp|gif)$/i.test(file.type || "") || /\.(png|jpe?g|webp|gif)$/i.test(file.name || "");
    if (!isImg && blockedBinaryExt.test(file.name || "")) {
      toast(`暂不支持直接读取二进制文件：${file.name}（请转换为文本或截图）`);
      continue;
    }
    try {
      if (isImg) {
        const dataUrl = await _readFileAsDataUrl(file);
        if (!_isSafeImageDataUrl(dataUrl)) {
          toast(`仅支持 PNG / JPG / WebP / GIF 格式图片：${file.name}`);
          continue;
        }
        COPILOT_ATTACHMENTS.push({
          kind: "image",
          name: file.name || "pasted_image.png",
          mime: file.type || "image/png",
          size: file.size || 0,
          data_url: dataUrl,
        });
        curTotalBytes += file.size || 0;
      } else {
        const txt = await _readFileAsText(file);
        COPILOT_ATTACHMENTS.push({
          kind: "file",
          name: file.name || "document.txt",
          mime: file.type || "text/plain",
          size: file.size || txt.length,
          content: txt,
        });
        curTotalBytes += file.size || txt.length;
      }
    } catch (e) {
      toast(`读取 ${file.name} 失败：${e.message || e}`);
    }
  }
  _renderCopilotAttachBar();
}

function onCopilotPaste(e) {
  const items = e?.clipboardData?.items;
  if (!items || !items.length) return;
  const files = [];
  for (const it of items) {
    if (it.kind === "file") {
      const f = it.getAsFile();
      if (f) files.push(f);
    }
  }
  if (files.length) {
    e.preventDefault();
    onCopilotFilesSelected(files);
  }
}

function onCopilotDragOver(e) {
  e.preventDefault();
}

function onCopilotDrop(e) {
  e.preventDefault();
  if (e?.dataTransfer?.files?.length) {
    onCopilotFilesSelected(e.dataTransfer.files);
  }
}

function stopCopilotStream() {
  if (COPILOT_ABORT) {
    COPILOT_ABORT.abort();
    COPILOT_ABORT = null;
  }
}

function sendCopilotQuick(text) {
  const inp = document.getElementById("copilotInput");
  if (inp) inp.value = text;
  sendCopilotMessage();
}

function _renderCopilotToolsHtml(tools) {
  if (!tools || !tools.length) return "";
  return `<div class="copilot-tools">${tools.map(t => {
    const lbl = COPILOT_TOOL_LABELS[t.tool] || t.tool;
    const stCls = t.status === "running" ? "gold" : t.ok ? "green" : "danger";
    const icon = t.status === "running" ? "⏳" : t.ok ? "✅" : "❌";
    const errNote = !t.ok && t.error ? `：${t.error}` : "";
    const tip = t.detail ? ` title="${esc(t.detail)}"` : "";
    return `<span class="tag ${stCls}"${tip}>${icon} ${esc(lbl)}${esc(errNote)}</span>`;
  }).join("")}</div>`;
}

function _renderCopilotMsgBody(m, isUser) {
  return isUser
    ? esc(m.content).replace(/\n/g, "<br/>")
    : (typeof renderRichProse === "function"
      ? renderRichProse(m.content || (m.streaming ? "正在思考并操作酒馆…" : ""))
      : esc(m.content || ""));
}

function renderCopilotMessages() {
  const box = document.getElementById("copilotMsgs");
  if (!box) return;
  const agyOn = isCopilotAgyDirect();
  const d = (typeof DATA !== "undefined" && DATA) ? DATA : (window.DATA || {});
  const prof = typeof getRoleApiProfile === "function"
    ? getRoleApiProfile("copilot")
    : (typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null);
  const sub = document.getElementById("copilotModelBadge");
  if (sub) {
    if (agyOn) {
      const m = (d.agy_cli && d.agy_cli.model) ? d.agy_cli.model : "反重力默认模型";
      sub.textContent = `🌌 ${m}`;
    } else {
      sub.textContent = prof?.model ? `⚡ ${prof.model}` : "未配置 API";
    }
  }

  if (!COPILOT_HISTORY.length) {
    box.innerHTML = `
      <div class="copilot-welcome">
        <div style="font-size:13px;font-weight:700;margin-bottom:6px;">🤖 你好！我是酒馆全能 AI 管家</div>
        <div style="font-size:12px;color:var(--text-muted);line-height:1.6;">
          全能侧边操控台：直接用自然语言吩咐我操作酒馆的任何功能——写角色卡、建剧本、补世界书、改规则、调好感、管图鉴、世界树回溯、蒸馏小说统统搞定！
        </div>
        <div class="copilot-chips">
          <button class="btn sm" onclick="sendCopilotQuick('帮我创作一张精美的原创赛博朋克女黑客角色卡（带3个开局选项）')">✨ 创作一张新角色卡</button>
          <button class="btn sm" onclick="sendCopilotQuick('查看当前激活存档的图鉴与状态，帮我总结一下现在的人物关系')">🧭 检查当前局状态与图鉴</button>
          <button class="btn sm" onclick="sendCopilotQuick('帮我新增一条全局导演规则：对话自然口语化、杜绝套路化AI腔与重复比喻')">📌 新增一条防OOC规则</button>
          <button class="btn sm" onclick="sendCopilotQuick('列出我导入的所有小说和剧本，告诉我接下来可以怎么玩')">📚 查看小说与剧本库</button>
        </div>
      </div>
    `;
    return;
  }

  box.innerHTML = COPILOT_HISTORY.map((m, i) => {
    const isUser = m.role === "user";
    const isLive = Boolean(m.streaming);
    const toolsHtml = isLive
      ? `<div id="copilotLiveTools">${_renderCopilotToolsHtml(m.tools)}</div>`
      : _renderCopilotToolsHtml(m.tools);
    const thinkHtml = isLive
      ? `<details id="copilotLiveThinkDet" class="copilot-think" style="display:${m.thinking ? "block" : "none"};"><summary id="copilotLiveThinkSum">🧠 思考过程（${(m.thinking || "").length} 字）</summary><div id="copilotLiveThinkBody">${esc(m.thinking || "")}</div></details>`
      : (m.thinking
        ? `<details class="copilot-think"><summary>🧠 思考过程（${m.thinking.length} 字）</summary><div>${esc(m.thinking)}</div></details>`
        : "");
    const bodyHtml = _renderCopilotMsgBody(m, isUser);
    const attHtml = isUser && Array.isArray(m.attachments) && m.attachments.length
      ? `<div class="copilot-msg-attachments">${m.attachments.map(a =>
          a.kind === "image" && _isSafeImageDataUrl(a.data_url)
            ? `<img class="copilot-msg-img" src="${esc(a.data_url)}" alt="${esc(a.name)}" title="${esc(a.name)}" />`
            : `<span class="tag accent">📄 ${esc(a.name)}</span>`
        ).join("")}</div>`
      : "";
    return `
      <div class="copilot-msg ${isUser ? "user" : "assistant"}" data-idx="${i}">
        ${thinkHtml}
        ${toolsHtml}
        ${attHtml}
        <div class="copilot-msg-body"${isLive ? ' id="copilotLiveBody"' : ""}>${bodyHtml}${isLive ? '<span class="stream-cursor"></span>' : ""}</div>
      </div>
    `;
  }).join("");
  box.scrollTop = box.scrollHeight;
}

function _updateCopilotStreamingDom(msg, kind) {
  const box = document.getElementById("copilotMsgs");
  const nearBottom = box ? (box.scrollHeight - box.scrollTop - box.clientHeight) < 80 : true;
  if (kind === "thinking") {
    const det = document.getElementById("copilotLiveThinkDet");
    const sum = document.getElementById("copilotLiveThinkSum");
    const body = document.getElementById("copilotLiveThinkBody");
    if (det && det.style.display === "none") det.style.display = "block";
    if (sum) sum.textContent = `🧠 思考过程（${msg.thinking.length} 字）`;
    if (body) body.textContent = msg.thinking;
  } else if (kind === "tools") {
    const wrap = document.getElementById("copilotLiveTools");
    if (wrap) wrap.innerHTML = _renderCopilotToolsHtml(msg.tools);
  } else if (kind === "delta") {
    const body = document.getElementById("copilotLiveBody");
    if (body) body.innerHTML = `${_renderCopilotMsgBody(msg, false)}<span class="stream-cursor"></span>`;
  }
  if (box && nearBottom) box.scrollTop = box.scrollHeight;
}

async function sendCopilotMessage() {
  if (COPILOT_STREAMING) return;
  const inp = document.getElementById("copilotInput");
  const rawText = (inp?.value || "").trim();
  const pendingAttachments = COPILOT_ATTACHMENTS.slice();
  if (!rawText && !pendingAttachments.length) return;
  const text = rawText || "请查看我上传的文件或图片，并协助处理。";

  const agyOn = isCopilotAgyDirect();
  if (!agyOn) {
    const prof = typeof getRoleApiProfile === "function"
      ? getRoleApiProfile("copilot")
      : (typeof getActiveApiProfile === "function" ? getActiveApiProfile() : null);
    const localFree = typeof isLocalNoKeyProfile === "function" ? isLocalNoKeyProfile(prof) : (prof && prof.id === "ollama_local");
    if (!prof || !prof.model || (!prof.has_key && !localFree)) {
      toast("请先在「🔌 API 接入」配置模型与 API Key（或开启本机反重力直连）");
      toggleCopilotDrawer(false);
      switchTab("api");
      return;
    }
  }

  const historyToSend = COPILOT_HISTORY
    .filter(m => !m.streaming && (m.content || (m.tools && m.tools.length)))
    .slice(-10)
    .map(m => {
      let c = String(m.content || "");
      if (m.role === "assistant" && m.tools && m.tools.length) {
        const tSummary = m.tools
          .map(t => `${COPILOT_TOOL_LABELS[t.tool] || t.tool}${t.detail ? `(${t.detail.slice(0, 80)})` : ""}:${t.ok ? "成功" : "失败"}`)
          .join("；");
        c = `${c}\n（上轮实际工具记录：${tSummary}）`.trim();
      }
      return { role: m.role, content: c };
    });

  inp.value = "";
  COPILOT_ATTACHMENTS = [];
  _renderCopilotAttachBar();
  COPILOT_HISTORY.push({ role: "user", content: text, attachments: pendingAttachments });
  const assistantMsg = { role: "assistant", content: "", thinking: "", tools: [], streaming: true };
  COPILOT_HISTORY.push(assistantMsg);
  COPILOT_STREAMING = true;
  COPILOT_ABORT = new AbortController();
  _updateCopilotControls();
  renderCopilotMessages();

  try {
    let didMutate = false;
    const dNow = (typeof DATA !== "undefined" && DATA) ? DATA : (window.DATA || {});
    const streamUrl = agyOn ? "/api/agy_cli/agent_stream" : "/api/llm/agent_stream";
    const reqPayload = agyOn
      ? {
          message: text,
          history: historyToSend,
          attachments: pendingAttachments,
          model: (dNow.agy_cli && dNow.agy_cli.model) || "",
          effort: (dNow.agy_cli && dNow.agy_cli.effort) || "",
        }
      : { message: text, history: historyToSend, attachments: pendingAttachments };
    await streamSsePost(
      streamUrl,
      reqPayload,
      ev => {
        if (ev.type === "thinking") {
          assistantMsg.thinking += ev.text || "";
          _updateCopilotStreamingDom(assistantMsg, "thinking");
        } else if (ev.type === "delta") {
          assistantMsg.content += ev.text || "";
          _updateCopilotStreamingDom(assistantMsg, "delta");
        } else if (ev.type === "tool_start") {
          const argBrief = ev.args ? JSON.stringify(ev.args).slice(0, 160) : "";
          assistantMsg.tools.push({ tool: ev.tool, status: "running", ok: false, detail: argBrief });
          _updateCopilotStreamingDom(assistantMsg, "tools");
          if (window.MascotPetUI) window.MascotPetUI.say(`🔧 ${COPILOT_TOOL_LABELS[ev.tool] || ev.tool}…`, 0);
        } else if (ev.type === "tool_result") {
          const item = [...assistantMsg.tools].reverse().find(x => x.tool === ev.tool && x.status === "running");
          if (item) {
            item.status = "done";
            item.ok = Boolean(ev.ok);
            item.error = ev.result?.error || "";
          }
          _updateCopilotStreamingDom(assistantMsg, "tools");
          if (ev.ok && ev.tool !== "get_overview" && ev.tool !== "read_item") {
            didMutate = true;
            if (typeof refresh === "function") {
              refresh(true).catch(() => {});
            }
          }
        } else if (ev.type === "error") {
          throw new Error(ev.error || "管家执行失败");
        } else if (ev.type === "done") {
          if (ev.mutated) didMutate = true;
          if (typeof ev.reply === "string" && ev.reply.trim()) {
            assistantMsg.content = ev.reply;
          }
        }
      },
      COPILOT_ABORT.signal
    );

    assistantMsg.streaming = false;
    if (!assistantMsg.content && assistantMsg.tools.length) {
      assistantMsg.content = "✅ 操作已执行完成！左侧界面已同步刷新。";
    }
    COPILOT_STREAMING = false;
    COPILOT_ABORT = null;
    _saveCopilotHistory();
    _updateCopilotControls();
    renderCopilotMessages();
    if (window.MascotPetUI) window.MascotPetUI.cheer(didMutate ? "✨ 酒馆操作已完成！" : "✨ 回复好啦~");
    if (didMutate && typeof refresh === "function") {
      await refresh(true).catch(() => {});
    }
  } catch (err) {
    assistantMsg.streaming = false;
    const isAbort = err && err.name === "AbortError";
    const errText = isAbort ? "⏹ 已停止本次执行。" : `❌ 执行出错：${err.message || err}`;
    if (!assistantMsg.content) {
      assistantMsg.content = errText;
    } else {
      assistantMsg.content += `\n\n${errText}`;
    }
    // Restore user's draft & attachments when request failed before receiving output
    if (!isAbort && !assistantMsg.tools.length) {
      if (inp && !inp.value && rawText) inp.value = rawText;
      if (!COPILOT_ATTACHMENTS.length && pendingAttachments.length) {
        COPILOT_ATTACHMENTS = pendingAttachments.slice();
        _renderCopilotAttachBar();
      }
    }
    COPILOT_STREAMING = false;
    COPILOT_ABORT = null;
    _saveCopilotHistory();
    if (window.MascotPetUI) window.MascotPetUI.setBusy(false);
    _updateCopilotControls();
    renderCopilotMessages();
  }
}

function _updateCopilotControls() {
  const sendBtn = document.getElementById("copilotSendBtn");
  const stopBtn = document.getElementById("copilotStopBtn");
  if (sendBtn) sendBtn.style.display = COPILOT_STREAMING ? "none" : "inline-flex";
  if (stopBtn) stopBtn.style.display = COPILOT_STREAMING ? "inline-flex" : "none";
  if (window.MascotPetUI && typeof window.MascotPetUI.setBusy === "function") {
    window.MascotPetUI.setBusy(COPILOT_STREAMING);
  }
}

function onCopilotKeydown(e) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendCopilotMessage();
  }
}
