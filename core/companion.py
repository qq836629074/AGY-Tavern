"""Opt-in LAN / Tailscale Mobile Companion server & PIN auth manager (pure Python stdlib)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable


MIN_PIN_LENGTH = 4
MAX_PIN_LENGTH = 12
LAN_COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 days persistent cookie


def make_lan_auth_cookie(token: str, *, clear: bool = False) -> str:
    """Build a persistent (or clearing) Set-Cookie header value for LAN companion auth."""
    if clear or not token:
        return "agy_lan_token=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
    return f"agy_lan_token={token}; Path=/; Max-Age={LAN_COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax"


class _CompanionHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer hardened against Windows port-hijack via SO_EXCLUSIVEADDRUSE."""

    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")  # Tailscale / WireGuard CGNAT range
_TUN_BENCH_NET = ipaddress.ip_network("198.18.0.0/15")  # RFC 2544 / Clash & Mihomo TUN fake-IP range


def is_allowed_companion_host(hostname: str) -> bool:
    """Allow loopback, RFC1918 private LAN IPv4/IPv6, and Tailscale CGNAT (100.64.0.0/10)."""
    h = str(hostname or "").strip().lower()
    if h in {"127.0.0.1", "localhost", "::1"}:
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in _TUN_BENCH_NET:
        return False
    if ip.is_private:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return False


def detect_lan_ipv4_candidates() -> list[dict[str, str]]:
    """Discover reachable private LAN and Tailscale IPv4 addresses without outbound traffic."""
    seen: list[str] = []
    primary = ""

    # 1) Primary outbound route probe (UDP connect never sends packets)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127.") and is_allowed_companion_host(ip):
            primary = ip
            seen.append(ip)
    except Exception:
        pass
    finally:
        sock.close()

    # 2) Enumerate local host interfaces (LAN Wi-Fi / Ethernet / Tailscale 100.x)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0] or "").strip()
            if not ip or ip.startswith("127.") or ip.startswith("169.254."):
                continue
            if is_allowed_companion_host(ip) and ip not in seen:
                seen.append(ip)
    except Exception:
        pass

    # Sort so real physical LAN (192.168.x / 10.x) always comes before virtual adapters & Tailscale
    def _rank(ip_str: str) -> tuple[int, int]:
        if ip_str.startswith("192.168."):
            return (0, 0 if ip_str == primary else 1)
        if ip_str.startswith("10."):
            return (1, 0 if ip_str == primary else 1)
        try:
            obj = ipaddress.ip_address(ip_str)
            if isinstance(obj, ipaddress.IPv4Address) and obj in _CGNAT_NET:
                return (2, 0)
        except ValueError:
            pass
        return (3, 0 if ip_str == primary else 1)

    seen.sort(key=_rank)
    best_ip = seen[0] if seen else ""

    results: list[dict[str, str]] = []
    for ip in seen:
        kind = "lan"
        label = "局域网 Wi-Fi"
        try:
            ip_obj = ipaddress.ip_address(ip)
            if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
                kind = "tailscale"
                label = "Tailscale / 异地内网"
            elif ip == best_ip:
                label = "推荐局域网 Wi-Fi"
            elif ip.startswith("172.") or ip.startswith("10."):
                label = "私有网段 / 虚拟网卡"
        except ValueError:
            pass
        results.append({"ip": ip, "kind": kind, "label": label, "primary": "1" if ip == best_ip else ""})

    if not results:
        results.append({"ip": "127.0.0.1", "kind": "loopback", "label": "仅本机（未检测到局域网 IP）", "primary": "1"})
    return results


