import threading
import time
import unittest

from core.task_manager import TaskManager
from routes import chat


class TaskManagerTests(unittest.TestCase):
    def test_worker_survives_consumer_and_resume_by_seq(self):
        tm = TaskManager()
        gate = threading.Event()

        def worker(ctx):
            ctx.emit({"type": "start"})
            ctx.emit({"type": "delta", "text": "你好"})
            gate.wait(2)
            ctx.emit({"type": "delta", "text": "世界"})
            ctx.emit({"type": "done", "prose": "你好世界"})

        rec = tm.start_task("chat", worker, session_id="s1")
        deadline = time.time() + 2
        while time.time() < deadline and rec.snapshot()["last_seq"] < 1:
            time.sleep(0.01)
        # consumer "disconnects" after seq 1; worker keeps going
        snap = tm.get_status(rec.task_id, after_seq=-1)
        self.assertEqual(snap["status"], "running")
        self.assertEqual(snap["accumulated_text"], "你好")
        gate.set()
        got = list(tm.iter_events(rec.task_id, after_seq=1))
        self.assertEqual([e["type"] for e in got if e["type"] != "ping"], ["delta", "done"])
        final = tm.get_status(rec.task_id)
        self.assertEqual(final["status"], "done")
        self.assertEqual(final["accumulated_text"], "你好世界")
        self.assertFalse(tm.get_status("nope")["found"])

    def test_worker_exception_becomes_error(self):
        tm = TaskManager()

        def boom(ctx):
            raise RuntimeError("x")

        rec = tm.start_task("chat", boom)
        list(tm.iter_events(rec.task_id))
        self.assertEqual(tm.get_status(rec.task_id)["status"], "error")


class _FakeHandler:
    def __init__(self):
        self.sent = []
        self.json = None
        self.wfile = self
        self.store = type("S", (), {"get_config": lambda s: {"active_session": "sid"}})()

    def write(self, b):
        self.sent.append(b)

    def flush(self):
        pass

    def send_response(self, c):
        self.sent.append(("status", c))

    def send_header(self, k, v):
        self.sent.append((k, v))

    def end_headers(self):
        pass

    def _send_json(self, data, status=200, etag=None):
        self.json = (data, status)

    def _send_sse_event(self, ev):
        self.sent.append(("ev", ev["type"]))

    def _handle_ok(self, body):
        self._begin_sse_response()
        self._send_sse_event({"type": "start"})
        self._send_sse_event({"type": "done"})

    def _handle_bad(self, body):
        self._send_json({"error": "bad"}, 400)


class RunAsTaskTests(unittest.TestCase):
    def test_stream_goes_through_task_and_sets_header(self):
        h = _FakeHandler()
        chat.run_stream_as_task(h, "_handle_ok", {}, "chat")
        self.assertIn(("ev", "start"), h.sent)
        self.assertIn(("ev", "done"), h.sent)
        self.assertTrue(any(isinstance(x, tuple) and x[0] == "X-Task-Id" for x in h.sent))

    def test_early_error_is_plain_json(self):
        h = _FakeHandler()
        chat.run_stream_as_task(h, "_handle_bad", {}, "chat")
        self.assertEqual(h.json, ({"error": "bad"}, 400))


if __name__ == "__main__":
    unittest.main()
