"""Chaquopy Android Entrypoint for AGY-Tavern.

Starts the pure-Python `web_ui.ThreadingHTTPServer` on 127.0.0.1 inside a
daemon thread while keeping all user saves, configs, characters, lorebooks,
novels, and sprites inside Android's persistent writable `filesDir`.
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
import threading
from pathlib import Path

_SERVER_LOCK = threading.Lock()
_SERVER = None
_ACTIVE_PORT: int = 0


def _locate_bundle_root() -> Path:
    here = Path(__file__).resolve().parent
    candidate = here / "agy_tavern"
    if (candidate / "web_ui.py").is_file():
        return candidate
    if (here / "web_ui.py").is_file():
        return here
    raise FileNotFoundError(f"AGY-Tavern bundle (web_ui.py) not found under {here}")


def _seed_writable_data(bundle_root: Path, writable_root: Path) -> None:
    """Copy default bundled data/ files into writable_root/data/ WITHOUT overwriting user files."""
    src_data = bundle_root / "data"
    dst_data = writable_root / "data"
    dst_data.mkdir(parents=True, exist_ok=True)
    if not src_data.is_dir():
        return
    for src_file in src_data.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src_data)
        dst_file = dst_data / rel
        if not dst_file.exists():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)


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

        bundle_root = _locate_bundle_root()
        writable_root = Path(writable_root_str).resolve()
        writable_root.mkdir(parents=True, exist_ok=True)
        _seed_writable_data(bundle_root, writable_root)

        if str(bundle_root) not in sys.path:
            sys.path.insert(0, str(bundle_root))
        os.environ["AGY_TAVERN_DATA_ROOT"] = str(writable_root)

        import web_ui
        from core.session import TavernStore

        store = TavernStore(writable_root)
        web_ui.TavernRequestHandler.store = store
        web_ui.WEB_DIR = bundle_root / "web"

        port = _find_free_port(int(preferred_port or 8765))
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
