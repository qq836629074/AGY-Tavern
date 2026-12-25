/* AGY-Tavern GitHub Update Checker & Lossless Hot Updater UI */
(function () {
  "use strict";

  var _UPDATE_INFO = null;
  var _UPDATE_CHECKING = false;
  var _UPDATE_APPLYING = false;
  var _UPDATE_BACKUPS = [];
  var _UPDATE_BACKUPS_LOADED = false;
  var _UPDATE_RESTORING = false;

  function _esc(s) {
    if (typeof escapeHtml === "function") return escapeHtml(String(s == null ? "" : s));
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function _getLiveAppVersion() {
    if (typeof DATA !== "undefined" && DATA && DATA.app_version) {
      return String(DATA.app_version);
    }
    if (window.DATA && window.DATA.app_version) {
      return String(window.DATA.app_version);
    }
    if (typeof STATE !== "undefined" && STATE && STATE.app_version) {
      return String(STATE.app_version);
    }
    if (_UPDATE_INFO && _UPDATE_INFO.current_version) {
      return String(_UPDATE_INFO.current_version);
    }
    return "";
  }

  function getCurrentAppVersion() {
    var live = _getLiveAppVersion();
    if (live) return live;
    var badge = document.getElementById("brandVerBadge");
    if (badge && badge.firstChild && badge.firstChild.nodeType === 3) {
      var m = String(badge.firstChild.nodeValue || "").trim().match(/^v?(\d+\.\d+\.\d+(?:[-+][\w.]+)?)$/i);
      if (m) return m[1];
    }
    return "0.8.1";
  }

  function _syncUpdateBadges() {
    var liveVer = _getLiveAppVersion();
    var ver = liveVer || getCurrentAppVersion();
    var badge = document.getElementById("brandVerBadge");
    if (badge && liveVer) {
      var dotEl = badge.querySelector("#brandUpdateDot");
      if (dotEl) {
        if (badge.firstChild && badge.firstChild.nodeType === 3) {
          badge.firstChild.nodeValue = "v" + ver;
        } else {
          badge.insertBefore(document.createTextNode("v" + ver), dotEl);
        }
      } else {
        badge.textContent = "v" + ver;
      }
    }
    var dot = document.getElementById("brandUpdateDot");
    if (dot) dot.style.display = _UPDATE_INFO && _UPDATE_INFO.has_update ? "inline-block" : "none";
    var settingsDot = document.getElementById("settingsUpdateDot");
    if (settingsDot) settingsDot.style.display = _UPDATE_INFO && _UPDATE_INFO.has_update ? "inline-block" : "none";
    var settingsVer = document.getElementById("settingsVerLabel");
    if (settingsVer) settingsVer.textContent = "v" + ver;
  }

  function renderUpdaterSettingsCard() {
    var ver = getCurrentAppVersion();
    var hasUpd = _UPDATE_INFO && _UPDATE_INFO.has_update;
    var statusText = hasUpd
      ? "发现新版本 v" + _esc(_UPDATE_INFO.latest_version) + "，支持国内镜像加速无损更新"
      : "当前已安装 v" + _esc(ver) + " · 自动保护存档、配置、人设与自建卡";
    return `
      <div class="card tts-settings-card" style="margin-bottom:14px;">
        <div class="tts-settings-head">
          <div>
            <h3 style="margin:0;font-size:15px;">🔄 版本与无损热更新 <span id="settingsVerLabel" class="tag" style="margin-left:6px;font-size:11px;">v${_esc(ver)}</span></h3>
            <div class="meta-text" style="font-size:12px;margin-top:2px;">${statusText}</div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <button class="btn" type="button" onclick="restoreDefaultBuiltins()" title="清空已删除内置资产记录并补齐缺失的默认剧本/角色/世界书/预设（不会覆盖现有文件）">
              ♻️ 恢复默认内置预设
            </button>
            <button class="btn ${hasUpd ? "primary" : ""}" type="button" onclick="openUpdateModal(true)" style="position:relative;">
              🔄 检查更新
              <span id="settingsUpdateDot" class="update-dot" style="display:${hasUpd ? "inline-block" : "none"};"></span>
            </button>
          </div>
        </div>
      </div>
    `;
  }

  function _formatReleaseNotes(text) {
    var raw = String(text || "").trim();
    if (!raw) return '<div class="meta-text">（该版本暂无更新日志说明）</div>';
    if (typeof renderMarkdown === "function") return renderMarkdown(raw);
    return '<pre style="white-space:pre-wrap;font-size:12.5px;line-height:1.6;">' + _esc(raw) + "</pre>";
  }

  function isAndroidEnv() {
    if (typeof window !== "undefined" && (window.AgyAndroid || window.AndroidBridge)) return true;
    if (_UPDATE_INFO && _UPDATE_INFO.is_android) return true;
    var ua = (typeof navigator !== "undefined" && navigator.userAgent) ? String(navigator.userAgent) : "";
    return /Android/i.test(ua);
  }

  function _getBestApkUrl() {
    if (!_UPDATE_INFO) return "";
    if (_UPDATE_INFO.apk_best_url) return String(_UPDATE_INFO.apk_best_url);
    return String(_UPDATE_INFO.apk_download_url || _UPDATE_INFO.release_url || "");
  }

  function _renderUpdateModalBody() {
    var bodyEl = document.getElementById("updateModalBody");
    var applyBtn = document.getElementById("updateApplyBtn");
    if (!bodyEl) return;

    var curVer = getCurrentAppVersion();
    if (_UPDATE_CHECKING) {
      bodyEl.innerHTML = '<div class="meta-text" style="padding:18px 4px;text-align:center;">⏳ 正在连接 GitHub 检测最新正式版…</div>';
      if (applyBtn) applyBtn.style.display = "none";
      return;
    }
    if (!_UPDATE_INFO) {
      bodyEl.innerHTML = '<div class="meta-text" style="padding:12px 4px;">点击下方「重新检查」检测 GitHub 最新版本。</div>';
      if (applyBtn) applyBtn.style.display = "none";
      return;
    }
    if (!_UPDATE_INFO.ok) {
      bodyEl.innerHTML =
        '<div style="padding:12px;border-radius:10px;background:var(--bg-sub);border:1px solid var(--border);">' +
        '<div style="font-weight:700;margin-bottom:6px;">⚠️ 暂时无法连上 GitHub</div>' +
        '<div class="meta-text" style="font-size:12px;">' + _esc(_UPDATE_INFO.error || "网络异常") + "</div>" +
        "</div>";
      if (applyBtn) applyBtn.style.display = "none";
      return;
    }

    var hasUpd = !!_UPDATE_INFO.has_update;
    var latest = _UPDATE_INFO.latest_version || curVer;
    var onAndroid = isAndroidEnv();
    var apkUrl = _getBestApkUrl();
    var apkDirect = String(_UPDATE_INFO.apk_download_url || "");
    var rawBytes = onAndroid ? (_UPDATE_INFO.apk_asset_size || _UPDATE_INFO.asset_size) : _UPDATE_INFO.asset_size;
    var sizeMb = rawBytes ? ((rawBytes / 1048576).toFixed(2) + " MB") : "";
    var bannerHint = onAndroid
      ? "检测到 Android 客户端：请直接下载最新固定签名版 APK 覆盖安装，无需卸载，100% 保留全部存档、人设与配置。"
      : "更新会自动走国内镜像加速并跳过你的存档、API 密钥、头像、壁纸与自建角色卡。";
    var bannerHtml = hasUpd
      ? '<div style="padding:10px 12px;border-radius:10px;background:rgba(124,92,255,0.14);border:1px solid var(--accent);margin-bottom:10px;">' +
        '<strong>🎉 发现新版本 v' + _esc(latest) + "</strong>" +
        ' <span class="meta-text" style="font-size:12px;">（当前 v' + _esc(curVer) + (sizeMb ? " · " + sizeMb : "") + "）</span>" +
        '<div class="meta-text" style="font-size:11.5px;margin-top:4px;">' + _esc(bannerHint) + "</div>" +
        "</div>"
      : '<div style="padding:10px 12px;border-radius:10px;background:var(--bg-sub);border:1px solid var(--border);margin-bottom:10px;">' +
        '<strong>✅ 已是最新版本 v' + _esc(curVer) + "</strong>" +
        ' <span class="meta-text" style="font-size:12px;">（GitHub 最新 Release：v' + _esc(latest) + "）</span>" +
        "</div>";

    var androidLinksHtml = "";
    if (onAndroid && (apkUrl || _UPDATE_INFO.release_url)) {
      var bestLabel = String(_UPDATE_INFO.apk_best_label || "").trim();
      var seen = {};
      var links = [];
      if (apkUrl) {
        seen[apkUrl] = 1;
        links.push('<a class="btn sm primary" href="' + _esc(apkUrl) + '" target="_blank" rel="noopener">📱 ' + _esc(bestLabel ? "推荐线路（" + bestLabel + "）" : "下载新版 APK") + '</a>');
      }
      var mirrorList = Array.isArray(_UPDATE_INFO.apk_mirror_urls) ? _UPDATE_INFO.apk_mirror_urls : [];
      var n = 0;
      mirrors_loop: for (var mi = 0; mi < mirrorList.length; mi++) {
        var mu = String(mirrorList[mi] || "");
        if (!mu || seen[mu] || mu === apkDirect) continue;
        seen[mu] = 1; n++;
        links.push('<a class="btn sm" href="' + _esc(mu) + '" target="_blank" rel="noopener">⚡ 备用镜像线路 ' + n + '</a>');
      }
      if (apkDirect && !seen[apkDirect]) {
        links.push('<a class="btn sm" href="' + _esc(apkDirect) + '" target="_blank" rel="noopener">🌐 GitHub 直链下载 APK</a>');
      }
      androidLinksHtml = '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;">' + links.join("") + "</div>";
    }

    var linkHtml = _UPDATE_INFO.release_url
      ? '<div style="margin-top:8px;font-size:12px;"><a href="' + _esc(_UPDATE_INFO.release_url) + '" target="_blank" rel="noopener" style="color:var(--text-em);">🔗 在 GitHub 查看完整 Release 页面</a></div>'
      : "";

    var backupsHtml = "";
    if (!onAndroid) {
      var listItems = "";
      if (!_UPDATE_BACKUPS_LOADED) {
        listItems = '<div class="meta-text" style="font-size:11.5px;">正在加载最近源码备份…</div>';
      } else if (!_UPDATE_BACKUPS.length) {
        listItems = '<div class="meta-text" style="font-size:11.5px;">暂无历史备份（下次热更新覆盖前会自动备份旧源码，最多保留最近 3 份）</div>';
      } else {
        listItems = _UPDATE_BACKUPS.map(function (b) {
          var bid = String(b.id || "");
          var bidEsc = _esc(bid);
          var bidJs = bid.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          var metaTxt = _esc(b.created_at || "") +
            (b.from_version ? (" · v" + _esc(b.from_version)) : "") +
            (b.to_version ? (" → v" + _esc(b.to_version)) : "") +
            " · " + _esc(b.file_count || 0) + " 个文件";
          return (
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 8px;border-radius:8px;background:var(--bg);border:1px solid var(--border);margin-top:6px;flex-wrap:wrap;">' +
            '<div style="min-width:0;flex:1 1 180px;">' +
            '<div style="font-size:12px;font-weight:600;word-break:break-all;">' + bidEsc + '</div>' +
            '<div class="meta-text" style="font-size:11px;">' + metaTxt + '</div>' +
            '</div>' +
            '<button class="btn sm" type="button" ' + (_UPDATE_RESTORING ? "disabled " : "") + 'onclick="restoreUpdateBackupNow(\'' + bidJs + '\')">↩️ 一键还原源码</button>' +
            '</div>'
          );
        }).join("");
      }
      backupsHtml =
        '<div style="margin-top:12px;padding:10px 12px;border-radius:10px;background:var(--bg-sub);border:1px solid var(--border);">' +
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
        '<div style="font-size:12.5px;font-weight:700;">🗂️ 最近源码备份（最多保留 3 份）</div>' +
        '<button class="btn sm" type="button" onclick="openUpdateBackupsFolder()">📂 打开备份文件夹</button>' +
        '</div>' +
        '<div style="margin-top:4px;">' + listItems + '</div>' +
        '</div>';
    }

    bodyEl.innerHTML =
      bannerHtml +
      '<div class="update-notes-box">' + _formatReleaseNotes(_UPDATE_INFO.release_notes) + "</div>" +
      androidLinksHtml +
      linkHtml +
      backupsHtml +
      '<div id="updateApplyStatus" class="meta-text" style="margin-top:8px;font-size:12px;"></div>';

    if (applyBtn) {
      if (onAndroid) {
        applyBtn.style.display = (hasUpd && (apkUrl || _UPDATE_INFO.release_url)) ? "" : "none";
        applyBtn.disabled = false;
        applyBtn.textContent = apkUrl ? "📱 下载新版 APK 覆盖安装" : "🔗 前往 Release 下载 APK";
      } else {
        applyBtn.style.display = hasUpd && _UPDATE_INFO.download_url ? "" : "none";
        applyBtn.disabled = _UPDATE_APPLYING;
        applyBtn.textContent = _UPDATE_APPLYING ? "⏳ 正在加速下载并热更新…" : "⚡ 一键无损更新";
      }
    }
  }

  async function checkUpdatesNow(opts) {
    opts = opts || {};
    if (_UPDATE_CHECKING) return _UPDATE_INFO;
    _UPDATE_CHECKING = true;
    if (!opts.silent) _renderUpdateModalBody();
    try {
      var res = await fetch("/api/update/check", { cache: "no-store" });
      var data = await res.json();
      _UPDATE_INFO = data;
      try {
        sessionStorage.setItem("agy_tavern_upd_cache", JSON.stringify({ ts: Date.now(), data: data }));
      } catch (e) {}
    } catch (err) {
      _UPDATE_INFO = { ok: false, has_update: false, error: String(err) };
    } finally {
      _UPDATE_CHECKING = false;
      _syncUpdateBadges();
      if (!opts.silent) _renderUpdateModalBody();
    }
    return _UPDATE_INFO;
  }

  async function loadUpdateBackups() {
    if (isAndroidEnv()) return [];
    try {
      var res = await fetch("/api/update/backups", { cache: "no-store" });
      var data = await res.json();
      if (data && data.ok && Array.isArray(data.backups)) {
        _UPDATE_BACKUPS = data.backups;
      }
    } catch (e) {
      _UPDATE_BACKUPS = [];
    } finally {
      _UPDATE_BACKUPS_LOADED = true;
      var modal = document.getElementById("updateModal");
      if (modal && modal.classList.contains("open")) {
        _renderUpdateModalBody();
      }
    }
    return _UPDATE_BACKUPS;
  }

  async function openUpdateBackupsFolder(backupId) {
    try {
      var res = await fetch("/api/update/backups/open", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ backup_id: backupId || "" }),
      });
      var data = await res.json();
      if (!res.ok || !data.ok) throw new Error((data && data.error) || "无法打开目录");
      if (typeof toast === "function") toast("📂 已打开备份文件夹：" + (data.path || "data/update_backups"));
    } catch (err) {
      if (typeof toast === "function") toast("❌ 打开失败：" + (err.message || err));
    }
  }

  async function restoreUpdateBackupNow(backupId) {
    if (_UPDATE_RESTORING || !backupId) return;
    if (!confirm("确认从备份「" + backupId + "」还原旧版源码？\n\n仅还原程序源码文件，绝不会触碰或覆盖 data/ 下的存档、配置、人设与自建资产。完成后请重启酒馆生效。")) {
      return;
    }
    _UPDATE_RESTORING = true;
    _renderUpdateModalBody();
    try {
      var res = await fetch("/api/update/backups/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ backup_id: backupId }),
      });
      var data = await res.json();
      if (!res.ok || !data.ok) throw new Error((data && data.error) || "还原失败");
      if (typeof toast === "function") toast("↩️ " + (data.message || "源码已还原，请重启酒馆"));
      var statusEl = document.getElementById("updateApplyStatus");
      if (statusEl) {
        statusEl.innerHTML = '<strong style="color:var(--green);">✅ ' + _esc(data.message || "源码已还原！请重启酒馆生效。") + "</strong>";
      }
    } catch (err) {
      if (typeof toast === "function") toast("❌ 还原失败：" + (err.message || err));
      var statusEl2 = document.getElementById("updateApplyStatus");
      if (statusEl2) {
        statusEl2.innerHTML = '<span style="color:var(--red);">❌ 还原失败：' + _esc(err.message || err) + "</span>";
      }
    } finally {
      _UPDATE_RESTORING = false;
      await loadUpdateBackups();
    }
  }

  async function restoreDefaultBuiltins() {
    if (!confirm("确认恢复默认内置预设/剧本/角色卡？\n\n• 会清空「已删除内置资产」记录，并补齐本地缺失的默认资产；\n• 绝不会覆盖你已存在或修改过的任何文件。")) {
      return;
    }
    try {
      var res = await fetch("/api/builtins/restore_defaults", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fetch_remote: false }),
      });
      var data = await res.json();
      if (!res.ok || !data.ok) throw new Error((data && data.error) || "恢复失败");
      if (data.needs_remote_fetch && !isAndroidEnv()) {
        if (confirm((data.message || "当前为便携版，缺少本地默认源。") + "\n\n是否从官方 GitHub Release 拉取并补齐缺失的默认预设（仅补缺失，不覆盖现有文件）？")) {
          var res2 = await fetch("/api/builtins/restore_defaults", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ fetch_remote: true }),
          });
          var data2 = await res2.json();
          if (!res2.ok || !data2.ok) throw new Error((data2 && data2.error) || "联网补齐失败");
          data = data2;
        }
      }
      if (typeof toast === "function") toast("♻️ " + (data.message || "已恢复默认内置预设"));
      if (typeof refresh === "function") await refresh(true);
    } catch (err) {
      if (typeof toast === "function") toast("❌ 恢复失败：" + (err.message || err));
    }
  }

  function openUpdateModal(forceRefresh) {
    var modal = document.getElementById("updateModal");
    if (!modal) return;
    modal.classList.add("open");
    loadUpdateBackups();
    if (forceRefresh || !_UPDATE_INFO) {
      checkUpdatesNow({ silent: false });
    } else {
      _renderUpdateModalBody();
    }
  }

  function closeUpdateModal() {
    var modal = document.getElementById("updateModal");
    if (modal) modal.classList.remove("open");
  }

  async function applyHotUpdateNow() {
    if (_UPDATE_APPLYING) return;
    if (isAndroidEnv()) {
      var targetUrl = _getBestApkUrl() || (_UPDATE_INFO && _UPDATE_INFO.release_url) || "";
      if (!targetUrl) {
        if (typeof toast === "function") toast("暂未找到新版 APK 下载链接，请稍后重试");
        return;
      }
      var stEl = document.getElementById("updateApplyStatus");
      if (stEl) {
        stEl.innerHTML = '<strong style="color:var(--green);">📱 已拉起新版 APK 下载，下载完成后直接覆盖安装即可（存档完整保留）。</strong>';
      }
      try {
        var win = window.open(targetUrl, "_blank", "noopener");
        if (!win) window.location.href = targetUrl;
      } catch (e) {
        window.location.href = targetUrl;
      }
      return;
    }
    if (!confirm("确认执行一键无损热更新？\n\n你的存档、配置、API Key、头像、壁纸与自建角色卡都会被严格保留。更新完成后重启酒馆即可生效。")) {
      return;
    }
    _UPDATE_APPLYING = true;
    _renderUpdateModalBody();
    var statusEl = document.getElementById("updateApplyStatus");
    if (statusEl) statusEl.textContent = "⏳ 正在轮询国内镜像下载更新包并校验完整性…";
    try {
      var payload = {
        download_url: _UPDATE_INFO ? _UPDATE_INFO.download_url || "" : "",
        prefer_git: false,
      };
      var res = await fetch("/api/update/apply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      var data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || "更新失败");
      }
      if (statusEl) {
        statusEl.innerHTML = '<strong style="color:var(--green);">✅ ' + _esc(data.message || "更新成功！请重启酒馆生效。") + "</strong>";
      }
      if (typeof toast === "function") toast("⚡ 无损热更新完成！重启酒馆即可体验新版");
      if (_UPDATE_INFO) _UPDATE_INFO.has_update = false;
      _syncUpdateBadges();
      loadUpdateBackups();
    } catch (err) {
      if (statusEl) {
        statusEl.innerHTML = '<span style="color:var(--red);">❌ 更新失败：' + _esc(err.message || err) + "</span>";
      }
      if (typeof toast === "function") toast("❌ 更新失败：" + (err.message || err));
    } finally {
      _UPDATE_APPLYING = false;
      var applyBtn = document.getElementById("updateApplyBtn");
      if (applyBtn) {
        applyBtn.disabled = false;
        applyBtn.textContent = "⚡ 一键无损更新";
      }
    }
  }

  // Passive cached check once per browser session (never blocks initial render)
  function _initPassiveCheck() {
    _syncUpdateBadges();
    try {
      var cached = JSON.parse(sessionStorage.getItem("agy_tavern_upd_cache") || "null");
      if (cached && cached.data && Date.now() - Number(cached.ts || 0) < 3600 * 1000) {
        _UPDATE_INFO = cached.data;
        _syncUpdateBadges();
        return;
      }
    } catch (e) {}
    setTimeout(function () {
      checkUpdatesNow({ silent: true });
    }, 3500);
  }

  window.renderUpdaterSettingsCard = renderUpdaterSettingsCard;
  window.openUpdateModal = openUpdateModal;
  window.closeUpdateModal = closeUpdateModal;
  window.checkUpdatesNow = checkUpdatesNow;
  window.applyHotUpdateNow = applyHotUpdateNow;
  window.syncUpdaterBadges = _syncUpdateBadges;
  window.loadUpdateBackups = loadUpdateBackups;
  window.openUpdateBackupsFolder = openUpdateBackupsFolder;
  window.restoreUpdateBackupNow = restoreUpdateBackupNow;
  window.restoreDefaultBuiltins = restoreDefaultBuiltins;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", _initPassiveCheck);
  } else {
    _initPassiveCheck();
  }
})();
