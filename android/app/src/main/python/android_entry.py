"""Chaquopy Android Entrypoint for AGY-Tavern.

`web_ui.py`, `tavern.py`, and `core/` are bundled directly under Chaquopy's
`src/main/python/` so they import natively without filesystem path assumptions.
`web/` and default `data/` are extracted by `TavernService.kt` from Android
APK assets into `writable_root_str` (`filesDir/agy_tavern_home`).
"""

from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path
from typing import Any

_SERVER_LOCK = threading.Lock()
_SERVER = None
_ACTIVE_PORT: int = 0


def register_android_bridges(bridge_obj: Any) -> bool:
    """Wire Android native offscreen WebView + V8 JS evaluator into Legado engine."""
    if bridge_obj is None:
        return False
    ok = False
    try:
        from core.legado_webview_bridge import register_android_webview_handler

        def _webview_fetch(
            url: str,
            headers: dict[str, str],
            web_js: str,
            source_regex: str,
            timeout_sec: float,
        ) -> dict[str, Any]:
            raw_json = str(
                bridge_obj.fetchPageJson(
                    str(url or ""),
                    json.dumps(headers or {}, ensure_ascii=False),
                    str(web_js or ""),
                    str(source_regex or ""),
                    float(timeout_sec or 12.0),
                )
            )
            data = json.loads(raw_json) if raw_json else {}
            return data if isinstance(data, dict) else {}

        register_android_webview_handler(_webview_fetch)
        ok = True
    except Exception:
        pass

    try:
        from core.legado_js_runtime import register_android_js_handler

        def _eval_js(
            wrapped_expr: str,
            timeout_sec: float = 4.0,
            bridge_port: int = 0,
            bridge_token: str = "",
        ) -> dict[str, Any]:
            if bridge_port:
                raw_json = str(
                    bridge_obj.evalJsWithBridgeJson(
                        str(wrapped_expr or ""),
                        int(bridge_port),
                        str(bridge_token or ""),
                        float(timeout_sec or 8.0),
                    )
                )
            else:
                raw_json = str(bridge_obj.evalJsJson(str(wrapped_expr or ""), float(timeout_sec or 4.0)))
            data = json.loads(raw_json) if raw_json else {}
            return data if isinstance(data, dict) else {}

        register_android_js_handler(_eval_js)
        ok = True
    except Exception:
        pass

    try:
        from core.updater import register_android_builtins_restorer

        def _restore_builtins(root_path: Path) -> list[str]:
            raw_json = str(bridge_obj.restoreDefaultBuiltins(str(root_path)))
            data = json.loads(raw_json) if raw_json else []
            return [str(x) for x in data if x] if isinstance(data, list) else []

        register_android_builtins_restorer(_restore_builtins)
        ok = True
    except Exception:
        pass
    return ok


def register_android_generation_service(service_obj: Any) -> bool:
    """Wire TavernService generation keep-alive WakeLock + dynamic notification into web_ui."""
    if service_obj is None:
        return False
    try:
        import web_ui

        def _on_gen_state(active: bool, count: int) -> None:
            try:
                service_obj.setGenerationActive(bool(active), int(count))
            except Exception:
                pass

        web_ui.register_android_generation_hook(_on_gen_state)
        return True
    except Exception:
        return False


def sync_android_proxy(http_proxy: str = "", https_proxy: str = "") -> None:
    """Sync Android system Wi-Fi/VPN HTTP proxy settings into Python urllib env."""
    hp = str(http_proxy or "").strip()
    sp = str(https_proxy or "").strip() or hp
    if hp:
        os.environ["http_proxy"] = hp
        os.environ["HTTP_PROXY"] = hp
    else:
        os.environ.pop("http_proxy", None)
        os.environ.pop("HTTP_PROXY", None)
    if sp:
        os.environ["https_proxy"] = sp
        os.environ["HTTPS_PROXY"] = sp
    else:
        os.environ.pop("https_proxy", None)
        os.environ.pop("HTTPS_PROXY", None)


def _find_free_port(preferred: int = 8765) -> int:
    for port in range(preferred, preferred + 20):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(writable_root_str: str, preferred_port: int = 8765) -> int:
    """Start AGY-Tavern local HTTP server idempotently; returns bound port."""
    global _SERVER, _ACTIVE_PORT
    with _SERVER_LOCK:
        if _SERVER is not None and _ACTIVE_PORT > 0:
            return _ACTIVE_PORT

        writable_root = Path(writable_root_str).resolve()
        writable_root.mkdir(parents=True, exist_ok=True)
        os.environ["AGY_TAVERN_ANDROID"] = "1"
        os.environ["AGY_TAVERN_DATA_ROOT"] = str(writable_root)
        try:
            import certifi  # type: ignore[import-not-found]
            ca_path = certifi.where()
            if ca_path and os.path.exists(ca_path):
                os.environ.setdefault("SSL_CERT_FILE", ca_path)
                os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_path)
        except Exception:
            pass

        import web_ui
        from core.session import TavernStore

        store = TavernStore(writable_root)
        web_ui.TavernRequestHandler.store = store
        web_ui.WEB_DIR = writable_root / "web"

        port = _find_free_port(int(preferred_port or 8765))
        web_ui.ThreadingHTTPServer.allow_reuse_address = True
        srv = web_ui.ThreadingHTTPServer(("127.0.0.1", port), web_ui.TavernRequestHandler)
        srv.daemon_threads = True

        t = threading.Thread(target=srv.serve_forever, name="agy-tavern-http", daemon=True)
        t.start()

        _SERVER = srv
        _ACTIVE_PORT = port
        return port


def get_active_port() -> int:
    return _ACTIVE_PORT


def stop_server() -> None:
    global _SERVER, _ACTIVE_PORT
    with _SERVER_LOCK:
        if _SERVER is not None:
            try:
                _SERVER.shutdown()
                _SERVER.server_close()
            except Exception:
                pass
            _SERVER = None
            _ACTIVE_PORT = 0
