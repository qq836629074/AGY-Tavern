"""Chat / generation HTTP routes: background-task streaming + task_id reconnect APIs.

Streams run in a background worker thread (core.task_manager). The request thread only
tails the task event log, so a client disconnect (mobile tab backgrounded, screen off)
stops pushing but never aborts generation or the on-disk commit.
"""

from __future__ import annotations

import copy
import threading
from typing import Any
from urllib.parse import ParseResult, parse_qs

from core.agy_cli import AgyCliManager
from core.task_manager import TASK_MANAGER, TaskContext

# path -> (handler method name, task kind, requires agy CLI permission)
STREAM_ROUTES: dict[str, tuple[str, str, bool]] = {
    "/api/llm/chat_stream": ("_handle_llm_chat_stream", "chat", False),
    "/api/agy_cli/chat_stream": ("_handle_agy_cli_chat_stream", "chat", True),
    "/api/agy_cli/agent_stream": ("_handle_agy_cli_agent_stream", "agent", True),
    "/api/llm/agent_stream": ("_handle_llm_agent_stream", "agent", False),
}


def _begin_task_sse(handler: Any, task_id: str) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("X-Task-Id", task_id)
    handler.end_headers()


def _tail_task(handler: Any, task_id: str, after_seq: int = -1) -> None:
    """Write task events to the client until the task finishes or the client disconnects."""
    try:
        for ev in TASK_MANAGER.iter_events(task_id, after_seq=after_seq):
            if ev.get("type") == "ping":
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
            else:
                handler._send_sse_event(ev)
    except OSError:
        # Client went away: generation keeps running in the background worker.
        return


def run_stream_as_task(handler: Any, method_name: str, body: dict[str, Any], kind: str) -> None:
    """Run an existing `_handle_*_stream` method in a worker thread and tail its events."""
    shim = copy.copy(handler)  # worker writes go to the task log, never to the socket
    box: dict[str, Any] = {"early": None}
    ready = threading.Event()
    impl = getattr(type(handler), method_name)

    def _early_json(data: Any, status: int = 200, etag: str | None = None) -> None:
        box["early"] = (data, status)
        ready.set()

    def _send_response(code: int, message: str | None = None) -> None:
        if int(code) == 200:
            ready.set()

    def worker(ctx: TaskContext) -> None:
        shim._send_sse_event = ctx.emit  # type: ignore[method-assign]
        shim._begin_sse_response = ready.set  # type: ignore[method-assign]
        shim._send_json = _early_json  # type: ignore[method-assign]
        shim.send_response = _send_response  # type: ignore[method-assign]
        shim.send_header = lambda *a, **k: None  # type: ignore[method-assign]
        shim.end_headers = lambda: None  # type: ignore[method-assign]
        shim._task_ctx = ctx
        shim._task_id = ctx.task_id
        try:
            impl(shim, body)
        finally:
            ready.set()

    sid = ""
    try:
        sid = str(handler.store.get_config().get("active_session") or "")
    except Exception:
        sid = ""
    rec = TASK_MANAGER.start_task(kind, worker, session_id=sid)
    ready.wait()
    early = box["early"]
    if early is not None:
        handler._send_json(early[0], early[1])
        return
    _begin_task_sse(handler, rec.task_id)
    _tail_task(handler, rec.task_id)


def handle_get(handler: Any, path: str, parsed: ParseResult) -> bool:
    if path == "/api/task/status":
        qs = parse_qs(parsed.query)
        tid = str((qs.get("task_id") or [""])[0]).strip()
        try:
            after = int(str((qs.get("after_seq") or ["-1"])[0]))
        except ValueError:
            after = -1
        inc = str((qs.get("events") or ["1"])[0]).strip().lower() not in ("0", "false", "no")
        handler._send_json(TASK_MANAGER.get_status(tid, after_seq=after, include_events=inc))
        return True

    if path == "/api/task/active":
        qs = parse_qs(parsed.query)
        handler._send_json(
            {
                "ok": True,
                "tasks": TASK_MANAGER.list_recent(
                    kind=str((qs.get("kind") or [""])[0]).strip(),
                    session_id=str((qs.get("session_id") or [""])[0]).strip(),
                    running_only=str((qs.get("running_only") or ["0"])[0]).strip() in ("1", "true"),
                ),
            }
        )
        return True

    if path == "/api/task/stream":
        qs = parse_qs(parsed.query)
        tid = str((qs.get("task_id") or [""])[0]).strip()
        try:
            after = int(str((qs.get("after_seq") or ["-1"])[0]))
        except ValueError:
            after = -1
        if TASK_MANAGER.get_record(tid) is None:
            handler._send_json({"ok": True, "found": False, "task_id": tid}, 404)
            return True
        _begin_task_sse(handler, tid)
        _tail_task(handler, tid, after_seq=after)
        return True

    return False


def handle_post(handler: Any, path: str, parsed: ParseResult, body: dict[str, Any]) -> bool:
    route = STREAM_ROUTES.get(path)
    if route is not None:
        method_name, kind, needs_cli = route
        if needs_cli:
            agy_mgr = AgyCliManager(handler.store)
            if not handler._is_agy_cli_allowed_for_client(agy_mgr):
                handler._send_json({"error": "为保护宿主机安全，默认禁止非本机客户端调用 agy CLI"}, 403)
                return True
        run_stream_as_task(handler, method_name, body, kind)
        return True

    if path in ("/api/task/cancel", "/api/chat/cancel"):
        import web_ui as w

        tid = str(body.get("task_id") or "").strip()
        sid = str(body.get("session_id") or "").strip()
        cancelled_task = TASK_MANAGER.cancel_task(tid) if tid else False
        cancelled_sess = w._cancel_session_generation(sid) if sid else False
        if tid and not sid:
            rec = TASK_MANAGER.get_record(tid)
            if rec is not None and getattr(rec, "session_id", ""):
                cancelled_sess = w._cancel_session_generation(str(rec.session_id)) or cancelled_sess
        handler._send_json({"ok": True, "cancelled": bool(cancelled_task or cancelled_sess)})
        return True

    return False
