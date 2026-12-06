/* AGY-Tavern v0.3.0 — Universal Avatar Upload (Crop/Paste/Drop) & AI Avatar Generator UI */

let AVATAR_TARGET = null; // { targetType: 'character'|'entity'|'persona', targetId, name, currentUrl, spriteUrl }
let AVATAR_PENDING_PNG_B64 = "";
let AVATAR_PENDING_RAW_DATAURL = "";
let AVATAR_GENERATING = false;
let AVATAR_GEN_MODE = "antigravity"; // "antigravity" | "api"

const AVATAR_STYLE_LABELS = {
  anime: "二次元动漫精绘（高清赛璐璐立绘、精致光影、清晰五官、干净背景、半身头像构图、无文字水印）",
  painterly: "半厚涂奇幻立绘（细腻笔触、氛围光效、虚化背景、居中胸像头像、无文字水印）",
  watercolor: "日系水彩彩铅（清透水彩质感、柔和色调、边缘光、居中半身头像、无文字水印）",
  cyber: "赛博战术干员风（明日方舟风格立绘质感、冷调轮廓光、利落极简背景、半身头像、无文字水印）",
  cinematic: "电影级写实肖像（浅景深、自然戏剧光影、精致面部刻画、居中肩部以上头像、无文字水印）",
};

const IMAGE_API_QUICK_PRESETS = {
  siliconflow_kolors: {
    provider: "openai_compat",
    base_url: "https://api.siliconflow.cn/v1",
    model: "Kwai-Kolors/Kolors",
    size: "1024x1024",
    use_active_profile: false,
  },
  siliconflow_flux: {
    provider: "openai_compat",
    base_url: "https://api.siliconflow.cn/v1",
    model: "black-forest-labs/FLUX.1-schnell",
    size: "1024x1024",
    use_active_profile: false,
  },
  gemini_flash_img: {
    provider: "gemini",
    base_url: "https://generativelanguage.googleapis.com/v1beta",
    model: "gemini-2.5-flash-image",
    size: "1024x1024",
    use_active_profile: false,
  },
  openai_gpt_img: {
    provider: "openai_compat",
    base_url: "https://api.openai.com/v1",
    model: "gpt-image-1",
    size: "1024x1024",
    use_active_profile: false,
  },
};

function _buildDefaultAvatarPrompt(targetType, targetId) {
  const sess = (DATA && DATA.active_session) || null;
  const world = (sess && sess.scenario && sess.scenario.world) || "";
  if (targetType === "character") {
    const c = (DATA && DATA.characters || []).find(x => x.id === targetId);
    if (!c) return "精致的二次元角色头像立绘";
    const bits = [
      c.name ? `角色：${c.name}` : "",
      c.personality ? `气质性格：${c.personality}` : "",
      c.description ? `外貌设定：${String(c.description).replace(/\s+/g, " ").slice(0, 160)}` : "",
      world ? `世界观：${world}` : "",
    ].filter(Boolean);
    return bits.join("，");
  }
  if (targetType === "persona") {
    const p = (DATA && DATA.personas || []).find(x => x.id === targetId);
    const pb = (sess && sess.persona_id === targetId && sess.player_profile && sess.player_profile.basic) || {};
    const bits = [
      `主角：${pb.name || (p && p.name) || "旅人"}`,
      pb.title ? `身份：${pb.title}` : "",
      pb.appearance ? `外貌：${pb.appearance}` : "",
      (p && p.description) ? `简介：${String(p.description).replace(/\s+/g, " ").slice(0, 120)}` : "",
      (p && p.world) ? `世界观：${p.world}` : (world ? `世界观：${world}` : ""),
    ].filter(Boolean);
    return bits.join("，");
  }
  if (targetType === "entity" && sess) {
    const ent = (sess.entities || []).find(x => x.id === targetId);
    if (!ent) return "精致的角色半身头像";
    const bits = [
      `角色：${ent.name || ""}`,
      ent.role ? `身份：${ent.role}` : "",
      ent.race ? `特征：${ent.race}` : "",
      ent.appearance ? `外貌：${ent.appearance}` : "",
      ent.personality ? `性格：${ent.personality}` : "",
      ent.summary ? `简介：${String(ent.summary).replace(/\s+/g, " ").slice(0, 120)}` : "",
      world ? `世界观：${world}` : "",
    ].filter(Boolean);
    return bits.join("，");
  }
  return "精致的角色头像立绘";
}

