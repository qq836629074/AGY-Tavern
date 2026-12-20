/* AGY-Tavern: disconnect-resilient generation (task_id reconnect).
 * - Caches the outgoing message in localStorage until the turn settles.
 * - Remembers the server-side task_id (X-Task-Id header) of the active stream.
 * - When the stream breaks (tab backgrounded / screen off) or the page is reloaded,
 *   polls /api/task/status until the background worker has finished and committed,
 *   then refreshes the UI from disk.
 * Pure vanilla JS, no build step.
 */
(function () {
  "use strict";
  var KEY_ACTIVE = "agy_active_task_v1";
  var KEY_DRAFT = "agy_pending_input_v1";
  var STREAM_RE = /\/api\/(llm\/chat_stream|agy_cli\/chat_stream|agy_cli\/agent_stream|llm\/agent_stream)(\?|$)/;
  var DONE_RE = /"type"\s*:\s*"(done|error)"/;
  var MAX_AGE_MS = 30 * 60 * 1000;
  var origFetch = window.fetch ? window.fetch.bind(window) : null;
  if (!origFetch) return;
  var settling = false;

  function load(k) {
    try { return JSON.parse(localStorage.getItem(k) || "null"); } catch (e) { return null; }
  }
  function save(k, v) {
    try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* quota */ }
  }
  function clear(k) {
    try { localStorage.removeItem(k); } catch (e) { /* ignore */ }
  }

  function finish(detail) {
    clear(KEY_ACTIVE);
    clear(KEY_DRAFT);
    try { window.dispatchEvent(new CustomEvent("agy:task-finished", { detail: detail || {} })); } catch (e) { /* ignore */ }
    if (typeof window.refresh === "function") {
      try { window.refresh(true); } catch (e) { /* ignore */ }
    }
  }

  function settle(taskId) {
    if (settling || !taskId) return;
    settling = true;
    var started = Date.now();
    (function tick() {
      origFetch("/api/task/status?events=0&task_id=" + encodeURIComponent(taskId), { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (st) {
          if (st && st.found && st.status === "running" && Date.now() - started < MAX_AGE_MS) {
            setTimeout(tick, 2000);
            return;
          }
          settling = false;
          finish({ task_id: taskId, status: st && st.found ? st.status : "unknown" });
        })
        .catch(function () {
          if (Date.now() - started < MAX_AGE_MS) { setTimeout(tick, 3000); return; }
          settling = false;
        });
    })();
  }

  function watchClone(resp, taskId) {
    var sawEnd = false;
    var done = function () {
      if (sawEnd) { clear(KEY_ACTIVE); clear(KEY_DRAFT); } else { settle(taskId); }
    };
    try {
      var rd = resp.clone().body.getReader();
      var dec = new TextDecoder();
      (function pump() {
        rd.read().then(function (r) {
          if (r.done) { done(); return; }
          if (!sawEnd && DONE_RE.test(dec.decode(r.value, { stream: true }))) sawEnd = true;
          pump();
        }).catch(function () { done(); });
      })();
    } catch (e) { /* no streaming body support */ }
  }

  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    if (!STREAM_RE.test(url)) return origFetch(input, init);
    try {
      var b = init && typeof init.body === "string" ? JSON.parse(init.body) : null;
      if (b && b.message) save(KEY_DRAFT, { url: url, message: String(b.message), ts: Date.now() });
    } catch (e) { /* ignore non-JSON */ }
    return origFetch(input, init).then(function (resp) {
      var tid = resp.headers && resp.headers.get("X-Task-Id");
      if (tid) {
        save(KEY_ACTIVE, { task_id: tid, url: url, ts: Date.now() });
        watchClone(resp, tid);
      }
      return resp;
    });
  };

  function resumeIfNeeded() {
    var act = load(KEY_ACTIVE);
    if (act && act.task_id && Date.now() - (act.ts || 0) < MAX_AGE_MS) settle(act.task_id);
    else if (act) clear(KEY_ACTIVE);
  }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") resumeIfNeeded();
  });
  window.addEventListener("online", resumeIfNeeded);
  window.addEventListener("load", function () { setTimeout(resumeIfNeeded, 800); });
  window.AgyTaskResume = { settle: settle, draft: function () { return load(KEY_DRAFT); } };
})();
