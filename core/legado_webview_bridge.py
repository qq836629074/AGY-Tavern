from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from core.legado_net import validate_public_url
from core.win_subproc import hidden_subprocess_kwargs


class WebViewUnavailableError(RuntimeError):
    """Raised when neither an Android WebView bridge nor a local Chromium browser is available."""


@dataclass
class WebViewResult:
    url: str
    html: str
    cookies: dict[str, str] = field(default_factory=dict)
    matched_urls: list[str] = field(default_factory=list)


_ANDROID_HANDLER: Callable[..., dict[str, Any]] | None = None


def register_android_webview_handler(fn: Callable[..., dict[str, Any]] | None) -> None:
    """Register (or clear) the Android host native WebView handler."""
    global _ANDROID_HANDLER
    _ANDROID_HANDLER = fn


def detect_local_browser() -> str | None:
    """Detect local Edge or Chrome executable paths without bundling a browser."""
    candidates = [
        # Windows Edge / Chrome
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        # macOS
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        # Linux
        shutil.which("microsoft-edge"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("msedge"),
        shutil.which("chrome"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _MinimalCDPWebSocket:
    """Pure-stdlib RFC 6455 client sufficient for local Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 5.0) -> None:
        parsed = urllib.parse.urlsplit(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket handshake closed prematurely")
            response += chunk
        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if accept.encode("ascii") not in response:
            raise RuntimeError("Invalid CDP WebSocket handshake response")
        self._next_id = 1
        self._buf = response.split(b"\r\n\r\n", 1)[1]

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise EOFError("CDP WebSocket closed")
            self._buf += chunk
        out = self._buf[:n]
        self._buf = self._buf[n:]
        return out

    def send_json(self, method: str, params: dict[str, Any] | None = None) -> int:
        msg_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": msg_id, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)
        return msg_id

    def recv_json(self, timeout: float = 2.0) -> dict[str, Any] | None:
        self._sock.settimeout(timeout)
        try:
            b1, b2 = self._recv_exact(2)
        except (socket.timeout, TimeoutError):
            return None
        opcode = b1 & 0x0F
        if opcode == 0x8:  # close frame
            return None
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else b""
        data = self._recv_exact(length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 0x9:  # ping -> ignore
            return None
        if opcode != 0x1:
            return None
        return json.loads(data.decode("utf-8", errors="replace"))

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass


class WebViewBridge:
    """Zero-bundle on-demand WebView bridge (Android native handler or local Edge/Chrome CDP)."""

    def __init__(self, browser_path: str | None = None) -> None:
        self._browser_path = browser_path

    def fetch(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        web_js: str = "",
        source_regex: str = "",
        timeout_sec: float = 12.0,
        cookie_jar: Any = None,
        source_url: str = "",
        allow_fake_ip: bool = True,
    ) -> WebViewResult:
        target_url = validate_public_url(url, allow_fake_ip=allow_fake_ip)
        deadline = time.monotonic() + max(1.0, float(timeout_sec))

        if _ANDROID_HANDLER is not None:
            raw = _ANDROID_HANDLER(target_url, headers or {}, web_js, source_regex, timeout_sec)
            result = WebViewResult(
                url=str(raw.get("url") or target_url),
                html=str(raw.get("html") or ""),
                cookies={str(k): str(v) for k, v in (raw.get("cookies") or {}).items()},
                matched_urls=[str(u) for u in (raw.get("matched_urls") or [])],
            )
            self._write_cookies(cookie_jar, result.url, result.cookies, source_url)
            return result

        browser = self._browser_path or detect_local_browser()
        if not browser:
            raise WebViewUnavailableError(
                "No Android WebView handler registered and no local Edge/Chrome executable detected."
            )

        return self._fetch_via_cdp(
            browser=browser,
            target_url=target_url,
            headers=headers or {},
            web_js=web_js,
            source_regex=source_regex,
            deadline=deadline,
            cookie_jar=cookie_jar,
            source_url=source_url,
        )

    @staticmethod
    def _write_cookies(cookie_jar: Any, url: str, cookies: dict[str, str], source_url: str) -> None:
        if cookie_jar is None or not cookies:
            return
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        cookie_jar.set_cookie_string(url, cookie_str, source_url=source_url or None)

    def _fetch_via_cdp(
        self,
        *,
        browser: str,
        target_url: str,
        headers: dict[str, str],
        web_js: str,
        source_regex: str,
        deadline: float,
        cookie_jar: Any,
        source_url: str,
    ) -> WebViewResult:
        port = _find_free_port()
        tmp_dir = tempfile.mkdtemp(prefix="agytavern_cdp_")
        proc: subprocess.Popen[bytes] | None = None
        ws: _MinimalCDPWebSocket | None = None
        matched_urls: list[str] = []
        pattern = re.compile(source_regex) if source_regex else None

        try:
            cmd = [
                browser,
                "--headless=new",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={tmp_dir}",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **hidden_subprocess_kwargs(),
            )

            ws_url = ""
            while time.monotonic() < deadline:
                try:
                    new_tab_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/json/new",
                        method="PUT",
                    )
                    with urllib.request.urlopen(new_tab_req, timeout=1.0) as resp:
                        info = json.loads(resp.read().decode("utf-8"))
                        ws_url = str(info.get("webSocketDebuggerUrl") or "")
                        if ws_url:
                            break
                except urllib.error.HTTPError as exc:
                    if exc.code == 405:
                        try:
                            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/new", timeout=1.0) as resp:
                                info = json.loads(resp.read().decode("utf-8"))
                                ws_url = str(info.get("webSocketDebuggerUrl") or "")
                                if ws_url:
                                    break
                        except Exception:
                            pass
                    time.sleep(0.15)
                except Exception:
                    time.sleep(0.15)
            if not ws_url:
                raise WebViewUnavailableError("Failed to connect to local browser CDP endpoint.")

            ws = _MinimalCDPWebSocket(ws_url, timeout=max(0.5, deadline - time.monotonic()))
            ws.send_json("Network.enable")
            ws.send_json("Page.enable")
            if headers:
                ws.send_json("Network.setExtraHTTPHeaders", {"headers": headers})
            ws.send_json("Page.navigate", {"url": target_url})

            while time.monotonic() < deadline:
                msg = ws.recv_json(timeout=min(0.5, max(0.1, deadline - time.monotonic())))
                if not msg:
                    continue
                method = msg.get("method")
                if method == "Network.requestWillBeSent" and pattern is not None:
                    req_url = str((msg.get("params") or {}).get("request", {}).get("url") or "")
                    if req_url and pattern.search(req_url):
                        matched_urls.append(req_url)
                elif method == "Page.loadEventFired":
                    break

            def _wait_result(cmd_id: int) -> dict[str, Any]:
                while time.monotonic() < deadline:
                    msg = ws.recv_json(timeout=min(0.5, max(0.1, deadline - time.monotonic())))
                    if msg and msg.get("id") == cmd_id:
                        return msg.get("result") or {}
                return {}

            if web_js:
                eval_id = ws.send_json(
                    "Runtime.evaluate",
                    {"expression": web_js, "awaitPromise": True, "returnByValue": True},
                )
                _wait_result(eval_id)

            html_id = ws.send_json(
                "Runtime.evaluate",
                {"expression": "document.documentElement.outerHTML", "returnByValue": True},
            )
            html_res = _wait_result(html_id)
            html_text = str(((html_res.get("result") or {}).get("value")) or "")

            cookie_id = ws.send_json("Network.getCookies")
            cookie_res = _wait_result(cookie_id)
            cookies: dict[str, str] = {}
            for item in cookie_res.get("cookies") or []:
                if isinstance(item, dict) and item.get("name"):
                    cookies[str(item["name"])] = str(item.get("value") or "")

            self._write_cookies(cookie_jar, target_url, cookies, source_url)
            return WebViewResult(url=target_url, html=html_text, cookies=cookies, matched_urls=matched_urls)
        finally:
            if ws is not None:
                ws.close()
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            shutil.rmtree(tmp_dir, ignore_errors=True)
