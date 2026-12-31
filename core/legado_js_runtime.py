from __future__ import annotations

import atexit
import base64
import hashlib
import http.server
import json
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from core.win_subproc import hidden_subprocess_kwargs

try:
    import quickjs  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    quickjs = None

_NODE_BIN: str | None = shutil.which("node")
_ANDROID_JS_HANDLER: Callable[..., dict[str, Any]] | None = None
_JS_CACHE_LOCK = threading.Lock()
_JS_CACHE_STORE: dict[str, tuple[Any, float]] = {}

_NODE_POOL_LOCK = threading.Lock()
_NODE_IDLE_WORKERS: list[subprocess.Popen[bytes]] = []
_NODE_POOL_MAX_IDLE = 2
_NODE_RUNNER_FILE_LOCK = threading.Lock()
_NODE_RUNNER_PATH: str | None = None


def _ensure_node_runner_file(runner_src: str) -> str:
    """Persist the Node VM runner script to a temp file to avoid huge `-e` CLI args on Windows."""
    global _NODE_RUNNER_PATH
    with _NODE_RUNNER_FILE_LOCK:
        if _NODE_RUNNER_PATH:
            import os
            if os.path.isfile(_NODE_RUNNER_PATH):
                return _NODE_RUNNER_PATH
        digest = hashlib.sha256(runner_src.encode("utf-8")).hexdigest()[:12]
        import os
        path = os.path.join(tempfile.gettempdir(), f"agy_legado_node_runner_{digest}.js")
        if not os.path.isfile(path):
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(runner_src)
            try:
                os.replace(tmp, path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        _NODE_RUNNER_PATH = path
        return path


def _shutdown_node_pool() -> None:
    with _NODE_POOL_LOCK:
        workers = list(_NODE_IDLE_WORKERS)
        _NODE_IDLE_WORKERS.clear()
    for p in workers:
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            p.terminate()
            p.wait(timeout=1.0)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


atexit.register(_shutdown_node_pool)


def _eval_via_persistent_node(runner_src: str, payload: dict[str, Any], timeout_s: float) -> str:
    """Execute a pure (bridge-free) JS snippet on a pooled persistent Node worker (~0.2ms/call)."""
    import os

    proc: subprocess.Popen[bytes] | None = None
    with _NODE_POOL_LOCK:
        while _NODE_IDLE_WORKERS:
            cand = _NODE_IDLE_WORKERS.pop()
            if cand.poll() is None:
                proc = cand
                break
    if proc is None:
        env = dict(os.environ)
        env["AGY_NODE_DAEMON"] = "1"
        runner_path = _ensure_node_runner_file(runner_src)
        proc = subprocess.Popen(
            [_NODE_BIN, runner_path],  # type: ignore[list-item]
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            **hidden_subprocess_kwargs(),
        )

    assert proc.stdin is not None and proc.stdout is not None
    req_line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    timed_out = False

    def _on_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        try:
            proc.kill()
        except Exception:
            pass

    timer = threading.Timer(max(1.0, float(timeout_s)), _on_timeout)
    timer.daemon = True
    timer.start()
    try:
        proc.stdin.write(req_line)
        proc.stdin.flush()
        raw_line = proc.stdout.readline()
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        if timed_out:
            raise JsRuntimeError("JS evaluation timed out") from exc
        raise JsRuntimeError(f"Persistent Node worker I/O failed: {exc}") from exc
    finally:
        timer.cancel()

    if timed_out:
        raise JsRuntimeError("JS evaluation timed out")

    raw_out = raw_line.decode("utf-8", errors="replace").strip()
    if not raw_out or proc.poll() is not None:
        try:
            proc.kill()
        except Exception:
            pass
        raise JsRuntimeError("Persistent Node worker exited unexpectedly")

    # Return healthy worker to pool (capped at _NODE_POOL_MAX_IDLE)
    reused = False
    with _NODE_POOL_LOCK:
        if len(_NODE_IDLE_WORKERS) < _NODE_POOL_MAX_IDLE and proc.poll() is None:
            _NODE_IDLE_WORKERS.append(proc)
            reused = True
    if not reused:
        try:
            proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
    return raw_out


def _cache_put(key: str, val: Any, save_sec: int = 0) -> None:
    exp = (time.time() + int(save_sec)) if save_sec and int(save_sec) > 0 else 0.0
    with _JS_CACHE_LOCK:
        if len(_JS_CACHE_STORE) > 512:
            # Evict expired or oldest entries
            now = time.time()
            for k in list(_JS_CACHE_STORE.keys())[:128]:
                if _JS_CACHE_STORE[k][1] and _JS_CACHE_STORE[k][1] < now:
                    _JS_CACHE_STORE.pop(k, None)
            if len(_JS_CACHE_STORE) > 512:
                for k in list(_JS_CACHE_STORE.keys())[:128]:
                    _JS_CACHE_STORE.pop(k, None)
        _JS_CACHE_STORE[str(key)] = (val, exp)


def _cache_get(key: str) -> Any:
    with _JS_CACHE_LOCK:
        entry = _JS_CACHE_STORE.get(str(key))
        if not entry:
            return None
        val, exp = entry
        if exp and time.time() > exp:
            _JS_CACHE_STORE.pop(str(key), None)
            return None
        return val


def _cache_delete(key: str) -> None:
    with _JS_CACHE_LOCK:
        _JS_CACHE_STORE.pop(str(key), None)


def _compose_with_js_lib(code: str, src_data: dict[str, Any]) -> str:
    js_lib = str(src_data.get("jsLib") or "").strip()
    if not js_lib or _is_forbidden_js(js_lib):
        return code
    return _normalize_rhino_js(js_lib) + "\n;\n" + code


class JsSandboxViolation(RuntimeError):
    """Raised when a JS snippet attempts forbidden host/Java reflection operations."""


class JsRuntimeError(RuntimeError):
    """Raised when JS execution fails or exceeds configured limits."""


_RISK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Packages.* Java reflection", re.compile(r"\bPackages\s*\.")),
    ("JavaImporter usage", re.compile(r"\bJavaImporter\b")),
    ("java.io filesystem access", re.compile(r"\bjava\.io\b")),
    ("java.lang.Runtime / ProcessBuilder", re.compile(r"\b(?:Runtime\.getRuntime|ProcessBuilder)\b")),
    ("Rhino/Node require or fs access", re.compile(r"\b(?:require\s*\(|child_process|fs\.readFile|fs\.writeFile)\b")),
)


def register_android_js_handler(fn: Callable[..., dict[str, Any]] | None) -> None:
    """Register (or clear) the Android native offscreen WebView V8 JS evaluator."""
    global _ANDROID_JS_HANDLER
    _ANDROID_JS_HANDLER = fn


def quickjs_available() -> bool:
    """Return True if quickjs, Node.js VM, or Android native WebView V8 is available."""
    return quickjs is not None or _NODE_BIN is not None or _ANDROID_JS_HANDLER is not None


def detect_js_risks(code: str) -> list[str]:
    """Scan JS code for high-risk patterns (red-light features for source import checks)."""
    text = code or ""
    risks: list[str] = []
    for label, pattern in _RISK_PATTERNS:
        if pattern.search(text):
            risks.append(label)
    return risks


def _normalize_rhino_js(code: str) -> str:
    """Normalize common Legado/Rhino JS quirks into standard ES6 for QuickJS & Node VM."""
    if not code:
        return code
    # Rhino allows destructuring arrow params without outer parens: .map([a, b] => ...) -> .map(([a, b]) => ...)
    fixed = re.sub(r"([(\[,=:\s])(\[[^\[\]()\n;]+\])\s*=>", r"\1(\2)=>", code)
    fixed = re.sub(r"([(\[,=:\s])(\{[a-zA-Z0-9_$,\s]+\})\s*=>", r"\1(\2)=>", fixed)
    return fixed


def _is_forbidden_js(code: str) -> str | None:
    text = code or ""
    if re.search(r"\bPackages\s*\.", text):
        return "Forbidden Java reflection: Packages.*"
    if re.search(r"\bJavaImporter\b", text):
        return "Forbidden Java reflection: JavaImporter"
    return None


_BATCH_DISALLOWED_BRIDGE_RE = re.compile(
    r"\bjava\s*\.\s*(?:ajaxAll|ajax|post|connect|head|webView|getString|getStringList|getElements|getElement|setContent|get\s*\(\s*['\"]?https?)"
)


def is_pure_batchable_js(code: str) -> bool:
    """Return True if *code* is safe & pure enough to evaluate in a single batched JS loop."""
    if not code or not code.strip():
        return False
    if _is_forbidden_js(code):
        return False
    if _BATCH_DISALLOWED_BRIDGE_RE.search(code):
        return False
    return True


