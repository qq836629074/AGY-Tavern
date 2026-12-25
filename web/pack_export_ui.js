/* AGY-Tavern v0.3.0 — Worldline Pack (.agypack.zip), SillyTavern PNG Export & Hardcover Story Export UI */

let PENDING_PACK_IMPORT = null;

function _downloadUrl(url) {
  const a = document.createElement("a");
  a.href = url;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  setTimeout(() => a.remove(), 600);
}

function _sanitizeExportFilename(rawName, fallbackName) {
  const base = String(rawName || "").replace(/^["']|["']$/g, "").trim();
  const cleaned = base
    .replace(/[\\/:*?"<>|\x00-\x1f]+/g, "_")
    .replace(/^\.+/, "")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned.slice(0, 140) || fallbackName || "AGY-Tavern_export.bin";
}

function _downloadBase64File(b64, filename, mime) {
  const safeName = _sanitizeExportFilename(filename, "AGY-Tavern_export.bin");
  const safeMime = mime || "application/octet-stream";
  if (window.AgyAndroid && typeof window.AgyAndroid.saveBase64File === "function") {
    try {
      const ok = window.AgyAndroid.saveBase64File(safeName, safeMime, String(b64 || ""));
      if (ok) {
        if (typeof toast === "function") {
          toast(`📱 已存入系统「下载/AGY-Tavern」目录：${safeName}`);
        }
        return "android";
      }
      if (typeof toast === "function") toast(`❌ 原生保存失败：${safeName}`);
      return false;
    } catch (e) {
      if (typeof toast === "function") toast(`❌ 原生保存异常：${e && e.message ? e.message : e}`);
      return false;
    }
  }
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  const blob = new Blob([arr], { type: safeMime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = safeName;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => {
    URL.revokeObjectURL(url);
    a.remove();
  }, 500);
  return "browser";
}

const _ANDROID_BASE64_LIMIT_BYTES = 24 * 1024 * 1024;

function _blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      const idx = dataUrl.indexOf(",");
      resolve(idx >= 0 ? dataUrl.slice(idx + 1) : dataUrl);
    };
    reader.onerror = () => reject(new Error("读取导出文件失败"));
    reader.readAsDataURL(blob);
  });
}

function _parseDispositionFilename(headerVal, fallbackName) {
  const h = String(headerVal || "");
  const utf8Match = h.match(/filename\*\s*=\s*(?:UTF-8|utf-8)''([^;\r\n]+)/i);
  if (utf8Match && utf8Match[1]) {
    try {
      const dec = decodeURIComponent(utf8Match[1].trim().replace(/^["']|["']$/g, ""));
      if (dec) return _sanitizeExportFilename(dec, fallbackName);
    } catch (_) {}
  }
  const plainMatch = h.match(/filename\s*=\s*"([^"\r\n]+)"|filename\s*=\s*([^;\r\n]+)/i);
  if (plainMatch) {
    const raw = (plainMatch[1] || plainMatch[2] || "").trim();
    if (raw) return _sanitizeExportFilename(raw, fallbackName);
  }
  return _sanitizeExportFilename(fallbackName, "AGY-Tavern_export.bin");
}

async function _downloadUrlSmart(url, fallbackName, fallbackMime) {
  if (window.AgyAndroid && typeof window.AgyAndroid.saveBase64File === "function") {
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const mime = (resp.headers.get("Content-Type") || fallbackMime || "application/octet-stream").split(";")[0].trim();
      const fname = _parseDispositionFilename(resp.headers.get("Content-Disposition"), fallbackName || "AGY-Tavern_export.bin");
      const blob = await resp.blob();
      if (blob.size > _ANDROID_BASE64_LIMIT_BYTES) {
        _downloadUrl(url);
        return;
      }
      const b64 = await _blobToBase64(blob);
      const saved = _downloadBase64File(b64, fname, mime);
      if (!saved) _downloadUrl(url);
      return;
    } catch (_) {
      _downloadUrl(url);
      return;
    }
  }
  _downloadUrl(url);
}

function exportWorldPack(scenarioId) {
  if (!scenarioId) return;
  toast("📦 正在打包世界线整合包 (.agypack.zip)...");
  _downloadUrlSmart(
    `/api/pack/export?scenario_id=${encodeURIComponent(scenarioId)}`,
    `${scenarioId}.agypack.zip`,
    "application/zip"
  );
}

function _renderCanvasCardCoverBase64(card) {
  try {
    const canvas = document.createElement("canvas");
    canvas.width = 400;
    canvas.height = 520;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "";

    // Deterministic jewel palette from card id/name
    const seedStr = `${card.id || ""}:${card.name || ""}`;
    let hash = 2166136261;
    for (let i = 0; i < seedStr.length; i++) {
      hash ^= seedStr.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    const hue1 = Math.abs(hash) % 360;
    const hue2 = (hue1 + 42) % 360;

    const grad = ctx.createLinearGradient(0, 0, 400, 520);
    grad.addColorStop(0, `hsl(${hue1}, 42%, 14%)`);
    grad.addColorStop(0.55, `hsl(${hue2}, 38%, 20%)`);
    grad.addColorStop(1, `hsl(${(hue2 + 30) % 360}, 45%, 10%)`);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 400, 520);

    // Soft halo
    const rad = ctx.createRadialGradient(200, 190, 12, 200, 190, 170);
    rad.addColorStop(0, `hsla(${hue2}, 75%, 72%, 0.34)`);
    rad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = rad;
    ctx.fillRect(0, 0, 400, 520);

    // Decorative frame
    ctx.strokeStyle = "rgba(234,185,109,0.42)";
    ctx.lineWidth = 2;
    ctx.strokeRect(18, 18, 364, 484);
    ctx.strokeStyle = "rgba(255,255,255,0.12)";
    ctx.lineWidth = 1;
    ctx.strokeRect(26, 26, 348, 468);

    // Center 4-point star emblem
    ctx.save();
    ctx.translate(200, 168);
    ctx.fillStyle = "rgba(250,242,255,0.9)";
    ctx.beginPath();
    for (let i = 0; i < 8; i++) {
      const ang = (i * Math.PI) / 4;
      const r = i % 2 === 0 ? 52 : 14;
      const px = Math.cos(ang) * r;
      const py = Math.sin(ang) * r;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    // Character Name
    const name = String(card.name || card.id || "Unnamed").trim();
    ctx.fillStyle = "#f5f4fc";
    ctx.textAlign = "center";
    ctx.font = name.length > 8 ? "700 28px 'Microsoft YaHei', sans-serif" : "700 36px 'Microsoft YaHei', sans-serif";
    ctx.fillText(name.slice(0, 14), 200, 292, 330);

    // Personality / subtitle
    const sub = String(card.personality || (card.tags || []).slice(0, 3).join(" · ") || "AGY-Tavern 角色卡").trim();
    ctx.fillStyle = "rgba(220,224,245,0.78)";
    ctx.font = "400 15px 'Microsoft YaHei', sans-serif";
    ctx.fillText(sub.slice(0, 24), 200, 332, 320);

    // Footer badge
    ctx.fillStyle = "rgba(234,185,109,0.86)";
    ctx.font = "600 12px system-ui, sans-serif";
    ctx.fillText("✦ AGY-TAVERN · SILLYTAVERN V2 CARD ✦", 200, 468);

    const dataUrl = canvas.toDataURL("image/png");
    const prefix = "data:image/png;base64,";
    return dataUrl.startsWith(prefix) ? dataUrl.slice(prefix.length) : "";
  } catch {
    return "";
  }
}

async function exportCharacterPng(charId) {
  if (!charId) return;
  const card = (DATA && DATA.characters || []).find(c => c.id === charId);
  if (card && card.avatar) {
    toast(`🖼️ 正在导出「${card.name}」的 SillyTavern PNG 角色卡...`);
    _downloadUrlSmart(
      `/api/character/export_png?id=${encodeURIComponent(charId)}`,
      `${charId}_card.png`,
      "image/png"
    );
    return;
  }
  try {
    toast(`🖼️ 正在绘制封面并封装「${card ? card.name : charId}」的 PNG 角色卡...`);
    const cover_base64 = card ? _renderCanvasCardCoverBase64(card) : "";
    const res = await api("/api/character/export_png", { id: charId, cover_base64 });
    const mode = _downloadBase64File(res.data_base64, res.filename || `${charId}_card.png`, "image/png");
    if (mode === "browser") {
      toast(`✅ 已导出 SillyTavern V2 PNG 角色卡：${res.filename}`);
    }
  } catch (e) {
    toast("导出 PNG 角色卡失败：" + e.message);
  }
}

async function inspectAndOpenPackModal(filename, b64) {
  const res = await api("/api/pack/inspect", { filename, data_base64: b64 });
  const prev = res.preview;
  PENDING_PACK_IMPORT = { filename, data_base64: b64, preview: prev };

  const titleEl = document.getElementById("packModalTitle");
  const bodyEl = document.getElementById("packModalBody");
  const policyEl = document.getElementById("packConflictPolicy");
  if (!titleEl || !bodyEl) return;

  titleEl.textContent = `📦 世界线整合包预览：${prev.name}`;
  const kindLabels = {
    scenarios: "📜 剧本",
    characters: "🪪 角色卡",
    avatars: "🖼️ 头像",
    lorebooks: "📖 世界书",
    personas: "👤 玩家人设",
    presets: "✍️ 文风预设",
    directives: "📌 世界规则",
  };

  const sections = Object.entries(kindLabels).map(([k, label]) => {
    const arr = (prev.items && prev.items[k]) || [];
    if (!arr.length) return "";
    const chips = arr.map(it =>
      `<span class="tag ${it.conflict ? "gold" : "accent"}">${esc(it.name || it.id)}${it.conflict ? " ⚠️同名" : ""}</span>`
    ).join("");
    return `<div style="margin-bottom:8px;"><div style="font-size:12px;color:var(--text-muted);margin-bottom:4px;">${label}（${arr.length}）</div><div style="display:flex;flex-wrap:wrap;gap:5px;">${chips}</div></div>`;
  }).filter(Boolean).join("");

  const conflictBanner = prev.has_conflicts
    ? `<div style="padding:8px 10px;border-radius:8px;background:var(--badge-gold-bg);border:1px solid var(--badge-gold-bd);font-size:12px;color:var(--badge-gold-fg);margin-bottom:10px;">
         ⚠️ 检测到 <strong>${prev.conflicts.length}</strong> 项与本地已有资产同 ID，请在下方选择冲突处理方式。
       </div>`
    : `<div style="padding:8px 10px;border-radius:8px;background:var(--badge-green-bg);border:1px solid var(--badge-green-bd);font-size:12px;color:var(--badge-green-fg);margin-bottom:10px;">
         ✅ 全部资产均无本地冲突，可安全一键导入！
       </div>`;

  bodyEl.innerHTML = `
    <div style="font-size:12.5px;color:var(--text-muted);margin-bottom:8px;">
      世界观：<strong style="color:var(--text);">${esc(prev.world)}</strong> · 包版本 v${esc(prev.pack_version)}
    </div>
    ${prev.summary ? `<div style="font-size:12.5px;color:var(--text-body);background:var(--bg-sub);padding:8px 10px;border-radius:8px;border:1px solid var(--border);margin-bottom:10px;">${esc(prev.summary)}</div>` : ""}
    ${conflictBanner}
    <div style="max-height:240px;overflow-y:auto;padding-right:4px;">${sections || "<div style='font-size:12px;color:var(--text-muted);'>（未检测到可安装资产）</div>"}</div>
  `;
  if (policyEl) policyEl.value = prev.has_conflicts ? "rename" : "skip";
  openModal("packImportModal");
}

async function confirmPackImport() {
  if (!PENDING_PACK_IMPORT) return;
  const policyEl = document.getElementById("packConflictPolicy");
  const conflict_policy = policyEl ? policyEl.value : "skip";
  try {
    const res = await api("/api/pack/import", {
      data_base64: PENDING_PACK_IMPORT.data_base64,
      conflict_policy,
    });
    const rep = res.report || {};
    closeModal("packImportModal");
    PENDING_PACK_IMPORT = null;
    const ins = (rep.installed || []).length;
    const ov = (rep.overwritten || []).length;
    const sk = (rep.skipped || []).length;
    toast(`🎉 世界线包「${rep.name || "整合包"}」导入完成：新增 ${ins} · 覆盖 ${ov} · 跳过 ${sk}`);
    switchTab("scenarios");
    await refresh(true);
  } catch (e) {
    toast("导入世界线包失败：" + e.message);
  }
}

async function openBookExportModal() {
  const sess = DATA && DATA.active_session;
  if (!sess) return toast("请先打开一个剧场存档再导出书稿");
  const apiMode = typeof isApiMode === "function" && isApiMode();
  const infoEl = document.getElementById("bookExportInfo");
  const agyEl = document.getElementById("bookExportAgyStatus");
  const agyRow = document.getElementById("bookRecoverAgyRow");
  const scName = (sess.scenario && sess.scenario.name) || `${sess.character_name} · 剧场物语`;
  if (infoEl) {
    infoEl.textContent = `当前存档：${scName}（分支 ${sess.active_branch} · 共 ${(sess.messages || []).length} 条记录）`;
  }
  if (agyRow) {
    agyRow.style.display = apiMode ? "none" : "flex";
  }
  if (agyEl) {
    agyEl.style.display = "none";
    agyEl.textContent = "";
  }
  const resultEl = document.getElementById("bookExportResultBanner");
  if (resultEl) {
    resultEl.style.display = "none";
    resultEl.innerHTML = "";
  }
  openModal("bookExportModal");

  try {
    const res = await fetch(
      `/api/session/export_info?session_id=${encodeURIComponent(sess.id)}&recover_agy=${apiMode ? "0" : "1"}`
    );
    if (!res.ok) return;
    const st = await res.json();
    if (!st || st.session_id !== (DATA && DATA.active_session && DATA.active_session.id)) return;
    const charsTxt = Number(st.total_chars || 0).toLocaleString("zh-CN");
    if (infoEl) {
      infoEl.textContent = `当前存档：${st.title || scName}（分支 ${st.branch} · ${st.scene_count} 幕剧情 · 约 ${charsTxt} 字）`;
    }
    if (!apiMode && agyEl && Number(st.summary_only_total || 0) > 0) {
      const rec = Number(st.recovered_count || 0);
      const tot = Number(st.summary_only_total || 0);
      const miss = Number(st.missing_count || 0);
      agyEl.style.display = "block";
      if (rec === tot) {
        agyEl.innerHTML = `✨ <strong>反重力极速速记已自动无损还原</strong>：检测到 ${tot} 幕反重力速记楼层，已从本地 Antigravity 对话日志完整恢复 <strong>${rec} / ${tot} 幕</strong>纯享长文（已自动剔除选项与状态栏）！`;
      } else if (rec > 0) {
        agyEl.innerHTML = `✨ <strong>反重力正文部分还原</strong>：已从本地 Antigravity 对话日志恢复 <strong>${rec} / ${tot} 幕</strong>完整长文；其余 ${miss} 幕未命中本地日志将保留速记节选。`;
      } else {
        agyEl.innerHTML = `⚠️ 检测到 ${tot} 幕反重力极速速记，但未在本机 Antigravity 对话日志中找到对应长文（可能已清理日志或来自其他设备），导出时将保留速记节选。`;
      }
    }
  } catch (_) {}
}

function downloadSessionBook(format) {
  const sess = DATA && DATA.active_session;
  if (!sess) return toast("当前没有激活存档");
  const apiMode = typeof isApiMode === "function" && isApiMode();
  const recoverChk = document.getElementById("bookRecoverAgyChk");
  const playerChk = document.getElementById("bookIncludePlayerChk");
  const oocChk = document.getElementById("bookStripOocChk");
  const recoverAgy = apiMode ? "0" : (recoverChk ? (recoverChk.checked ? "1" : "0") : "1");
  const includePlayer = playerChk ? (playerChk.checked ? "1" : "0") : "1";
  const stripOoc = oocChk ? (oocChk.checked ? "1" : "0") : "1";
  closeModal("bookExportModal");
  const fmt = format === "md" ? "md" : (format === "epub" ? "epub" : "html");
  const msg = fmt === "epub"
    ? "📘 正在生成标准 EPUB 电子书..."
    : (fmt === "html" ? "📖 正在生成离线精装 HTML 典藏书..." : "📝 正在生成 Markdown 电子书稿...");
  const mime = fmt === "epub"
    ? "application/epub+zip"
    : (fmt === "html" ? "text/html" : "text/markdown");
  toast(msg);
  _downloadUrlSmart(
    `/api/session/export?format=${fmt}&session_id=${encodeURIComponent(sess.id)}&recover_agy=${recoverAgy}&include_player=${includePlayer}&strip_ooc=${stripOoc}`,
    `${sess.id}_book.${fmt}`,
    mime
  );
}

async function publishSessionToBookshelf() {
  const sess = DATA && DATA.active_session;
  if (!sess) return toast("当前没有激活存档");
  const apiMode = typeof isApiMode === "function" && isApiMode();
  const recoverChk = document.getElementById("bookRecoverAgyChk");
  const playerChk = document.getElementById("bookIncludePlayerChk");
  const oocChk = document.getElementById("bookStripOocChk");
  const btn = document.getElementById("bookPublishShelfBtn");
  const resultEl = document.getElementById("bookExportResultBanner");
  const recoverAgy = !apiMode && (recoverChk ? recoverChk.checked : true);
  const includePlayer = playerChk ? playerChk.checked : true;
  const stripOoc = oocChk ? oocChk.checked : true;

  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/session/publish_to_shelf", {
      session_id: sess.id,
      recover_agy: recoverAgy,
      include_player: includePlayer,
      strip_ooc: stripOoc,
    });
    if (typeof refresh === "function") await refresh(true);
    const readerUrl = String(res.reader_url || (`/m?novel=${encodeURIComponent(res.novel_id || "")}`));
    const charsTxt = Number(res.total_chars || 0).toLocaleString("zh-CN");
    if (resultEl) {
      resultEl.innerHTML =
        `<div>✅ <strong>已送进极简书架！</strong>《${esc(res.title || "剧场物语")}》（共 ${Number(res.chapter_count || 0)} 章 · 约 ${charsTxt} 字）</div>` +
        `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;">` +
        `  <a class="btn sm primary" href="${esc(readerUrl)}" style="text-decoration:none;">📖 立刻在极简阅读器打开（可听书）</a>` +
        `  <button class="btn sm" type="button" onclick="closeModal('bookExportModal');if(typeof switchTab==='function')switchTab('novels')">📚 去小说工坊查看</button>` +
        `</div>`;
      resultEl.style.display = "block";
    }
    toast(`📚 已收录至极简书架：《${res.title || "剧场物语"}》（${res.chapter_count || 0} 章）`);
  } catch (e) {
    toast("送入书架失败：" + ((e && e.message) || e));
  } finally {
    if (btn) btn.disabled = false;
  }
}

function renderActClearBanner(ac) {
  if (!ac || typeof ac !== "object") return "";
  const cleared = esc(ac.cleared_title || "阶段章节");
  const nextTitle = esc(ac.next_title || "全章完结");
  const doneCnt = Number(ac.done_count || 0);
  const totalCnt = Number(ac.total_acts || 0);
  const pct = totalCnt > 0 ? Math.min(100, Math.round((doneCnt / totalCnt) * 100)) : 100;
  return `
    <div class="act-clear-banner">
      <div class="act-clear-kicker">🏆 ACT CLEAR · ${ac.all_done ? "全章通关" : `章节通关（${doneCnt}/${totalCnt}）`}</div>
      <div class="act-clear-main">已完成：${cleared}</div>
      <div class="act-clear-sub">${ac.all_done ? "✨ 这段史诗篇章已圆满落幕，可继续自由续写或导出典藏书留念" : `下一幕启程 → <strong>${nextTitle}</strong>`}</div>
      ${totalCnt > 0 ? `<div class="act-clear-bar"><div class="act-clear-bar-fill" style="width:${pct}%"></div></div>` : ""}
    </div>
  `;
}