function _normalizeImageBlobToSquarePngBase64(imgSrc) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      try {
        const size = 512;
        const canvas = document.createElement("canvas");
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext("2d");
        const sw = img.naturalWidth || img.width;
        const sh = img.naturalHeight || img.height;
        const side = Math.min(sw, sh);
        const sx = Math.max(0, (sw - side) / 2);
        // Slightly favor upper-center crop for portraits (y offset 25% instead of 50%)
        const sy = Math.max(0, (sh - side) * 0.25);
        ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
        const dataUrl = canvas.toDataURL("image/png");
        const prefix = "data:image/png;base64,";
        if (!dataUrl.startsWith(prefix)) return reject(new Error("Canvas PNG 导出失败"));
        resolve(dataUrl.slice(prefix.length));
      } catch (err) {
        reject(err);
      }
    };
    img.onerror = () => reject(new Error("图片解码失败，请确认是有效的 PNG/JPG/WebP 图片"));
    img.src = imgSrc;
  });
}

function _resolveTargetSpriteUrl(targetType, targetId) {
  try {
    const sess = (DATA && DATA.active_session) || null;
    let sp = null;
    if (targetType === "entity" && sess) {
      const ent = (sess.entities || []).find(x => x && x.id === targetId);
      sp = ent && ent.sprites;
    } else if (targetType === "character") {
      if (sess && sess.character_id === targetId && sess.character_sprites) {
        sp = sess.character_sprites;
      } else {
        const c = ((DATA && DATA.characters) || []).find(x => x && x.id === targetId);
        sp = c && c.sprites;
      }
    }
    if (!sp) return "";
    const slots = sp.slots || {};
    return slots.normal || sp.sprite_url || sp.main_url || Object.values(slots)[0] || "";
  } catch (_) {
    return "";
  }
}

function openAvatarStudio(targetType, targetId, displayName, currentUrl) {
  const spriteUrl = _resolveTargetSpriteUrl(targetType, targetId);
  AVATAR_TARGET = {
    targetType,
    targetId,
    name: displayName || targetId,
    currentUrl: currentUrl || "",
    spriteUrl: spriteUrl || "",
  };
  AVATAR_PENDING_PNG_B64 = "";
  AVATAR_PENDING_RAW_DATAURL = "";

  const titleEl = document.getElementById("avModalTitle");
  const promptEl = document.getElementById("avPromptInput");
  const statusEl = document.getElementById("avStatusText");
  const applyBtn = document.getElementById("avApplyBtn");
  const delBtn = document.getElementById("avDeleteBtn");
  const fromSpriteBtn = document.getElementById("avFromSpriteBtn");

  const typeLabel = targetType === "character" ? "角色卡" : (targetType === "persona" ? "玩家人设" : "图鉴人物");
  if (titleEl) titleEl.textContent = `🎨 头像工坊 · ${typeLabel}「${AVATAR_TARGET.name}」`;
  if (promptEl) promptEl.value = _buildDefaultAvatarPrompt(targetType, targetId);
  if (statusEl) statusEl.textContent = "支持本地上传、从当前立绘裁剪（透明立绘自动配虚化风景背景），或使用 AI 一键生成头像。";
  if (applyBtn) applyBtn.style.display = "none";
  if (delBtn) delBtn.style.display = currentUrl ? "inline-flex" : "none";
  if (fromSpriteBtn) {
    fromSpriteBtn.style.display = targetType === "persona" ? "none" : "inline-flex";
    fromSpriteBtn.disabled = !spriteUrl;
    fromSpriteBtn.title = spriteUrl
      ? "直接读取该角色当前立绘，自由缩放对准人脸裁剪成头像（透明立绘自动配风景背景）"
      : "该角色尚未配置立绘，请先在舞台或图鉴中配一张立绘";
    fromSpriteBtn.textContent = spriteUrl ? "🖼️ 从当前立绘裁剪头像" : "🖼️ 暂无立绘可裁剪";
  }

  _renderAvatarPreviewBox(currentUrl || "");
  _populateImageApiFields();
  const defaultMode = (typeof isApiMode === "function" && isApiMode()) ? "api" : "antigravity";
  switchAvatarGenMode(defaultMode);
  openModal("avatarStudioModal");
}

