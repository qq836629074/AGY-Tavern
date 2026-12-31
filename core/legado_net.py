from __future__ import annotations

import ast
import codecs
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field, field
from datetime import datetime, timezone
from typing import Any, Callable

try:
    from core.reader_db import ReaderDB
except ImportError:  # pragma: no cover - allow standalone import in isolated tests
    ReaderDB = Any  # type: ignore[misc,assignment]

_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_FAKE_IP6_NET = ipaddress.ip_network("fc00::/7")
_MAX_REDIRECTS = 5


def _is_android_env() -> bool:
    return bool(
        os.environ.get("ANDROID_ARGUMENT")
        or os.environ.get("CHAQUOPY")
        or os.environ.get("AGY_TAVERN_ANDROID")
        or "/data/user/" in os.environ.get("AGY_TAVERN_DATA_ROOT", "")
        or "/data/data/" in os.environ.get("AGY_TAVERN_DATA_ROOT", "")
    )


_DEFAULT_MAX_CONCURRENCY = 24 if _is_android_env() else 48
_GLOBAL_SEMAPHORE = threading.BoundedSemaphore(_DEFAULT_MAX_CONCURRENCY)
_SEARCH_SEMAPHORE_LOCK = threading.Lock()
_SEARCH_SEMAPHORE_OBJ: threading.BoundedSemaphore | None = None
_IMAGE_SEMAPHORE = threading.BoundedSemaphore(8)


def _get_search_semaphore() -> threading.BoundedSemaphore:
    global _SEARCH_SEMAPHORE_OBJ
    if _SEARCH_SEMAPHORE_OBJ is None:
        with _SEARCH_SEMAPHORE_LOCK:
            if _SEARCH_SEMAPHORE_OBJ is None:
                cap = 18 if _is_android_env() else 36
                _SEARCH_SEMAPHORE_OBJ = threading.BoundedSemaphore(cap)
    return _SEARCH_SEMAPHORE_OBJ
_RELAXED_SSL_LOCK = threading.Lock()
_RELAXED_SSL_HOSTS: set[str] = set()

_REAL_GETADDRINFO = socket.getaddrinfo
_DNS_CACHE_LOCK = threading.Lock()
_DNS_CACHE: dict[tuple[str, int, bool], tuple[bool, str, float]] = {}
_DNS_CACHE_OK_TTL = 300.0
_DNS_CACHE_ERR_TTL = 60.0
_DNS_CACHE_MAX = 2048

