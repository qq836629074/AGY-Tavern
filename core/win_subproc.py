"""Windows silent-subprocess helpers (zero external dependencies).

Ensures background CLI / Node / PowerShell / Git / headless-browser subprocesses
never flash a transient console window on Windows desktops, while remaining a
harmless no-op on Linux / macOS / Android.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any


def hidden_subprocess_kwargs() -> dict[str, Any]:
    """Return `creationflags` + hidden `STARTUPINFO` kwargs on Windows; `{}` elsewhere."""
    if os.name != "nt":
        return {}
    kwargs: dict[str, Any] = {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    }
    si_cls = getattr(subprocess, "STARTUPINFO", None)
    if si_cls is not None:
        si = si_cls()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = si
    return kwargs