function switchAvatarGenMode(mode) {
  AVATAR_GEN_MODE = mode === "api" ? "api" : "antigravity";
  const tabAgy = document.getElementById("avTabAgy");
  const tabApi = document.getElementById("avTabApi");
  const paneAgy = document.getElementById("avPaneAgy");
  const paneApi = document.getElementById("avPaneApi");
  if (tabAgy) tabAgy.classList.toggle("active", AVATAR_GEN_MODE === "antigravity");
  if (tabApi) tabApi.classList.toggle("active", AVATAR_GEN_MODE === "api");
  if (paneAgy) paneAgy.style.display = AVATAR_GEN_MODE === "antigravity" ? "flex" : "none";
  if (paneApi) paneApi.style.display = AVATAR_GEN_MODE === "api" ? "flex" : "none";
}

async function copyAntigravityAvatarPrompt() {
  if (!AVATAR_TARGET) return;
  const promptText = document.getElementById("avPromptInput")?.value.trim() || `角色「${AVATAR_TARGET.name}」的半身头像`;
  const styleKey = document.getElementById("avStyleSel")?.value || "";
  const styleDesc = AVATAR_STYLE_LABELS[styleKey] || "";
  const cliPath = (DATA && DATA.tavern_cli_path) || "tavern.py";
  const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
  const typeLabel = AVATAR_TARGET.targetType === "character" ? "角色卡" : (AVATAR_TARGET.targetType === "persona" ? "玩家人设" : "图鉴人物");
  const sessArg = AVATAR_TARGET.targetType === "entity" && sessId ? ` --session "${sessId}"` : "";

  const cmdLine = `python "${cliPath}" set-avatar --type ${AVATAR_TARGET.targetType} --id "${AVATAR_TARGET.targetId}"${sessArg} --file "<生成的图片绝对路径>"`;
  const fullInstruction = [
    `请用内置生图工具为 AGY-Tavern 的${typeLabel}「${AVATAR_TARGET.name}」生成一张 1:1 方形角色头像（半身/胸像居中构图，无文字无水印）：`,
    `- 画面与角色描述：${promptText}`,
    styleDesc ? `- 指定画风：${styleDesc}` : "",
    ``,
    `生成完成后，请立刻运行以下命令将图片裁切并自动绑定到酒馆（无需手动修改 JSON，网页端 2 秒内会自动刷新）：`,
    "```powershell",
    cmdLine,
    "```",
  ].filter((line, idx, arr) => !(line === "" && arr[idx - 1] === "")).join("\n");

  if (typeof _copyText === "function") {
    await _copyText(fullInstruction);
  } else if (navigator.clipboard) {
    await navigator.clipboard.writeText(fullInstruction);
  }
  const statusEl = document.getElementById("avStatusText");
  if (statusEl) {
    statusEl.textContent = "📋 已复制反重力生图指令！直接切回 Antigravity 聊天框按 Ctrl+V 回车，出图并绑定后本页 2 秒内自动刷新新头像～";
  }
  toast("📋 已复制反重力生图指令！发给 Antigravity 即可自动出图并绑定头像～");
}

function _renderAvatarPreviewBox(src) {
  const box = document.getElementById("avPreviewBox");
  if (!box) return;
  if (src) {
    box.innerHTML = `<img src="${esc(src)}" alt="头像预览" style="width:100%;height:100%;object-fit:cover;display:block;" />`;
  } else {
    const ch = String((AVATAR_TARGET && AVATAR_TARGET.name) || "✦").trim().slice(0, 1);
    box.innerHTML = `<div style="font-size:48px;font-weight:700;color:var(--accent);">${esc(ch)}</div>`;
  }
}