class CompanionManager:
    """Thread-safe runtime manager for opt-in LAN phone access (hot toggle without dropping 127.0.0.1)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._enabled: bool = False
        self._bound_by_main: bool = False
        self._main_host: str = "127.0.0.1"
        self._main_port: int = 8765
        self._companion_port: int = 0
        self._pin_code: str = ""
        self._auth_token: str = ""
        self._pair_codes: dict[str, float] = {}  # one-time QR pair codes -> expires_at monotonic
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._handler_cls: Any = None
        self._started_at: float = 0.0
        self._auth_state_path: Path = Path(__file__).resolve().parent.parent / "data" / "companion_auth.json"

    @staticmethod
    def _hash_pin(pin: str) -> str:
        return hashlib.sha256(str(pin or "").encode("utf-8")).hexdigest()

    def _load_or_mint_token(self, pin: str, *, force_rotate: bool = False) -> str:
        """Reuse persisted auth_token when the same PIN is active across restarts; rotate on PIN change or explicit reset."""
        pin_hash = self._hash_pin(pin)
        if not force_rotate:
            try:
                if self._auth_state_path.is_file():
                    saved = json.loads(self._auth_state_path.read_text(encoding="utf-8"))
                    if (
                        isinstance(saved, dict)
                        and isinstance(saved.get("pin_hash"), str)
                        and isinstance(saved.get("auth_token"), str)
                        and len(saved["auth_token"]) >= 32
                        and secrets.compare_digest(saved["pin_hash"], pin_hash)
                    ):
                        return saved["auth_token"]
            except Exception:
                pass
        tok = secrets.token_hex(24)
        self._persist_token(pin_hash, tok)
        return tok

    def _persist_token(self, pin_hash: str, token: str) -> None:
        try:
            self._auth_state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"pin_hash": pin_hash, "auth_token": token, "updated_at": int(time.time())}
            tmp = self._auth_state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._auth_state_path)
        except Exception:
            pass

    def configure_main(
        self,
        *,
        host: str,
        port: int,
        handler_cls: Any,
        lan_mode: bool = False,
        lan_pin: str = "",
    ) -> None:
        with self._lock:
            self._main_host = str(host or "127.0.0.1")
            self._main_port = int(port or 8765)
            self._handler_cls = handler_cls
            if lan_mode or self._main_host == "0.0.0.0":
                pin_val = self._validate_custom_pin(lan_pin) if (lan_pin is not None and str(lan_pin) != "") else self._gen_pin()
                self._enabled = True
                self._bound_by_main = True
                self._companion_port = self._main_port
                self._pin_code = pin_val
                self._auth_token = self._load_or_mint_token(pin_val, force_rotate=False)
                self._started_at = time.time()
            else:
                self._enabled = False
                self._bound_by_main = False
                self._companion_port = 0
                self._pin_code = ""
                self._auth_token = ""
                self._pair_codes.clear()

    @staticmethod
    def _validate_custom_pin(pin: str) -> str:
        cleaned = str(pin or "").strip()
        if len(cleaned) < MIN_PIN_LENGTH:
            raise ValueError(f"自定义 PIN 口令长度至少需要 {MIN_PIN_LENGTH} 位（去除首尾空白后判断）")
        return cleaned[:MAX_PIN_LENGTH]

    @staticmethod
    def _gen_pin() -> str:
        pin = f"{secrets.randbelow(900000) + 100000}"
        if len(pin) < MIN_PIN_LENGTH:
            raise ValueError(f"生成的 PIN 口令长度不足 {MIN_PIN_LENGTH} 位")
        return pin

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def pin_code(self) -> str:
        with self._lock:
            return self._pin_code

    @property
    def auth_token(self) -> str:
        with self._lock:
            return self._auth_token

    def verify_pin(self, pin: str) -> bool:
        with self._lock:
            if not self._enabled or not self._pin_code:
                return False
            return secrets.compare_digest(str(pin or "").strip(), self._pin_code)

    def verify_cookie_token(self, token: str) -> bool:
        with self._lock:
            if not self._enabled or not self._auth_token:
                return False
            return secrets.compare_digest(str(token or "").strip(), self._auth_token)

    def issue_pair_code(self, ttl_seconds: int = 300) -> str:
        """Issue a short-lived QR quick-pair code (valid for 5 minutes, usable multiple times within TTL)."""
        with self._lock:
            if not self._enabled:
                return ""
            now = time.monotonic()
            # Prune expired
            self._pair_codes = {k: v for k, v in self._pair_codes.items() if v > now}
            # Reuse latest valid code if >60s remaining so repeated UI refreshes keep QR stable
            for code, exp in self._pair_codes.items():
                if exp - now > 60:
                    return code
            code = secrets.token_urlsafe(12)
            self._pair_codes[code] = now + max(30, int(ttl_seconds))
            return code

    def verify_pair_code(self, code: str) -> bool:
        with self._lock:
            if not self._enabled or not code:
                return False
            now = time.monotonic()
            self._pair_codes = {k: v for k, v in self._pair_codes.items() if v > now}
            for stored, exp in list(self._pair_codes.items()):
                if secrets.compare_digest(stored, str(code).strip()) and exp > now:
                    return True
            return False

    def enable(self, preferred_port: int | None = None, custom_pin: str = "") -> dict[str, Any]:
        with self._lock:
            has_custom = custom_pin is not None and str(custom_pin) != ""
            validated_pin = self._validate_custom_pin(custom_pin) if has_custom else ""
            if self._enabled:
                if has_custom:
                    pin_changed = not secrets.compare_digest(validated_pin, self._pin_code)
                    self._pin_code = validated_pin
                    if pin_changed:
                        self._auth_token = self._load_or_mint_token(validated_pin, force_rotate=True)
                        self._pair_codes.clear()
                return self.get_status()

            if self._handler_cls is None:
                raise RuntimeError("主服务尚未初始化，无法开启局域网伴侣")

            start_port = int(preferred_port or (self._main_port + 1))
            if start_port == self._main_port and self._main_host == "127.0.0.1":
                start_port = self._main_port + 1

            srv: _CompanionHTTPServer | None = None
            chosen_port = 0
            last_err: Exception | None = None
            for cand in range(start_port, start_port + 30):
                if cand == self._main_port:
                    continue
                try:
                    srv = _CompanionHTTPServer(("0.0.0.0", cand), self._handler_cls)
                    srv.daemon_threads = True
                    chosen_port = cand
                    break
                except OSError as exc:
                    last_err = exc
                    continue

            if srv is None or chosen_port <= 0:
                raise RuntimeError(f"无法监听局域网伴侣端口（{start_port}~{start_port + 29} 均被占用）：{last_err}")

            self._server = srv
            self._companion_port = chosen_port
            self._pin_code = validated_pin if has_custom else self._gen_pin()
            self._auth_token = self._load_or_mint_token(self._pin_code, force_rotate=not has_custom)
            self._pair_codes.clear()
            self._enabled = True
            self._started_at = time.time()

            th = threading.Thread(target=srv.serve_forever, name=f"agy-companion-{chosen_port}", daemon=True)
            th.start()
            self._thread = th
            return self.get_status()

    def disable(self) -> dict[str, Any]:
        srv_to_close: ThreadingHTTPServer | None = None
        with self._lock:
            if self._bound_by_main:
                raise RuntimeError("当前服务以 --lan 命令行启动，无法在网页端单独关闭主监听；请直接重启普通模式。")
            srv_to_close = self._server
            self._server = None
            self._thread = None
            self._enabled = False
            self._companion_port = 0
            self._pin_code = ""
            self._auth_token = ""
            self._pair_codes.clear()
            self._started_at = 0.0

        if srv_to_close is not None:
            try:
                srv_to_close.shutdown()
            except Exception:
                pass
            try:
                srv_to_close.server_close()
            except Exception:
                pass
        return self.get_status()

    def rotate_pin(self, custom_pin: str = "") -> dict[str, Any]:
        with self._lock:
            if not self._enabled:
                raise RuntimeError("请先开启手机伴侣局域网服务")
            has_custom = custom_pin is not None and str(custom_pin) != ""
            self._pin_code = self._validate_custom_pin(custom_pin) if has_custom else self._gen_pin()
            self._auth_token = self._load_or_mint_token(self._pin_code, force_rotate=True)
            self._pair_codes.clear()
            return self.get_status()

    def get_status(self, include_secrets: bool = True) -> dict[str, Any]:
        with self._lock:
            port = self._companion_port if self._enabled else (self._main_port + 1)
            candidates = detect_lan_ipv4_candidates()
            urls: list[dict[str, str]] = []
            pair_code = self.issue_pair_code() if (self._enabled and include_secrets) else ""
            for item in candidates:
                ip = item["ip"]
                base_url = f"http://{ip}:{port}"
                pair_url = f"{base_url}/api/lan/pair?code={pair_code}" if pair_code else base_url
                urls.append({
                    "ip": ip,
                    "kind": item["kind"],
                    "label": item["label"],
                    "primary": item["primary"],
                    "url": base_url,
                    "pair_url": pair_url,
                })
            primary_url = urls[0]["url"] if urls else f"http://127.0.0.1:{port}"
            primary_pair_url = urls[0]["pair_url"] if urls else primary_url
            return {
                "enabled": self._enabled,
                "bound_by_main": self._bound_by_main,
                "main_port": self._main_port,
                "port": self._companion_port if self._enabled else 0,
                "pin": self._pin_code if (self._enabled and include_secrets) else "",
                "primary_url": primary_url,
                "primary_pair_url": primary_pair_url,
                "urls": urls,
                "started_at": self._started_at,
            }


COMPANION = CompanionManager()
