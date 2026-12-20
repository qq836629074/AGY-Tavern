/* AGY-Tavern v0.5.0 Pillar 5 — Optional External Engine Extension Center UI
 * Pure vanilla JS (zero dependencies). Exposes `window.ExtCenterUI`.
 * - ALL external engines default to OFF ("默认关闭 · 随插随用").
 * - Image Engine: ComfyUI / SD Forge, .safetensors auto-fetch, workflow placeholder editor,
 *   neural rembg toggle, 6-expression async sprite forge with progress + single-slot reroll + cancel,
 *   and 16:9 floor story CG trigger.
 * - Voice Engine: GPT-SoVITS v2/v1 / SiliconFlow CosyVoice2 / Custom HTTP template,
 *   quotes-only toggle, BA/Arknights 5s ref cache reuse toggle, test-speak button,
 *   and `speakDialogueIfEnabled(page, actor)` with AbortController + generation counter.
 */
(function () {
  "use strict";

  var EMOTION_LIST = [
    { key: "normal", label: "常态" },
    { key: "happy", label: "开心" },
    { key: "shy", label: "害羞" },
    { key: "angry", label: "生气" },
    { key: "sad", label: "难过" },
    { key: "surprised", label: "惊讶" },
  ];

  var DEFAULT_IMG_URLS = {
    comfyui: "http://127.0.0.1:8188",
    sd_forge: "http://127.0.0.1:7860",
  };

  var DEFAULT_VOICE_URLS = {
    gpt_sovits: "http://127.0.0.1:9880",
    siliconflow_cosyvoice2: "https://api.siliconflow.cn/v1/audio/speech",
    custom_http: "",
  };

  var QUOTE_DETECT_RE = /“[^”\r\n]+”|「[^」\r\n]+」|『[^』\r\n]+』|"[^"\r\n]{2,}"/;

  var S = {
    loaded: false,
    loadingPromise: null,
    activeTab: "image",
    config: {
      image: {
        enabled: false,
        provider: "comfyui",
        base_url: DEFAULT_IMG_URLS.comfyui,
        api_key: "",
        has_api_key: false,
        checkpoint: "",
        custom_workflow_json: "",
        custom_cg_workflow_json: "",
        neural_rembg: false,
        rembg_model: "isnet-anime",
        negative_prompt: "",
        steps: 24,
        cfg_scale: 7.0,
      },
      voice: {
        enabled: false,
        provider: "gpt_sovits",
        base_url: DEFAULT_VOICE_URLS.gpt_sovits,
        api_key: "",
        has_api_key: false,
        api_mode: "auto",
        model: "FunAudioLLM/CosyVoice2-0.5B",
        voice: "",
        text_lang: "zh",
        prompt_lang: "ja",
        default_ref_audio: "",
        default_prompt_text: "",
        quotes_only: true,
        reuse_builtin_voice_ref: true,
        custom_http_template: {
          url: "",
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body_template: '{"text": "{{text}}", "speaker": "{{speaker}}", "ref_audio": "{{ref_audio}}", "prompt_text": "{{prompt_text}}", "lang": "{{lang}}"}',
          response_format: "audio",
          json_audio_field: "audio",
        },
        speaker_map: {},
      },
    },
    templates: { portrait: null, cg: null },
    checkpoints: [],
    probeImage: null,
    probeVoice: null,
    voiceCacheStats: null,
    activeSpriteJob: null,
    activeCgJob: null,
    pollTimer: null,
    pollInFlight: false,
    pollFailCount: 0,
    allowBackgroundPoll: false,
    // Galgame TTS cancellation & overlap guard
    ttsGen: 0,
    ttsAbort: null,
    ttsAudio: null,
    // Optional hooks for integrator callbacks
    onSpritesUpdated: null,
    onFloorCgReady: null,
  };

  function _esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _toast(msg, isErr) {
    if (typeof window.toast === "function") {
      window.toast(msg);
      return;
    }
    if (typeof window.showToast === "function") {
      window.showToast(msg, isErr ? "error" : "info");
      return;
    }
    var statusEl = document.getElementById("extCenterStatus");
    if (statusEl) {
      statusEl.textContent = msg;
      statusEl.className = "extc-status " + (isErr ? "err" : "ok");
    }
  }

  async function _apiJson(url, opts) {
    var fetchOpts = Object.assign({ headers: { "Content-Type": "application/json" } }, opts || {});
    var res = await fetch(url, fetchOpts);
    var data = await res.json().catch(function () {
      return { ok: false, error: "HTTP " + res.status };
    });
    if (!res.ok && data && data.ok !== false) {
      data.ok = false;
      data.error = data.error || ("HTTP " + res.status);
    }
    return data;
  }

  function _injectStyles() {
    if (document.getElementById("extCenterStyles")) return;
    var style = document.createElement("style");
    style.id = "extCenterStyles";
    style.textContent = [
      ".extc-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;inset:0;z-index:var(--z-modal-ext,1460);background:var(--bg-backdrop);backdrop-filter:blur(6px);display:none;align-items:center;justify-content:center;padding:16px;}",
      ".extc-backdrop.open{display:flex;}",
      ".extc-modal{width:min(880px,96vw);max-height:90vh;background:var(--bg-elev);border:1px solid var(--border-strong);border-radius:var(--radius-modal,18px);box-shadow:var(--shadow-modal);color:var(--text);display:flex;flex-direction:column;overflow:hidden;font-size:13px;}",
      ".extc-head{min-height:54px;display:flex;align-items:center;justify-content:space-between;padding:14px 20px;border-bottom:1px solid var(--border);background:var(--bg-card);}",
      ".extc-title{font-size:15.5px;font-weight:700;display:flex;align-items:center;gap:8px;color:var(--text-strong);}",
      ".extc-badge{font-size:11px;padding:2px 8px;border-radius:999px;background:var(--badge-accent-bg);color:var(--badge-accent-fg);border:1px solid var(--badge-accent-bd);font-weight:600;}",
      ".extc-close{background:transparent;border:1px solid var(--border);color:var(--text-muted);border-radius:10px;padding:4px 10px;cursor:pointer;}",
      ".extc-close:hover{color:var(--text-strong);border-color:var(--border-strong);background:var(--bg-hover);}",
      ".extc-tabs{display:flex;align-items:center;gap:8px;padding:10px 20px;border-bottom:1px solid var(--border);background:var(--bg-sub);}",
      ".extc-tab{background:transparent;border:1px solid var(--border);color:var(--text-muted);padding:7px 14px;border-radius:10px;cursor:pointer;font-weight:600;display:flex;align-items:center;gap:6px;}",
      ".extc-tab.active{background:var(--accent-soft);border-color:var(--accent);color:var(--text-strong);}",
      ".extc-dot{width:8px;height:8px;border-radius:50%;background:var(--switch-off);display:inline-block;}",
      ".extc-dot.on{background:var(--green);box-shadow:0 0 8px rgba(90,210,157,.55);}",
      ".extc-spacer{flex:1;}",
      ".extc-body{padding:16px 20px;overflow-y:auto;display:flex;flex-direction:column;gap:14px;}",
      ".extc-card{background:var(--bg-card);border:1px solid var(--border);border-radius:14px;padding:14px;display:flex;flex-direction:column;gap:10px;}",
      ".extc-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}",
      ".extc-grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;}",
      ".extc-field{display:flex;flex-direction:column;gap:4px;}",
      ".extc-field label{font-size:12px;color:var(--text-muted);}",
      ".extc-input,.extc-select,.extc-textarea{width:100%;box-sizing:border-box;background:var(--bg-input,var(--bg-track));border:1px solid var(--border);color:var(--text);border-radius:var(--radius-input,12px);padding:8px 12px;font-size:12.5px;font-family:inherit;}",
      ".extc-input:focus,.extc-select:focus,.extc-textarea:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft);}",
      ".extc-textarea{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;min-height:110px;resize:vertical;line-height:1.45;}",
      ".extc-toggle{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none;font-weight:600;}",
      ".extc-toggle input{width:16px;height:16px;accent-color:var(--accent);}",
      ".extc-btn{background:var(--bg-hover);border:1px solid var(--border-strong);color:var(--text-strong);border-radius:10px;padding:7px 13px;cursor:pointer;font-size:12.5px;font-weight:600;}",
      ".extc-btn:hover{filter:brightness(1.06);}",
      ".extc-btn.primary{background:var(--accent-btn);border-color:transparent;color:#fff;}",
      ".extc-btn.danger{background:var(--badge-red-bg);border-color:var(--badge-red-bd);color:var(--badge-red-fg);}",
      ".extc-btn.sm{padding:4px 9px;font-size:11.5px;border-radius:9px;}",
      ".extc-btn:disabled{opacity:.45;cursor:not-allowed;}",
      ".extc-hint{font-size:11.5px;color:var(--text-dim);line-height:1.5;}",
      ".extc-status{font-size:12px;padding:7px 11px;border-radius:10px;background:var(--bg-surface-soft);border:1px solid var(--border);}",
      ".extc-status.ok{background:var(--badge-green-bg);border-color:var(--badge-green-bd);color:var(--badge-green-fg);}",
      ".extc-status.err{background:var(--badge-red-bg);border-color:var(--badge-red-bd);color:var(--badge-red-fg);}",
      ".extc-progress{height:8px;border-radius:999px;background:var(--bg-track);overflow:hidden;border:1px solid var(--border);}",
      ".extc-progress>div{height:100%;background:var(--accent-btn);transition:width .25s ease;}",
      ".extc-slots{display:grid;grid-template-columns:repeat(auto-fill,minmax(118px,1fr));gap:8px;}",
      ".extc-slot{background:var(--bg-surface-soft);border:1px solid var(--border);border-radius:12px;padding:8px;display:flex;flex-direction:column;align-items:center;gap:6px;text-align:center;}",
      ".extc-slot img{width:84px;height:112px;object-fit:cover;border-radius:8px;background:var(--bg-sub);}",
      ".extc-slot-ph{width:84px;height:112px;border-radius:8px;background:var(--bg-sub);display:flex;align-items:center;justify-content:center;font-size:11px;color:var(--text-dim);}",
      ".extc-cg-preview{width:100%;max-height:220px;object-fit:cover;border-radius:12px;border:1px solid var(--border);}",
      ".extc-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 20px;border-top:1px solid var(--border);background:var(--bg-card);}",
    ].join("\n");
    document.head.appendChild(style);
  }

  async function refreshConfig() {
    if (S.loadingPromise) return S.loadingPromise;
    S.loadingPromise = _apiJson("/api/ext/config", { method: "GET" })
      .then(function (res) {
        if (res && res.ok && res.config) {
          S.config = res.config;
          if (res.templates) S.templates = res.templates;
          if (res.voice_cache_stats) S.voiceCacheStats = res.voice_cache_stats;
          S.loaded = true;
        }
        return S.config;
      })
      .catch(function () {
        return S.config;
      })
      .finally(function () {
        S.loadingPromise = null;
      });
    return S.loadingPromise;
  }

  async function saveConfig(patch) {
    var res = await _apiJson("/api/ext/config", {
      method: "POST",
      body: JSON.stringify(patch || {}),
    });
    if (res && res.ok && res.config) {
      S.config = res.config;
      S.loaded = true;
      _toast("扩展中心配置已保存");
      return res;
    }
    _toast("保存失败: " + ((res && res.error) || "未知错误"), true);
    return res;
  }

  // ── Galgame Page-Flip Voice Hook (AbortController + Generation Counter) ──

  function stopVoice() {
    S.ttsGen += 1;
    if (S.ttsAbort) {
      try {
        S.ttsAbort.abort();
      } catch (e) {}
      S.ttsAbort = null;
    }
    if (S.ttsAudio) {
      try {
        S.ttsAudio.pause();
        S.ttsAudio.src = "";
      } catch (e) {}
      S.ttsAudio = null;
    }
  }

  function _resolvePageFields(page, actor) {
    var text = "";
    var kind = "";
    var mood = "normal";
    var actorName = "";
    if (typeof page === "string") {
      text = page;
    } else if (page && typeof page === "object") {
      text = String(page.text || page.spoken_text || "");
      kind = String(page.kind || "");
      mood = String(page.mood || "normal");
      if (page.speaker && typeof page.speaker === "object") {
        actorName = String(page.speaker.name || page.speaker.shortName || page.speaker.key || "");
      } else if (typeof page.speaker === "string") {
        actorName = page.speaker;
      } else if (page.speakerLabel && page.speakerLabel !== "旁白" && page.speakerLabel !== "系统提示") {
        actorName = String(page.speakerLabel);
      }
    }
    if (actor) {
      if (typeof actor === "string") {
        actorName = actor;
      } else if (typeof actor === "object") {
        actorName = String(actor.name || actor.shortName || actor.key || actorName);
      }
    }
    return { text: text.trim(), kind: kind, mood: mood, actor: actorName.trim() };
  }

  async function speakDialogueIfEnabled(page, actor) {
    // Always abort prior in-flight TTS and stop active audio on EVERY page flip!
    stopVoice();
    var myGen = S.ttsGen;

    if (!S.loaded) {
      await refreshConfig();
      if (myGen !== S.ttsGen) return { played: false, skipped: true, reason: "superseded" };
    }

    var vc = (S.config && S.config.voice) || {};
    if (!vc.enabled) {
      return { played: false, skipped: true, reason: "disabled" };
    }

    var info = _resolvePageFields(page, actor);
    if (!info.text) {
      return { played: false, skipped: true, reason: "empty" };
    }
    if (info.kind === "system") {
      return { played: false, skipped: true, reason: "system_line" };
    }
    // Fast client-side narration skip when quotes_only is enabled
    if (vc.quotes_only !== false && info.kind === "narration" && !QUOTE_DETECT_RE.test(info.text)) {
      return { played: false, skipped: true, reason: "narration_skipped" };
    }

    var controller = typeof AbortController === "function" ? new AbortController() : null;
    S.ttsAbort = controller;

    try {
      var res = await fetch("/api/ext/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller ? controller.signal : undefined,
        body: JSON.stringify({
          text: info.text,
          actor: info.actor,
          mood: info.mood,
        }),
      });
      if (myGen !== S.ttsGen) {
        return { played: false, skipped: true, reason: "aborted_after_fetch" };
      }
      var data = await res.json().catch(function () {
        return { ok: false };
      });
      if (!data || !data.ok || data.skipped || !data.audio_url) {
        return { played: false, skipped: true, reason: (data && data.reason) || "no_audio" };
      }
      if (myGen !== S.ttsGen) {
        return { played: false, skipped: true, reason: "superseded" };
      }

      var audio = new Audio(data.audio_url);
      S.ttsAudio = audio;
      try {
        await audio.play();
      } catch (playErr) {
        return { played: false, skipped: false, reason: "autoplay_blocked", audio_url: data.audio_url };
      }
      return { played: true, cached: Boolean(data.cached), audio_url: data.audio_url, spoken_text: data.spoken_text };
    } catch (err) {
      if (err && err.name === "AbortError") {
        return { played: false, skipped: true, reason: "aborted" };
      }
      return { played: false, skipped: false, reason: String(err && err.message ? err.message : err) };
    } finally {
      if (S.ttsAbort === controller) {
        S.ttsAbort = null;
      }
    }
  }


  async function probeConnections() {
    _toast("正在测试连接并刷新模型列表…");
    var res = await _apiJson("/api/ext/probe", { method: "POST", body: "{}" });
    if (res && res.ok) {
      S.probeImage = res.image || null;
      S.probeVoice = res.voice || null;
      if (S.probeImage && Array.isArray(S.probeImage.checkpoints)) {
        S.checkpoints = S.probeImage.checkpoints;
      }
      var msgParts = [];
      if (S.probeImage) {
        msgParts.push(
          "图像(" + S.probeImage.provider + "): " +
          (S.probeImage.ok ? ("✅ " + S.probeImage.count + " 个模型") : ("❌ " + (S.probeImage.error || "未连接")))
        );
      }
      if (S.probeVoice) {
        msgParts.push(
          "语音(" + S.probeVoice.provider + "): " +
          (S.probeVoice.ok ? "✅ 已连接" : ("❌ " + (S.probeVoice.error || "未连接")))
        );
      }
      _toast(msgParts.join(" ｜ "), !(S.probeImage && S.probeImage.ok) && !(S.probeVoice && S.probeVoice.ok));
      _renderBody();
    } else {
      _toast("探测失败: " + ((res && res.error) || "未知错误"), true);
    }
    return res;
  }

  async function refreshCheckpoints() {
    var res = await _apiJson("/api/ext/image/checkpoints", { method: "GET" });
    if (res && res.ok && Array.isArray(res.checkpoints)) {
      S.checkpoints = res.checkpoints;
      S.probeImage = res;
      _toast("已刷新 " + res.checkpoints.length + " 个 .safetensors 模型");
      _renderBody();
    } else {
      _toast("获取模型失败: " + ((res && res.error) || "请确认引擎已启动"), true);
    }
    return res;
  }

  var MAX_POLL_FAILS = 3;

  function _isJobActive(job) {
    return Boolean(job && (job.status === "running" || job.status === "queued"));
  }

  function _isModalOpen() {
    var bd = document.getElementById("extCenterBackdrop");
    return Boolean(bd && bd.classList.contains("open"));
  }

  function _canPoll() {
    if (typeof document !== "undefined" && document.hidden) return false;
    if (!_isJobActive(S.activeSpriteJob) && !_isJobActive(S.activeCgJob)) return false;
    if (_isModalOpen()) return S.activeTab === "image" || S.allowBackgroundPoll;
    return S.allowBackgroundPoll;
  }

  function _pausePolling() {
    if (S.pollTimer) {
      clearInterval(S.pollTimer);
      S.pollTimer = null;
    }
  }

  function _setStatusText(msg, isErr) {
    var statusEl = document.getElementById("extCenterStatus");
    if (statusEl) {
      statusEl.textContent = msg;
      statusEl.className = "extc-status " + (isErr ? "err" : "ok");
    }
  }

  function _stopPollingIfIdle() {
    if (!_isJobActive(S.activeSpriteJob) && !_isJobActive(S.activeCgJob)) {
      _pausePolling();
      S.allowBackgroundPoll = false;
    }
  }

  function _ensurePolling() {
    if (!_canPoll()) return;
    if (S.pollTimer) return;
    S.pollTimer = setInterval(function () {
      _pollActiveJobs();
    }, 1000);
  }

  async function _pollActiveJobs() {
    if (S.pollInFlight) return;
    if (!_canPoll()) {
      _pausePolling();
      return;
    }
    S.pollInFlight = true;
    var changed = false;
    try {
      if (_isJobActive(S.activeSpriteJob)) {
        try {
          var sr = await _apiJson("/api/ext/image/jobs/" + encodeURIComponent(S.activeSpriteJob.job_id), { method: "GET" });
          if (sr && sr.ok) {
            S.pollFailCount = 0;
            S.activeSpriteJob = sr;
            changed = true;
            if (sr.status === "done") {
              _toast("立绘锻造完成（成功 " + sr.succeeded + "/" + sr.total + "）" + (sr.rembg_fallback ? " · 已回退前端抠图" : ""));
              _setStatusText("立绘锻造已完成（成功 " + sr.succeeded + "/" + sr.total + "）", false);
              if (typeof S.onSpritesUpdated === "function") {
                try { S.onSpritesUpdated(sr.avatar_key, sr.sprite_manifest || sr.slots); } catch (e) {}
              }
              if (window.VNStageUI && typeof window.VNStageUI.refreshSprites === "function") {
                try { window.VNStageUI.refreshSprites(sr.avatar_key); } catch (e) {}
              }
            } else if (sr.status === "cancelled") {
              _toast("立绘锻造任务已取消");
              _setStatusText("立绘锻造任务已取消", false);
            } else if (sr.status === "error") {
              var sErr = sr.error || "请检查引擎";
              _toast("立绘锻造失败: " + sErr, true);
              _setStatusText("立绘锻造失败: " + sErr, true);
            } else if (!_isJobActive(sr)) {
              var sEndMsg = sr.error || ("任务已结束 (" + (sr.status || "unknown") + ")");
              _toast("立绘锻造已停止: " + sEndMsg, true);
              _setStatusText("立绘锻造已停止: " + sEndMsg, true);
            }
          } else {
            var sNotOk = (sr && sr.error) || "任务不存在或已过期";
            S.activeSpriteJob = Object.assign({}, S.activeSpriteJob, { status: "expired", error: sNotOk });
            changed = true;
            _toast("立绘锻造轮询已停止: " + sNotOk, true);
            _setStatusText("立绘锻造已停止: " + sNotOk, true);
          }
        } catch (err) {
          S.pollFailCount += 1;
        }
      }
      if (_isJobActive(S.activeCgJob)) {
        try {
          var cr = await _apiJson("/api/ext/image/jobs/" + encodeURIComponent(S.activeCgJob.job_id), { method: "GET" });
          if (cr && cr.ok) {
            S.pollFailCount = 0;
            S.activeCgJob = cr;
            changed = true;
            if (cr.status === "done" && cr.result) {
              _toast("16:9 剧情 CG 已生成并绑定到楼层 #" + cr.floor);
              _setStatusText("16:9 剧情 CG 已生成（楼层 #" + cr.floor + "）", false);
              if (typeof S.onFloorCgReady === "function") {
                try { S.onFloorCgReady(cr.result); } catch (e) {}
              }
            } else if (cr.status === "cancelled") {
              _toast("剧情 CG 任务已取消");
              _setStatusText("剧情 CG 任务已取消", false);
            } else if (cr.status === "error") {
              var cErr = cr.error || "请检查引擎";
              _toast("剧情 CG 生成失败: " + cErr, true);
              _setStatusText("剧情 CG 生成失败: " + cErr, true);
            } else if (!_isJobActive(cr)) {
              var cEndMsg = cr.error || ("任务已结束 (" + (cr.status || "unknown") + ")");
              _toast("剧情 CG 轮询已停止: " + cEndMsg, true);
              _setStatusText("剧情 CG 已停止: " + cEndMsg, true);
            }
          } else {
            var cNotOk = (cr && cr.error) || "任务不存在或已过期";
            S.activeCgJob = Object.assign({}, S.activeCgJob, { status: "expired", error: cNotOk });
            changed = true;
            _toast("剧情 CG 轮询已停止: " + cNotOk, true);
            _setStatusText("剧情 CG 已停止: " + cNotOk, true);
          }
        } catch (err2) {
          S.pollFailCount += 1;
        }
      }
      if (S.pollFailCount >= MAX_POLL_FAILS) {
        var netStopMsg = "后台任务状态轮询连续失败 " + MAX_POLL_FAILS + " 次，已停止轮询";
        if (_isJobActive(S.activeSpriteJob)) {
          S.activeSpriteJob = Object.assign({}, S.activeSpriteJob, { status: "error", error: netStopMsg });
          changed = true;
        }
        if (_isJobActive(S.activeCgJob)) {
          S.activeCgJob = Object.assign({}, S.activeCgJob, { status: "error", error: netStopMsg });
          changed = true;
        }
        _toast(netStopMsg, true);
        _setStatusText(netStopMsg, true);
      }
    } finally {
      S.pollInFlight = false;
      if (changed && _isModalOpen()) _renderBody();
      _stopPollingIfIdle();
    }
  }

  async function startSpriteForge(opts) {
    var payload = Object.assign({}, opts || {});
    var res = await _apiJson("/api/ext/image/forge_sprites", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (res && res.ok && res.job_id) {
      S.activeSpriteJob = res;
      S.pollFailCount = 0;
      if (!_isModalOpen()) S.allowBackgroundPoll = true;
      _ensurePolling();
      _toast("已启动后台 6 表情立绘锻造（不阻塞界面）");
      _renderBody();
    } else {
      _toast("启动立绘锻造失败: " + ((res && res.error) || "请先开启外部图像引擎"), true);
    }
    return res;
  }

  async function rerollSpriteSlot(avatarKey, slot, characterPrompt) {
    var res = await _apiJson("/api/ext/image/reroll_slot", {
      method: "POST",
      body: JSON.stringify({
        avatar_key: avatarKey,
        slot: slot,
        character_prompt: characterPrompt || "",
      }),
    });
    if (res && res.ok && res.job_id) {
      S.activeSpriteJob = res;
      S.pollFailCount = 0;
      if (!_isModalOpen()) S.allowBackgroundPoll = true;
      _ensurePolling();
      _toast("正在重绘单表情槽位：" + slot);
      _renderBody();
    } else {
      _toast("重绘失败: " + ((res && res.error) || "未知错误"), true);
    }
    return res;
  }

  async function cancelImageJob(jobId) {
    var jid = jobId || (S.activeSpriteJob && S.activeSpriteJob.job_id) || (S.activeCgJob && S.activeCgJob.job_id);
    if (!jid) return { ok: false, error: "无活动任务" };
    var res = await _apiJson("/api/ext/image/jobs/" + encodeURIComponent(jid) + "/cancel", {
      method: "POST",
      body: "{}",
    });
    if (res && res.ok) {
      if (S.activeSpriteJob && S.activeSpriteJob.job_id === jid) S.activeSpriteJob = res;
      if (S.activeCgJob && S.activeCgJob.job_id === jid) S.activeCgJob = res;
      _toast("已发送取消信号");
      _renderBody();
      _stopPollingIfIdle();
    }
    return res;
  }

  async function startFloorCg(opts) {
    var payload = Object.assign({}, opts || {});
    var res = await _apiJson("/api/ext/image/floor_cg", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (res && res.ok && res.job_id) {
      S.activeCgJob = res;
      S.pollFailCount = 0;
      if (!_isModalOpen()) S.allowBackgroundPoll = true;
      _ensurePolling();
      _toast("已启动后台 16:9 剧情 CG 绘制");
      _renderBody();
    } else {
      _toast("启动 CG 生成失败: " + ((res && res.error) || "请先开启外部图像引擎"), true);
    }
    return res;
  }

  async function testSpeak(sampleText, actor) {
    stopVoice();
    var text = String(sampleText || "“主人，扩展语音引擎连接正常，随时可以开始演绎哦！”");
    var res = await _apiJson("/api/ext/voice/speak", {
      method: "POST",
      body: JSON.stringify({
        text: text,
        actor: String(actor || ""),
        bypass_quotes_filter: true,
      }),
    });
    if (res && res.ok && res.audio_url) {
      var audio = new Audio(res.audio_url);
      S.ttsAudio = audio;
      audio.play().catch(function () {});
      _toast(
        "试听成功" + (res.cached ? "（命中本地缓存）" : "") +
        (res.ref_source ? (" · 复用原声: " + res.ref_source) : "")
      );
      return res;
    }
    _toast("试听失败: " + ((res && (res.error || res.reason)) || "请检查语音引擎开关与地址"), true);
    return res;
  }

  function _guessActiveContext() {
    var d = (typeof DATA === "object" && DATA) ? DATA : (typeof window.DATA === "object" && window.DATA ? window.DATA : null);
    var sess = d && d.active_session ? d.active_session : null;
    var charId = (sess && (sess.character_id || (sess.character && sess.character.id))) || "demo_char";
    var charName = (sess && (sess.character_name || (sess.character && sess.character.name))) || "";
    var sid = (sess && sess.id) || "session_default";
    var floor = (sess && Array.isArray(sess.messages) && sess.messages.length) ? sess.messages.length : 1;
    var loc = (sess && sess.state && sess.state.location) ? String(sess.state.location) : "";
    return { avatarKey: charId, charName: charName, sessionId: sid, floor: floor, location: loc };
  }

  function _ensureModal() {
    _injectStyles();
    var bd = document.getElementById("extCenterBackdrop");
    if (bd) return bd;
    bd = document.createElement("div");
    bd.id = "extCenterBackdrop";
    bd.className = "extc-backdrop";
    bd.innerHTML = [
      '<div class="extc-modal" role="dialog" aria-modal="true" aria-label="外部引擎扩展中心">',
      '  <div class="extc-head">',
      '    <div class="extc-title">🧩 外部引擎扩展中心 <span class="extc-badge">默认关闭 · 随插随用</span></div>',
      '    <button type="button" class="extc-close" data-extc-close>✕ 关闭</button>',
      '  </div>',
      '  <div class="extc-tabs">',
      '    <button type="button" class="extc-tab" data-extc-tab="image"><span id="extcImgDot" class="extc-dot"></span>🎨 图像引擎 (ComfyUI / SD Forge)</button>',
      '    <button type="button" class="extc-tab" data-extc-tab="voice"><span id="extcVoiceDot" class="extc-dot"></span>🎙️ 语音引擎 (GPT-SoVITS / CosyVoice2)</button>',
      '    <div class="extc-spacer"></div>',
      '    <button type="button" class="extc-btn sm" data-extc-probe>🔌 测试连接 &amp; 刷新模型</button>',
      '  </div>',
      '  <div id="extCenterBody" class="extc-body"></div>',
      '  <div class="extc-foot">',
      '    <div id="extCenterStatus" class="extc-status">所有外部引擎默认关闭，关闭时自动沿用内置免 Key 搜图与原声缓存。</div>',
      '    <div class="extc-row">',
      '      <button type="button" class="extc-btn primary" data-extc-save>💾 保存配置</button>',
      '    </div>',
      '  </div>',
      '</div>',
    ].join("\n");
    bd.addEventListener("click", function (ev) {
      if (ev.target === bd || ev.target.closest("[data-extc-close]")) {
        close();
        return;
      }
      var tabBtn = ev.target.closest("[data-extc-tab]");
      if (tabBtn) {
        _syncFormIntoState();
        S.activeTab = tabBtn.getAttribute("data-extc-tab") || "image";
        _renderBody();
        if (_canPoll()) {
          _ensurePolling();
          _pollActiveJobs();
        } else {
          _pausePolling();
        }
        return;
      }
      if (ev.target.closest("[data-extc-probe]")) {
        _syncFormIntoState();
        saveConfig({ image: S.config.image, voice: S.config.voice }).then(function () {
          probeConnections();
        });
        return;
      }
      if (ev.target.closest("[data-extc-save]")) {
        _syncFormIntoState();
        saveConfig({ image: S.config.image, voice: S.config.voice }).then(function () {
          _updateTabDots();
        });
      }
    });
    document.body.appendChild(bd);
    return bd;
  }

  function _updateTabDots() {
    var imgDot = document.getElementById("extcImgDot");
    var vcDot = document.getElementById("extcVoiceDot");
    if (imgDot) imgDot.classList.toggle("on", Boolean(S.config.image && S.config.image.enabled));
    if (vcDot) vcDot.classList.toggle("on", Boolean(S.config.voice && S.config.voice.enabled));
    var tabs = document.querySelectorAll("[data-extc-tab]");
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].classList.toggle("active", tabs[i].getAttribute("data-extc-tab") === S.activeTab);
    }
  }

  function _renderImageTab() {
    var img = S.config.image || {};
    var ctx = _guessActiveContext();
    var ckpts = S.checkpoints.slice();
    if (img.checkpoint && ckpts.indexOf(img.checkpoint) === -1) ckpts.unshift(img.checkpoint);
    var ckptOpts = ['<option value="">（自动 / 刷新列表后选择 .safetensors）</option>'].concat(
      ckpts.map(function (c) {
        return '<option value="' + _esc(c) + '"' + (c === img.checkpoint ? " selected" : "") + ">" + _esc(c) + "</option>";
      })
    ).join("");

    var sJob = S.activeSpriteJob;
    var sRunning = Boolean(sJob && (sJob.status === "running" || sJob.status === "queued"));
    var sSlotsHtml = "";
    if (sJob && sJob.slots) {
      sSlotsHtml = '<div class="extc-slots">' + EMOTION_LIST.map(function (em) {
        var st = sJob.slots[em.key];
        if (!st) return "";
        var visual = st.url
          ? '<img src="' + _esc(st.url) + '" alt="' + _esc(em.label) + '">'
          : '<div class="extc-slot-ph">' + _esc(st.status === "running" ? "绘制中…" : (st.status === "error" ? "失败" : st.status)) + "</div>";
        return [
          '<div class="extc-slot">',
          visual,
          '  <div><strong>' + _esc(em.label) + "</strong> <span class=\"extc-hint\">(" + _esc(st.status) + ")</span></div>",
          '  <button type="button" class="extc-btn sm" data-extc-reroll="' + _esc(em.key) + '"' + (sRunning ? " disabled" : "") + ">🎲 重绘</button>",
          "</div>",
        ].join("");
      }).join("") + "</div>";
    }

    var cgJob = S.activeCgJob;
    var cgRunning = Boolean(cgJob && (cgJob.status === "running" || cgJob.status === "queued"));
    var cgPreview = (cgJob && cgJob.result && cgJob.result.url)
      ? '<img class="extc-cg-preview" src="' + _esc(cgJob.result.url) + '" alt="16:9 CG">'
      : "";

    return [
      '<div class="extc-card">',
      '  <div class="extc-row">',
      '    <label class="extc-toggle"><input type="checkbox" id="extcImgEnabled"' + (img.enabled ? " checked" : "") + "> 启用外部图像引擎（默认关闭 · 随插随用）</label>",
      '    <div class="extc-spacer"></div>',
      '    <button type="button" class="extc-btn sm" data-extc-refresh-ckpts>🔄 刷新 .safetensors 模型</button>',
      '  </div>',
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>图像引擎后端</label><select id="extcImgProvider" class="extc-select">',
      '      <option value="comfyui"' + (img.provider === "comfyui" ? " selected" : "") + '>ComfyUI（默认 :8188）</option>',
      '      <option value="sd_forge"' + (img.provider === "sd_forge" ? " selected" : "") + '>SD Forge / A1111（默认 :7860）</option>',
      '    </select></div>',
      '    <div class="extc-field"><label>接口地址 Base URL</label><input id="extcImgUrl" class="extc-input" value="' + _esc(img.base_url || "") + '" placeholder="http://127.0.0.1:8188"></div>',
      '    <div class="extc-field"><label>可选 API Key（云端反代/鉴权用）</label><input id="extcImgKey" type="password" class="extc-input" value="' + _esc(img.api_key || "") + '" placeholder="本地部署留空即可"></div>',
      '    <div class="extc-field"><label>主模型 Checkpoint (.safetensors)</label><select id="extcImgCkpt" class="extc-select">' + ckptOpts + '</select></div>',
      '  </div>',
      '  <div class="extc-row">',
      '    <label class="extc-toggle"><input type="checkbox" id="extcImgRembg"' + (img.neural_rembg ? " checked" : "") + "> 启用神经网络抠图 (SD Forge rembg / ComfyUI RMBG，不可用时自动回退前端抠图)</label>",
      '  </div>',
      img.provider === "comfyui" ? [
        '  <div class="extc-field">',
        '    <div class="extc-row"><label>ComfyUI 自定义 API 工作流 JSON（留空使用内置极简立绘/CG 模板）</label><div class="extc-spacer"></div>',
        '      <button type="button" class="extc-btn sm" data-extc-load-tpl="portrait">📋 填入立绘模板</button>',
        '      <button type="button" class="extc-btn sm" data-extc-load-tpl="cg">🖼️ 填入 16:9 CG 模板</button>',
        '      <button type="button" class="extc-btn sm" data-extc-reset-tpl>↩️ 恢复默认</button>',
        '    </div>',
        '    <textarea id="extcImgWorkflow" class="extc-textarea" placeholder="粘贴 ComfyUI 导出的 API JSON，支持占位符：{{prompt}} {{negative_prompt}} {{ckpt_name}} {{width}} {{height}} {{seed}}">' + _esc(img.custom_workflow_json || "") + '</textarea>',
        '    <div class="extc-hint">可用占位符：<code>{{prompt}}</code>、<code>{{negative_prompt}}</code>、<code>{{ckpt_name}}</code>、<code>{{width}}</code>、<code>{{height}}</code>、<code>{{seed}}</code></div>',
        '  </div>',
      ].join("\n") : "",
      '</div>',
      '<div class="extc-card">',
      '  <div class="extc-row"><strong>🎭 6 表情同种子透明立绘批量锻造（后台异步 · 不阻塞界面）</strong><div class="extc-spacer"></div>',
      sRunning ? '<button type="button" class="extc-btn danger sm" data-extc-cancel-sprite>⏹️ 取消任务</button>' : "",
      '  </div>',
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>角色槽位 ID (avatar_key)</label><input id="extcForgeKey" class="extc-input" value="' + _esc((sJob && sJob.avatar_key) || ctx.avatarKey) + '"></div>',
      '    <div class="extc-field"><label>固定基础种子（留空随机，6 表情共享一致脸型）</label><input id="extcForgeSeed" class="extc-input" value="' + _esc((sJob && sJob.base_seed) || "") + '" placeholder="留空自动随机"></div>',
      '  </div>',
      '  <div class="extc-field"><label>角色外观提示词 Prompt</label><input id="extcForgePrompt" class="extc-input" value="' + _esc((sJob && sJob.character_prompt) || (ctx.charName ? (ctx.charName + ", anime girl") : "")) + '" placeholder="例如: 1girl, silver hair, blue eyes, academy uniform"></div>',
      '  <div class="extc-row">',
      '    <button type="button" class="extc-btn primary" data-extc-forge-sprites' + (sRunning ? " disabled" : "") + '>✨ 开始 6 表情批量锻造</button>',
      sJob ? '<span class="extc-hint">进度：' + _esc(sJob.done || 0) + "/" + _esc(sJob.total || 6) + " (" + _esc(sJob.percent || 0) + "%) · 状态: " + _esc(sJob.status) + (sJob.error ? (" · " + _esc(sJob.error)) : "") + (sJob.rembg_fallback ? " · rembg 已回退" : "") + "</span>" : "",
      '  </div>',
      sJob ? '<div class="extc-progress"><div style="width:' + Math.min(100, Number(sJob.percent || 0)) + '%"></div></div>' : "",
      sSlotsHtml,
      '</div>',
      '<div class="extc-card">',
      '  <div class="extc-row"><strong>🖼️ 楼层 16:9 剧情 CG 绘测</strong><div class="extc-spacer"></div>',
      cgRunning ? '<button type="button" class="extc-btn danger sm" data-extc-cancel-cg>⏹️ 取消</button>' : "",
      '  </div>',
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>绑定会话 ID / 楼层</label><input id="extcCgFloor" class="extc-input" value="' + _esc(ctx.floor) + '" placeholder="楼层号"></div>',
      '    <div class="extc-field"><label>剧情画面描述 Prompt</label><input id="extcCgPrompt" class="extc-input" value="' + _esc(ctx.location ? (ctx.location + ", dramatic sunset lighting") : "") + '" placeholder="例如: rooftop at sunset, sakura petals, two students talking"></div>',
      '  </div>',
      '  <div class="extc-row">',
      '    <button type="button" class="extc-btn" data-extc-forge-cg' + (cgRunning ? " disabled" : "") + '>🎬 生成 16:9 剧情 CG</button>',
      cgJob ? '<span class="extc-hint">CG 状态：' + _esc(cgJob.status) + (cgJob.error ? (" · " + _esc(cgJob.error)) : "") + "</span>" : "",
      '  </div>',
      cgPreview,
      '</div>',
    ].join("\n");
  }


  function _renderVoiceTab() {
    var vc = S.config.voice || {};
    var tpl = vc.custom_http_template || {};
    var headersStr = "{}";
    try {
      headersStr = JSON.stringify(tpl.headers || { "Content-Type": "application/json" }, null, 2);
    } catch (e) {}
    var cacheNote = S.voiceCacheStats
      ? ("本地语音缓存：" + (S.voiceCacheStats.files || 0) + " 条 / " + (S.voiceCacheStats.total_mb || 0) + " MB")
      : "相同角色台词自动命中本地确定性缓存，绝不重复扣费。";

    return [
      '<div class="extc-card">',
      '  <div class="extc-row">',
      '    <label class="extc-toggle"><input type="checkbox" id="extcVoiceEnabled"' + (vc.enabled ? " checked" : "") + "> 启用外部语音合成引擎（默认关闭 · 随插随用）</label>",
      '  </div>',
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>语音引擎后端</label><select id="extcVoiceProvider" class="extc-select">',
      '      <option value="gpt_sovits"' + (vc.provider === "gpt_sovits" ? " selected" : "") + '>本地 GPT-SoVITS（默认 :9880）</option>',
      '      <option value="siliconflow_cosyvoice2"' + (vc.provider === "siliconflow_cosyvoice2" ? " selected" : "") + '>云端 SiliconFlow CosyVoice2</option>',
      '      <option value="custom_http"' + (vc.provider === "custom_http" ? " selected" : "") + '>自定义 HTTP TTS 模板 (Fish/IndexTTS/F5)</option>',
      '    </select></div>',
      '    <div class="extc-field"><label>接口地址 Base URL</label><input id="extcVoiceUrl" class="extc-input" value="' + _esc(vc.base_url || "") + '" placeholder="http://127.0.0.1:9880"></div>',
      vc.provider === "gpt_sovits" ? (
        '    <div class="extc-field"><label>GPT-SoVITS 接口版本</label><select id="extcVoiceApiMode" class="extc-select">' +
        '      <option value="auto"' + (vc.api_mode === "auto" ? " selected" : "") + '>自动探测（优先 api_v2.py /tts，失败回退 api.py）</option>' +
        '      <option value="v2"' + (vc.api_mode === "v2" ? " selected" : "") + '>仅 api_v2.py (POST /tts)</option>' +
        '      <option value="v1"' + (vc.api_mode === "v1" ? " selected" : "") + '>仅旧版 api.py (POST /)</option>' +
        '    </select></div>'
      ) : (
        '    <div class="extc-field"><label>API Key (Bearer)</label><input id="extcVoiceKey" type="password" class="extc-input" value="' + _esc(vc.api_key || "") + '" placeholder="sk-..."></div>'
      ),
      vc.provider === "siliconflow_cosyvoice2" ? (
        '    <div class="extc-field"><label>模型名 Model</label><input id="extcVoiceModel" class="extc-input" value="' + _esc(vc.model || "FunAudioLLM/CosyVoice2-0.5B") + '"></div>' +
        '    <div class="extc-field"><label>音色 ID Voice（留空则自动用参考音频克隆）</label><input id="extcVoiceSpeaker" class="extc-input" value="' + _esc(vc.voice || "") + '" placeholder="例如: FunAudioLLM/CosyVoice2-0.5B:alex"></div>'
      ) : (
        '    <div class="extc-field"><label>合成语言 / 参考音色语言</label><div class="extc-row">' +
        '      <input id="extcVoiceLang" class="extc-input" style="flex:1" value="' + _esc(vc.text_lang || "zh") + '" placeholder="zh">' +
        '      <input id="extcVoicePromptLang" class="extc-input" style="flex:1" value="' + _esc(vc.prompt_lang || "ja") + '" placeholder="ja">' +
        '    </div></div>'
      ),
      '  </div>',
      vc.provider === "custom_http" ? [
        '  <div class="extc-grid2">',
        '    <div class="extc-field"><label>模板请求 URL</label><input id="extcTplUrl" class="extc-input" value="' + _esc(tpl.url || vc.base_url || "") + '" placeholder="http://127.0.0.1:8080/v1/tts"></div>',
        '    <div class="extc-field"><label>请求方法 / 返回格式</label><div class="extc-row">',
        '      <select id="extcTplMethod" class="extc-select" style="flex:1"><option value="POST"' + (tpl.method !== "GET" ? " selected" : "") + '>POST</option><option value="GET"' + (tpl.method === "GET" ? " selected" : "") + '>GET</option></select>',
        '      <select id="extcTplRespFmt" class="extc-select" style="flex:1"><option value="audio"' + (tpl.response_format !== "json_base64" ? " selected" : "") + '>原始音频流</option><option value="json_base64"' + (tpl.response_format === "json_base64" ? " selected" : "") + '>JSON Base64</option></select>',
        '    </div></div>',
        '  </div>',
        '  <div class="extc-field"><label>自定义请求头 Headers (JSON)</label><textarea id="extcTplHeaders" class="extc-textarea" style="min-height:66px">' + _esc(headersStr) + '</textarea></div>',
        '  <div class="extc-field"><label>自定义 Body 模板 JSON</label><textarea id="extcTplBody" class="extc-textarea">' + _esc(tpl.body_template || "") + '</textarea>',
        '    <div class="extc-hint">占位符：<code>{{text}}</code>、<code>{{speaker}}</code>、<code>{{ref_audio}}</code>、<code>{{ref_audio_b64}}</code>、<code>{{prompt_text}}</code>、<code>{{lang}}</code></div>',
        '  </div>',
      ].join("\n") : "",
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>默认参考音频路径（可选）</label><input id="extcVoiceRef" class="extc-input" value="' + _esc(vc.default_ref_audio || "") + '" placeholder="留空时自动复用内置 BA/方舟 缓存音频"></div>',
      '    <div class="extc-field"><label>默认参考文本 prompt_text（可选）</label><input id="extcVoicePromptText" class="extc-input" value="' + _esc(vc.default_prompt_text || "") + '" placeholder="参考音频对应的台词文本"></div>',
      '  </div>',
      '  <div class="extc-row">',
      '    <label class="extc-toggle"><input type="checkbox" id="extcVoiceQuotesOnly"' + (vc.quotes_only !== false ? " checked" : "") + "> 仅念引号内角色台词（自动跳过旁白描写，省流又沉浸）</label>",
      '  </div>',
      '  <div class="extc-row">',
      '    <label class="extc-toggle"><input type="checkbox" id="extcVoiceReuseRef"' + (vc.reuse_builtin_voice_ref !== false ? " checked" : "") + "> 复用内置 BA / 明日方舟 5 秒原声缓存作为参考音色</label>",
      '  </div>',
      '</div>',
      '<div class="extc-card">',
      '  <div class="extc-row"><strong>🔊 语音试听 &amp; 本地缓存</strong><div class="extc-spacer"></div><span class="extc-hint">' + _esc(cacheNote) + '</span></div>',
      '  <div class="extc-grid2">',
      '    <div class="extc-field"><label>试听角色名（自动匹配 BA/方舟 缓存）</label><input id="extcTestActor" class="extc-input" value="' + _esc(_guessActiveContext().charName || "日奈") + '"></div>',
      '    <div class="extc-field"><label>试听台词</label><input id="extcTestLine" class="extc-input" value="“你好呀，外部语音引擎已经准备就绪了！”"></div>',
      '  </div>',
      '  <div class="extc-row">',
      '    <button type="button" class="extc-btn primary" data-extc-test-speak>▶️ 试听测试</button>',
      '    <button type="button" class="extc-btn sm" data-extc-stop-speak>⏹️ 停止播放</button>',
      '    <button type="button" class="extc-btn danger sm" data-extc-clear-vcache>🧹 清空语音缓存</button>',
      '  </div>',
      '</div>',
    ].join("\n");
  }

  function _val(id) {
    var el = document.getElementById(id);
    return el ? el.value : null;
  }

  function _checked(id) {
    var el = document.getElementById(id);
    return el ? Boolean(el.checked) : null;
  }

  function _syncFormIntoState() {
    var img = S.config.image || (S.config.image = {});
    var vc = S.config.voice || (S.config.voice = {});

    if (document.getElementById("extcImgEnabled")) {
      img.enabled = _checked("extcImgEnabled");
      img.provider = _val("extcImgProvider") || img.provider;
      img.base_url = (_val("extcImgUrl") || "").trim();
      img.api_key = (_val("extcImgKey") || "").trim();
      img.checkpoint = (_val("extcImgCkpt") || "").trim();
      img.neural_rembg = _checked("extcImgRembg");
      if (document.getElementById("extcImgWorkflow")) {
        img.custom_workflow_json = _val("extcImgWorkflow") || "";
      }
    }

    if (document.getElementById("extcVoiceEnabled")) {
      vc.enabled = _checked("extcVoiceEnabled");
      vc.provider = _val("extcVoiceProvider") || vc.provider;
      vc.base_url = (_val("extcVoiceUrl") || "").trim();
      if (document.getElementById("extcVoiceApiMode")) vc.api_mode = _val("extcVoiceApiMode") || "auto";
      if (document.getElementById("extcVoiceKey")) vc.api_key = (_val("extcVoiceKey") || "").trim();
      if (document.getElementById("extcVoiceModel")) vc.model = (_val("extcVoiceModel") || "").trim();
      if (document.getElementById("extcVoiceSpeaker")) vc.voice = (_val("extcVoiceSpeaker") || "").trim();
      if (document.getElementById("extcVoiceLang")) vc.text_lang = (_val("extcVoiceLang") || "zh").trim();
      if (document.getElementById("extcVoicePromptLang")) vc.prompt_lang = (_val("extcVoicePromptLang") || "ja").trim();
      vc.default_ref_audio = (_val("extcVoiceRef") || "").trim();
      vc.default_prompt_text = (_val("extcVoicePromptText") || "").trim();
      vc.quotes_only = _checked("extcVoiceQuotesOnly");
      vc.reuse_builtin_voice_ref = _checked("extcVoiceReuseRef");
      if (document.getElementById("extcTplUrl")) {
        var hdrs = (vc.custom_http_template && vc.custom_http_template.headers) || { "Content-Type": "application/json" };
        try {
          var parsedHdr = JSON.parse(_val("extcTplHeaders") || "{}");
          if (parsedHdr && typeof parsedHdr === "object") hdrs = parsedHdr;
        } catch (e) {}
        vc.custom_http_template = {
          url: (_val("extcTplUrl") || "").trim(),
          method: _val("extcTplMethod") || "POST",
          response_format: _val("extcTplRespFmt") || "audio",
          headers: hdrs,
          body_template: _val("extcTplBody") || "",
          json_audio_field: (vc.custom_http_template && vc.custom_http_template.json_audio_field) || "audio",
        };
      }
    }
  }

  function _bindBodyEvents(body) {
    body.onchange = function (ev) {
      var id = ev.target && ev.target.id;
      if (id === "extcImgProvider") {
        _syncFormIntoState();
        var nextProv = ev.target.value;
        S.config.image.provider = nextProv;
        if (S.config.image.base_url === DEFAULT_IMG_URLS.comfyui || S.config.image.base_url === DEFAULT_IMG_URLS.sd_forge || !S.config.image.base_url) {
          S.config.image.base_url = DEFAULT_IMG_URLS[nextProv] || "";
        }
        _renderBody();
      } else if (id === "extcVoiceProvider") {
        _syncFormIntoState();
        var nextVp = ev.target.value;
        S.config.voice.provider = nextVp;
        if (!S.config.voice.base_url || S.config.voice.base_url === DEFAULT_VOICE_URLS.gpt_sovits || S.config.voice.base_url === DEFAULT_VOICE_URLS.siliconflow_cosyvoice2) {
          S.config.voice.base_url = DEFAULT_VOICE_URLS[nextVp] || "";
        }
        _renderBody();
      } else if (id === "extcImgEnabled" || id === "extcVoiceEnabled") {
        _syncFormIntoState();
        _updateTabDots();
      }
    };

    body.onclick = function (ev) {
      var target = ev.target;
      if (target.closest("[data-extc-refresh-ckpts]")) {
        _syncFormIntoState();
        saveConfig({ image: S.config.image }).then(refreshCheckpoints);
        return;
      }
      var tplBtn = target.closest("[data-extc-load-tpl]");
      if (tplBtn) {
        var kind = tplBtn.getAttribute("data-extc-load-tpl");
        var tplObj = S.templates && S.templates[kind];
        var ta = document.getElementById("extcImgWorkflow");
        if (ta && tplObj) {
          ta.value = JSON.stringify(tplObj, null, 2);
          _syncFormIntoState();
          _toast("已载入内置 " + (kind === "cg" ? "16:9 CG" : "立绘") + " 工作流模板");
        }
        return;
      }
      if (target.closest("[data-extc-reset-tpl]")) {
        var taReset = document.getElementById("extcImgWorkflow");
        if (taReset) taReset.value = "";
        S.config.image.custom_workflow_json = "";
        _toast("已清空自定义 JSON，将使用内置极简模板");
        return;
      }
      if (target.closest("[data-extc-forge-sprites]")) {
        _syncFormIntoState();
        var fKey = (_val("extcForgeKey") || "").trim();
        var fPrompt = (_val("extcForgePrompt") || "").trim();
        var fSeedRaw = (_val("extcForgeSeed") || "").trim();
        var fSeed = fSeedRaw ? parseInt(fSeedRaw, 10) : null;
        saveConfig({ image: S.config.image }).then(function () {
          startSpriteForge({
            avatar_key: fKey,
            character_prompt: fPrompt,
            base_seed: isNaN(fSeed) ? null : fSeed,
          });
        });
        return;
      }
      var rerollBtn = target.closest("[data-extc-reroll]");
      if (rerollBtn) {
        var slot = rerollBtn.getAttribute("data-extc-reroll");
        var rKey = (_val("extcForgeKey") || (S.activeSpriteJob && S.activeSpriteJob.avatar_key) || "").trim();
        var rPrompt = (_val("extcForgePrompt") || (S.activeSpriteJob && S.activeSpriteJob.character_prompt) || "").trim();
        rerollSpriteSlot(rKey, slot, rPrompt);
        return;
      }
      if (target.closest("[data-extc-cancel-sprite]") && S.activeSpriteJob) {
        cancelImageJob(S.activeSpriteJob.job_id);
        return;
      }
      if (target.closest("[data-extc-cancel-cg]") && S.activeCgJob) {
        cancelImageJob(S.activeCgJob.job_id);
        return;
      }
      if (target.closest("[data-extc-forge-cg]")) {
        _syncFormIntoState();
        var ctx = _guessActiveContext();
        var cgFloor = (_val("extcCgFloor") || String(ctx.floor)).trim();
        var cgPrompt = (_val("extcCgPrompt") || "").trim();
        saveConfig({ image: S.config.image }).then(function () {
          startFloorCg({
            session_id: ctx.sessionId,
            floor: cgFloor,
            scene_prompt: cgPrompt,
          });
        });
        return;
      }
      if (target.closest("[data-extc-test-speak]")) {
        _syncFormIntoState();
        var actor = (_val("extcTestActor") || "").trim();
        var line = (_val("extcTestLine") || "").trim();
        saveConfig({ voice: S.config.voice }).then(function () {
          testSpeak(line, actor);
        });
        return;
      }
      if (target.closest("[data-extc-stop-speak]")) {
        stopVoice();
        _toast("已停止语音播放");
        return;
      }
      if (target.closest("[data-extc-clear-vcache]")) {
        _apiJson("/api/ext/voice/cache/clear", { method: "POST", body: "{}" }).then(function (r) {
          if (r && r.ok) {
            S.voiceCacheStats = r.cache_stats || null;
            _toast("已清空 " + (r.removed || 0) + " 条外部语音缓存");
            _renderBody();
          }
        });
      }
    };
  }

  function _renderBody() {
    var body = document.getElementById("extCenterBody");
    if (!body) return;
    _updateTabDots();
    body.innerHTML = S.activeTab === "voice" ? _renderVoiceTab() : _renderImageTab();
    _bindBodyEvents(body);
  }

  function open(tab) {
    if (tab === "image" || tab === "voice") S.activeTab = tab;
    S.allowBackgroundPoll = false;
    S.pollFailCount = 0;
    var bd = _ensureModal();
    bd.classList.add("open");
    _renderBody();
    if (_canPoll()) {
      _ensurePolling();
      _pollActiveJobs();
    }
    refreshConfig().then(function () {
      _renderBody();
    });
  }

  function close() {
    var bd = document.getElementById("extCenterBackdrop");
    if (bd) bd.classList.remove("open");
    S.allowBackgroundPoll = false;
    _pausePolling();
  }

  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) {
        _pausePolling();
      } else if (_canPoll()) {
        _ensurePolling();
        _pollActiveJobs();
      }
    });
  }
  if (typeof window !== "undefined") {
    window.addEventListener("pagehide", _pausePolling);
  }

  function toggle(tab) {
    var bd = document.getElementById("extCenterBackdrop");
    if (bd && bd.classList.contains("open")) {
      close();
    } else {
      open(tab);
    }
  }

  function isImageEnabled() {
    return Boolean(S.config && S.config.image && S.config.image.enabled);
  }

  function isVoiceEnabled() {
    return Boolean(S.config && S.config.voice && S.config.voice.enabled);
  }

  function getState() {
    return {
      loaded: S.loaded,
      imageEnabled: isImageEnabled(),
      voiceEnabled: isVoiceEnabled(),
      config: S.config,
      checkpoints: S.checkpoints.slice(),
      activeSpriteJob: S.activeSpriteJob,
      activeCgJob: S.activeCgJob,
    };
  }

  window.ExtCenterUI = {
    open: open,
    close: close,
    toggle: toggle,
    refreshConfig: refreshConfig,
    saveConfig: saveConfig,
    probeConnections: probeConnections,
    refreshCheckpoints: refreshCheckpoints,
    startSpriteForge: startSpriteForge,
    rerollSpriteSlot: rerollSpriteSlot,
    cancelImageJob: cancelImageJob,
    startFloorCg: startFloorCg,
    testSpeak: testSpeak,
    speakDialogueIfEnabled: speakDialogueIfEnabled,
    stopVoice: stopVoice,
    isImageEnabled: isImageEnabled,
    isVoiceEnabled: isVoiceEnabled,
    getState: getState,
    setHooks: function (hooks) {
      if (!hooks || typeof hooks !== "object") return;
      if (typeof hooks.onSpritesUpdated === "function") S.onSpritesUpdated = hooks.onSpritesUpdated;
      if (typeof hooks.onFloorCgReady === "function") S.onFloorCgReady = hooks.onFloorCgReady;
    },
  };
})();
