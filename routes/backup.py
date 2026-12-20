"""Backup & restore HTTP routes (strict loopback-only boundary)."""

from __future__ import annotations

from typing import Any
from urllib.parse import ParseResult, parse_qs, quote


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    if path != "/api/backup/export":
        return False
    if not handler._is_loopback_client():
        handler._send_json({"error": "为保护宿主机数据安全，导出全量备份仅允许电脑本机操作"}, 403)
        return True
    from core.backup import export_full_backup_zip

    qs = parse_qs(parsed.query)
    inc_sec = str((qs.get("include_secrets") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
    fname, zbytes, _ = export_full_backup_zip(handler.store, include_secrets=inc_sec)
    disp = f"attachment; filename=\"agy_tavern_backup.zip\"; filename*=UTF-8''{quote(fname)}"
    handler._send_bytes(zbytes, "application/zip", extra_headers={"Content-Disposition": disp})
    return True


def handle_raw_post(handler: Any, path: str, parsed: ParseResult, ctype: str) -> bool:
    if path != "/api/backup/restore":
        return False
    if not handler._is_loopback_client():
        handler._send_json({"error": "为保护宿主机安全，恢复备份仅允许电脑本机操作"}, 403)
        return True
    import web_ui as w
    from core.backup import MAX_BACKUP_RESTORE_BYTES, restore_full_backup_zip

    qs = parse_qs(parsed.query)
    restore_sec = str((qs.get("restore_secrets") or ["1"])[0]).strip().lower() not in ("0", "false", "no")
    raw_bytes = handler._read_raw_body(MAX_BACKUP_RESTORE_BYTES, label="全量备份包")
    res = restore_full_backup_zip(handler.store, raw_bytes, restore_secrets=restore_sec)
    w._invalidate_live_cache()
    handler._send_json(res)
    return True