function _populateImageApiFields() {
  const cfg = (DATA && DATA.image_api) || {};
  const provEl = document.getElementById("avImgProvider");
  const urlEl = document.getElementById("avImgBaseUrl");
  const keyEl = document.getElementById("avImgApiKey");
  const modelEl = document.getElementById("avImgModel");
  const useActEl = document.getElementById("avImgUseActive");
  const keyHintEl = document.getElementById("avImgKeyHint");

  if (provEl) provEl.value = cfg.provider || "openai_compat";
  if (urlEl) urlEl.value = cfg.base_url || "https://api.siliconflow.cn/v1";
  if (keyEl) keyEl.value = "";
  if (modelEl) modelEl.value = cfg.model || "Kwai-Kolors/Kolors";
  if (useActEl) useActEl.checked = Boolean(cfg.use_active_profile);
  if (keyHintEl) {
    keyHintEl.textContent = cfg.has_key
      ? `已保存生图 Key：${cfg.api_key_masked}（留空则沿用已保存 Key）`
      : "未单独填写 Key（若勾选“复用当前 API 方案”则自动使用对话 API 的 Key）";
  }
}

function applyImageApiQuickPreset(presetKey) {
  const p = IMAGE_API_QUICK_PRESETS[presetKey];
  if (!p) return;
  const provEl = document.getElementById("avImgProvider");
  const urlEl = document.getElementById("avImgBaseUrl");
  const modelEl = document.getElementById("avImgModel");
  const useActEl = document.getElementById("avImgUseActive");
  if (provEl) provEl.value = p.provider;
  if (urlEl) urlEl.value = p.base_url;
  if (modelEl) modelEl.value = p.model;
  if (useActEl) useActEl.checked = Boolean(p.use_active_profile);
  toast(`已填入生图模板：${p.model}`);
}

async function saveAvatarImageApiConfig() {
  const payload = {
    provider: document.getElementById("avImgProvider")?.value || "openai_compat",
    base_url: document.getElementById("avImgBaseUrl")?.value.trim() || "",
    api_key: document.getElementById("avImgApiKey")?.value.trim() || "",
    model: document.getElementById("avImgModel")?.value.trim() || "",
    use_active_profile: Boolean(document.getElementById("avImgUseActive")?.checked),
  };
  try {
    const res = await api("/api/avatar/config", payload);
    if (DATA) DATA.image_api = res.image_api;
    _populateImageApiFields();
    toast("✅ 生图 API 配置已保存！");
  } catch (e) {
    toast("保存生图配置失败：" + e.message);
  }
}

async function handleAvatarLocalFile(file) {
  if (!file) return;
  if (!/^image\/(png|jpeg|jpg|webp|gif)$/i.test(file.type || "") && !/\.(png|jpe?g|webp)$/i.test(file.name || "")) {
    return toast("请选择 PNG / JPG / WebP 格式的图片文件");
  }
  if (file.size > 12 * 1024 * 1024) {
    return toast("图片文件请勿超过 12 MB");
  }
  const statusEl = document.getElementById("avStatusText");
  if (statusEl) statusEl.textContent = "正在裁切并转为 512×512 高清 PNG……";
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = () => reject(new Error("读取图片失败"));
      fr.readAsDataURL(file);
    });
    const pngB64 = await _normalizeImageBlobToSquarePngBase64(dataUrl);
    AVATAR_PENDING_RAW_DATAURL = String(dataUrl || "");
    AVATAR_PENDING_PNG_B64 = pngB64;
    _renderAvatarPreviewBox(`data:image/png;base64,${pngB64}`);
    const applyBtn = document.getElementById("avApplyBtn");
    if (applyBtn) applyBtn.style.display = "inline-flex";
    if (statusEl) statusEl.textContent = "✅ 已预裁为 512×512，点「✂️ 裁剪」可按原图精调人脸构图，或直接点「✅ 设为当前头像」生效！";
  } catch (e) {
    if (statusEl) statusEl.textContent = `❌ 处理失败：${e.message}`;
    toast("处理图片失败：" + e.message);
  }
}

