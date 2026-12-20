from __future__ import annotations

import base64
import hashlib
import json
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable

try:
    import quickjs  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    quickjs = None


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


def quickjs_available() -> bool:
    """Return True if the `quickjs` engine package is installed."""
    return quickjs is not None


def detect_js_risks(code: str) -> list[str]:
    """Scan JS code for high-risk patterns (red-light features for source import checks)."""
    text = code or ""
    risks: list[str] = []
    for label, pattern in _RISK_PATTERNS:
        if pattern.search(text):
            risks.append(label)
    return risks


def _is_forbidden_js(code: str) -> str | None:
    text = code or ""
    if re.search(r"\bPackages\s*\.", text):
        return "Forbidden Java reflection: Packages.*"
    if re.search(r"\bJavaImporter\b", text):
        return "Forbidden Java reflection: JavaImporter"
    return None


class LegadoJsRuntime:
    """Sandboxed QuickJS runtime exposing Legado-compatible `java`, `cookie`, `source`, and `book` helpers."""

    def __init__(
        self,
        timeout_ms: int = 500,
        memory_limit_bytes: int = 16 * 1024 * 1024,
        net_fetcher: Callable[[str], str] | None = None,
        cookie_jar: Any = None,
        max_ajax_calls: int = 5,
    ) -> None:
        self.timeout_ms = max(50, int(timeout_ms))
        self.memory_limit_bytes = max(1024 * 1024, int(memory_limit_bytes))
        self.net_fetcher = net_fetcher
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
        rule_eval: Callable[[str, bool], Any] | None = None,
    ) -> Any:
        """Execute *code* inside a sandboxed QuickJS context."""
        violation = _is_forbidden_js(code)
        if violation:
            raise JsSandboxViolation(violation)

        ctx = self._create_context()
        state_vars: dict[str, Any] = dict(variables or {})
        src_data: dict[str, Any] = dict(source_ctx or {})
        book_data: dict[str, Any] = dict(book_ctx or {})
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
            return urllib.parse.quote(str(s), encoding=str(enc or "utf-8"), safe="")

        def _java_time_format(ts: float | int) -> str:
            val = float(ts)
            if val > 1e12:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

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
            "__java_aesDecodeToString": _java_aes_decode_to_string,
            "__java_getString": _java_get_string,
            "__java_ajax": _java_ajax,
            "__java_log": _java_log,
            "__cookie_getCookie": _cookie_get,
            "__cookie_setCookie": _cookie_set,
            "__cookie_removeCookie": _cookie_remove,
            "__source_getKey": _source_get_key,
            "__source_getVariable": _source_get_variable,
            "__source_setVariable": _source_set_variable,
            "__source_getLoginHeader": _source_get_login_header,
            "__book_getVariable": _book_get_variable,
            "__book_putVariable": _book_put_variable,
        }
        for name, fn in bindings.items():
            ctx.add_callable(name, fn)

        bootstrap = f"""
        globalThis.result = {json.dumps(result, ensure_ascii=False)};
        globalThis.baseUrl = {json.dumps(base_url, ensure_ascii=False)};
        globalThis.key = {json.dumps(key, ensure_ascii=False)};
        globalThis.page = {json.dumps(page)};
        globalThis.src = {json.dumps(src, ensure_ascii=False)};
        globalThis.java = {{
          put: __java_put,
          get: __java_get,
          base64Decode: __java_base64Decode,
          base64Encode: __java_base64Encode,
          md5Encode: __java_md5Encode,
          md5Encode16: __java_md5Encode16,
          hexDecodeToString: __java_hexDecodeToString,
          encodeURI: __java_encodeURI,
          timeFormat: __java_timeFormat,
          aesDecodeToString: __java_aesDecodeToString,
          getString: __java_getString,
          ajax: __java_ajax,
          log: __java_log
        }};
        globalThis.cookie = {{
          getCookie: __cookie_getCookie,
          setCookie: __cookie_setCookie,
          removeCookie: __cookie_removeCookie
        }};
        globalThis.source = {{
          getKey: __source_getKey,
          getVariable: __source_getVariable,
          setVariable: __source_setVariable,
          getLoginHeader: __source_getLoginHeader
        }};
        globalThis.book = {{
          name: {json.dumps(book_data.get("name", ""), ensure_ascii=False)},
          author: {json.dumps(book_data.get("author", ""), ensure_ascii=False)},
          bookUrl: {json.dumps(book_data.get("bookUrl", ""), ensure_ascii=False)},
          getVariable: __book_getVariable,
          putVariable: __book_putVariable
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