_CHARSET_META_RE = re.compile(
    rb"<meta[^>]+charset\s*=\s*['\"]?\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_CONTENT_TYPE_CHARSET_RE = re.compile(
    r"charset\s*=\s*['\"]?\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
_TEMPLATE_EXPR_RE = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_BRANCH_RE = re.compile(r"<([^<>]*),([^<>]*)>")


class SSRFError(ValueError):
    """Raised when a URL or resolved IP violates public-network SSRF policy."""


class NetworkFetchError(RuntimeError):
    """Raised when fetching a remote resource fails."""


def is_blocked_ip(ip_str: str, *, allow_fake_ip: bool = False) -> bool:
    """Return True if *ip_str* is not a globally routable public IP address."""
    try:
        ip = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return True

    if allow_fake_ip and (
        (ip.version == 4 and ip in _FAKE_IP_NET)
        or (ip.version == 6 and ip in _FAKE_IP6_NET)
    ):
        return False

    return not ip.is_global


def _encode_non_ascii_url(url: str) -> str:
    """Percent-encode non-ASCII characters (and spaces) in URL path/query/fragment without double-encoding."""
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        raw.encode("ascii")
        if " " not in raw:
            return raw
    except UnicodeEncodeError:
        pass
    parsed = urllib.parse.urlsplit(raw)
    netloc = parsed.netloc
    if netloc:
        try:
            netloc.encode("ascii")
        except UnicodeEncodeError:
            host = parsed.hostname or ""
            try:
                ascii_host = host.encode("idna").decode("ascii")
            except Exception:
                ascii_host = host
            port_part = f":{parsed.port}" if parsed.port else ""
            netloc = f"{ascii_host}{port_part}"
    safe_path = "/:@!$&'()*+,;=-._~%"
    safe_query = "/?:@!$&'()*+,;=-._~%"
    path = urllib.parse.quote(parsed.path, safe=safe_path)
    query = urllib.parse.quote(parsed.query, safe=safe_query)
    fragment = urllib.parse.quote(parsed.fragment, safe=safe_query)
    return urllib.parse.urlunsplit((parsed.scheme, netloc, path, query, fragment))


def validate_public_url(url: str, *, allow_fake_ip: bool = True) -> str:
    """Validate that *url* uses http/https and resolves strictly to public IPs."""
    raw = _encode_non_ascii_url(url)
    if not raw:
        raise SSRFError("URL is empty")

    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFError(f"Disallowed URL scheme: {scheme or '<empty>'}")

    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URL must not contain userinfo credentials")

    host = parsed.hostname
    if not host:
        raise SSRFError("URL host is empty")

    port = parsed.port or (443 if scheme == "https" else 80)

    # Check literal IP directly before DNS lookup
    try:
        ipaddress.ip_address(host)
    except ValueError:
        use_dns_cache = socket.getaddrinfo is _REAL_GETADDRINFO
        cache_key = (host.lower(), int(port), bool(allow_fake_ip))
        if use_dns_cache:
            now = time.monotonic()
            with _DNS_CACHE_LOCK:
                cached = _DNS_CACHE.get(cache_key)
            if cached is not None and cached[2] > now:
                if not cached[0]:
                    raise SSRFError(cached[1])
                return raw
        try:
            addr_info = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            err_msg = f"DNS resolution failed for host '{host}': {exc}"
            if use_dns_cache:
                with _DNS_CACHE_LOCK:
                    if len(_DNS_CACHE) >= _DNS_CACHE_MAX:
                        _DNS_CACHE.clear()
                    _DNS_CACHE[cache_key] = (False, err_msg, time.monotonic() + _DNS_CACHE_ERR_TTL)
            raise SSRFError(err_msg) from exc
        if not addr_info:
            raise SSRFError(f"DNS resolution returned no addresses for host '{host}'")
        for info in addr_info:
            sockaddr = info[4]
            if not sockaddr:
                continue
            resolved_ip = sockaddr[0]
            if is_blocked_ip(resolved_ip, allow_fake_ip=allow_fake_ip):
                err_msg = f"Blocked non-public IP '{resolved_ip}' for host '{host}'"
                if use_dns_cache:
                    with _DNS_CACHE_LOCK:
                        if len(_DNS_CACHE) >= _DNS_CACHE_MAX:
                            _DNS_CACHE.clear()
                        _DNS_CACHE[cache_key] = (False, err_msg, time.monotonic() + _DNS_CACHE_ERR_TTL)
                raise SSRFError(err_msg)
        if use_dns_cache:
            with _DNS_CACHE_LOCK:
                if len(_DNS_CACHE) >= _DNS_CACHE_MAX:
                    _DNS_CACHE.clear()
                _DNS_CACHE[cache_key] = (True, "", time.monotonic() + _DNS_CACHE_OK_TTL)
    else:
        # Never allow literal non-public IP addresses (even 198.18.x.x); fake-IP tolerance applies only to DNS-resolved hostnames behind TUN proxies.
        if is_blocked_ip(host, allow_fake_ip=False):
            raise SSRFError(f"Blocked non-public IP literal '{host}'")

    return raw


class SourceCookieJar:
    """Per-(source_url, domain) isolated cookie jar with optional ReaderDB persistence."""

    def __init__(self, db: ReaderDB | None = None, source_url: str = "") -> None:
        self._db = db
        self._source_url = source_url or ""
        self._lock = threading.RLock()
        self._store: dict[tuple[str, str], dict[str, str]] = {}
        if self._db is not None:
            self._load_from_db()

    @staticmethod
    def _extract_domain(url: str) -> str:
        raw = str(url or "").strip()
        if not raw:
            return ""
        # Strip Legado comment fragments like https://example.com##note or #pb1101
        raw = raw.split("#", 1)[0].strip()
        if not raw:
            return ""
        if "://" not in raw and "." in raw and "/" not in raw.split("?", 1)[0]:
            raw = "https://" + raw
        elif "://" not in raw and "." in raw.split("/", 1)[0] and " " not in raw.split("/", 1)[0]:
            raw = "https://" + raw
        parsed = urllib.parse.urlsplit(raw)
        return (parsed.hostname or "").lower()

    @staticmethod
    def _registrable_root(domain: str) -> str:
        parts = [p for p in (domain or "").lower().strip(".").split(".") if p]
        if len(parts) <= 2:
            return ".".join(parts)
        multi_tlds = {
            "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
            "co.uk", "org.uk", "co.jp", "ne.jp", "com.hk", "com.tw", "org.tw",
        }
        tail2 = ".".join(parts[-2:])
        if tail2 in multi_tlds and len(parts) >= 3:
            return ".".join(parts[-3:])
        return tail2

    @classmethod
    def from_db_snapshot(cls, db: ReaderDB | None) -> "SourceCookieJar":
        """Load all persisted cookies once into a read-only in-memory jar (zero DB locks in worker threads)."""
        jar = cls(db=db, source_url="")
        jar._db = None
        return jar

    def _load_from_db(self) -> None:
        if self._db is None:
            return
        try:
            conn = self._db._get_conn()
            if self._source_url:
                rows = conn.execute(
                    "SELECT domain, source_url, cookies_json FROM source_cookies "
                    "WHERE source_url = ? AND deleted_at IS NULL",
                    (self._source_url,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT domain, source_url, cookies_json FROM source_cookies "
                    "WHERE deleted_at IS NULL"
                ).fetchall()
            for row in rows:
                raw_dom = (row[0] or "").lower()
                src = row[1] or ""
                domain = raw_dom.split("|", 1)[1] if (src and "|" in raw_dom) else raw_dom
                cookies_json = row[2] or "{}"
                try:
                    data = json.loads(cookies_json)
                except (TypeError, ValueError):
                    data = {}
                if isinstance(data, dict):
                    self._store[(src, domain)] = {str(k): str(v) for k, v in data.items()}
        except Exception:
            # Keep memory jar operational even if DB table isn't initialized yet
            return

    def _persist_domain(self, source_url: str, domain: str) -> None:
        if self._db is None or not domain:
            return
        cookies = self._store.get((source_url, domain), {})
        now_ms = int(time.time() * 1000)
        payload = json.dumps(cookies, ensure_ascii=False)
        db_domain_key = f"{source_url.lower()}|{domain}" if source_url else domain
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT INTO source_cookies (domain, source_url, cookies_json, updated_at, deleted_at) "
                    "VALUES (?, ?, ?, ?, NULL) "
                    "ON CONFLICT(domain) DO UPDATE SET "
                    "source_url = excluded.source_url, cookies_json = excluded.cookies_json, "
                    "updated_at = excluded.updated_at, deleted_at = NULL",
                    (db_domain_key, source_url, payload, now_ms),
                )
        except Exception:
            return

    def set_cookies_from_headers(
        self,
        url: str,
        headers: Any,
        *,
        source_url: str | None = None,
        persist: bool = True,
    ) -> None:
        src = self._source_url if source_url is None else source_url
        domain = self._extract_domain(url)
        if not domain or headers is None:
            return
        set_cookies: list[str] = []
        if hasattr(headers, "get_all"):
            set_cookies = list(headers.get_all("Set-Cookie") or [])
        elif isinstance(headers, dict):
            for k, v in headers.items():
                if k.lower() == "set-cookie":
                    if isinstance(v, (list, tuple)):
                        set_cookies.extend(str(item) for item in v)
                    else:
                        set_cookies.append(str(v))
        if not set_cookies:
            return
        with self._lock:
            bucket = self._store.setdefault((src, domain), {})
            changed = False
            for line in set_cookies:
                first_part = line.split(";", 1)[0].strip()
                if "=" not in first_part:
                    continue
                name, val = first_part.split("=", 1)
                name = name.strip()
                if not name:
                    continue
                bucket[name] = val.strip()
                changed = True
            if changed and persist:
                self._persist_domain(src, domain)

    def set_cookie_string(
        self,
        url: str,
        cookie_str: str,
        *,
        source_url: str | None = None,
        persist: bool = True,
    ) -> None:
        src = self._source_url if source_url is None else source_url
        domain = self._extract_domain(url)
        if not domain:
            return
        with self._lock:
            bucket = self._store.setdefault((src, domain), {})
            for part in (cookie_str or "").split(";"):
                part = part.strip()
                if not part or "=" not in part:
                    continue
                name, val = part.split("=", 1)
                name = name.strip()
                if not name:
                    continue
                if name.lower() in {"path", "domain", "expires", "max-age", "samesite", "secure", "httponly"}:
                    continue
                bucket[name] = val.strip()
            if persist:
                self._persist_domain(src, domain)

    def remove_cookie(self, url: str, *, source_url: str | None = None) -> None:
        src = self._source_url if source_url is None else source_url
        domain = self._extract_domain(url)
        with self._lock:
            if domain:
                self._store.pop((src, domain), None)
            if src:
                for key in list(self._store.keys()):
                    if key[0] == src:
                        self._store.pop(key, None)
            if self._db is not None:
                try:
                    now_ms = int(time.time() * 1000)
                    with self._db.transaction() as conn:
                        if src:
                            conn.execute(
                                "UPDATE source_cookies SET deleted_at = ?, updated_at = ? "
                                "WHERE source_url = ? AND deleted_at IS NULL",
                                (now_ms, now_ms, src),
                            )
                        elif domain:
                            conn.execute(
                                "UPDATE source_cookies SET deleted_at = ?, updated_at = ? "
                                "WHERE domain = ? AND source_url = '' AND deleted_at IS NULL",
                                (now_ms, now_ms, domain),
                            )
                except Exception:
                    pass

    def get_cookie_header(self, url: str, *, source_url: str | None = None) -> str:
        src = self._source_url if source_url is None else source_url
        domain = self._extract_domain(url)
        if not domain and not src:
            return ""
        with self._lock:
            merged: dict[str, str] = {}
            if domain:
                # 1) Same-source parent/sibling domain cookies (e.g. login.site.com -> www.site.com)
                if src:
                    target_root = self._registrable_root(domain)
                    src_entries = [(d, b) for (s, d), b in self._store.items() if s == src and b]
                    for stored_dom, b in src_entries:
                        if stored_dom == domain:
                            continue
                        if (
                            domain.endswith("." + stored_dom)
                            or stored_dom.endswith("." + domain)
                            or (target_root and self._registrable_root(stored_dom) == target_root)
                        ):
                            merged.update(b)
                # 2) Exact (src, domain) takes highest precedence
                exact = self._store.get((src, domain), {})
                if exact:
                    merged.update(exact)
            elif src:
                # Fallback when url has no valid hostname (e.g. custom source ID)
                for (s, _d), b in self._store.items():
                    if s == src and b:
                        merged.update(b)
            if not merged:
                return ""
            return "; ".join(f"{k}={v}" for k, v in merged.items())

    def export_dict(self) -> dict[str, dict[str, str]]:
        with self._lock:
            result: dict[str, dict[str, str]] = {}
            for (src, domain), cookies in self._store.items():
                key = f"{src}|{domain}" if src else domain
                result[key] = dict(cookies)
            return result


class _SourceRateLimiter:
    """Thread-safe sliding window rate limiter for Legado concurrentRate strings."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, list[float]] = {}

    @staticmethod
    def parse_rate(concurrent_rate: str | None) -> tuple[int, float]:
        if not concurrent_rate:
            return (0, 0.0)
        text = str(concurrent_rate).strip()
        if not text:
            return (0, 0.0)
        if "/" in text:
            count_s, window_s = text.split("/", 1)
            try:
                count = max(1, int(count_s.strip()))
                window_ms = max(0.0, float(window_s.strip()))
                return (count, window_ms / 1000.0)
            except ValueError:
                return (0, 0.0)
        try:
            window_ms = max(0.0, float(text))
            return (1, window_ms / 1000.0)
        except ValueError:
            return (0, 0.0)

    def acquire(self, source_url: str, concurrent_rate: str | None) -> None:
        max_calls, window_sec = self.parse_rate(concurrent_rate)
        if max_calls <= 0 or window_sec <= 0.0:
            return
        key = source_url or "__default__"
        while True:
            with self._lock:
                now = time.monotonic()
                timestamps = [t for t in self._history.get(key, []) if now - t < window_sec]
                if len(timestamps) < max_calls:
                    timestamps.append(now)
                    self._history[key] = timestamps
                    return
                sleep_for = window_sec - (now - timestamps[0])
            if sleep_for > 0:
                time.sleep(min(sleep_for, 1.0))


_RATE_LIMITER = _SourceRateLimiter()


def _parse_relaxed_json_option(raw: str) -> dict[str, Any]:
    """Parse Legado relaxed JSON option objects (single quotes, bare keys)."""
    text = (raw or "").strip()
    if not text:
        return {}
    if not (text.startswith("{") and text.endswith("}")):
        return {}
    # Fast path: valid JSON
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        pass

    # Normalize bare keys and single-quoted strings
    normalized = re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r'\1"\2":', text)
    # Replace single-quoted string literals safely
    def _replace_single_quoted(match: re.Match[str]) -> str:
        inner = match.group(1).replace('\\"', '"').replace('"', '\\"')
        return f'"{inner}"'

    normalized = re.sub(r"'((?:\\.|[^'\\])*)'", _replace_single_quoted, normalized)
    normalized = re.sub(r",\s*([}\]])", r"\1", normalized)
    try:
        parsed = json.loads(normalized)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        pass

    # Final fallback: Python literal_eval for dict-like expressions
    try:
        py_text = re.sub(r"\btrue\b", "True", normalized)
        py_text = re.sub(r"\bfalse\b", "False", py_text)
        py_text = re.sub(r"\bnull\b", "None", py_text)
        parsed = ast.literal_eval(py_text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


_SAFE_AST_BINOPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
}


def _safe_eval_arithmetic(expr: str, env: dict[str, Any]) -> tuple[bool, Any]:
    """Evaluate simple safe AST arithmetic expressions and variable lookups."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return (False, None)

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)):
            return node.value
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -_eval(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_AST_BINOPS:
            left = _eval(node.left)
            right = _eval(node.right)
            return _SAFE_AST_BINOPS[type(node.op)](left, right)
        raise ValueError(f"Unsupported AST node: {type(node).__name__}")

    try:
        return (True, _eval(tree))
    except Exception:
        return (False, None)


def _split_url_and_option(url_template: str) -> tuple[str, str]:
    """Split `<url_template>,<option_json>` while ignoring commas inside `<...>` or `{{...}}`."""
    s = (url_template or "").strip()
    if not s:
        return ("", "")
    depth_angle = 0
    depth_brace = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if s.startswith("{{", i):
            depth_brace += 1
            i += 2
            continue
        if s.startswith("}}", i) and depth_brace > 0:
            depth_brace -= 1
            i += 2
            continue
        if ch == "<" and depth_brace == 0:
            depth_angle += 1
        elif ch == ">" and depth_brace == 0 and depth_angle > 0:
            depth_angle -= 1
        elif ch == "," and depth_angle == 0 and depth_brace == 0:
            rest = s[i + 1 :].strip()
            if rest.startswith("{"):
                return (s[:i].strip(), rest)
        i += 1
    return (s, "")


@dataclass
class AnalyzeUrl:
    """Legado URL template parser supporting options, branches, interpolation, and charset encoding."""

    raw_url: str
    base_url: str = ""
    key: str = ""
    page: int = 1
    variables: dict[str, Any] = field(default_factory=dict)
    js_eval: Callable[[str], Any] | None = None

    url: str = field(init=False)
    method: str = field(init=False, default="GET")
    headers: dict[str, str] = field(init=False, default_factory=dict)
    body: str | None = field(init=False, default=None)
    body_bytes: bytes | None = field(init=False, default=None)
    charset: str | None = field(init=False, default=None)
    use_webview: bool = field(init=False, default=False)
    web_js: str = field(init=False, default="")
    source_regex: str = field(init=False, default="")
    url_js: str = field(init=False, default="")
    options: dict[str, Any] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        url_part, opt_part = _split_url_and_option(self.raw_url)
        opts = _parse_relaxed_json_option(opt_part) if opt_part else {}
        self.options = opts

        self.method = str(opts.get("method", "GET")).upper() or "GET"
        raw_headers = opts.get("headers") or {}
        if isinstance(raw_headers, str):
            raw_headers = _parse_relaxed_json_option(raw_headers)
        if isinstance(raw_headers, dict):
            self.headers = {str(k): str(v) for k, v in raw_headers.items()}
        else:
            self.headers = {}

        charset = opts.get("charset")
        self.charset = str(charset).strip() if charset else None
        self.use_webview = bool(opts.get("webView") or opts.get("webview") or False)
        self.web_js = str(opts.get("webJs") or "")
        self.source_regex = str(opts.get("sourceRegex") or "")
        self.url_js = str(opts.get("js") or "").strip()

        # Resolve page branches: <first,second>
        def _pick_branch(match: re.Match[str]) -> str:
            first, second = match.group(1), match.group(2)
            return first if self.page <= 1 else second

        resolved_url = _BRANCH_RE.sub(_pick_branch, url_part)
        enc = _normalize_charset(self.charset) or "utf-8"

        env = dict(self.variables)
        env["page"] = self.page
        env["key"] = self.key

        def _eval_builtin_url_expr(expr: str) -> tuple[bool, str]:
            # Built-in fast path for the most common Legado {{...}} URL expressions (zero JS dep!)
            m_enc = re.match(
                r"^(?:java\.encodeURI|encodeURIComponent|encodeURI)\(\s*key\s*(?:,\s*['\"]([^'\"]+)['\"])?\s*\)$",
                expr,
            )
            if m_enc:
                target_enc = _normalize_charset(m_enc.group(1)) or enc
                return (True, urllib.parse.quote(self.key, encoding=target_enc, errors="ignore", safe=""))
            m_put = re.match(r"^java\.put\(\s*['\"]([^'\"]+)['\"]\s*,\s*key\s*\)$", expr)
            if m_put:
                self.variables[m_put.group(1)] = self.key
                return (True, urllib.parse.quote(self.key, encoding=enc, errors="ignore", safe=""))
            m_get = re.match(r"^java\.get\(\s*['\"]([^'\"]+)['\"]\s*\)$", expr)
            if m_get:
                return (True, str(self.variables.get(m_get.group(1), "")))
            return (False, "")

        def _interpolate(text: str, *, quote_key: bool) -> str:
            def _sub(match: re.Match[str]) -> str:
                expr = match.group(1).strip()
                if expr == "key":
                    return urllib.parse.quote(self.key, encoding=enc, errors="ignore", safe="") if quote_key else self.key
                ok, val = _safe_eval_arithmetic(expr, env)
                if ok:
                    return str(val)
                ok_b, val_b = _eval_builtin_url_expr(expr)
                if ok_b:
                    return val_b
                if self.js_eval is not None:
                    try:
                        return str(self.js_eval(expr))
                    except Exception:
                        return ""
                return ""

            return _TEMPLATE_EXPR_RE.sub(_sub, text)

        final_url = _interpolate(resolved_url, quote_key=True)
        if self.base_url and not urllib.parse.urlsplit(final_url).scheme:
            final_url = urllib.parse.urljoin(self.base_url, final_url)
        self.url = final_url

        raw_body = opts.get("body")
        if raw_body is not None:
            body_str = json.dumps(raw_body, ensure_ascii=False) if isinstance(raw_body, (dict, list)) else str(raw_body)
            content_type = ""
            for hk, hv in self.headers.items():
                if hk.lower() == "content-type":
                    content_type = hv.lower()
                    break
            stripped = body_str.lstrip()
            is_json = "application/json" in content_type or stripped.startswith("{") or stripped.startswith("[")
            if is_json:
                self.body = _interpolate(body_str, quote_key=False)
                self.body_bytes = self.body.encode(enc, errors="replace")
                if not content_type:
                    self.headers["Content-Type"] = f"application/json; charset={enc}"
            else:
                self.body = _interpolate(body_str, quote_key=True)
                self.body_bytes = self.body.encode(enc, errors="replace")
                if not content_type:
                    self.headers["Content-Type"] = f"application/x-www-form-urlencoded; charset={enc}"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler enforcing max hops, SSRF re-validation, and Set-Cookie capture."""

    def __init__(
        self,
        *,
        cookie_jar: SourceCookieJar,
        source_url: str,
        allow_fake_ip: bool = False,
        max_redirects: int = _MAX_REDIRECTS,
        persist_cookies: bool = True,
        cancel_event: threading.Event | None = None,
    ) -> None:
        super().__init__()
        self._cookie_jar = cookie_jar
        self._source_url = source_url
        self._allow_fake_ip = allow_fake_ip
        self._max_redirects = max_redirects
        self._persist_cookies = persist_cookies
        self._cancel_event = cancel_event
        self._redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise NetworkFetchError("Request cancelled")
        self._redirect_count += 1
        if self._redirect_count > self._max_redirects:
            raise NetworkFetchError(f"Exceeded maximum redirects ({self._max_redirects})")
        self._cookie_jar.set_cookies_from_headers(
            req.full_url,
            headers,
            source_url=self._source_url,
            persist=self._persist_cookies,
        )
        validated = validate_public_url(newurl, allow_fake_ip=self._allow_fake_ip)
        new_req = super().redirect_request(req, fp, code, msg, headers, validated)
        if new_req is not None:
            cookie_hdr = self._cookie_jar.get_cookie_header(validated, source_url=self._source_url)
            if cookie_hdr:
                new_req.add_header("Cookie", cookie_hdr)
        return new_req


@dataclass
class FetchResult:
    url: str
    status: int
    headers: dict[str, str]
    raw_bytes: bytes
    text: str
    encoding: str
    from_webview: bool = False
    cookies: dict[str, str] = field(default_factory=dict)


def _extract_response_cookies(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    raw_list: list[str] = []
    if headers is None:
        return out
    if hasattr(headers, "get_all"):
        raw_list = list(headers.get_all("Set-Cookie") or [])
    elif isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == "set-cookie":
                if isinstance(v, (list, tuple)):
                    raw_list.extend(str(item) for item in v)
                else:
                    raw_list.append(str(v))
    for sc in raw_list:
        first = str(sc or "").split(";", 1)[0].strip()
        if "=" in first:
            ck, cv = first.split("=", 1)
            ck = ck.strip()
            if ck:
                out[ck] = cv.strip()
    return out


def _read_bounded_stream(
    resp: Any,
    *,
    content_encoding: str,
    max_bytes: int,
    max_decompressed_bytes: int,
) -> bytes:
    enc = (content_encoding or "").lower().strip()
    decompressor = None
    if "gzip" in enc:
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif "deflate" in enc:
        decompressor = zlib.decompressobj()

    compressed_total = 0
    output_total = 0
    chunks: list[bytes] = []

    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        compressed_total += len(chunk)
        if compressed_total > max_bytes:
            raise NetworkFetchError(f"Response exceeded max_bytes limit ({max_bytes})")
        if decompressor is not None:
            out = decompressor.decompress(chunk, max_decompressed_bytes - output_total + 1)
            output_total += len(out)
            if output_total > max_decompressed_bytes:
                raise NetworkFetchError(
                    f"Decompressed response exceeded max_decompressed_bytes ({max_decompressed_bytes})"
                )
            chunks.append(out)
        else:
            output_total += len(chunk)
            if output_total > max_decompressed_bytes:
                raise NetworkFetchError(
                    f"Response exceeded max_decompressed_bytes ({max_decompressed_bytes})"
                )
            chunks.append(chunk)

    if decompressor is not None:
        tail = decompressor.flush()
        output_total += len(tail)
        if output_total > max_decompressed_bytes:
            raise NetworkFetchError(
                f"Decompressed response exceeded max_decompressed_bytes ({max_decompressed_bytes})"
            )
        chunks.append(tail)

    return b"".join(chunks)


def _normalize_charset(name: str | None) -> str | None:
    if not name:
        return None
    cleaned = name.strip().strip("\"'").lower()
    if cleaned in {"gb2312", "gbk"}:
        return "gb18030"
    try:
        codecs.lookup(cleaned)
        return cleaned
    except LookupError:
        return None


def _decode_bytes(raw: bytes, headers: dict[str, str], hint_charset: str | None = None) -> tuple[str, str]:
    candidates: list[str] = []
    norm_hint = _normalize_charset(hint_charset)
    if norm_hint:
        candidates.append(norm_hint)

    content_type = ""
    for k, v in headers.items():
        if k.lower() == "content-type":
            content_type = v
            break
    if content_type:
        m = _CONTENT_TYPE_CHARSET_RE.search(content_type)
        if m:
            norm_ct = _normalize_charset(m.group(1))
            if norm_ct and norm_ct not in candidates:
                candidates.append(norm_ct)

    m_meta = _CHARSET_META_RE.search(raw[:4096])
    if m_meta:
        norm_meta = _normalize_charset(m_meta.group(1).decode("ascii", errors="ignore"))
        if norm_meta and norm_meta not in candidates:
            candidates.append(norm_meta)

    for enc in candidates:
        try:
            return (raw.decode(enc), enc)
        except UnicodeDecodeError:
            continue

    for fallback in ("utf-8", "gb18030"):
        try:
            return (raw.decode(fallback), fallback)
        except UnicodeDecodeError:
            continue

    return (raw.decode("utf-8", errors="replace"), "utf-8")


def _decompress_error_body_bounded(
    data: bytes,
    *,
    content_encoding: str,
    max_decompressed_bytes: int,
) -> bytes:
    """Safely decompress 403/503/HTTP error response bodies with a strict output cap."""
    if not data:
        return b""
    enc_low = (content_encoding or "").lower()
    if "gzip" in enc_low or data[:2] == b"\x1f\x8b":
        wbits = 16 + zlib.MAX_WBITS
    elif "deflate" in enc_low:
        wbits = zlib.MAX_WBITS
    else:
        return data
    limit = max(1, int(max_decompressed_bytes))
    try:
        dobj = zlib.decompressobj(wbits)
        out = dobj.decompress(data, limit + 1)
        if len(out) > limit or bool(dobj.unconsumed_tail):
            raise NetworkFetchError(
                f"HTTP error response decompressed size exceeded limit ({limit})"
            )
        tail = dobj.flush()
        if len(out) + len(tail) > limit:
            raise NetworkFetchError(
                f"HTTP error response decompressed size exceeded limit ({limit})"
            )
        return out + tail
    except NetworkFetchError:
        raise
    except zlib.error:
        return data


def fetch_url(
    analyzed: AnalyzeUrl | str,
    *,
    source_url: str = "",
    db: ReaderDB | None = None,
    timeout: float = 15.0,
    max_bytes: int = 5 * 1024 * 1024,
    max_decompressed_bytes: int = 10 * 1024 * 1024,
    webview_bridge: Any = None,
    concurrent_rate: str | None = None,
    allow_fake_ip: bool = True,
    is_search: bool = False,
    cookie_jar: SourceCookieJar | None = None,
    cancel_event: threading.Event | None = None,
    skip_challenge_webview: bool = False,
) -> FetchResult:
    """Safely fetch a URL with SSRF validation, isolated CookieJar, rate limiting, and decoding."""
    if cancel_event is not None and cancel_event.is_set():
        raise NetworkFetchError("Request cancelled")
    req_obj = analyzed if isinstance(analyzed, AnalyzeUrl) else AnalyzeUrl(analyzed)
    target_url = validate_public_url(req_obj.url, allow_fake_ip=allow_fake_ip)
    jar = cookie_jar if cookie_jar is not None else SourceCookieJar(db=db, source_url=source_url)
    persist_cookies = not is_search

    if not is_search:
        _RATE_LIMITER.acquire(source_url, concurrent_rate)
    elif concurrent_rate:
        # Avoid blocking bulk search threads for long rate-limit sleeps
        max_calls, win_sec = _RATE_LIMITER.parse_rate(concurrent_rate)
        if max_calls > 0 and 0.0 < win_sec <= 1.5:
            _RATE_LIMITER.acquire(source_url, concurrent_rate)

    if cancel_event is not None and cancel_event.is_set():
        raise NetworkFetchError("Request cancelled")

    if req_obj.use_webview and webview_bridge is not None:
        try:
            wv_timeout = min(timeout, 6.0) if is_search else min(timeout, 30.0)
            wv_res = webview_bridge.fetch(
                target_url,
                headers=req_obj.headers,
                web_js=req_obj.web_js,
                source_regex=req_obj.source_regex,
                timeout_sec=wv_timeout,
                cookie_jar=jar if persist_cookies else None,
                source_url=source_url,
                allow_fake_ip=allow_fake_ip,
            )
            if wv_res and getattr(wv_res, "html", ""):
                raw_html = wv_res.html.encode("utf-8", errors="replace")
                return FetchResult(
                    url=wv_res.url or target_url,
                    status=200,
                    headers={"Content-Type": "text/html; charset=utf-8"},
                    raw_bytes=raw_html,
                    text=wv_res.html,
                    encoding="utf-8",
                    from_webview=True,
                )
        except SSRFError:
            raise
        except Exception:
            # Graceful fallback to normal HTTP fetch when headless WebView is unavailable or fails
            pass

    parsed_target = urllib.parse.urlsplit(target_url)
    default_referer = f"{parsed_target.scheme}://{parsed_target.netloc}/" if parsed_target.netloc else ""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    }
    if default_referer:
        headers["Referer"] = default_referer
    headers.update(req_obj.headers)
    cookie_hdr = jar.get_cookie_header(target_url, source_url=source_url)
    if cookie_hdr and "Cookie" not in headers and "cookie" not in headers:
        headers["Cookie"] = cookie_hdr

    redirect_handler = _SafeRedirectHandler(
        cookie_jar=jar,
        source_url=source_url,
        allow_fake_ip=allow_fake_ip,
        persist_cookies=persist_cookies,
        cancel_event=cancel_event,
    )

    def _is_retryable_exc(exc: Exception) -> bool:
        if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError, BrokenPipeError, http.client.RemoteDisconnected)):
            return True
        if isinstance(exc, urllib.error.URLError):
            reason = getattr(exc, "reason", None)
            if isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError, ssl.SSLError, http.client.RemoteDisconnected)):
                return True
            msg = str(reason or exc).lower()
            return any(k in msg for k in ("timed out", "reset by peer", "remote end closed", "eof occurred", "certificate verify failed", "ssl"))
        if isinstance(exc, ssl.SSLError):
            return True
        return False

    def _is_ssl_cert_error(exc: Exception) -> bool:
        if isinstance(exc, ssl.SSLCertVerificationError):
            return True
        if isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None), ssl.SSLError):
            return True
        return "certificate verify failed" in str(exc).lower()

    def _looks_like_challenge(status_code: int, body_text: str) -> bool:
        if status_code not in (403, 503):
            return False
        low = (body_text or "")[:4096].lower()
        return any(sig in low for sig in ("cloudflare", "cf-browser-verification", "just a moment", "ddos-guard", "verify you are human", "__cf_chl"))

    # Separate concurrency lanes so bulk multi-source search NEVER starves interactive book opening / reading!
    sem = _get_search_semaphore() if is_search else _GLOBAL_SEMAPHORE
    deadline = time.monotonic() + (max(1.5, float(timeout)) if is_search else max(4.0, float(timeout) * 2.5))
    sem_wait = max(0.5, min(float(timeout), deadline - time.monotonic()))
    acquired = sem.acquire(timeout=sem_wait)
    if not acquired:
        raise NetworkFetchError(f"Concurrency semaphore timed out fetching '{target_url}'")
    max_attempts = 0 if is_search else (2 if req_obj.method == "GET" else 1)
    host_key = (parsed_target.hostname or "").lower()
    with _RELAXED_SSL_LOCK:
        relaxed_ssl = host_key in _RELAXED_SSL_HOSTS
    ssl_fallback_used = False
    try:
        last_exc: Exception | None = None
        attempt = 0
        while attempt <= max_attempts:
            if cancel_event is not None and cancel_event.is_set():
                raise NetworkFetchError("Request cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0.15:
                raise NetworkFetchError(f"Request timed out fetching '{target_url}'")
            req_timeout = min(float(timeout), max(0.8, remaining))
            request = urllib.request.Request(
                target_url,
                data=req_obj.body_bytes if req_obj.method != "GET" else None,
                headers=headers,
                method=req_obj.method,
            )
            if relaxed_ssl:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                opener = urllib.request.build_opener(redirect_handler, urllib.request.HTTPSHandler(context=ctx))
            else:
                opener = urllib.request.build_opener(redirect_handler)
            try:
                with opener.open(request, timeout=req_timeout) as resp:
                    final_url = resp.geturl() or target_url
                    status = getattr(resp, "status", resp.getcode())
                    resp_headers = dict(resp.headers.items())
                    resp_cookies = _extract_response_cookies(resp.headers)
                    jar.set_cookies_from_headers(
                        final_url,
                        resp.headers,
                        source_url=source_url,
                        persist=persist_cookies,
                    )
                    raw_bytes = _read_bounded_stream(
                        resp,
                        content_encoding=resp.headers.get("Content-Encoding", ""),
                        max_bytes=max_bytes,
                        max_decompressed_bytes=max_decompressed_bytes,
                    )
                text, encoding = _decode_bytes(raw_bytes, resp_headers, req_obj.charset)
                return FetchResult(
                    url=final_url,
                    status=int(status),
                    headers=resp_headers,
                    raw_bytes=raw_bytes,
                    text=text,
                    encoding=encoding,
                    cookies=resp_cookies,
                )
            except SSRFError:
                raise
            except urllib.error.HTTPError as exc:
                code = int(exc.code)
                if code in (429, 502, 503, 504) and attempt < max_attempts:
                    attempt += 1
                    time.sleep(0.25 * attempt)
                    continue
                final_url = exc.geturl() or target_url
                resp_headers = dict(exc.headers.items()) if exc.headers else {}
                resp_cookies = _extract_response_cookies(exc.headers) if exc.headers else {}
                if exc.headers:
                    jar.set_cookies_from_headers(
                        final_url,
                        exc.headers,
                        source_url=source_url,
                        persist=persist_cookies,
                    )
                raw_bytes = exc.read(min(max_bytes, 256 * 1024)) if hasattr(exc, "read") else b""
                enc_hdr = (resp_headers.get("Content-Encoding") or resp_headers.get("content-encoding") or "").lower()
                if raw_bytes:
                    raw_bytes = _decompress_error_body_bounded(
                        raw_bytes,
                        content_encoding=enc_hdr,
                        max_decompressed_bytes=min(max_decompressed_bytes, 2 * 1024 * 1024),
                    )
                text, encoding = _decode_bytes(raw_bytes, resp_headers, req_obj.charset)
                if (
                    webview_bridge is not None
                    and not is_search
                    and not skip_challenge_webview
                    and _looks_like_challenge(code, text)
                ):
                    try:
                        wv_res = webview_bridge.fetch(
                            final_url,
                            headers=req_obj.headers,
                            web_js=req_obj.web_js,
                            source_regex=req_obj.source_regex,
                            timeout_sec=min(timeout, 20.0),
                            cookie_jar=jar if persist_cookies else None,
                            source_url=source_url,
                            allow_fake_ip=allow_fake_ip,
                        )
                        if wv_res and getattr(wv_res, "html", ""):
                            raw_html = wv_res.html.encode("utf-8", errors="replace")
                            return FetchResult(
                                url=wv_res.url or final_url,
                                status=200,
                                headers={"Content-Type": "text/html; charset=utf-8"},
                                raw_bytes=raw_html,
                                text=wv_res.html,
                                encoding="utf-8",
                                from_webview=True,
                            )
                    except Exception:
                        pass
                return FetchResult(
                    url=final_url,
                    status=code,
                    headers=resp_headers,
                    raw_bytes=raw_bytes,
                    text=text,
                    encoding=encoding,
                    cookies=resp_cookies,
                )
            except Exception as exc:
                last_exc = exc
                if _is_ssl_cert_error(exc) and not relaxed_ssl and not ssl_fallback_used:
                    relaxed_ssl = True
                    ssl_fallback_used = True
                    if host_key:
                        with _RELAXED_SSL_LOCK:
                            if len(_RELAXED_SSL_HOSTS) > 2048:
                                _RELAXED_SSL_HOSTS.clear()
                            _RELAXED_SSL_HOSTS.add(host_key)
                    continue
                if attempt < max_attempts and _is_retryable_exc(exc):
                    attempt += 1
                    time.sleep(0.25 * attempt)
                    continue
                raise NetworkFetchError(f"Failed to fetch '{target_url}': {exc}") from exc
        raise NetworkFetchError(f"Failed to fetch '{target_url}': {last_exc}") from last_exc
    finally:
        sem.release()


def fetch_image_proxy(
    image_url: str,
    *,
    referer: str = "",
    source_url: str = "",
    db: ReaderDB | None = None,
    max_bytes: int = 8 * 1024 * 1024,
    timeout: float = 15.0,
    allow_fake_ip: bool = True,
) -> tuple[bytes, str]:
    """Fetch an image safely with SSRF validation, Referer passthrough, and Content-Type checks."""
    target_url = validate_public_url(image_url, allow_fake_ip=allow_fake_ip)
    jar = SourceCookieJar(db=db, source_url=source_url)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    cookie_hdr = jar.get_cookie_header(target_url, source_url=source_url)
    if cookie_hdr:
        headers["Cookie"] = cookie_hdr

    request = urllib.request.Request(target_url, headers=headers, method="GET")
    redirect_handler = _SafeRedirectHandler(
        cookie_jar=jar,
        source_url=source_url,
        allow_fake_ip=allow_fake_ip,
    )
    opener = urllib.request.build_opener(redirect_handler)

    acquired = _IMAGE_SEMAPHORE.acquire(timeout=max(1.0, float(timeout)))
    if not acquired:
        raise NetworkFetchError(f"Image concurrency semaphore timed out fetching '{target_url}'")
    try:
        try:
            with opener.open(request, timeout=timeout) as resp:
                content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if content_type and not content_type.startswith("image/"):
                    raise NetworkFetchError(f"Unexpected image Content-Type: {content_type}")
                raw_bytes = _read_bounded_stream(
                    resp,
                    content_encoding=resp.headers.get("Content-Encoding", ""),
                    max_bytes=max_bytes,
                    max_decompressed_bytes=max_bytes,
                )
                return (raw_bytes, content_type or "application/octet-stream")
        except (SSRFError, NetworkFetchError):
            raise
        except Exception as exc:
            raise NetworkFetchError(f"Failed to fetch image '{target_url}': {exc}") from exc
    finally:
        _IMAGE_SEMAPHORE.release()