function onAvatarPaste(e) {
  const items = e.clipboardData && e.clipboardData.items;
  if (!items) return;
  for (const it of items) {
    if (it.kind === "file" && /^image\//i.test(it.type)) {
      const f = it.getAsFile();
      if (f) {
        e.preventDefault();
        handleAvatarLocalFile(f);
        return;
      }
    }
  }
}

async function triggerAiGenerateAvatar() {
  if (AVATAR_GENERATING) return;
  const prompt = document.getElementById("avPromptInput")?.value.trim() || "";
  if (!prompt) return toast("请先输入角色外貌描述提示词");
  const styleEl = document.getElementById("avStyleSel");
  const style = styleEl ? styleEl.value : "anime";

  const useActive = Boolean(document.getElementById("avImgUseActive")?.checked);
  const rawProv = document.getElementById("avImgProvider")?.value || "openai_compat";
  const overrides = {
    provider: useActive ? (rawProv === "gemini_imagen" ? "gemini_imagen" : "") : rawProv,
    base_url: useActive ? "" : (document.getElementById("avImgBaseUrl")?.value.trim() || ""),
    api_key: document.getElementById("avImgApiKey")?.value.trim() || "",
    model: document.getElementById("avImgModel")?.value.trim() || "",
    use_active_profile: useActive,
  };

  const genBtn = document.getElementById("avGenBtn");
  const statusEl = document.getElementById("avStatusText");
  AVATAR_GENERATING = true;
  if (genBtn) {
    genBtn.disabled = true;
    genBtn.textContent = "🎨 正在绘制中…";
  }
  if (statusEl) statusEl.textContent = `正在调用 ${overrides.model || "AI 生图模型"} 绘制角色头像，通常需要 5~25 秒……`;

  try {
    // Auto-save image API config if user entered a new key or modified fields
    if (overrides.api_key) {
      try {
        const saved = await api("/api/avatar/config", overrides);
        if (DATA) DATA.image_api = saved.image_api;
        _populateImageApiFields();
      } catch {}
    }

    const res = await api("/api/avatar/generate", { prompt, style, overrides });
    const rawDataUrl = `data:${res.mime || "image/png"};base64,${res.data_base64}`;
    const pngB64 = await _normalizeImageBlobToSquarePngBase64(rawDataUrl);
    AVATAR_PENDING_PNG_B64 = pngB64;
    _renderAvatarPreviewBox(`data:image/png;base64,${pngB64}`);
    const applyBtn = document.getElementById("avApplyBtn");
    if (applyBtn) applyBtn.style.display = "inline-flex";
    if (statusEl) statusEl.textContent = `✨ 生成完成（${res.model}）！满意请点击「✅ 设为当前头像」，不满意可修改提示词重画。`;
  } catch (e) {
    if (statusEl) statusEl.textContent = `❌ 生成失败：${e.message}`;
    switchAvatarGenMode("api");
    toast("AI 生成头像失败：" + e.message);
  } finally {
    AVATAR_GENERATING = false;
    if (genBtn) {
      genBtn.disabled = false;
      genBtn.textContent = "✨ 立即调用 API 生图";
    }
  }
}

async function applyPendingAvatar() {
  if (!AVATAR_TARGET || !AVATAR_PENDING_PNG_B64) return;
  try {
    const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
    await api("/api/avatar/upload", {
      target_type: AVATAR_TARGET.targetType,
      target_id: AVATAR_TARGET.targetId,
      session_id: sessId,
      data_base64: AVATAR_PENDING_PNG_B64,
    });
    closeModal("avatarStudioModal");
    toast(`✅ 已更新「${AVATAR_TARGET.name}」的头像！`);
    AVATAR_PENDING_PNG_B64 = "";
    await refresh(true);
  } catch (e) {
    toast("保存头像失败：" + e.message);
  }
}

