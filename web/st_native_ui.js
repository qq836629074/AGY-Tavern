/* AGY-Tavern Native ST High-ROI Utilities (Zero-Dependency, 97%+ Prefix-Cache Safe)
 * 1. Quick Replies (customizable capsule bar above chat input)
 * 2. Guided Generations (single-turn ephemeral director instruction, tail-only)
 * 3. ST Preset JSON Importer + Safe Pure-Text Display Regex Engine
 * 4. Prompt Inspector (read-only context & prefix-cache telemetry viewer)
 */
(function () {
  "use strict";

  var QR_STORAGE_KEY = "agy_tavern_quick_replies_v1";
  var QR_MODE_KEY = "agy_tavern_qr_autosend_v1";
  var QR_COLLAPSE_KEY = "agy_tavern_qr_collapsed_v1";

  var DEFAULT_QUICK_REPLIES = [
    { label: "⏩ 继续推进", text: "顺着当前节奏继续往下推进剧情，展开新的互动与细节。" },
    { label: "💭 细腻心理", text: "放慢一点节奏，细腻描写角色此刻的内心情绪变化、微表情与语气停顿。" },
    { label: "👀 观察四周", text: "环顾四周环境与光影细节，留意是否有被忽略的线索、物件或旁人反应。" },
    { label: "🎬 推进场景", text: "自然收束当前对话，将时间与场景流畅推向下一个关键节点。" },
  ];

  var _GUIDED_OPEN = false;
  var _GUIDED_TEXT = "";

  function _esc(s) {
    if (typeof esc === "function") return esc(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _getData() {
    if (typeof DATA !== "undefined" && DATA) return DATA;
    return window.DATA || null;
  }

  /* ==================== 1. Quick Replies ==================== */
  function loadQuickReplies() {
    try {
      var raw = localStorage.getItem(QR_STORAGE_KEY);
      if (raw) {
        var arr = JSON.parse(raw);
        if (Array.isArray(arr) && arr.length) {
          return arr
            .filter(function (x) { return x && x.label && x.text; })
            .map(function (x) { return { label: String(x.label).slice(0, 24), text: String(x.text).slice(0, 400) }; });
        }
      }
    } catch (e) {}
    return DEFAULT_QUICK_REPLIES.slice();
  }

  function saveQuickReplies(list) {
    try {
      localStorage.setItem(QR_STORAGE_KEY, JSON.stringify(list));
    } catch (e) {}
  }

  function isQrAutoSend() {
    try { return localStorage.getItem(QR_MODE_KEY) !== "fill"; } catch (e) { return true; }
  }

  function setQrAutoSend(autoSend) {
    try { localStorage.setItem(QR_MODE_KEY, autoSend ? "send" : "fill"); } catch (e) {}
  }

  function isQrCollapsed() {
    try { return localStorage.getItem(QR_COLLAPSE_KEY) === "1"; } catch (e) { return false; }
  }

  function toggleQrBar() {
    try { localStorage.setItem(QR_COLLAPSE_KEY, isQrCollapsed() ? "0" : "1"); } catch (e) {}
    if (typeof renderActionDock === "function") renderActionDock();
  }

  function triggerQuickReply(idx, ev) {
    var list = loadQuickReplies();
    var item = list[idx];
    if (!item) return;
    var fillOnly = !isQrAutoSend() || (ev && ev.shiftKey);
    var inp = document.getElementById("apiChatInput") || document.getElementById("freeActionInput");
    if (fillOnly) {
      if (inp) {
        inp.value = inp.value.trim() ? (inp.value.trim() + " " + item.text) : item.text;
        inp.focus();
      }
      if (typeof toast === "function") toast("已填入快捷指令「" + item.label + "」");
      return;
    }
    if (typeof isApiMode === "function" && isApiMode() && typeof sendApiMessage === "function") {
      sendApiMessage(item.text);
    } else if (inp) {
      inp.value = item.text;
      inp.focus();
      if (typeof toast === "function") toast("已填入快捷指令，点击发送/复制即可");
    }
  }

  function renderQuickRepliesBarHtml(disabled) {
    if (isQrCollapsed()) return "";
    var list = loadQuickReplies();
    var dis = disabled ? "disabled" : "";
    var modeTip = isQrAutoSend() ? "点击直接发送（Shift+点击仅填入）" : "点击填入输入框";
    var pills = list.map(function (it, idx) {
      return '<button type="button" class="qr-pill" ' + dis +
        ' title="' + _esc(it.text + "\n(" + modeTip + ")") + '"' +
        ' onclick="window.StNativeUI.triggerQuickReply(' + idx + ', event)">' +
        _esc(it.label) + "</button>";
    }).join("");
    return (
      '<div class="qr-bar">' +
      pills +
      '<button type="button" class="qr-pill qr-pill-gear" title="自定义快捷指令胶囊 / 切换点击直发或填入" onclick="window.StNativeUI.openQuickReplyModal()">⚙️</button>' +
      "</div>"
    );
  }

  function openQuickReplyModal() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    var modal = document.getElementById("stNativeModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "stNativeModal";
      modal.className = "modal-backdrop";
      modal.onclick = function (e) { if (e.target === modal) modal.classList.remove("open"); };
      document.body.appendChild(modal);
    }
    var list = loadQuickReplies();
    var autoSend = isQrAutoSend();
    var rows = list.map(function (it, idx) {
      return (
        '<div class="qr-edit-row" data-idx="' + idx + '" style="display:flex;gap:6px;align-items:center;margin-bottom:6px;">' +
        '<input class="qr-in-label" style="width:118px;flex-shrink:0;" value="' + _esc(it.label) + '" placeholder="胶囊名" />' +
        '<input class="qr-in-text" style="flex:1;min-width:0;" value="' + _esc(it.text) + '" placeholder="发送的快捷文本/指令" />' +
        '<button type="button" class="btn sm danger" onclick="this.parentElement.remove()">✕</button>' +
        "</div>"
      );
    }).join("");
    modal.innerHTML =
      '<div class="modal" style="width:min(620px,94vw);">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
      '<h3 style="margin:0;">⚡ 快捷指令胶囊（Quick Replies）</h3>' +
      '<button type="button" class="btn sm" onclick="document.getElementById(\'stNativeModal\').classList.remove(\'open\')">✕</button>' +
      "</div>" +
      '<label style="display:flex;align-items:center;gap:8px;font-size:12.5px;cursor:pointer;">' +
      '<input type="checkbox" id="qrAutoSendChk" ' + (autoSend ? "checked" : "") + ' /> 点击胶囊直接发送（取消勾选则仅填入输入框；按住 Shift 点击也可临时填入）' +
      "</label>" +
      '<div id="qrEditList" style="max-height:46vh;overflow-y:auto;padding-right:2px;">' + rows + "</div>" +
      '<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-top:6px;">' +
      '<div style="display:flex;gap:6px;">' +
      '<button type="button" class="btn sm" onclick="window.StNativeUI.appendQuickReplyRow()">＋ 新增胶囊</button>' +
      '<button type="button" class="btn sm" onclick="window.StNativeUI.resetQuickReplies()">↺ 恢复默认</button>' +
      "</div>" +
      '<button type="button" class="btn primary" onclick="window.StNativeUI.saveQuickReplyModal()">💾 保存生效</button>' +
      "</div></div>";
    modal.classList.add("open");
  }

  function appendQuickReplyRow() {
    var box = document.getElementById("qrEditList");
    if (!box) return;
    var row = document.createElement("div");
    row.className = "qr-edit-row";
    row.style.cssText = "display:flex;gap:6px;align-items:center;margin-bottom:6px;";
    row.innerHTML =
      '<input class="qr-in-label" style="width:118px;flex-shrink:0;" value="" placeholder="胶囊名（如：💬 追问）" />' +
      '<input class="qr-in-text" style="flex:1;min-width:0;" value="" placeholder="发送的快捷指令文本" />' +
      '<button type="button" class="btn sm danger" onclick="this.parentElement.remove()">✕</button>';
    box.appendChild(row);
    var inp = row.querySelector(".qr-in-label");
    if (inp) inp.focus();
  }

  function resetQuickReplies() {
    saveQuickReplies(DEFAULT_QUICK_REPLIES.slice());
    openQuickReplyModal();
    if (typeof renderActionDock === "function") renderActionDock();
    if (typeof toast === "function") toast("已恢复默认快捷指令胶囊");
  }

  function saveQuickReplyModal() {
    var box = document.getElementById("qrEditList");
    var chk = document.getElementById("qrAutoSendChk");
    if (chk) setQrAutoSend(chk.checked);
    var items = [];
    if (box) {
      box.querySelectorAll(".qr-edit-row").forEach(function (row) {
        var lbl = (row.querySelector(".qr-in-label")?.value || "").trim();
        var txt = (row.querySelector(".qr-in-text")?.value || "").trim();
        if (lbl && txt) items.push({ label: lbl.slice(0, 24), text: txt.slice(0, 400) });
      });
    }
    if (!items.length) items = DEFAULT_QUICK_REPLIES.slice();
    saveQuickReplies(items);
    var modal = document.getElementById("stNativeModal");
    if (modal) modal.classList.remove("open");
    if (typeof renderActionDock === "function") renderActionDock();
    if (typeof toast === "function") toast("⚡ 已保存 " + items.length + " 个快捷指令胶囊");
  }

  /* ==================== 2. Guided Generations (Single-Turn Burn-After-Send) ==================== */
  function toggleGuidedBar() {
    _GUIDED_OPEN = !_GUIDED_OPEN;
    if (typeof renderActionDock === "function") renderActionDock();
    if (_GUIDED_OPEN) {
      setTimeout(function () {
        var el = document.getElementById("guidedGenInput");
        if (el) el.focus();
      }, 20);
    }
  }

  function setGuidedText(val) {
    _GUIDED_TEXT = String(val || "");
  }

  function consumeGuidedText() {
    var el = document.getElementById("guidedGenInput");
    var txt = String((el ? el.value : _GUIDED_TEXT) || "").trim();
    _GUIDED_TEXT = "";
    if (el) el.value = "";
    return txt;
  }

  function clearGuidedText() {
    _GUIDED_TEXT = "";
    var el = document.getElementById("guidedGenInput");
    if (el) el.value = "";
    _GUIDED_OPEN = false;
    if (typeof renderActionDock === "function") renderActionDock();
  }

  function renderGuidedBarHtml(disabled) {
    if (!_GUIDED_OPEN && !_GUIDED_TEXT) return "";
    return (
      '<div class="guided-bar">' +
      '<span class="guided-lbl" title="仅注入本轮尾部动态区，发完自动清空，100% 不污染前缀缓存">🎯 临时指令</span>' +
      '<input id="guidedGenInput" type="text" ' + (disabled ? "disabled" : "") +
      ' value="' + _esc(_GUIDED_TEXT) + '"' +
      ' placeholder="本轮临时导演指令（用完即焚 · 0 影响前缀缓存，例：让她嘴硬心软地递过一杯热茶）"' +
      ' oninput="window.StNativeUI.setGuidedText(this.value)" />' +
      '<button type="button" class="btn sm" style="padding:2px 7px;flex-shrink:0;" title="清空并收起临时指令" onclick="window.StNativeUI.clearGuidedText()">✕</button>' +
      "</div>"
    );
  }

  function hasGuidedText() {
    return Boolean(_GUIDED_TEXT.trim()) || _GUIDED_OPEN;
  }

  /* ==================== 3. Safe Pure-Text Display Regex & ST Preset Importer ==================== */
  function _compileSafeRegex(rawPattern) {
    var pat = String(rawPattern || "").trim();
    if (!pat || pat.length > 400) return null;
    var body = pat;
    var flags = "g";
    var m = pat.match(/^\/([\s\S]+)\/([gimsuy]*)$/);
    if (m) {
      body = m[1];
      flags = m[2] || "g";
    }
    try {
      return new RegExp(body, flags);
    } catch (e) {
      return null;
    }
  }

  function applySafeRegexScripts(text) {
    var out = String(text || "");
    if (!out) return out;
    var d = _getData();
    var scripts = d && d.active_session && Array.isArray(d.active_session.active_regex_scripts)
      ? d.active_session.active_regex_scripts
      : [];
    if (!scripts.length) return out;
    for (var i = 0; i < scripts.length; i++) {
      var sc = scripts[i];
      if (!sc || sc.disabled) continue;
      // Only run pure display-layer AI output rules (placement includes 2, or unspecified)
      if (Array.isArray(sc.placement) && sc.placement.length && sc.placement.indexOf(2) === -1) continue;
      var rx = _compileSafeRegex(sc.findRegex || sc.find_regex);
      if (!rx) continue;
      var repl = String(sc.replaceString != null ? sc.replaceString : (sc.replace_string || ""));
      // Strip any accidental script/iframe tags from replacement
      repl = repl.replace(/<(?:script|style|iframe)\b[^>]*>[\s\S]*?<\/(?:script|style|iframe)>/gi, "");
      try {
        out = out.replace(rx, repl);
      } catch (e) {}
    }
    return out;
  }

  function triggerImportStPreset() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    var inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".json,application/json";
    inp.onchange = async function () {
      var file = inp.files && inp.files[0];
      if (!file) return;
      try {
        var text = await file.text();
        var rawObj = JSON.parse(text);
        var hasSampling = ["temperature", "temp", "top_p", "min_p", "frequency_penalty", "presence_penalty"]
          .some(function (k) { return typeof rawObj[k] === "number"; });
        var applySampling = false;
        if (hasSampling) {
          applySampling = confirm(
            "检测到该 ST 预设包含采样参数（temperature / top_p / min_p / 复读惩罚等）。\n\n是否同时将这组采样参数同步应用到当前激活的 API 方案？\n（「确定」= 导入文风并同步参数；「取消」= 仅导入文风预设）"
          );
        }
        var res = await api("/api/preset/import_st", {
          raw: rawObj,
          filename: file.name,
          apply_sampling: applySampling,
        });
        var extra = [];
        if (res.sampling_applied) extra.push("已同步采样参数");
        if (res.regex_count) extra.push("附带 " + res.regex_count + " 条纯文本正则");
        var suffix = extra.length ? "（" + extra.join(" · ") + "）" : "";
        if (typeof toast === "function") {
          toast("📥 已导入 ST 预设「" + (res.preset && res.preset.name ? res.preset.name : file.name) + "」" + suffix, 4500);
        }
        if (typeof refresh === "function") await refresh(true);
      } catch (err) {
        if (typeof toast === "function") toast("❌ 导入 ST 预设失败：" + (err.message || err));
      }
    };
    inp.click();
  }

  /* ==================== 4. Prompt Inspector (Read-Only Context & Cache Viewer) ==================== */
  async function openPromptInspectorModal() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    var modal = document.getElementById("stNativeModal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "stNativeModal";
      modal.className = "modal-backdrop";
      modal.onclick = function (e) { if (e.target === modal) modal.classList.remove("open"); };
      document.body.appendChild(modal);
    }
    var d = _getData();
    var sid = d && d.active_session ? d.active_session.id : "";
    modal.innerHTML =
      '<div class="modal" style="width:min(680px,95vw);">' +
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
      '<h3 style="margin:0;">🔍 上下文与缓存透视镜（Prompt Inspector）</h3>' +
      '<button type="button" class="btn sm" onclick="document.getElementById(\'stNativeModal\').classList.remove(\'open\')">✕</button>' +
      "</div>" +
      '<div class="meta-text" style="padding:18px 0;text-align:center;">⏳ 正在读取上一轮上下文与前缀缓存遥测数据…</div>' +
      "</div>";
    modal.classList.add("open");

    try {
      var res = await fetch("/api/llm/inspect?session_id=" + encodeURIComponent(sid), { cache: "no-store" });
      var payload = await res.json();
      var info = payload && payload.inspection;
      if (!info) {
        modal.querySelector(".modal").innerHTML =
          '<div style="display:flex;justify-content:space-between;align-items:center;">' +
          '<h3 style="margin:0;">🔍 上下文与缓存透视镜</h3>' +
          '<button type="button" class="btn sm" onclick="document.getElementById(\'stNativeModal\').classList.remove(\'open\')">✕</button>' +
          "</div>" +
          '<div class="panel-box" style="font-size:13px;color:var(--text-muted);line-height:1.6;">' +
          '当前会话尚未在 API 直连模式下完成过生成。先发送一轮对话后，即可在此查看各区块 Token 分布、前缀缓存命中率与实际触发的世界书词条！' +
          "</div>";
        return;
      }

      var totalTok = Math.max(1, Number(info.total_est_tokens || 1));
      var sysPct = Math.round((Number(info.system_est_tokens || 0) * 100) / totalTok);
      var histPct = Math.round((Number(info.history_est_tokens || 0) * 100) / totalTok);
      var tailPct = Math.max(1, 100 - sysPct - histPct);
      var hitPct = Number(info.cache_hit_pct || 0);
      var hitColor = hitPct >= 80 ? "var(--green)" : (hitPct > 0 ? "var(--gold)" : "var(--text-muted)");

      var loreList = Array.isArray(info.triggered_lore) ? info.triggered_lore : [];
      var loreHtml = loreList.length
        ? loreList.map(function (it) {
            return '<span class="tag ' + (it.constant ? "gold" : "accent") + '" style="font-size:11px;">' +
              (it.constant ? "📌 " : "🔑 ") + _esc(it.comment) + " · " + it.chars + "字 (~" + it.est_tokens + "t)</span>";
          }).join("")
        : '<span class="meta-text" style="font-size:12px;">（上一轮未命中动态世界书词条）</span>';

      var guidedHtml = info.guided_instruction
        ? '<div class="panel-box" style="padding:8px 10px;font-size:12px;"><strong>🎯 上一轮临时导演指令（尾部动态注入）：</strong> ' + _esc(info.guided_instruction) + "</div>"
        : "";

      var reasoningTok = Number(
        info.reasoning_tokens ||
        (info.usage && info.usage.reasoning_tokens) ||
        (info.meta && info.meta.reasoning_tokens) ||
        0
      );
      var reasoningHtml = reasoningTok > 0
        ? ' <span style="font-size:11px;color:var(--accent);">思考 ' + Math.round(reasoningTok) + "</span>"
        : "";

      modal.querySelector(".modal").innerHTML =
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
        '<h3 style="margin:0;">🔍 上下文与缓存透视镜 <span class="tag" style="font-size:11px;margin-left:4px;">' + _esc(info.model || "API") + "</span></h3>" +
        '<button type="button" class="btn sm" onclick="document.getElementById(\'stNativeModal\').classList.remove(\'open\')">✕</button>' +
        "</div>" +
        '<div class="pi-kpi-grid">' +
        '  <div class="pi-kpi"><div class="pi-kpi-lbl">前缀缓存命中率</div><div class="pi-kpi-val" style="color:' + hitColor + ';">' + (info.prompt_tokens > 0 ? (hitPct + "%") : "冷启动") + "</div></div>" +
        '  <div class="pi-kpi"><div class="pi-kpi-lbl">实测输入 / 省流</div><div class="pi-kpi-val">' + (info.prompt_tokens || info.total_est_tokens) + 't <span style="font-size:11px;color:var(--green);">省 ' + (info.cached_tokens || 0) + "t</span></div></div>" +
        '  <div class="pi-kpi"><div class="pi-kpi-lbl">未命中新增量</div><div class="pi-kpi-val">' + (info.miss_tokens || info.tail_est_tokens) + "t</div></div>" +
        '  <div class="pi-kpi"><div class="pi-kpi-lbl">总字数 / 历史轮数</div><div class="pi-kpi-val">' + (info.total_chars || 0) + "字 · " + (info.history_turns || 0) + "条" + reasoningHtml + "</div></div>" +
        "</div>" +
        '<div style="font-size:12px;">' +
        '  <div style="display:flex;justify-content:space-between;margin-bottom:4px;color:var(--text-muted);">' +
        '    <span>🧊 静态系统前缀（100% 缓存）：' + info.system_chars + "字 (~" + info.system_est_tokens + "t)</span>" +
        '    <span>📜 历史：' + info.history_chars + "字</span>" +
        '    <span>⚡ 动态尾：' + info.tail_chars + "字</span>" +
        "  </div>" +
        '  <div class="pi-bar-track">' +
        '    <div style="width:' + sysPct + '%;background:var(--accent);" title="静态系统前缀"></div>' +
        '    <div style="width:' + histPct + '%;background:var(--green);" title="历史对话缓存区"></div>' +
        '    <div style="width:' + tailPct + '%;background:var(--gold);" title="本轮动态尾（状态+触发词条+临时指令）"></div>' +
        "  </div>" +
        "</div>" +
        guidedHtml +
        '<div><div style="font-size:12px;font-weight:700;margin-bottom:5px;">📖 上一轮注入的世界书词条（' + loreList.length + ' 条）</div><div style="display:flex;flex-wrap:wrap;gap:5px;">' + loreHtml + "</div></div>" +
        '<details style="font-size:12px;background:var(--bg-sub);border:1px solid var(--border);border-radius:8px;padding:7px 10px;margin-top:6px;">' +
        '  <summary style="cursor:pointer;color:var(--accent);font-weight:700;">🧊 静态系统前缀全文（共 ' + Number(info.system_chars || (info.system_full || info.system_preview || "").length) + ' 字）</summary>' +
        '  <div style="display:flex;justify-content:flex-end;margin:6px 0 4px;">' +
        '    <button type="button" class="btn sm" id="piCopySysBtn">📋 复制静态前缀</button>' +
        '  </div>' +
        '  <pre id="piSysFullPre" style="white-space:pre-wrap;word-break:break-word;font-size:11px;max-height:38vh;overflow:auto;margin:0;padding:8px;border-radius:6px;background:var(--bg);border:1px solid var(--border);">' + _esc(info.system_full || info.system_preview || "") + "</pre>" +
        "</details>" +
        '<details style="font-size:12px;background:var(--bg-sub);border:1px solid var(--border);border-radius:8px;padding:7px 10px;margin-top:6px;">' +
        '  <summary style="cursor:pointer;color:var(--gold);font-weight:700;">⚡ 本轮动态尾部全文（共 ' + Number(info.tail_chars || (info.tail_full || info.tail_preview || "").length) + ' 字）</summary>' +
        '  <div style="display:flex;justify-content:flex-end;margin:6px 0 4px;">' +
        '    <button type="button" class="btn sm" id="piCopyTailBtn">📋 复制动态尾部</button>' +
        '  </div>' +
        '  <pre id="piTailFullPre" style="white-space:pre-wrap;word-break:break-word;font-size:11px;max-height:38vh;overflow:auto;margin:0;padding:8px;border-radius:6px;background:var(--bg);border:1px solid var(--border);">' + _esc(info.tail_full || info.tail_preview || "") + "</pre>" +
        "</details>";
      var _copyText = function (txt, label) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(txt).then(function () {
            if (typeof toast === "function") toast("📋 已复制" + label);
          }).catch(function () {
            if (typeof toast === "function") toast("复制失败，请手动选中文本复制");
          });
        } else if (typeof toast === "function") {
          toast("当前环境不支持一键复制，请手动选中文本复制");
        }
      };
      var sysBtn = document.getElementById("piCopySysBtn");
      if (sysBtn) sysBtn.onclick = function () { _copyText(String(info.system_full || info.system_preview || ""), "静态系统前缀"); };
      var tailBtn = document.getElementById("piCopyTailBtn");
      if (tailBtn) tailBtn.onclick = function () { _copyText(String(info.tail_full || info.tail_preview || ""), "本轮动态尾部"); };
    } catch (err) {
      modal.querySelector(".modal").innerHTML =
        '<div style="color:var(--red);">读取上下文透视数据失败：' + _esc(err.message || err) + "</div>";
    }
  }

  /* ==================== 5. Reading Font Size & Full Data Backup/Restore ==================== */
  var FONT_KEY = "agy_tavern_font_size_v1";
  var FONT_MODES = [
    { id: "sm", label: "紧凑" },
    { id: "md", label: "标准" },
    { id: "lg", label: "大号" },
    { id: "xl", label: "超大" },
  ];

  function getReadingFontSize() {
    try {
      var v = localStorage.getItem(FONT_KEY) || "md";
      if (FONT_MODES.some(function (m) { return m.id === v; })) return v;
    } catch (e) {}
    return "md";
  }

  function applyReadingFontSize(sizeId, silent) {
    var ok = FONT_MODES.some(function (m) { return m.id === sizeId; }) ? sizeId : "md";
    try { localStorage.setItem(FONT_KEY, ok); } catch (e) {}
    document.documentElement.dataset.fontSize = ok;
    if (!silent) {
      var found = FONT_MODES.find(function (m) { return m.id === ok; });
      if (typeof toast === "function") toast("📖 正文阅读字号已切换为：" + (found ? found.label : ok));
      if (typeof ACTIVE_TAB !== "undefined" && (ACTIVE_TAB === "settings" || ACTIVE_TAB === "stage") && typeof renderAll === "function") {
        renderAll({ preserveScroll: true });
      }
    }
  }

  function cycleReadingFontSize() {
    var cur = getReadingFontSize();
    var idx = FONT_MODES.findIndex(function (m) { return m.id === cur; });
    var next = FONT_MODES[(idx + 1) % FONT_MODES.length];
    applyReadingFontSize(next.id, false);
  }

  function renderReadingFontSettingsCard() {
    var cur = getReadingFontSize();
    var btns = FONT_MODES.map(function (m) {
      return '<button type="button" class="btn sm ' + (cur === m.id ? "primary" : "") +
        '" onclick="window.StNativeUI.applyReadingFontSize(\'' + m.id + '\', false)">' + m.label + "</button>";
    }).join("");
    return (
      '<div class="card tts-settings-card" style="margin-bottom:0;">' +
      '  <div class="tts-settings-head" style="flex-wrap:wrap;gap:10px;">' +
      '    <div>' +
      '      <h3 style="margin:0;font-size:15px;">📖 剧场阅读字号</h3>' +
      '      <div class="meta-text" style="font-size:12px;margin-top:2px;">调节对话正文与 Galgame 台词框字号，长篇阅读和手机竖屏更护眼（剧场顶栏也可随时点 🅰️ 切换）</div>' +
      "    </div>" +
      '    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">' + btns + "</div>" +
      "  </div>" +
      "</div>"
    );
  }

  function renderBackupSettingsCard() {
    return (
      '<div class="card tts-settings-card" style="margin-bottom:0;">' +
      '  <div class="tts-settings-head" style="flex-wrap:wrap;gap:10px;">' +
      '    <div>' +
      '      <h3 style="margin:0;font-size:15px;">💾 一键全量备份与恢复</h3>' +
      '      <div class="meta-text" style="font-size:12px;margin-top:2px;">把你所有的剧情存档、自建角色卡、世界书、人设、头像和背景打包成一个压缩包，换手机或重装系统也不怕丢档</div>' +
      '      <label style="display:inline-flex;align-items:center;gap:6px;margin-top:6px;font-size:11.5px;color:var(--text-muted);cursor:pointer;">' +
      '        <input type="checkbox" id="backupIncludeSecretsChk" /> 同时备份 API 密钥配置（仅限自己换设备迁移时勾选，分享给别人请勿勾选）' +
      "      </label>" +
      "    </div>" +
      '    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">' +
      '      <button type="button" class="btn sm primary" onclick="window.StNativeUI.exportFullBackup()">📦 一键备份 (.zip)</button>' +
      '      <button type="button" class="btn sm" onclick="window.StNativeUI.triggerRestoreBackup()">📥 从备份恢复</button>' +
      "    </div>" +
      "  </div>" +
      "</div>"
    );
  }

  function _parseDispositionFilename(disp, fallback) {
    if (!disp) return fallback;
    var mUtf8 = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;\r\n]+)/i.exec(disp);
    if (mUtf8 && mUtf8[1]) {
      try {
        var dec = decodeURIComponent(mUtf8[1].trim().replace(/^["']|["']$/g, ""));
        if (dec) return dec;
      } catch (_) {}
    }
    var mPlain = /filename\s*=\s*"([^"\r\n]+)"/i.exec(disp) || /filename\s*=\s*([^;\r\n]+)/i.exec(disp);
    if (mPlain && mPlain[1]) {
      var nm = mPlain[1].trim().replace(/^["']|["']$/g, "");
      if (nm) return nm;
    }
    return fallback;
  }

  function _triggerAnchorDownload(url, filename) {
    var a = document.createElement("a");
    a.href = url;
    if (filename) a.download = filename;
    a.style.display = "none";
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { a.remove(); }, 800);
  }

  function exportFullBackup() {
    var chk = document.getElementById("backupIncludeSecretsChk");
    var inc = chk && chk.checked ? "1" : "0";
    var url = "/api/backup/export?include_secrets=" + inc;
    if (typeof toast === "function") toast("📦 正在打包你的全部本地存档与资产…");

    // Android APK: prefer native bridge (Base64 for standard backups, WebView DownloadListener stream for huge zips)
    if (window.AgyAndroid && typeof window.AgyAndroid.saveBase64File === "function") {
      fetch(url)
        .then(function (res) {
          if (!res.ok) throw new Error("HTTP " + res.status);
          var fname = _parseDispositionFilename(res.headers.get("Content-Disposition"), "AGY-Tavern_Backup.zip");
          return res.blob().then(function (blob) { return { blob: blob, fname: fname }; });
        })
        .then(function (pack) {
          if (pack.blob.size > 24 * 1024 * 1024) {
            _triggerAnchorDownload(url, pack.fname);
            return;
          }
          var reader = new FileReader();
          reader.onload = function () {
            var dataUrl = String(reader.result || "");
            var idx = dataUrl.indexOf(",");
            var b64 = idx >= 0 ? dataUrl.slice(idx + 1) : dataUrl;
            var ok = false;
            try {
              ok = !!window.AgyAndroid.saveBase64File(pack.fname, "application/zip", b64);
            } catch (_) {
              ok = false;
            }
            if (ok) {
              if (typeof toast === "function") {
                toast("📱 备份已存入系统「下载/AGY-Tavern」目录：" + pack.fname);
              }
            } else {
              _triggerAnchorDownload(url, pack.fname);
            }
          };
          reader.onerror = function () {
            _triggerAnchorDownload(url, pack.fname);
          };
          reader.readAsDataURL(pack.blob);
        })
        .catch(function () {
          _triggerAnchorDownload(url, "AGY-Tavern_Backup.zip");
        });
      return;
    }

    _triggerAnchorDownload(url, "AGY-Tavern_Backup.zip");
  }

  function triggerRestoreBackup() {
    if (window.MobileNav && typeof window.MobileNav.close === "function") window.MobileNav.close();
    var inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".zip,application/zip";
    inp.onchange = async function () {
      var file = inp.files && inp.files[0];
      if (!file) return;
      if (!confirm("确认从「" + file.name + "」恢复本地数据？\n\n同名存档和自建卡会按备份内容恢复，备份包里没有的其他文件不会被删除。")) {
        return;
      }
      try {
        if (typeof toast === "function") toast("⏳ 正在安全校验并恢复备份包…", 4000);
        var res = await fetch("/api/backup/restore", {
          method: "POST",
          headers: { "Content-Type": "application/zip" },
          body: file,
        });
        var data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || "恢复失败");
        var c = data.counts || {};
        if (typeof toast === "function") {
          toast(
            "✅ 已恢复 " + data.total_restored + " 个文件（存档 " + (c.sessions || 0) +
            " · 角色 " + (c.characters || 0) + " · 世界书 " + (c.lorebooks || 0) + " · 剧本 " + (c.scenarios || 0) + "）！",
            5500
          );
        }
        if (typeof refresh === "function") await refresh(true);
      } catch (err) {
        if (typeof toast === "function") toast("❌ 恢复备份失败：" + (err.message || err), 5000);
      }
    };
    inp.click();
  }

  // Apply persisted reading font size immediately on load
  applyReadingFontSize(getReadingFontSize(), true);

  window.StNativeUI = {
    renderQuickRepliesBarHtml: renderQuickRepliesBarHtml,
    triggerQuickReply: triggerQuickReply,
    openQuickReplyModal: openQuickReplyModal,
    appendQuickReplyRow: appendQuickReplyRow,
    resetQuickReplies: resetQuickReplies,
    saveQuickReplyModal: saveQuickReplyModal,
    toggleQrBar: toggleQrBar,
    isQrCollapsed: isQrCollapsed,
    toggleGuidedBar: toggleGuidedBar,
    setGuidedText: setGuidedText,
    consumeGuidedText: consumeGuidedText,
    clearGuidedText: clearGuidedText,
    renderGuidedBarHtml: renderGuidedBarHtml,
    hasGuidedText: hasGuidedText,
    applySafeRegexScripts: applySafeRegexScripts,
    triggerImportStPreset: triggerImportStPreset,
    openPromptInspectorModal: openPromptInspectorModal,
    getReadingFontSize: getReadingFontSize,
    applyReadingFontSize: applyReadingFontSize,
    cycleReadingFontSize: cycleReadingFontSize,
    renderReadingFontSettingsCard: renderReadingFontSettingsCard,
    renderBackupSettingsCard: renderBackupSettingsCard,
    exportFullBackup: exportFullBackup,
    triggerRestoreBackup: triggerRestoreBackup,
  };
  window.openPromptInspectorModal = openPromptInspectorModal;
  window.triggerImportStPreset = triggerImportStPreset;
  window.renderReadingFontSettingsCard = renderReadingFontSettingsCard;
  window.renderBackupSettingsCard = renderBackupSettingsCard;
  window.cycleReadingFontSize = cycleReadingFontSize;
})();