class LegadoJsRuntime:
    """Sandboxed QuickJS runtime exposing Legado-compatible `java`, `cookie`, `source`, and `book` helpers."""

    def __init__(
        self,
        timeout_ms: int = 500,
        memory_limit_bytes: int = 16 * 1024 * 1024,
        net_fetcher: Callable[[str], str] | None = None,
        http_request: Callable[..., dict[str, Any]] | None = None,
        webview_fetcher: Callable[..., str] | None = None,
        cookie_jar: Any = None,
        max_ajax_calls: int = 5,
    ) -> None:
        self.timeout_ms = max(50, int(timeout_ms))
        self.memory_limit_bytes = max(1024 * 1024, int(memory_limit_bytes))
        self.net_fetcher = net_fetcher
        self.http_request = http_request
        self.webview_fetcher = webview_fetcher
        self.cookie_jar = cookie_jar
        self.max_ajax_calls = max(0, int(max_ajax_calls))
        self.debug_logs: list[str] = []

    def _create_context(self) -> Any:
        if quickjs is None:
            raise JsRuntimeError("quickjs is not installed; JS execution is unavailable.")
        ctx = quickjs.Context()
        if hasattr(ctx, "set_time_limit"):
            ctx.set_time_limit(self.timeout_ms / 1000.0)
        if hasattr(ctx, "set_memory_limit"):
            ctx.set_memory_limit(self.memory_limit_bytes)
        return ctx

    def _start_loopback_bridge(
        self,
        *,
        rule_eval: Callable[[str, bool], Any] | None = None,
        string_list_eval: Callable[[str, bool], list[str]] | None = None,
        elements_eval: Callable[[str], list[Any]] | None = None,
        content_setter: Callable[[Any, str], None] | None = None,
    ) -> tuple[http.server.ThreadingHTTPServer, int, str]:
        bridge_token = secrets.token_hex(12)
        rt = self
        ajax_count = 0

        class _BridgeHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                nonlocal ajax_count
                if self.headers.get("X-Bridge-Token") != bridge_token:
                    self.send_response(403)
                    self.end_headers()
                    return
                ln = int(self.headers.get("Content-Length") or 0)
                raw_b = self.rfile.read(min(ln, 512 * 1024))
                try:
                    req_j = json.loads(raw_b.decode("utf-8", errors="replace"))
                    kind = str(req_j.get("kind") or "")
                    if kind == "rule_get_string":
                        val = rule_eval(str(req_j.get("rule") or ""), bool(req_j.get("is_url", False))) if rule_eval else ""
                        out = {"ok": True, "value": "" if val is None else str(val)}
                    elif kind == "rule_get_string_list":
                        vals = list(string_list_eval(str(req_j.get("rule") or ""), bool(req_j.get("is_url", False))) or []) if string_list_eval else []
                        out = {"ok": True, "value": [str(x) for x in vals]}
                    elif kind == "rule_get_elements":
                        els = list(elements_eval(str(req_j.get("rule") or "")) or []) if elements_eval else []
                        out = {"ok": True, "value": [str(x) for x in els]}
                    elif kind == "rule_set_content":
                        if content_setter is not None:
                            content_setter(req_j.get("content"), str(req_j.get("base_url") or ""))
                        out = {"ok": True}
                    else:
                        ajax_count += 1
                        if ajax_count > rt.max_ajax_calls:
                            out = {"ok": False, "error": f"ajax limit ({rt.max_ajax_calls})"}
                        else:
                            m = str(req_j.get("method") or "GET").upper()
                            u = str(req_j.get("url") or "")
                            b = str(req_j.get("body") or "")
                            h = req_j.get("headers") if isinstance(req_j.get("headers"), dict) else {}
                            if kind == "webview":
                                if rt.webview_fetcher is not None:
                                    html_res = rt.webview_fetcher(
                                        html_s=str(req_j.get("html") or ""),
                                        url=u,
                                        web_js=str(req_j.get("js") or ""),
                                    )
                                    out = {"ok": True, "body": str(html_res or ""), "url": u, "headers": {}}
                                elif rt.net_fetcher is not None and u:
                                    out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                                else:
                                    out = {"ok": True, "body": str(req_j.get("html") or ""), "url": u, "headers": {}}
                            elif kind == "ajax" and rt.net_fetcher is not None:
                                out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                            elif rt.http_request is not None:
                                r = rt.http_request(u, method=m, body=b, headers=h)
                                out = {"ok": True, **(r if isinstance(r, dict) else {"body": str(r)})}
                            elif rt.net_fetcher is not None:
                                out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                            else:
                                out = {"ok": False, "error": "no net_fetcher"}
                except Exception as exc:
                    out = {"ok": False, "error": str(exc)[:300]}
                data = json.dumps(out, ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    return

        class _QuietBridgeServer(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                return

        bridge_server = _QuietBridgeServer(("127.0.0.1", 0), _BridgeHandler)
        bridge_port = bridge_server.server_address[1]
        threading.Thread(target=bridge_server.serve_forever, daemon=True).start()
        return bridge_server, bridge_port, bridge_token

    def _eval_via_android_webview(
        self,
        code: str,
        *,
        result: Any,
        base_url: str,
        key: str,
        page: int,
        src: Any,
        state_vars: dict[str, Any],
        src_data: dict[str, Any],
        book_data: dict[str, Any],
        chapter_data: dict[str, Any] | None = None,
        rule_eval: Callable[[str, bool], Any] | None = None,
        string_list_eval: Callable[[str, bool], list[str]] | None = None,
        elements_eval: Callable[[str], list[Any]] | None = None,
        content_setter: Callable[[Any, str], None] | None = None,
        batch_results: list[Any] | None = None,
    ) -> Any:
        if _ANDROID_JS_HANDLER is None:
            raise JsRuntimeError("Android WebView JS handler is not registered.")

        cookie_map: dict[str, str] = {}
        if self.cookie_jar is not None:
            for u in (base_url, str(src_data.get("bookSourceUrl") or "")):
                if u:
                    try:
                        hdr = self.cookie_jar.get_cookie_header(u)
                        if hdr:
                            cookie_map[u] = hdr
                    except Exception:
                        pass

        needs_net_bridge = bool(
            (self.net_fetcher or self.http_request or self.webview_fetcher)
            and re.search(r"\bjava\s*\.\s*(?:ajaxAll|ajax|post|connect|head|webView|get\s*\(\s*['\"]?https?)", code)
        )
        needs_rule_bridge = bool(
            (rule_eval or string_list_eval or elements_eval or content_setter)
            and re.search(r"\bjava\s*\.\s*(?:getString|getStringList|getElements|getElement|setContent)\b", code)
        )
        needs_bridge = needs_net_bridge or needs_rule_bridge
        bridge_server = None
        bridge_port = 0
        bridge_token = ""
        if needs_bridge:
            bridge_server, bridge_port, bridge_token = self._start_loopback_bridge(
                rule_eval=rule_eval,
                string_list_eval=string_list_eval,
                elements_eval=elements_eval,
                content_setter=content_setter,
            )

        with _JS_CACHE_LOCK:
            cache_snap = {k: v[0] for k, v in list(_JS_CACHE_STORE.items())[:128] if not v[1] or v[1] > time.time()}

        payload = {
            "code": code,
            "result": result if isinstance(result, (str, int, float, bool, list, dict, type(None))) else str(result),
            "batchResults": [
                (x if isinstance(x, (str, int, float, bool, list, dict, type(None))) else str(x))
                for x in batch_results
            ] if batch_results is not None else None,
            "baseUrl": base_url,
            "key": key,
            "page": page,
            "src": (src if src != "" else result) if isinstance(src if src != "" else result, (str, int, float, bool, list, dict, type(None))) else str(src if src != "" else result),
            "stateVars": {str(k): (v if isinstance(v, (str, int, float, bool, type(None))) else str(v)) for k, v in state_vars.items()},
            "cache": cache_snap,
            "bridgePort": bridge_port,
            "bridgeToken": bridge_token,
            "source": {
                "bookSourceUrl": str(src_data.get("bookSourceUrl") or src_data.get("key") or ""),
                "bookSourceName": str(src_data.get("bookSourceName") or ""),
                "loginUrl": str(src_data.get("loginUrl") or ""),
                "variable": str(src_data.get("variable") or ""),
                "loginHeader": str(src_data.get("loginHeader") or ""),
                "loginInfo": src_data.get("loginInfo") if isinstance(src_data.get("loginInfo"), dict) else {},
            },
            "book": {
                "name": str(book_data.get("name") or ""),
                "author": str(book_data.get("author") or ""),
                "bookUrl": str(book_data.get("bookUrl") or book_data.get("book_url") or ""),
                "tocUrl": str(book_data.get("tocUrl") or book_data.get("toc_url") or ""),
                "kind": str(book_data.get("kind") or ""),
                "intro": str(book_data.get("intro") or ""),
                "coverUrl": str(book_data.get("coverUrl") or book_data.get("cover_url") or ""),
                "wordCount": str(book_data.get("wordCount") or book_data.get("word_count") or ""),
                "latestChapterTitle": str(book_data.get("lastChapter") or book_data.get("latestChapterTitle") or book_data.get("latest_chapter_title") or ""),
                "origin": str(book_data.get("origin") or book_data.get("sourceUrl") or ""),
                "originName": str(book_data.get("originName") or book_data.get("origin_name") or book_data.get("sourceName") or ""),
                "variables": book_data.get("variables") if isinstance(book_data.get("variables"), dict) else {},
            },
            "chapter": {
                "title": str((chapter_data or {}).get("title") or (chapter_data or {}).get("name") or ""),
                "name": str((chapter_data or {}).get("name") or (chapter_data or {}).get("title") or ""),
                "url": str((chapter_data or {}).get("url") or ""),
            },
            "cookieMap": cookie_map,
        }
        payload_json = json.dumps(payload, ensure_ascii=False)
        wrapped = f"""(function(){{
  var P = {payload_json};
  if (!Array.prototype.toArray) Object.defineProperty(Array.prototype, "toArray", {{ value: function(){{ return this; }} }});
  if (!Array.prototype.size) Object.defineProperty(Array.prototype, "size", {{ value: function(){{ return this.length; }} }});
  if (!Array.prototype.get) Object.defineProperty(Array.prototype, "get", {{ value: function(i){{ return this[i]; }} }});
  if (!Array.prototype.isEmpty) Object.defineProperty(Array.prototype, "isEmpty", {{ value: function(){{ return this.length === 0; }} }});
  var _native = (typeof AgyNativeBridge !== "undefined") ? AgyNativeBridge : null;
  var stateVars = Object.assign({{}}, P.stateVars || {{}});
  var cacheMap = Object.assign({{}}, P.cache || {{}});
  var cacheOps = [];
  var logs = [];
  var result = P.result;
  var baseUrl = P.baseUrl || "";
  var key = P.key || "";
  var page = P.page || 1;
  var src = P.src !== undefined ? P.src : result;
  var srcObj = Object.assign({{}}, P.source || {{}});
  var bookObj = Object.assign({{}}, P.book || {{}});
  var bookVars = Object.assign({{}}, bookObj.variables || {{}});
  var cookieMap = Object.assign({{}}, P.cookieMap || {{}});
  function syncBridge(reqObj) {{
    if (!P.bridgePort || !_native || typeof _native.bridgePost !== "function") {{
      return {{ ok: false, body: "", url: reqObj.url || "", headers: {{}} }};
    }}
    try {{
      var raw = _native.bridgePost(Number(P.bridgePort), String(P.bridgeToken || ""), JSON.stringify(reqObj));
      return JSON.parse(raw || "{{}}");
    }} catch (e) {{
      return {{ ok: false, body: "", url: reqObj.url || "", headers: {{}}, error: String(e && e.message || e) }};
    }}
  }}
  function _parseRespCookies(r) {{
    var out = Object.assign({{}}, (r && r.cookies && typeof r.cookies === "object") ? r.cookies : {{}});
    var hdrs = (r && r.headers && typeof r.headers === "object") ? r.headers : {{}};
    for (var k in hdrs) {{
      if (String(k).toLowerCase() === "set-cookie") {{
        var vals = Array.isArray(hdrs[k]) ? hdrs[k] : [hdrs[k]];
        for (var i = 0; i < vals.length; i++) {{
          var first = String(vals[i] || "").split(";")[0].trim();
          var eq = first.indexOf("=");
          if (eq > 0) out[first.slice(0, eq).trim()] = first.slice(eq + 1).trim();
        }}
      }}
    }}
    return out;
  }}
  function _hdrCI(hdrs, k) {{
    if (!hdrs || typeof hdrs !== "object") return "";
    if (hdrs[k] !== undefined) return hdrs[k];
    var lk = String(k || "").toLowerCase();
    for (var hk in hdrs) {{
      if (String(hk).toLowerCase() === lk) return hdrs[hk];
    }}
    return "";
  }}
  function wrapResp(o) {{
    var r = o || {{}};
    return {{
      body: function(){{ return r.body || ""; }},
      url: function(){{ return r.url || ""; }},
      statusCode: function(){{ return Number(r.status || 200); }},
      headers: function(){{ return r.headers || {{}}; }},
      header: function(k){{ return _hdrCI(r.headers || {{}}, k) || ""; }},
      cookies: function(){{ return _parseRespCookies(r); }},
      cookie: function(k){{ return _parseRespCookies(r)[String(k || "")] || ""; }}
    }};
  }}
  function getCookie(u, k) {{
    var raw = String(cookieMap[String(u || baseUrl)] || "");
    if (!raw) {{
      var ks = Object.keys(cookieMap);
      if (ks.length) raw = String(cookieMap[ks[0]] || "");
    }}
    if (!k) return raw;
    var parts = raw.split(";");
    for (var i = 0; i < parts.length; i++) {{
      var p = parts[i].trim();
      var eq = p.indexOf("=");
      if (eq > 0 && p.slice(0, eq).trim() === String(k)) return p.slice(eq + 1).trim();
    }}
    return "";
  }}
  function toNumChapter(s) {{
    var digits = {{"零":0,"〇":0,"一":1,"二":2,"两":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9}};
    var units = {{"十":10,"百":100,"千":1000,"万":10000}};
    return String(s || "").replace(/第([零〇一二两三四五六七八九十百千万]+)([章节回卷集部篇话])/g, function(_, raw, suf){{
      var total = 0, sec = 0, num = 0;
      for (var i = 0; i < raw.length; i++) {{
        var ch = raw[i];
        if (ch in digits) num = digits[ch];
        else if (ch in units) {{
          var u = units[ch];
          if (u === 10000) {{ sec = (sec + num) * u; total += sec; sec = 0; num = 0; }}
          else {{ if (num === 0) num = 1; sec += num * u; num = 0; }}
        }}
      }}
      return "第" + (total + sec + num) + suf;
    }});
  }}
  function fmtDate(ts, fmt, sh) {{
    var n = Number(ts || 0); if (n < 1e12) n *= 1000;
    var d = new Date(n + (Number(sh || 0) * 3600 * 1000));
    var pad = function(x){{ return (x < 10 ? "0" : "") + x; }};
    return String(fmt || "yyyy-MM-dd HH:mm:ss")
      .replace("yyyy", d.getUTCFullYear())
      .replace("MM", pad(d.getUTCMonth() + 1))
      .replace("dd", pad(d.getUTCDate()))
      .replace("HH", pad(d.getUTCHours()))
      .replace("mm", pad(d.getUTCMinutes()))
      .replace("ss", pad(d.getUTCSeconds()));
  }}
  function _hash(algo, s) {{
    if (_native && typeof _native.hash === "function") return String(_native.hash(algo, String(s || "")));
    return "";
  }}
  function _aesDec(d, k, tr, iv, enc) {{
    if (_native && typeof _native.aesDecrypt === "function") return String(_native.aesDecrypt(String(d || ""), String(k || ""), String(tr || "AES/ECB/PKCS5Padding"), String(iv || ""), String(enc || "base64")));
    return "";
  }}
  function _aesEnc(d, k, tr, iv, enc) {{
    if (_native && typeof _native.aesEncrypt === "function") return String(_native.aesEncrypt(String(d || ""), String(k || ""), String(tr || "AES/ECB/PKCS5Padding"), String(iv || ""), String(enc || "base64")));
    return "";
  }}
  var source = Object.assign({{}}, srcObj, {{
    getKey: function(){{ return String(srcObj.bookSourceUrl || ""); }},
    getVariable: function(){{ return String(srcObj.variable || ""); }},
    setVariable: function(v){{ srcObj.variable = String(v == null ? "" : v); return v; }},
    getLoginHeader: function(){{ return String(srcObj.loginHeader || ""); }},
    putLoginHeader: function(v){{ srcObj.loginHeader = String(v == null ? "" : v); return v; }},
    getLoginInfoMap: function(){{ return srcObj.loginInfo || {{}}; }},
    bookSourceUrl: String(srcObj.bookSourceUrl || ""),
    bookSourceName: String(srcObj.bookSourceName || ""),
    loginUrl: String(srcObj.loginUrl || "")
  }});
  var book = Object.assign({{}}, bookObj, {{
    getVariable: function(k){{ return bookVars[String(k || "")] == null ? "" : String(bookVars[String(k || "")]); }},
    putVariable: function(k, v){{ bookVars[String(k || "")] = v; return v; }},
    setReverseToc: function(){{}}
  }});
  var chapter = Object.assign({{ title: "", name: "", url: "" }}, P.chapter || {{}});
  var cookie = {{
    getCookie: function(u, k){{ return getCookie(u, k); }},
    getKey: function(u, k){{ return getCookie(u, k); }},
    setCookie: function(u, v){{ cookieMap[String(u || baseUrl)] = String(v || ""); return ""; }},
    removeCookie: function(u){{ delete cookieMap[String(u || baseUrl)]; return ""; }}
  }};
  var _cPut = function(k, v, t){{ cacheMap[String(k)] = v == null ? "" : String(v); cacheOps.push(["put", String(k), cacheMap[String(k)], Number(t || 0)]); return v; }};
  var _cGet = function(k){{ return cacheMap[String(k)] === undefined ? null : cacheMap[String(k)]; }};
  var _cDel = function(k){{ delete cacheMap[String(k)]; cacheOps.push(["del", String(k)]); }};
  var cache = {{
    put: _cPut, get: _cGet, delete: _cDel,
    putFile: _cPut, getFile: _cGet,
    putMemory: _cPut, getFromMemory: _cGet, deleteMemory: _cDel
  }};
  var java = {{
    put: function(k, v){{ stateVars[String(k)] = v == null ? "" : String(v); return v; }},
    get: function(k, h){{
      if (h !== undefined && /^https?:\\/\\//i.test(String(k || ""))) return wrapResp(syncBridge({{ kind: "http", method: "GET", url: String(k), headers: h || {{}} }}));
      var v = stateVars[String(k)]; return v == null ? "" : String(v);
    }},
    ajax: function(u){{ var r = syncBridge({{ kind: "ajax", method: "GET", url: String(u || "") }}); return r.body || ""; }},
    ajaxAll: function(urls){{
      var arr = Array.isArray(urls) ? urls : [urls];
      var out = [];
      for (var i = 0; i < Math.min(arr.length, 5); i++) {{
        var r = syncBridge({{ kind: "ajax", method: "GET", url: String(arr[i] || "") }});
        out.push(wrapResp(r));
      }}
      return out;
    }},
    post: function(u, b, h){{ return wrapResp(syncBridge({{ kind: "http", method: "POST", url: String(u || ""), body: b == null ? "" : String(b), headers: h || {{}} }})); }},
    connect: function(u, h){{ return wrapResp(syncBridge({{ kind: "http", method: "GET", url: String(u || ""), headers: h || {{}} }})); }},
    head: function(u, h){{ return wrapResp(syncBridge({{ kind: "http", method: "HEAD", url: String(u || ""), headers: h || {{}} }})); }},
    webView: function(h, u, j){{ var r = syncBridge({{ kind: "webview", html: h == null ? "" : String(h), url: String(u || ""), js: String(j || "") }}); return r.body || ""; }},
    base64Decode: function(s){{ try {{ return decodeURIComponent(escape(atob(String(s || "")))); }} catch(e) {{ try {{ return atob(String(s || "")); }} catch(e2) {{ return ""; }} }} }},
    base64Encode: function(s){{ try {{ return btoa(unescape(encodeURIComponent(String(s || "")))); }} catch(e) {{ return ""; }} }},
    base64DecodeToByteArray: function(s){{ try {{ var bin = atob(String(s || "")); var arr = []; for (var i = 0; i < bin.length; i++) arr.push(bin.charCodeAt(i)); return arr; }} catch(e) {{ return []; }} }},
    md5Encode: function(s){{ return _hash("MD5", s); }},
    md5Encode16: function(s){{ return _hash("MD5", s).slice(8, 24); }},
    sha1Encode: function(s){{ return _hash("SHA-1", s); }},
    sha256Encode: function(s){{ return _hash("SHA-256", s); }},
    aesDecodeToString: function(d, k, tr, iv){{ return _aesDec(d, k, tr, iv, "base64"); }},
    aesBase64DecodeToString: function(d, k, tr, iv){{ return _aesDec(d, k, tr, iv, "base64"); }},
    aesEncodeToString: function(d, k, tr, iv){{ return _aesEnc(d, k, tr, iv, "base64"); }},
    aesEncodeToBase64String: function(d, k, tr, iv){{ return _aesEnc(d, k, tr, iv, "base64"); }},
    createSymmetricCrypto: function(tr, k, iv){{
      return {{
        decryptStr: function(d){{ return _aesDec(d, k, tr, iv, "base64"); }},
        encryptBase64: function(d){{ return _aesEnc(d, k, tr, iv, "base64"); }},
        encryptHex: function(d){{ return _aesEnc(d, k, tr, iv, "hex"); }}
      }};
    }},
    hexDecodeToString: function(s){{
      var h = String(s || "").replace(/\\s+/g, "");
      var bytes = [];
      for (var i = 0; i < h.length; i += 2) bytes.push(parseInt(h.slice(i, i + 2), 16));
      try {{ return new TextDecoder("utf-8").decode(new Uint8Array(bytes)); }} catch(e) {{ return String.fromCharCode.apply(null, bytes); }}
    }},
    encodeURI: function(s){{ return encodeURIComponent(String(s || "")); }},
    timeFormat: function(ts){{ return fmtDate(ts, "yyyy-MM-dd HH:mm:ss", 0); }},
    timeFormatUTC: function(ts, fmt, sh){{ return fmtDate(ts, fmt, sh); }},
    toNumChapter: toNumChapter,
    t2s: function(s){{ return String(s || ""); }},
    s2t: function(s){{ return String(s || ""); }},
    randomUUID: function(){{
      if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
      return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function(c){{ var r = Math.random() * 16 | 0; return (c === "x" ? r : (r & 0x3 | 0x8)).toString(16); }});
    }},
    getCookie: getCookie,
    getString: function(rule, isUrl){{ var r = syncBridge({{ kind: "rule_get_string", rule: String(rule || ""), is_url: Boolean(isUrl) }}); return r && r.ok ? String(r.value == null ? "" : r.value) : ""; }},
    getStringList: function(rule, isUrl){{ var r = syncBridge({{ kind: "rule_get_string_list", rule: String(rule || ""), is_url: Boolean(isUrl) }}); return r && r.ok && Array.isArray(r.value) ? r.value : []; }},
    getElements: function(rule){{ var r = syncBridge({{ kind: "rule_get_elements", rule: String(rule || "") }}); return r && r.ok && Array.isArray(r.value) ? r.value : []; }},
    getElement: function(rule){{ var r = syncBridge({{ kind: "rule_get_elements", rule: String(rule || "") }}); return r && r.ok && Array.isArray(r.value) && r.value.length ? r.value[0] : ""; }},
    setContent: function(c, bu){{ syncBridge({{ kind: "rule_set_content", content: c == null ? "" : String(c), base_url: String(bu || "") }}); }},
    log: function(m){{ if (logs.length < 100) logs.push(String(m).slice(0, 500)); }},
    toast: function(m){{ if (logs.length < 100) logs.push(String(m).slice(0, 500)); }},
    longToast: function(m){{ if (logs.length < 100) logs.push(String(m).slice(0, 500)); }},
    refreshTocUrl: function(){{}}
  }};
  try {{
    var __codeStr = String(P.code || "");
    var __evalSingle = function(result, src) {{
      var __v;
      try {{
        __v = eval(__codeStr);
      }} catch (_e1) {{
        if (_e1 instanceof SyntaxError && /\\breturn\\b/.test(__codeStr)) {{
          var __retFn = new Function("result","baseUrl","key","page","src","java","cookie","source","book","cache", __codeStr);
          __v = __retFn(result, baseUrl, key, page, src, java, cookie, source, book, cache);
        }} else {{
          throw _e1;
        }}
      }}
      return __v === undefined ? result : __v;
    }};
    if (Array.isArray(P.batchResults)) {{
      var __outList = new Array(P.batchResults.length);
      for (var __bi = 0; __bi < P.batchResults.length; __bi++) {{
        var __item = P.batchResults[__bi];
        __outList[__bi] = __evalSingle(__item, __item);
      }}
      return JSON.stringify({{ ok: true, value: __outList, stateVars: stateVars, logs: logs, sourceVar: srcObj.variable, cacheOps: cacheOps }});
    }}
    var __val = __evalSingle(result, src);
    return JSON.stringify({{ ok: true, value: __val, stateVars: stateVars, logs: logs, sourceVar: srcObj.variable, cacheOps: cacheOps }});
  }} catch (err) {{
    return JSON.stringify({{ ok: false, error: String(err && err.message ? err.message : err) }});
  }}
}})()"""
        run_timeout = max(
            1.5,
            8.0 if batch_results is not None else ((self.timeout_ms / 1000.0 + 2.0) if not needs_net_bridge else 12.0),
        )
        try:
            try:
                resp = _ANDROID_JS_HANDLER(wrapped, run_timeout, bridge_port, bridge_token) if needs_bridge else _ANDROID_JS_HANDLER(wrapped, run_timeout)
            except TypeError:
                resp = _ANDROID_JS_HANDLER(wrapped, run_timeout)
        finally:
            if bridge_server is not None:
                try:
                    bridge_server.shutdown()
                    bridge_server.server_close()
                except Exception:
                    pass

        if not isinstance(resp, dict) or not resp.get("ok"):
            raise JsRuntimeError(str((resp or {}).get("error") or "Android WebView JS failed"))
        raw_str = str(resp.get("raw") or "").strip()
        if not raw_str:
            return ""
        try:
            unwrapped = json.loads(raw_str)
            parsed = json.loads(unwrapped) if isinstance(unwrapped, str) else unwrapped
        except Exception as exc:
            raise JsRuntimeError(f"Invalid Android WebView JS JSON: {exc}") from exc
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            raise JsRuntimeError(str((parsed or {}).get("error") or "Android WebView JS execution error"))
        if isinstance(parsed.get("stateVars"), dict):
            state_vars.update(parsed["stateVars"])
        if isinstance(parsed.get("logs"), list):
            for lg in parsed["logs"]:
                if len(self.debug_logs) < 100:
                    self.debug_logs.append(str(lg)[:500])
        if parsed.get("sourceVar") is not None:
            src_data["variable"] = str(parsed["sourceVar"])
        for op in (parsed.get("cacheOps") or []):
            if isinstance(op, list) and len(op) >= 2:
                if op[0] == "put" and len(op) >= 3:
                    _cache_put(op[1], op[2], int(op[3]) if len(op) > 3 else 0)
                elif op[0] == "del":
                    _cache_delete(op[1])
        return parsed.get("value", "")

    def _eval_via_node_vm(
        self,
        code: str,
        *,
        result: Any,
        base_url: str,
        key: str,
        page: int,
        src: Any,
        state_vars: dict[str, Any],
        src_data: dict[str, Any],
        book_data: dict[str, Any],
        chapter_data: dict[str, Any] | None = None,
        rule_eval: Callable[[str, bool], Any] | None = None,
        string_list_eval: Callable[[str, bool], list[str]] | None = None,
        elements_eval: Callable[[str], list[Any]] | None = None,
        content_setter: Callable[[Any, str], None] | None = None,
        batch_results: list[Any] | None = None,
    ) -> Any:
        if not _NODE_BIN:
            raise JsRuntimeError("Neither quickjs nor node is available; JS execution is unavailable.")

        # Preload cookie snapshot for base_url & source_url so cookie.getCookie/getKey works inside isolated VM
        cookie_map: dict[str, str] = {}
        if self.cookie_jar is not None:
            for u in (base_url, str(src_data.get("bookSourceUrl") or "")):
                if u:
                    try:
                        hdr = self.cookie_jar.get_cookie_header(u)
                        if hdr:
                            cookie_map[u] = hdr
                    except Exception:
                        pass

        # Spin up an ephemeral loopback HTTP bridge when the script invokes network or rule callback APIs
        needs_net_bridge = bool(
            (self.net_fetcher or self.http_request or self.webview_fetcher)
            and re.search(r"\bjava\s*\.\s*(?:ajaxAll|ajax|post|connect|head|webView|get\s*\(\s*['\"]?https?)", code)
        )
        needs_rule_bridge = bool(
            (rule_eval or string_list_eval or elements_eval or content_setter)
            and re.search(r"\bjava\s*\.\s*(?:getString|getStringList|getElements|getElement|setContent)\b", code)
        )
        needs_bridge = needs_net_bridge or needs_rule_bridge
        bridge_server = None
        bridge_port = 0
        bridge_token = ""
        ajax_count = 0
        if needs_bridge:
            bridge_token = secrets.token_hex(12)
            rt = self

            class _BridgeHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_POST(self):
                    nonlocal ajax_count
                    if self.headers.get("X-Bridge-Token") != bridge_token:
                        self.send_response(403)
                        self.end_headers()
                        return
                    ln = int(self.headers.get("Content-Length") or 0)
                    raw_b = self.rfile.read(min(ln, 512 * 1024))
                    try:
                        req_j = json.loads(raw_b.decode("utf-8", errors="replace"))
                        kind = str(req_j.get("kind") or "")
                        if kind == "rule_get_string":
                            val = rule_eval(str(req_j.get("rule") or ""), bool(req_j.get("is_url", False))) if rule_eval else ""
                            out = {"ok": True, "value": "" if val is None else str(val)}
                        elif kind == "rule_get_string_list":
                            vals = list(string_list_eval(str(req_j.get("rule") or ""), bool(req_j.get("is_url", False))) or []) if string_list_eval else []
                            out = {"ok": True, "value": [str(x) for x in vals]}
                        elif kind == "rule_get_elements":
                            els = list(elements_eval(str(req_j.get("rule") or "")) or []) if elements_eval else []
                            out = {"ok": True, "value": [str(x) for x in els]}
                        elif kind == "rule_set_content":
                            if content_setter is not None:
                                content_setter(req_j.get("content"), str(req_j.get("base_url") or ""))
                            out = {"ok": True}
                        else:
                            ajax_count += 1
                            if ajax_count > rt.max_ajax_calls:
                                out = {"ok": False, "error": f"ajax limit ({rt.max_ajax_calls})"}
                            else:
                                m = str(req_j.get("method") or "GET").upper()
                                u = str(req_j.get("url") or "")
                                b = str(req_j.get("body") or "")
                                h = req_j.get("headers") if isinstance(req_j.get("headers"), dict) else {}
                                if kind == "webview":
                                    if rt.webview_fetcher is not None:
                                        html_res = rt.webview_fetcher(
                                            html_s=str(req_j.get("html") or ""),
                                            url=u,
                                            web_js=str(req_j.get("js") or ""),
                                        )
                                        out = {"ok": True, "body": str(html_res or ""), "url": u, "headers": {}}
                                    elif rt.net_fetcher is not None and u:
                                        out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                                    else:
                                        out = {"ok": True, "body": str(req_j.get("html") or ""), "url": u, "headers": {}}
                                elif kind == "ajax" and rt.net_fetcher is not None:
                                    out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                                elif rt.http_request is not None:
                                    r = rt.http_request(u, method=m, body=b, headers=h)
                                    out = {"ok": True, **(r if isinstance(r, dict) else {"body": str(r)})}
                                elif rt.net_fetcher is not None:
                                    out = {"ok": True, "body": str(rt.net_fetcher(u)), "url": u, "headers": {}}
                                else:
                                    out = {"ok": False, "error": "no net_fetcher"}
                    except Exception as exc:
                        out = {"ok": False, "error": str(exc)[:300]}
                    data = json.dumps(out, ensure_ascii=False).encode("utf-8")
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    except OSError:
                        return

            class _QuietNodeBridgeServer(http.server.ThreadingHTTPServer):
                def handle_error(self, request, client_address):
                    return

            bridge_server = _QuietNodeBridgeServer(("127.0.0.1", 0), _BridgeHandler)
            bridge_port = bridge_server.server_address[1]
            threading.Thread(target=bridge_server.serve_forever, daemon=True).start()

        with _JS_CACHE_LOCK:
            cache_snap = {k: v[0] for k, v in list(_JS_CACHE_STORE.items())[:128] if not v[1] or v[1] > time.time()}

        payload = {
            "code": code,
            "timeout_ms": max(
                100,
                min(
                    8000 if batch_results is not None else (self.timeout_ms if not needs_net_bridge else max(self.timeout_ms, 8000)),
                    10000,
                ),
            ),
            "result": result if isinstance(result, (str, int, float, bool, list, dict, type(None))) else str(result),
            "batchResults": [
                (x if isinstance(x, (str, int, float, bool, list, dict, type(None))) else str(x))
                for x in batch_results
            ] if batch_results is not None else None,
            "baseUrl": base_url,
            "key": key,
            "page": page,
            "src": src if isinstance(src, (str, int, float, bool, list, dict, type(None))) else str(src),
            "vars": {str(k): (v if isinstance(v, (str, int, float, bool, type(None))) else str(v)) for k, v in state_vars.items()},
            "cache": cache_snap,
            "bridgePort": bridge_port,
            "bridgeToken": bridge_token,
            "source": {
                "bookSourceUrl": str(src_data.get("bookSourceUrl") or src_data.get("key") or ""),
                "bookSourceName": str(src_data.get("bookSourceName") or ""),
                "loginUrl": str(src_data.get("loginUrl") or ""),
                "variable": str(src_data.get("variable") or ""),
                "loginHeader": str(src_data.get("loginHeader") or ""),
                "loginInfo": src_data.get("loginInfo") if isinstance(src_data.get("loginInfo"), dict) else {},
            },
            "book": {
                "name": str(book_data.get("name") or ""),
                "author": str(book_data.get("author") or ""),
                "bookUrl": str(book_data.get("bookUrl") or book_data.get("book_url") or ""),
                "tocUrl": str(book_data.get("tocUrl") or book_data.get("toc_url") or ""),
                "kind": str(book_data.get("kind") or ""),
                "intro": str(book_data.get("intro") or ""),
                "coverUrl": str(book_data.get("coverUrl") or book_data.get("cover_url") or ""),
                "wordCount": str(book_data.get("wordCount") or book_data.get("word_count") or ""),
                "latestChapterTitle": str(book_data.get("lastChapter") or book_data.get("latestChapterTitle") or book_data.get("latest_chapter_title") or ""),
                "origin": str(book_data.get("origin") or book_data.get("sourceUrl") or ""),
                "originName": str(book_data.get("originName") or book_data.get("origin_name") or book_data.get("sourceName") or ""),
                "variables": book_data.get("variables") if isinstance(book_data.get("variables"), dict) else {},
            },
            "chapter": {
                "title": str((chapter_data or {}).get("title") or (chapter_data or {}).get("name") or ""),
                "name": str((chapter_data or {}).get("name") or (chapter_data or {}).get("title") or ""),
                "url": str((chapter_data or {}).get("url") or ""),
            },
            "cookies": cookie_map,
        }

        runner = r"""
const fs = require('fs');
const vm = require('vm');
const crypto = require('crypto');
const cp = require('child_process');
const readline = require('readline');

function runOne(input) {
const vars = Object.assign({}, input.vars || {});
const cacheMap = Object.assign({}, input.cache || {});
const cacheOps = [];
const srcObj = Object.assign({}, input.source || {});
const bookObj = Object.assign({}, input.book || {});
const bookVars = Object.assign({}, bookObj.variables || {});
const cookies = Object.assign({}, input.cookies || {});
const logs = [];

function syncBridgeReq(reqObj) {
  if (!input.bridgePort) return { ok: false, body: '', url: reqObj.url || '', headers: {} };
  const helper = `
    const http = require('http');
    const body = process.env._B_REQ;
    const req = http.request({
      hostname: '127.0.0.1', port: Number(process.env._B_PORT), path: '/', method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body), 'X-Bridge-Token': process.env._B_TOK }
    }, res => {
      const bufs = [];
      res.on('data', c => bufs.push(c));
      res.on('end', () => process.stdout.write(Buffer.concat(bufs).toString('utf8')));
    });
    req.on('error', e => process.stdout.write(JSON.stringify({ ok: false, error: e.message })));
    req.write(body); req.end();
  `;
  try {
    const out = cp.execFileSync(process.execPath, ['-e', helper], {
      env: Object.assign({}, process.env, { _B_PORT: String(input.bridgePort), _B_TOK: String(input.bridgeToken), _B_REQ: JSON.stringify(reqObj) }),
      timeout: 7000,
      maxBuffer: 8 * 1024 * 1024,
      encoding: 'utf8',
      windowsHide: true,
    });
    return JSON.parse(out || '{}');
  } catch (e) {
    return { ok: false, body: '', url: reqObj.url || '', headers: {}, error: String(e && e.message || e) };
  }
}
function _parseRespCookies(r) {
  const out = Object.assign({}, (r && r.cookies && typeof r.cookies === 'object') ? r.cookies : {});
  const hdrs = (r && r.headers && typeof r.headers === 'object') ? r.headers : {};
  for (const k of Object.keys(hdrs)) {
    if (String(k).toLowerCase() === 'set-cookie') {
      const vals = Array.isArray(hdrs[k]) ? hdrs[k] : [hdrs[k]];
      for (const v of vals) {
        const first = String(v || '').split(';')[0].trim();
        const eq = first.indexOf('=');
        if (eq > 0) out[first.slice(0, eq).trim()] = first.slice(eq + 1).trim();
      }
    }
  }
  return out;
}
function _findHeaderCI(hdrs, k) {
  if (!hdrs || typeof hdrs !== 'object') return '';
  if (hdrs[k] !== undefined) return hdrs[k];
  const lk = String(k || '').toLowerCase();
  for (const hk of Object.keys(hdrs)) {
    if (String(hk).toLowerCase() === lk) return hdrs[hk];
  }
  return '';
}
function wrapResp(o) {
  const r = o || {};
  return {
    body: () => r.body || '',
    url: () => r.url || '',
    statusCode: () => Number(r.status || 200),
    headers: () => r.headers || {},
    header: (k) => _findHeaderCI(r.headers || {}, k) || '',
    cookies: () => _parseRespCookies(r),
    cookie: (k) => _parseRespCookies(r)[String(k || '')] || '',
  };
}

function getCookie(u, k) {
  let hdr = cookies[String(u || '')] || '';
  if (!hdr) {
    const keys = Object.keys(cookies);
    if (keys.length) hdr = cookies[keys[0]] || '';
  }
  if (!k) return hdr;
  for (const part of String(hdr).split(';')) {
    const idx = part.indexOf('=');
    if (idx > 0 && part.slice(0, idx).trim() === String(k)) return part.slice(idx + 1).trim();
  }
  return '';
}

function toNumChapter(s) {
  const digits = {'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9};
  const units = {'十':10,'百':100,'千':1000,'万':10000};
  return String(s || '').replace(/第([零〇一二两三四五六七八九十百千万]+)([章节回卷集部篇话])/g, (_, raw, suf) => {
    let total = 0, sec = 0, num = 0;
    for (const ch of raw) {
      if (ch in digits) num = digits[ch];
      else if (ch in units) {
        const u = units[ch];
        if (u === 10000) { sec = (sec + num) * u; total += sec; sec = 0; num = 0; }
        else { if (num === 0) num = 1; sec += num * u; num = 0; }
      }
    }
    return '第' + (total + sec + num) + suf;
  });
}

function fmtDate(ts, fmt, sh) {
  let v = Number(ts);
  if (v < 1e12) v *= 1000;
  const d = new Date(v + (Number(sh || 0) * 3600 * 1000));
  const pad = (n) => String(n).padStart(2, '0');
  return String(fmt || 'yyyy-MM-dd HH:mm:ss')
    .replace('yyyy', d.getUTCFullYear())
    .replace('MM', pad(d.getUTCMonth() + 1))
    .replace('dd', pad(d.getUTCDate()))
    .replace('HH', pad(d.getUTCHours()))
    .replace('mm', pad(d.getUTCMinutes()))
    .replace('ss', pad(d.getUTCSeconds()));
}

function _toBuf(val, encodingHint) {
  if (Buffer.isBuffer(val)) return val;
  if (Array.isArray(val) || ArrayBuffer.isView(val)) return Buffer.from(val);
  const s = String(val == null ? '' : val);
  if (encodingHint === 'base64') return Buffer.from(s, 'base64');
  if (encodingHint === 'hex') return Buffer.from(s.replace(/\s+/g, ''), 'hex');
  return Buffer.from(s, 'utf8');
}
function _aesResolve(keyBuf, transformation, ivVal) {
  const tr = String(transformation || 'AES/ECB/PKCS5Padding').toUpperCase();
  let mode = 'ecb';
  if (tr.includes('CBC')) mode = 'cbc';
  else if (tr.includes('CFB')) mode = 'cfb';
  else if (tr.includes('OFB')) mode = 'ofb';
  else if (tr.includes('CTR')) mode = 'ctr';
  const noPad = tr.includes('NOPADDING');
  let bits = keyBuf.length * 8;
  if (bits !== 128 && bits !== 192 && bits !== 256) {
    bits = bits <= 16 ? 128 : (bits <= 24 ? 192 : 256);
    const fixed = Buffer.alloc(bits / 8);
    keyBuf.copy(fixed, 0, 0, Math.min(keyBuf.length, fixed.length));
    keyBuf = fixed;
  }
  const algo = `aes-${bits}-${mode}`;
  let ivBuf = null;
  if (mode !== 'ecb') {
    const rawIv = _toBuf(ivVal == null ? '' : ivVal, 'utf8');
    ivBuf = Buffer.alloc(16);
    rawIv.copy(ivBuf, 0, 0, Math.min(rawIv.length, 16));
  }
  return { algo, keyBuf, ivBuf, noPad };
}
function _aesDecryptBuf(data, key, transformation, iv, inputEncoding) {
  const enc = inputEncoding || (typeof data === 'string' ? 'base64' : 'raw');
  const raw = _toBuf(data, enc === 'raw' ? undefined : enc);
  const { algo, keyBuf, ivBuf, noPad } = _aesResolve(_toBuf(key, 'utf8'), transformation, iv);
  const decipher = crypto.createDecipheriv(algo, keyBuf, ivBuf);
  decipher.setAutoPadding(!noPad);
  return Buffer.concat([decipher.update(raw), decipher.final()]);
}
function _aesEncryptBuf(data, key, transformation, iv) {
  const raw = _toBuf(data, 'utf8');
  const { algo, keyBuf, ivBuf, noPad } = _aesResolve(_toBuf(key, 'utf8'), transformation, iv);
  const cipher = crypto.createCipheriv(algo, keyBuf, ivBuf);
  cipher.setAutoPadding(!noPad);
  return Buffer.concat([cipher.update(raw), cipher.final()]);
}

const sandbox = Object.create(null);
sandbox.result = input.result;
sandbox.baseUrl = input.baseUrl;
sandbox.key = input.key;
sandbox.page = input.page;
sandbox.src = input.src;
sandbox.java = {
  put: (k, v) => { vars[String(k)] = v == null ? '' : String(v); return v; },
  get: (k, h) => {
    if (h !== undefined && /^https?:\/\//i.test(String(k || ''))) return wrapResp(syncBridgeReq({ kind: 'http', method: 'GET', url: String(k), headers: h || {} }));
    return (vars[String(k)] == null ? '' : String(vars[String(k)]));
  },
  ajax: (u) => { const r = syncBridgeReq({ kind: 'ajax', method: 'GET', url: String(u || '') }); return r.body || ''; },
  ajaxAll: (urls) => {
    const arr = Array.isArray(urls) ? urls : [urls];
    const out = [];
    for (let i = 0; i < Math.min(arr.length, 5); i++) {
      out.push(wrapResp(syncBridgeReq({ kind: 'ajax', method: 'GET', url: String(arr[i] || '') })));
    }
    return out;
  },
  post: (u, b, h) => wrapResp(syncBridgeReq({ kind: 'http', method: 'POST', url: String(u || ''), body: b == null ? '' : String(b), headers: h || {} })),
  connect: (u, h) => wrapResp(syncBridgeReq({ kind: 'http', method: 'GET', url: String(u || ''), headers: h || {} })),
  head: (u, h) => wrapResp(syncBridgeReq({ kind: 'http', method: 'HEAD', url: String(u || ''), headers: h || {} })),
  webView: (html, url, js) => { const r = syncBridgeReq({ kind: 'webview', html: html == null ? '' : String(html), url: String(url || ''), js: String(js || '') }); return r.body || ''; },
  base64Encode: (s) => Buffer.from(String(s || ''), 'utf8').toString('base64'),
  base64Decode: (s) => Buffer.from(String(s || ''), 'base64').toString('utf8'),
  base64DecodeToByteArray: (s) => Array.from(Buffer.from(String(s || ''), 'base64')),
  md5Encode: (s) => crypto.createHash('md5').update(String(s || ''), 'utf8').digest('hex'),
  md5Encode16: (s) => crypto.createHash('md5').update(String(s || ''), 'utf8').digest('hex').slice(8, 24),
  sha256Encode: (s) => crypto.createHash('sha256').update(String(s || ''), 'utf8').digest('hex'),
  sha1Encode: (s) => crypto.createHash('sha1').update(String(s || ''), 'utf8').digest('hex'),
  aesDecodeToString: (data, key, transformation, iv) => _aesDecryptBuf(data, key, transformation, iv, 'base64').toString('utf8'),
  aesBase64DecodeToString: (data, key, transformation, iv) => _aesDecryptBuf(data, key, transformation, iv, 'base64').toString('utf8'),
  aesDecodeToByteArray: (data, key, transformation, iv) => Array.from(_aesDecryptBuf(data, key, transformation, iv)),
  aesEncodeToString: (data, key, transformation, iv) => _aesEncryptBuf(data, key, transformation, iv).toString('base64'),
  aesEncodeToBase64String: (data, key, transformation, iv) => _aesEncryptBuf(data, key, transformation, iv).toString('base64'),
  createSymmetricCrypto: (transformation, key, iv) => ({
    decryptStr: (data) => _aesDecryptBuf(data, key, transformation, iv, 'base64').toString('utf8'),
    decrypt: (data) => Array.from(_aesDecryptBuf(data, key, transformation, iv)),
    encryptBase64: (data) => _aesEncryptBuf(data, key, transformation, iv).toString('base64'),
    encryptHex: (data) => _aesEncryptBuf(data, key, transformation, iv).toString('hex'),
  }),
  hexDecodeToString: (s) => Buffer.from(String(s || '').replace(/\s+/g, ''), 'hex').toString('utf8'),
  encodeURI: (s) => encodeURIComponent(String(s || '')),
  timeFormat: (ts) => fmtDate(ts, 'yyyy-MM-dd HH:mm:ss', 0),
  timeFormatUTC: (ts, fmt, sh) => fmtDate(ts, fmt, sh),
  toNumChapter,
  t2s: (s) => String(s || ''),
  s2t: (s) => String(s || ''),
  randomUUID: () => crypto.randomUUID(),
  getCookie,
  log: (m) => { if (logs.length < 100) logs.push(String(m).slice(0, 500)); },
  toast: (m) => { if (logs.length < 100) logs.push(String(m).slice(0, 500)); },
  longToast: (m) => { if (logs.length < 100) logs.push(String(m).slice(0, 500)); },
  refreshTocUrl: () => {},
  getString: (rule, isUrl) => {
    const r = syncBridgeReq({ kind: 'rule_get_string', rule: String(rule || ''), is_url: Boolean(isUrl) });
    return r && r.ok ? String(r.value == null ? '' : r.value) : '';
  },
  getStringList: (rule, isUrl) => {
    const r = syncBridgeReq({ kind: 'rule_get_string_list', rule: String(rule || ''), is_url: Boolean(isUrl) });
    return r && r.ok && Array.isArray(r.value) ? r.value : [];
  },
  getElements: (rule) => {
    const r = syncBridgeReq({ kind: 'rule_get_elements', rule: String(rule || '') });
    return r && r.ok && Array.isArray(r.value) ? r.value : [];
  },
  getElement: (rule) => {
    const r = syncBridgeReq({ kind: 'rule_get_elements', rule: String(rule || '') });
    return r && r.ok && Array.isArray(r.value) && r.value.length ? r.value[0] : '';
  },
  setContent: (c, baseUrl) => {
    syncBridgeReq({ kind: 'rule_set_content', content: c == null ? '' : String(c), base_url: String(baseUrl || '') });
  },
};
sandbox.cookie = {
  getCookie,
  getKey: getCookie,
  setCookie: (u, v) => { cookies[String(u || '')] = String(v || ''); },
  removeCookie: (u) => { delete cookies[String(u || '')]; },
};
const _cachePut = (k, v, t) => { cacheMap[String(k)] = v == null ? '' : String(v); cacheOps.push(['put', String(k), cacheMap[String(k)], Number(t || 0)]); };
const _cacheGet = (k) => (cacheMap[String(k)] === undefined ? null : cacheMap[String(k)]);
const _cacheDel = (k) => { delete cacheMap[String(k)]; cacheOps.push(['del', String(k)]); };
sandbox.cache = {
  put: _cachePut, get: _cacheGet, delete: _cacheDel,
  putFile: _cachePut, getFile: _cacheGet,
  putMemory: _cachePut, getFromMemory: _cacheGet, deleteMemory: _cacheDel,
};
sandbox.source = {
  bookSourceUrl: srcObj.bookSourceUrl,
  bookSourceName: srcObj.bookSourceName,
  loginUrl: srcObj.loginUrl,
  getKey: () => srcObj.bookSourceUrl,
  getVariable: () => srcObj.variable || '',
  setVariable: (v) => { srcObj.variable = v == null ? '' : String(v); },
  getLoginHeader: () => srcObj.loginHeader || '',
  putLoginHeader: (v) => { srcObj.loginHeader = v == null ? '' : String(v); },
  getLoginInfoMap: () => srcObj.loginInfo || {},
};
sandbox.book = {
  name: bookObj.name || '',
  author: bookObj.author || '',
  bookUrl: bookObj.bookUrl || '',
  tocUrl: bookObj.tocUrl || '',
  kind: bookObj.kind || '',
  intro: bookObj.intro || '',
  coverUrl: bookObj.coverUrl || '',
  wordCount: bookObj.wordCount || '',
  latestChapterTitle: bookObj.latestChapterTitle || '',
  origin: bookObj.origin || '',
  originName: bookObj.originName || '',
  getVariable: (k) => (bookVars[String(k)] == null ? '' : String(bookVars[String(k)])),
  putVariable: (k, v) => { bookVars[String(k)] = v == null ? '' : String(v); },
  setReverseToc: () => {},
};
sandbox.chapter = Object.assign({ title: '', name: '', url: '' }, input.chapter || {});

try {
  const ctx = vm.createContext(sandbox);
  vm.runInContext(`
    if (!Array.prototype.toArray) Object.defineProperty(Array.prototype, 'toArray', { value: function(){ return this; } });
    if (!Array.prototype.size) Object.defineProperty(Array.prototype, 'size', { value: function(){ return this.length; } });
    if (!Array.prototype.get) Object.defineProperty(Array.prototype, 'get', { value: function(i){ return this[i]; } });
    if (!Array.prototype.isEmpty) Object.defineProperty(Array.prototype, 'isEmpty', { value: function(){ return this.length === 0; } });
  `, ctx);
  if (Array.isArray(input.batchResults)) {
    sandbox.__batchItems = input.batchResults;
    sandbox.__batchCode = String(input.code || '');
    const batchRunner = `
      (function(){
        var __arr = __batchItems;
        var __c = __batchCode;
        var __out = new Array(__arr.length);
        for (var __i = 0; __i < __arr.length; __i++) {
          result = __arr[__i];
          src = __arr[__i];
          var __v;
          try {
            __v = eval(__c);
          } catch (_e1) {
            if (_e1 instanceof SyntaxError && /\\breturn\\b/.test(__c)) {
              __v = (new Function('result','baseUrl','key','page','src','java','cookie','source','book','cache', __c))(result, baseUrl, key, page, src, java, cookie, source, book, cache);
            } else {
              throw _e1;
            }
          }
          __out[__i] = (__v === undefined ? result : __v);
        }
        return __out;
      })()
    `;
    const batchOut = vm.runInContext(batchRunner, ctx, { timeout: input.timeout_ms });
    return { ok: true, value: batchOut, vars, logs, sourceVar: srcObj.variable, cacheOps };
  }
  const out = vm.runInContext(input.code, ctx, { timeout: input.timeout_ms });
  const finalVal = out === undefined ? sandbox.result : out;
  return { ok: true, value: finalVal, vars, logs, sourceVar: srcObj.variable, cacheOps };
} catch (err) {
  return { ok: false, error: String(err && err.message || err) };
}
}

if (process.env.AGY_NODE_DAEMON === '1') {
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  rl.on('line', (line) => {
    const trimmed = String(line || '').trim();
    if (!trimmed) return;
    let res;
    try {
      res = runOne(JSON.parse(trimmed));
    } catch (e) {
      res = { ok: false, error: String(e && e.message || e) };
    }
    process.stdout.write(JSON.stringify(res) + '\n');
  });
} else {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  process.stdout.write(JSON.stringify(runOne(input)));
}
"""
        run_timeout = max(
            1.5,
            8.0 if batch_results is not None else ((self.timeout_ms / 1000.0 + 1.0) if not needs_net_bridge else 12.0),
        )
        raw_out = ""
        try:
            if not needs_bridge:
                try:
                    raw_out = _eval_via_persistent_node(runner, payload, run_timeout)
                except JsRuntimeError as exc:
                    if "timed out" in str(exc).lower():
                        raise
                    # Fallback once to a fresh one-shot process if pooled worker failed transiently
                    runner_path = _ensure_node_runner_file(runner)
                    proc = subprocess.run(
                        [_NODE_BIN, runner_path],
                        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=run_timeout,
                        check=False,
                        **hidden_subprocess_kwargs(),
                    )
                    raw_out = proc.stdout.decode("utf-8", errors="replace").strip()
                    if not raw_out:
                        err_txt = proc.stderr.decode("utf-8", errors="replace").strip()
                        raise JsRuntimeError(f"JS evaluation error: {err_txt or 'empty output'}")
            else:
                runner_path = _ensure_node_runner_file(runner)
                proc = subprocess.run(
                    [_NODE_BIN, runner_path],
                    input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=run_timeout,
                    check=False,
                    **hidden_subprocess_kwargs(),
                )
                raw_out = proc.stdout.decode("utf-8", errors="replace").strip()
                if not raw_out:
                    err_txt = proc.stderr.decode("utf-8", errors="replace").strip()
                    raise JsRuntimeError(f"JS evaluation error: {err_txt or 'empty output'}")
        except subprocess.TimeoutExpired as exc:
            raise JsRuntimeError("JS evaluation timed out") from exc
        except JsRuntimeError:
            raise
        except Exception as exc:
            raise JsRuntimeError(f"Node VM execution failed: {exc}") from exc
        finally:
            if bridge_server is not None:
                try:
                    bridge_server.shutdown()
                    bridge_server.server_close()
                except Exception:
                    pass

        try:
            res_obj = json.loads(raw_out)
        except Exception as exc:
            raise JsRuntimeError(f"Invalid JS VM response: {raw_out[:200]}") from exc
        if not res_obj.get("ok"):
            raise JsRuntimeError(f"JS evaluation error: {res_obj.get('error', 'unknown')}")
        if isinstance(res_obj.get("vars"), dict):
            state_vars.update(res_obj["vars"])
        if isinstance(res_obj.get("logs"), list):
            for lg in res_obj["logs"]:
                if len(self.debug_logs) < 100:
                    self.debug_logs.append(str(lg)[:500])
        if res_obj.get("sourceVar") is not None:
            src_data["variable"] = str(res_obj["sourceVar"])
        for op in (res_obj.get("cacheOps") or []):
            if isinstance(op, list) and len(op) >= 2:
                if op[0] == "put" and len(op) >= 3:
                    _cache_put(op[1], op[2], int(op[3]) if len(op) > 3 else 0)
                elif op[0] == "del":
                    _cache_delete(op[1])
        return res_obj.get("value")

    def eval_js_batch(
        self,
        code: str,
        results: list[Any],
        *,
        base_url: str = "",
        key: str = "",
        page: int = 1,
        variables: dict[str, Any] | None = None,
        source_ctx: dict[str, Any] | None = None,
        book_ctx: dict[str, Any] | None = None,
        chunk_size: int = 800,
    ) -> list[Any]:
        """Evaluate pure (bridge-free) *code* across a batch of *results* in minimal JS round-trips."""
        if not results:
            return []
        if len(results) == 1:
            return [
                self.eval_js(
                    code,
                    result=results[0],
                    base_url=base_url,
                    key=key,
                    page=page,
                    src=results[0],
                    variables=variables,
                    source_ctx=source_ctx,
                    book_ctx=book_ctx,
                )
            ]
        violation = _is_forbidden_js(code)
        if violation:
            raise JsSandboxViolation(violation)
        norm_code = _normalize_rhino_js(code)
        state_vars: dict[str, Any] = variables if variables is not None else {}
        src_data: dict[str, Any] = source_ctx if source_ctx is not None else {}
        book_data: dict[str, Any] = book_ctx if book_ctx is not None else {}
        composed = _compose_with_js_lib(norm_code, src_data)
        step = max(50, int(chunk_size or 800))

        if quickjs is None:
            out_all: list[Any] = []
            for start in range(0, len(results), step):
                chunk = results[start : start + step]
                if _NODE_BIN:
                    res_chunk = self._eval_via_node_vm(
                        composed,
                        result="",
                        base_url=base_url,
                        key=key,
                        page=page,
                        src="",
                        state_vars=state_vars,
                        src_data=src_data,
                        book_data=book_data,
                        batch_results=chunk,
                    )
                elif _ANDROID_JS_HANDLER is not None:
                    res_chunk = self._eval_via_android_webview(
                        composed,
                        result="",
                        base_url=base_url,
                        key=key,
                        page=page,
                        src="",
                        state_vars=state_vars,
                        src_data=src_data,
                        book_data=book_data,
                        batch_results=chunk,
                    )
                else:
                    raise JsRuntimeError("Neither quickjs, node, nor Android WebView JS is available.")
                if not isinstance(res_chunk, list) or len(res_chunk) != len(chunk):
                    raise JsRuntimeError("Batch JS evaluation returned unexpected length")
                out_all.extend(res_chunk)
            return out_all

        # QuickJS fallback: execute per item (QuickJS runs in-process at native speed)
        return [
            self.eval_js(
                code,
                result=item,
                base_url=base_url,
                key=key,
                page=page,
                src=item,
                variables=state_vars,
                source_ctx=src_data,
                book_ctx=book_data,
            )
            for item in results
        ]

    def eval_js(
        self,
        code: str,
        *,
        result: Any = "",
        base_url: str = "",
        key: str = "",
        page: int = 1,
        src: Any = "",
        variables: dict[str, Any] | None = None,
        source_ctx: dict[str, Any] | None = None,
        book_ctx: dict[str, Any] | None = None,
        chapter_ctx: dict[str, Any] | None = None,
        rule_eval: Callable[[str, bool], Any] | None = None,
        string_list_eval: Callable[[str, bool], list[str]] | None = None,
        elements_eval: Callable[[str], list[Any]] | None = None,
        content_setter: Callable[[Any, str], None] | None = None,
    ) -> Any:
        """Execute *code* inside a sandboxed QuickJS (or Node VM fallback) context."""
        violation = _is_forbidden_js(code)
        if violation:
            raise JsSandboxViolation(violation)
        code = _normalize_rhino_js(code)

        state_vars: dict[str, Any] = variables if variables is not None else {}
        src_data: dict[str, Any] = source_ctx if source_ctx is not None else {}
        book_data: dict[str, Any] = book_ctx if book_ctx is not None else {}
        chapter_data: dict[str, Any] = chapter_ctx if chapter_ctx is not None else {}
        code = _compose_with_js_lib(code, src_data)

        if quickjs is None:
            if _NODE_BIN:
                return self._eval_via_node_vm(
                    code,
                    result=result,
                    base_url=base_url,
                    key=key,
                    page=page,
                    src=src,
                    state_vars=state_vars,
                    src_data=src_data,
                    book_data=book_data,
                    chapter_data=chapter_data,
                    rule_eval=rule_eval,
                    string_list_eval=string_list_eval,
                    elements_eval=elements_eval,
                    content_setter=content_setter,
                )
            if _ANDROID_JS_HANDLER is not None:
                return self._eval_via_android_webview(
                    code,
                    result=result,
                    base_url=base_url,
                    key=key,
                    page=page,
                    src=src,
                    state_vars=state_vars,
                    src_data=src_data,
                    book_data=book_data,
                    chapter_data=chapter_data,
                    rule_eval=rule_eval,
                    string_list_eval=string_list_eval,
                    elements_eval=elements_eval,
                    content_setter=content_setter,
                )
            raise JsRuntimeError("Neither quickjs, node, nor Android WebView JS is available.")

        ctx = self._create_context()
        ajax_count = 0

        def _java_put(k: str, v: Any) -> Any:
            state_vars[str(k)] = v
            return v

        def _java_get(k: str) -> Any:
            val = state_vars.get(str(k), "")
            return "" if val is None else str(val)

        def _java_base64_decode(s: str) -> str:
            return base64.b64decode(str(s)).decode("utf-8", errors="replace")

        def _java_base64_encode(s: str) -> str:
            return base64.b64encode(str(s).encode("utf-8")).decode("ascii")

        def _java_md5_encode(s: str) -> str:
            return hashlib.md5(str(s).encode("utf-8")).hexdigest()

        def _java_md5_encode16(s: str) -> str:
            return _java_md5_encode(s)[8:24]

        def _java_hex_decode_to_string(s: str) -> str:
            cleaned = re.sub(r"\s+", "", str(s))
            return bytes.fromhex(cleaned).decode("utf-8", errors="replace")

        def _java_encode_uri(s: str, enc: str = "utf-8") -> str:
            e = str(enc or "utf-8").strip().lower()
            if e in ("gb2312", "gbk"):
                e = "gb18030"
            try:
                return urllib.parse.quote(str(s), encoding=e, errors="ignore", safe="")
            except LookupError:
                return urllib.parse.quote(str(s), encoding="utf-8", errors="ignore", safe="")

        def _java_time_format(ts: float | int) -> str:
            val = float(ts)
            if val > 1e12:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        def _java_time_format_utc(ts: float | int, fmt: str = "yyyy-MM-dd HH:mm:ss", sh: int = 8) -> str:
            val = float(ts)
            if val > 1e12:
                val /= 1000.0
            tz = timezone(timedelta(hours=int(sh or 0)))
            dt = datetime.fromtimestamp(val, tz=tz)
            py_fmt = (
                str(fmt or "yyyy-MM-dd HH:mm:ss")
                .replace("yyyy", "%Y")
                .replace("MM", "%m")
                .replace("dd", "%d")
                .replace("HH", "%H")
                .replace("mm", "%M")
                .replace("ss", "%S")
            )
            return dt.strftime(py_fmt)

        def _java_base64_decode_bytes(s: str) -> list[int]:
            return list(base64.b64decode(str(s)))

        def _java_to_num_chapter(s: str) -> str:
            text = str(s or "")
            cn_digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
            cn_units = {"十": 10, "百": 100, "千": 1000, "万": 10000}

            def _conv(m: re.Match[str]) -> str:
                raw_n = m.group(1)
                if raw_n.isdigit():
                    return m.group(0)
                total = sec = num = 0
                for ch in raw_n:
                    if ch in cn_digits:
                        num = cn_digits[ch]
                    elif ch in cn_units:
                        u = cn_units[ch]
                        if u == 10000:
                            sec = (sec + num) * u
                            total += sec
                            sec = num = 0
                        else:
                            if num == 0:
                                num = 1
                            sec += num * u
                            num = 0
                return f"第{total + sec + num}{m.group(2)}"

            return re.sub(r"第([零〇一二两三四五六七八九十百千万]+)([章节回卷集部篇话])", _conv, text)

        def _java_t2s(s: str) -> str:
            return str(s or "")

        def _java_random_uuid() -> str:
            return str(uuid.uuid4())

        def _java_get_string_list(rule: str, is_url: bool = False) -> str:
            if string_list_eval is None:
                return "[]"
            return json.dumps(list(string_list_eval(str(rule), bool(is_url)) or []), ensure_ascii=False)

        def _java_get_elements(rule: str) -> str:
            if elements_eval is None:
                return "[]"
            els = elements_eval(str(rule)) or []
            return json.dumps([str(x) for x in els], ensure_ascii=False)

        def _java_set_content(new_c: Any, new_base: str = "") -> None:
            if content_setter is not None:
                content_setter(new_c, str(new_base or ""))

        def _java_http_req(method: str, url: str, body_s: str = "", headers_json: str = "{}") -> str:
            nonlocal ajax_count
            ajax_count += 1
            if ajax_count > self.max_ajax_calls:
                raise JsSandboxViolation(f"java.{method.lower()} call limit exceeded ({self.max_ajax_calls})")
            hdrs: dict[str, str] = {}
            if headers_json:
                try:
                    parsed_h = json.loads(str(headers_json))
                    if isinstance(parsed_h, dict):
                        hdrs = {str(k): str(v) for k, v in parsed_h.items()}
                except Exception:
                    pass
            if self.http_request is not None:
                res = self.http_request(str(url), method=method, body=str(body_s or ""), headers=hdrs)
                return json.dumps(res if isinstance(res, dict) else {"body": str(res)}, ensure_ascii=False)
            if self.net_fetcher is not None:
                return json.dumps({"body": str(self.net_fetcher(str(url))), "url": str(url), "headers": {}}, ensure_ascii=False)
            raise JsRuntimeError(f"java.{method.lower()} is unavailable because no net_fetcher is configured.")

        def _java_webview(html_s: str = "", url: str = "", js_s: str = "") -> str:
            nonlocal ajax_count
            ajax_count += 1
            if ajax_count > self.max_ajax_calls:
                raise JsSandboxViolation(f"java.webView call limit exceeded ({self.max_ajax_calls})")
            if self.webview_fetcher is not None:
                return str(self.webview_fetcher(html_s=str(html_s or ""), url=str(url or ""), web_js=str(js_s or "")))
            if self.net_fetcher is not None and url:
                return str(self.net_fetcher(str(url)))
            return str(html_s or "")

        def _source_get_login_info_map() -> str:
            info = src_data.get("loginInfo") or {}
            return json.dumps(info if isinstance(info, dict) else {}, ensure_ascii=False)

        def _source_put_login_header(val: Any) -> None:
            src_data["loginHeader"] = "" if val is None else str(val)

        def _book_set_reverse_toc(flag: Any) -> None:
            book_data["reverseToc"] = bool(flag)

        def _java_aes_decode_to_string(
            data: str,
            key_str: str,
            transformation: str = "",
            iv: str = "",
        ) -> str:
            try:
                from Crypto.Cipher import AES  # type: ignore[import-not-found]
                from Crypto.Util.Padding import unpad  # type: ignore[import-not-found]
            except ImportError as exc:
                raise JsRuntimeError("AES decryption requires pycryptodome (not installed).") from exc
            raw_data = base64.b64decode(str(data))
            raw_key = str(key_str).encode("utf-8")
            mode_str = str(transformation or "AES/ECB/PKCS5Padding").upper()
            if "CBC" in mode_str:
                cipher = AES.new(raw_key, AES.MODE_CBC, str(iv).encode("utf-8"))
            else:
                cipher = AES.new(raw_key, AES.MODE_ECB)
            decrypted = cipher.decrypt(raw_data)
            if "NOPADDING" not in mode_str:
                decrypted = unpad(decrypted, AES.block_size)
            return decrypted.decode("utf-8", errors="replace")

        def _java_get_string(rule: str, is_url: bool = False) -> str:
            if rule_eval is None:
                return ""
            val = rule_eval(str(rule), bool(is_url))
            return "" if val is None else str(val)

        def _java_ajax(url: str) -> str:
            nonlocal ajax_count
            ajax_count += 1
            if ajax_count > self.max_ajax_calls:
                raise JsSandboxViolation(f"java.ajax call limit exceeded ({self.max_ajax_calls})")
            if self.net_fetcher is None:
                raise JsRuntimeError("java.ajax is unavailable because no net_fetcher is configured.")
            return str(self.net_fetcher(str(url)))

        def _java_log(msg: Any) -> None:
            if len(self.debug_logs) < 100:
                self.debug_logs.append(str(msg)[:500])

        def _cookie_get(url: str, key_name: str = "") -> str:
            if self.cookie_jar is None:
                return ""
            hdr = self.cookie_jar.get_cookie_header(str(url))
            if not key_name:
                return hdr
            for part in hdr.split(";"):
                part = part.strip()
                if "=" in part:
                    ck, cv = part.split("=", 1)
                    if ck.strip() == key_name:
                        return cv.strip()
            return ""

        def _cookie_set(url: str, value: str) -> None:
            if self.cookie_jar is not None:
                self.cookie_jar.set_cookie_string(str(url), str(value))

        def _cookie_remove(url: str) -> None:
            if self.cookie_jar is not None and hasattr(self.cookie_jar, "remove_cookie"):
                self.cookie_jar.remove_cookie(str(url))

        def _source_get_key() -> str:
            return str(src_data.get("key") or src_data.get("bookSourceUrl") or "")

        def _source_get_variable() -> str:
            return str(src_data.get("variable") or "")

        def _source_set_variable(v: Any) -> None:
            src_data["variable"] = "" if v is None else str(v)

        def _source_get_login_header() -> str:
            val = src_data.get("loginHeader") or ""
            return val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)

        def _book_get_variable(k: str) -> str:
            bvars = book_data.get("variables")
            if isinstance(bvars, dict):
                return str(bvars.get(str(k), ""))
            return ""

        def _book_put_variable(k: str, v: Any) -> None:
            bvars = book_data.setdefault("variables", {})
            if isinstance(bvars, dict):
                bvars[str(k)] = v

        bindings = {
            "__java_put": _java_put,
            "__java_get": _java_get,
            "__java_base64Decode": _java_base64_decode,
            "__java_base64Encode": _java_base64_encode,
            "__java_md5Encode": _java_md5_encode,
            "__java_md5Encode16": _java_md5_encode16,
            "__java_hexDecodeToString": _java_hex_decode_to_string,
            "__java_encodeURI": _java_encode_uri,
            "__java_timeFormat": _java_time_format,
            "__java_timeFormatUTC": _java_time_format_utc,
            "__java_base64DecodeToByteArray": _java_base64_decode_bytes,
            "__java_toNumChapter": _java_to_num_chapter,
            "__java_t2s": _java_t2s,
            "__java_randomUUID": _java_random_uuid,
            "__java_aesDecodeToString": _java_aes_decode_to_string,
            "__java_getString": _java_get_string,
            "__java_getStringList": _java_get_string_list,
            "__java_getElements": _java_get_elements,
            "__java_setContent": _java_set_content,
            "__java_ajax": _java_ajax,
            "__java_httpReq": _java_http_req,
            "__java_webView": _java_webview,
            "__java_log": _java_log,
            "__cookie_getCookie": _cookie_get,
            "__cookie_setCookie": _cookie_set,
            "__cookie_removeCookie": _cookie_remove,
            "__source_getKey": _source_get_key,
            "__source_getVariable": _source_get_variable,
            "__source_setVariable": _source_set_variable,
            "__source_getLoginHeader": _source_get_login_header,
            "__source_getLoginInfoMap": _source_get_login_info_map,
            "__source_putLoginHeader": _source_put_login_header,
            "__book_getVariable": _book_get_variable,
            "__book_putVariable": _book_put_variable,
            "__book_setReverseToc": _book_set_reverse_toc,
            "__cache_put": lambda k, v, t=0: _cache_put(str(k), "" if v is None else str(v), int(t or 0)),
            "__cache_get": lambda k: _cache_get(str(k)),
            "__cache_del": lambda k: _cache_delete(str(k)),
        }
        for name, fn in bindings.items():
            ctx.add_callable(name, fn)

        bootstrap = f"""
        globalThis.result = {json.dumps(result, ensure_ascii=False)};
        if (!Array.prototype.toArray) Array.prototype.toArray = function() {{ return this; }};
        if (!Array.prototype.size) Array.prototype.size = function() {{ return this.length; }};
        if (!Array.prototype.get) Array.prototype.get = function(i) {{ return this[i]; }};
        if (!Array.prototype.isEmpty) Array.prototype.isEmpty = function() {{ return this.length === 0; }};
        globalThis.baseUrl = {json.dumps(base_url, ensure_ascii=False)};
        globalThis.key = {json.dumps(key, ensure_ascii=False)};
        globalThis.page = {json.dumps(page)};
        globalThis.src = {json.dumps(src, ensure_ascii=False)};
        function __wrapResp(jsonStr) {{
          var o = JSON.parse(jsonStr || '{{}}');
          function _parseC() {{
            var out = Object.assign({{}}, (o.cookies && typeof o.cookies === 'object') ? o.cookies : {{}});
            var hdrs = o.headers || {{}};
            for (var k in hdrs) {{
              if (String(k).toLowerCase() === 'set-cookie') {{
                var first = String(hdrs[k] || '').split(';')[0].trim();
                var eq = first.indexOf('=');
                if (eq > 0) out[first.slice(0, eq).trim()] = first.slice(eq + 1).trim();
              }}
            }}
            return out;
          }}
          function _hdrCI(k) {{
            var hdrs = o.headers || {{}};
            if (hdrs[k] !== undefined) return hdrs[k];
            var lk = String(k || '').toLowerCase();
            for (var hk in hdrs) {{
              if (String(hk).toLowerCase() === lk) return hdrs[hk];
            }}
            return '';
          }}
          return {{
            body: function() {{ return o.body || ''; }},
            url: function() {{ return o.url || ''; }},
            statusCode: function() {{ return Number(o.status || 200); }},
            headers: function() {{ return o.headers || {{}}; }},
            header: function(k) {{ return _hdrCI(k) || ''; }},
            cookies: function() {{ return _parseC(); }},
            cookie: function(k) {{ return _parseC()[String(k || '')] || ''; }}
          }};
        }}
        globalThis.java = {{
          put: __java_put,
          get: function(k, headers) {{
            if (headers !== undefined && String(k).indexOf('http') === 0) {{
              return __wrapResp(__java_httpReq('GET', String(k), '', JSON.stringify(headers || {{}})));
            }}
            return __java_get(String(k));
          }},
          base64Decode: __java_base64Decode,
          base64Encode: __java_base64Encode,
          base64DecodeToByteArray: __java_base64DecodeToByteArray,
          md5Encode: __java_md5Encode,
          md5Encode16: __java_md5Encode16,
          hexDecodeToString: __java_hexDecodeToString,
          encodeURI: __java_encodeURI,
          timeFormat: __java_timeFormat,
          timeFormatUTC: __java_timeFormatUTC,
          toNumChapter: __java_toNumChapter,
          t2s: __java_t2s,
          s2t: __java_t2s,
          randomUUID: __java_randomUUID,
          aesDecodeToString: __java_aesDecodeToString,
          aesBase64DecodeToString: __java_aesDecodeToString,
          getString: __java_getString,
          getStringList: function(r, isUrl) {{ return JSON.parse(__java_getStringList(String(r), !!isUrl)); }},
          getElements: function(r) {{ return JSON.parse(__java_getElements(String(r))); }},
          getElement: function(r) {{ var arr = JSON.parse(__java_getElements(String(r))); return arr.length ? arr[0] : ''; }},
          setContent: __java_setContent,
          ajax: __java_ajax,
          ajaxAll: function(urls) {{
            var arr = Array.isArray(urls) ? urls : [urls];
            var out = [];
            for (var i = 0; i < Math.min(arr.length, 5); i++) {{
              out.push(__wrapResp(__java_httpReq('GET', String(arr[i] || ''), '', '{{}}')));
            }}
            return out;
          }},
          post: function(u, b, h) {{ return __wrapResp(__java_httpReq('POST', String(u), b == null ? '' : String(b), JSON.stringify(h || {{}}))); }},
          connect: function(u, h) {{ return __wrapResp(__java_httpReq('GET', String(u), '', JSON.stringify(h || {{}}))); }},
          head: function(u, h) {{ return __wrapResp(__java_httpReq('HEAD', String(u), '', JSON.stringify(h || {{}}))); }},
          webView: function(h, u, j) {{ return __java_webView(h || '', u || '', j || ''); }},
          getCookie: __cookie_getCookie,
          log: __java_log,
          toast: __java_log,
          longToast: __java_log,
          refreshTocUrl: function() {{}}
        }};
        globalThis.cookie = {{
          getCookie: __cookie_getCookie,
          getKey: function(u, k) {{ return __cookie_getCookie(String(u || ''), String(k || '')); }},
          setCookie: __cookie_setCookie,
          removeCookie: __cookie_removeCookie
        }};
        globalThis.cache = {{
          put: __cache_put, get: __cache_get, delete: __cache_del,
          putFile: __cache_put, getFile: __cache_get,
          putMemory: __cache_put, getFromMemory: __cache_get, deleteMemory: __cache_del
        }};
        globalThis.source = {{
          bookSourceUrl: {json.dumps(str(src_data.get("bookSourceUrl") or src_data.get("key") or ""), ensure_ascii=False)},
          bookSourceName: {json.dumps(str(src_data.get("bookSourceName") or ""), ensure_ascii=False)},
          loginUrl: {json.dumps(str(src_data.get("loginUrl") or ""), ensure_ascii=False)},
          getKey: __source_getKey,
          getVariable: __source_getVariable,
          setVariable: __source_setVariable,
          getLoginHeader: __source_getLoginHeader,
          putLoginHeader: __source_putLoginHeader,
          getLoginInfoMap: function() {{ return JSON.parse(__source_getLoginInfoMap()); }}
        }};
        globalThis.book = {{
          name: {json.dumps(str(book_data.get("name") or ""), ensure_ascii=False)},
          author: {json.dumps(str(book_data.get("author") or ""), ensure_ascii=False)},
          bookUrl: {json.dumps(str(book_data.get("bookUrl") or book_data.get("book_url") or ""), ensure_ascii=False)},
          tocUrl: {json.dumps(str(book_data.get("tocUrl") or book_data.get("toc_url") or ""), ensure_ascii=False)},
          kind: {json.dumps(str(book_data.get("kind") or ""), ensure_ascii=False)},
          intro: {json.dumps(str(book_data.get("intro") or ""), ensure_ascii=False)},
          coverUrl: {json.dumps(str(book_data.get("coverUrl") or book_data.get("cover_url") or ""), ensure_ascii=False)},
          wordCount: {json.dumps(str(book_data.get("wordCount") or book_data.get("word_count") or ""), ensure_ascii=False)},
          latestChapterTitle: {json.dumps(str(book_data.get("lastChapter") or book_data.get("latestChapterTitle") or book_data.get("latest_chapter_title") or ""), ensure_ascii=False)},
          origin: {json.dumps(str(book_data.get("origin") or book_data.get("sourceUrl") or ""), ensure_ascii=False)},
          originName: {json.dumps(str(book_data.get("originName") or book_data.get("origin_name") or book_data.get("sourceName") or ""), ensure_ascii=False)},
          getVariable: __book_getVariable,
          putVariable: __book_putVariable,
          setReverseToc: __book_setReverseToc
        }};
        globalThis.chapter = {{
          title: {json.dumps(str(chapter_data.get("title") or chapter_data.get("name") or ""), ensure_ascii=False)},
          name: {json.dumps(str(chapter_data.get("name") or chapter_data.get("title") or ""), ensure_ascii=False)},
          url: {json.dumps(str(chapter_data.get("url") or ""), ensure_ascii=False)}
        }};
        """
        try:
            ctx.eval(bootstrap)
            out = ctx.eval(code)
            if out is None:
                return ctx.get("result")
            return out
        except (JsSandboxViolation, JsRuntimeError):
            raise
        except Exception as exc:
            raise JsRuntimeError(f"JS evaluation error: {exc}") from exc