async function clearCurrentTargetAvatar() {
  if (!AVATAR_TARGET) return;
  if (!confirm(`确定清除「${AVATAR_TARGET.name}」的自定义头像吗？`)) return;
  try {
    const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
    await api("/api/avatar/delete", {
      target_type: AVATAR_TARGET.targetType,
      target_id: AVATAR_TARGET.targetId,
      session_id: sessId,
    });
    closeModal("avatarStudioModal");
    toast(`已清除「${AVATAR_TARGET.name}」的自定义头像`);
    await refresh(true);
  } catch (e) {
    toast("清除头像失败：" + e.message);
  }
}

function syncOpenAvatarStudioPreview() {
  const modal = document.getElementById("avatarStudioModal");
  if (!modal || !modal.classList.contains("open") || !AVATAR_TARGET || AVATAR_PENDING_PNG_B64 || !DATA) return;
  let latestUrl = "";
  if (AVATAR_TARGET.targetType === "character") {
    const c = (DATA.characters || []).find(x => x.id === AVATAR_TARGET.targetId);
    latestUrl = (c && c.avatar) || "";
  } else if (AVATAR_TARGET.targetType === "persona") {
    const p = (DATA.personas || []).find(x => x.id === AVATAR_TARGET.targetId);
    latestUrl = (p && p.avatar) || "";
  } else if (AVATAR_TARGET.targetType === "entity") {
    const ent = ((DATA.active_session && DATA.active_session.entities) || []).find(x => x.id === AVATAR_TARGET.targetId);
    latestUrl = (ent && ent.avatar) || "";
  }
  if (latestUrl && latestUrl !== AVATAR_TARGET.currentUrl) {
    AVATAR_TARGET.currentUrl = latestUrl;
    _renderAvatarPreviewBox(latestUrl);
    const delBtn = document.getElementById("avDeleteBtn");
    if (delBtn) delBtn.style.display = "inline-flex";
    const statusEl = document.getElementById("avStatusText");
    if (statusEl) statusEl.textContent = "🎉 检测到新头像已自动同步生效！";
  }
}


function openAvatarCandidatePicker() {
  if (!AVATAR_TARGET || typeof openMediaPickerModal !== "function") {
    autoFetchTargetAvatar(false);
    return;
  }
  const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
  const desc = document.getElementById("avPromptInput")?.value.trim() || "";
  openMediaPickerModal({
    kind: "avatar",
    target_type: AVATAR_TARGET.targetType,
    target_id: AVATAR_TARGET.targetId,
    session_id: sessId,
    name: AVATAR_TARGET.name,
    description: desc,
    current_url: AVATAR_TARGET.currentUrl || "",
    onApplied: async (res) => {
      if (res && res.avatar_url) {
        AVATAR_TARGET.currentUrl = res.avatar_url;
        AVATAR_PENDING_PNG_B64 = "";
        _renderAvatarPreviewBox(res.avatar_url);
        const delBtn = document.getElementById("avDeleteBtn");
        if (delBtn) delBtn.style.display = "inline-flex";
        const statusEl = document.getElementById("avStatusText");
        if (statusEl) statusEl.textContent = "✨ 已更新所选头像！";
      }
      if (typeof refresh === "function") await refresh(true);
    },
  });
}

function openAvatarCropFromSprite() {
  if (!AVATAR_TARGET) return;
  const spriteUrl = AVATAR_TARGET.spriteUrl || _resolveTargetSpriteUrl(AVATAR_TARGET.targetType, AVATAR_TARGET.targetId);
  if (!spriteUrl) {
    toast("该角色尚未配置立绘，请先在舞台为其挑选一张立绘，或上传本地图片后裁剪～");
    return;
  }
  if (typeof openImageCropperModal !== "function") return;
  const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
  openImageCropperModal({
    kind: "avatar",
    target_type: AVATAR_TARGET.targetType,
    target_id: AVATAR_TARGET.targetId,
    session_id: sessId,
    image_url: spriteUrl,
    onApplied: async (res) => {
      if (res && res.avatar_url) {
        AVATAR_TARGET.currentUrl = res.avatar_url;
        AVATAR_PENDING_PNG_B64 = "";
        AVATAR_PENDING_RAW_DATAURL = "";
        _renderAvatarPreviewBox(res.avatar_url);
        const delBtn = document.getElementById("avDeleteBtn");
        if (delBtn) delBtn.style.display = "inline-flex";
        const applyBtn = document.getElementById("avApplyBtn");
        if (applyBtn) applyBtn.style.display = "none";
        const statusEl = document.getElementById("avStatusText");
        if (statusEl) statusEl.textContent = "🖼️ 已从立绘裁剪并保存为角色头像！";
      }
      if (typeof refresh === "function") await refresh(true);
    },
  });
}

