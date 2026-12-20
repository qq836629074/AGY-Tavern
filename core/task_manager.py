"""Background generation task manager for disconnect-resilient SSE streaming & reconnect.

Pure Python stdlib. Shared by main chat streams (API & AGY CLI) and AI Copilot streams.
When a mobile/browser client disconnects or backgrounds the tab, the HTTP writer stops
pushing, while the background worker thread continues generation and commits cleanly to disk.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


MAX_RETAINED_TASKS = 48
FINISHED_TASK_TTL_SEC = 1800.0  # 30 minutes
MAX_EVENTS_PER_TASK = 6000


@dataclass
class TaskRecord:
    task_id: str
    kind: str
    session_id: str = ""
    task_key: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    status: str = "running"  # running | done | error | cancelled
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    accumulated_text: str = ""
    accumulated_thinking: str = ""
    done_event: dict[str, Any] | None = None
    error_event: dict[str, Any] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    cond: threading.Condition = field(default_factory=threading.Condition)
    _seq: int = 0

    def snapshot(self, after_seq: int = -1, include_events: bool = True) -> dict[str, Any]:
        with self.cond:
            evs: list[dict[str, Any]] = []
            if include_events:
                evs = [e for e in self.events if int(e.get("seq", -1)) > after_seq]
            return {
                "ok": True,
                "found": True,
                "task_id": self.task_id,
                "task_key": self.task_key,
                "meta": dict(self.meta),
                "kind": self.kind,
                "session_id": self.session_id,
                "status": self.status,
                "last_seq": self._seq - 1,
                "accumulated_text": self.accumulated_text,
                "accumulated_thinking": self.accumulated_thinking,
                "events": evs,
                "done_event": dict(self.done_event) if isinstance(self.done_event, dict) else None,
                "error_event": dict(self.error_event) if isinstance(self.error_event, dict) else None,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "finished_at": self.finished_at,
            }


class TaskContext:
    """Handle passed to background worker functions to emit events and check cancellation."""

    def __init__(self, record: TaskRecord) -> None:
        self._record = record

    @property
    def task_id(self) -> str:
        return self._record.task_id

    @property
    def task_key(self) -> str:
        return self._record.task_key

    def is_cancelled(self) -> bool:
        return self._record.cancel_event.is_set()

    def emit(self, payload: dict[str, Any]) -> None:
        rec = self._record
        ev = dict(payload)
        ev["task_id"] = rec.task_id
        ev_type = str(ev.get("type") or "")
        with rec.cond:
            ev["seq"] = rec._seq
            rec._seq += 1
            rec.updated_at = time.time()
            if ev_type == "delta":
                rec.accumulated_text += str(ev.get("text") or "")
            elif ev_type == "thinking":
                rec.accumulated_thinking += str(ev.get("text") or "")
            elif ev_type == "done":
                rec.done_event = dict(ev)
                if rec.status == "running":
                    rec.status = "done"
                    rec.finished_at = rec.updated_at
            elif ev_type == "error":
                rec.error_event = dict(ev)
                if rec.status == "running":
                    rec.status = "error"
                    rec.finished_at = rec.updated_at

            if len(rec.events) < MAX_EVENTS_PER_TASK:
                rec.events.append(ev)
            else:
                # Keep terminal events even if stream was exceptionally verbose
                if ev_type in ("done", "error", "choices", "meta_syncing", "tool_call", "tool_result"):
                    rec.events[-1] = ev
            rec.cond.notify_all()

    def finish(self, status: str = "done") -> None:
        rec = self._record
        with rec.cond:
            if rec.status == "running":
                rec.status = status
                rec.finished_at = time.time()
                rec.updated_at = rec.finished_at
            rec.cond.notify_all()


class TaskManager:
    """In-memory background task registry for disconnect-resilient generation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, TaskRecord] = {}

    def _prune_locked(self) -> None:
        now = time.time()
        expired = [
            tid
            for tid, rec in self._tasks.items()
            if rec.status != "running"
            and rec.finished_at is not None
            and (now - rec.finished_at) > FINISHED_TASK_TTL_SEC
        ]
        for tid in expired:
            self._tasks.pop(tid, None)
        if len(self._tasks) > MAX_RETAINED_TASKS:
            finished = sorted(
                (rec for rec in self._tasks.values() if rec.status != "running"),
                key=lambda r: r.updated_at,
            )
            excess = len(self._tasks) - MAX_RETAINED_TASKS
            for rec in finished[:excess]:
                self._tasks.pop(rec.task_id, None)

    def _spawn_worker_thread(self, rec: TaskRecord, worker_fn: Callable[[TaskContext], None]) -> None:
        ctx = TaskContext(rec)

        def _runner() -> None:
            try:
                worker_fn(ctx)
            except Exception as exc:
                if rec.error_event is None and rec.done_event is None:
                    ctx.emit({"type": "error", "error": str(exc) or exc.__class__.__name__})
                ctx.finish("error")
            else:
                if rec.cancel_event.is_set() and rec.done_event is None:
                    ctx.finish("cancelled")
                else:
                    ctx.finish("done")

        th = threading.Thread(target=_runner, name=f"tavern-task-{rec.task_id}", daemon=True)
        th.start()

    def start_task(
        self,
        kind: str,
        worker_fn: Callable[[TaskContext], None],
        *,
        session_id: str = "",
        task_key: str = "",
        meta: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task_id = f"tsk_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
        rec = TaskRecord(
            task_id=task_id,
            kind=str(kind or "chat"),
            session_id=str(session_id or ""),
            task_key=str(task_key or "").strip(),
            meta=dict(meta) if isinstance(meta, dict) else {},
        )
        with self._lock:
            self._prune_locked()
            self._tasks[task_id] = rec
        self._spawn_worker_thread(rec, worker_fn)
        return rec

    def find_by_key(self, task_key: str, *, running_only: bool = True) -> TaskRecord | None:
        key = str(task_key or "").strip()
        if not key:
            return None
        with self._lock:
            matches = [
                rec
                for rec in self._tasks.values()
                if rec.task_key == key and (not running_only or rec.status == "running")
            ]
        if not matches:
            return None
        matches.sort(key=lambda r: (1 if r.status == "running" else 0, r.created_at, r.updated_at), reverse=True)
        return matches[0]

    def start_or_attach_task(
        self,
        kind: str,
        worker_fn: Callable[[TaskContext], None],
        *,
        task_key: str = "",
        session_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> tuple[TaskRecord, bool]:
        """Atomically attach to an existing running task with the same `task_key`, or start a new one."""
        key = str(task_key or "").strip()
        with self._lock:
            self._prune_locked()
            if key:
                for existing in self._tasks.values():
                    if existing.task_key == key and existing.status == "running":
                        return existing, False
            task_id = f"tsk_{int(time.time() * 1000)}_{secrets.token_hex(4)}"
            rec = TaskRecord(
                task_id=task_id,
                kind=str(kind or "chat"),
                session_id=str(session_id or ""),
                task_key=key,
                meta=dict(meta) if isinstance(meta, dict) else {},
            )
            self._tasks[task_id] = rec
        self._spawn_worker_thread(rec, worker_fn)
        return rec, True

    def attach_task(
        self,
        task_id_or_key: str,
        *,
        after_seq: int = -1,
        heartbeat_sec: float = 15.0,
    ) -> Iterator[dict[str, Any]]:
        """Subscribe to a task's event stream by either `task_id` or `task_key`."""
        ident = str(task_id_or_key or "").strip()
        if not ident:
            return
        rec = self.get_record(ident)
        if rec is None:
            rec = self.find_by_key(ident, running_only=False)
        if rec is None:
            return
        yield from self.iter_events(rec.task_id, after_seq=after_seq, heartbeat_sec=heartbeat_sec)

    def get_record(self, task_id: str) -> TaskRecord | None:
        tid = str(task_id or "").strip()
        if not tid:
            return None
        with self._lock:
            return self._tasks.get(tid)

    def get_status(self, task_id: str, *, after_seq: int = -1, include_events: bool = True) -> dict[str, Any]:
        rec = self.get_record(task_id)
        if rec is None:
            return {"ok": True, "found": False, "task_id": str(task_id or "").strip()}
        return rec.snapshot(after_seq=after_seq, include_events=include_events)

    def list_recent(
        self,
        *,
        kind: str = "",
        session_id: str = "",
        running_only: bool = False,
        max_age_sec: float = 300.0,
    ) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._prune_locked()
            recs = list(self._tasks.values())
        out: list[dict[str, Any]] = []
        for rec in sorted(recs, key=lambda r: r.created_at, reverse=True):
            if kind and rec.kind != kind:
                continue
            if session_id and rec.session_id != session_id:
                continue
            if running_only and rec.status != "running":
                continue
            if not running_only and rec.status != "running" and (now - rec.updated_at) > max_age_sec:
                continue
            out.append(rec.snapshot(after_seq=-1, include_events=False))
        return out

    def cancel_task(self, task_id: str) -> bool:
        rec = self.get_record(task_id)
        if rec is None:
            return False
        rec.cancel_event.set()
        with rec.cond:
            rec.cond.notify_all()
        return True

    def iter_events(
        self,
        task_id: str,
        *,
        after_seq: int = -1,
        heartbeat_sec: float = 15.0,
    ) -> Iterator[dict[str, Any]]:
        """Yield task SSE events sequentially, blocking until new events arrive or task finishes."""
        rec = self.get_record(task_id)
        if rec is None:
            return
        cursor = int(after_seq)
        while True:
            batch: list[dict[str, Any]] = []
            is_running = True
            with rec.cond:
                batch = [e for e in rec.events if int(e.get("seq", -1)) > cursor]
                is_running = rec.status == "running"
                if not batch and is_running:
                    rec.cond.wait(timeout=heartbeat_sec)
                    batch = [e for e in rec.events if int(e.get("seq", -1)) > cursor]
                    is_running = rec.status == "running"
            if batch:
                for ev in batch:
                    cursor = max(cursor, int(ev.get("seq", cursor)))
                    yield ev
            elif is_running:
                yield {"type": "ping", "task_id": rec.task_id}
            else:
                break


TASK_MANAGER = TaskManager()