function openAvatarCropCurrent() {
  if (!AVATAR_TARGET) return;
  const src = AVATAR_PENDING_RAW_DATAURL
    || (AVATAR_PENDING_PNG_B64 ? `data:image/png;base64,${AVATAR_PENDING_PNG_B64}` : "")
    || AVATAR_TARGET.currentUrl
    || AVATAR_TARGET.spriteUrl;
  if (!src) {
    toast("当前还没有可裁剪的图片，先上传或点「🔎 候选寻头像」选一张吧～");
    return;
  }
  if (typeof openImageCropperModal !== "function") return;
  const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
  openImageCropperModal({
    kind: "avatar",
    target_type: AVATAR_TARGET.targetType,
    target_id: AVATAR_TARGET.targetId,
    session_id: sessId,
    image_url: src,
    onApplied: async (res) => {
      if (res && res.avatar_url) {
        AVATAR_TARGET.currentUrl = res.avatar_url;
        AVATAR_PENDING_PNG_B64 = "";
        AVATAR_PENDING_RAW_DATAURL = "";
        _renderAvatarPreviewBox(res.avatar_url);
        const delBtn = document.getElementById("avDeleteBtn");
        if (delBtn) delBtn.style.display = "inline-flex";
        const applyBtn = document.getElementById("avApplyBtn");
        if (applyBtn) applyBtn.style.display = "none";
        const statusEl = document.getElementById("avStatusText");
        if (statusEl) statusEl.textContent = "✂️ 头像裁剪已保存并生效！";
      }
      if (typeof refresh === "function") await refresh(true);
    },
  });
}

async function autoFetchTargetAvatar(isCycle = false) {
  if (!AVATAR_TARGET) return;
  const statusEl = document.getElementById("avStatusText");
  const btn = document.getElementById(isCycle ? "avCycleBtn" : "avAutoFetchBtn");
  const origTxt = btn ? btn.textContent : "";
  if (btn) btn.disabled = true;
  if (statusEl) statusEl.textContent = isCycle ? `🎲 正在为「${AVATAR_TARGET.name}」切换下一张候选头像…` : `🔍 正在免 Key 搜寻「${AVATAR_TARGET.name}」的专属头像…`;
  try {
    const sessId = (DATA && DATA.active_session && DATA.active_session.id) || "";
    const desc = document.getElementById("avPromptInput")?.value.trim() || "";
    const endpoint = isCycle ? "/api/avatar/cycle" : "/api/avatar/auto_fetch";
    const res = await api(endpoint, {
      target_type: AVATAR_TARGET.targetType,
      target_id: AVATAR_TARGET.targetId,
      session_id: sessId,
      name: AVATAR_TARGET.name,
      description: desc,
    });
    if (!res || !res.ok || !res.avatar_url) throw new Error((res && res.error) || "未找到匹配头像");
    AVATAR_TARGET.currentUrl = res.avatar_url;
    AVATAR_PENDING_PNG_B64 = "";
    _renderAvatarPreviewBox(res.avatar_url);
    const delBtn = document.getElementById("avDeleteBtn");
    if (delBtn) delBtn.style.display = "inline-flex";
    const applyBtn = document.getElementById("avApplyBtn");
    if (applyBtn) applyBtn.style.display = "none";
    if (statusEl) statusEl.textContent = `✨ 已自动配好头像（来源：${res.source || "公开图库"}，与舞台立绘完全独立）`;
    toast(`✨ 已为「${AVATAR_TARGET.name}」配好新头像！`);
    await refresh(true);
  } catch (e) {
    if (statusEl) statusEl.textContent = `⚠️ 自动寻头像未命中：${e.message}`;
    toast("⚠️ 寻头像失败：" + e.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origTxt;
    }
  }
}
