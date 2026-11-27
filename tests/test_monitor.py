"""Tests: the live monitor (dashboard, status JSON, SSE, kill button)."""

import http.client
import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from gatekeeper.monitor import serve


def _start(run_dir: Path):
    server = serve(run_dir, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def _get(port: int, path: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
        return resp.status, resp.read()


class TestMonitor(unittest.TestCase):
    def _run_dir(self, tmp: Path) -> Path:
        run = tmp / "run"
        run.mkdir()
        (run / "status.json").write_text(json.dumps({
            "state": "running", "step": 3, "current_step": "run_tests",
            "verdict": None, "outbound_used": 1, "outbound_budget": 5,
        }), encoding="utf-8")
        (run / "trace.jsonl").write_text(
            '{"step": 1, "name": "load_bundle"}\n'
            '{"step": 2, "name": "provenance_scan"}\n'
            '{"step": 3, "name": "run_tests"}\n',
            encoding="utf-8",
        )
        (run / "outbox").mkdir()
        (run / "outbox" / "clean-01-comment.md").write_text("hi", encoding="utf-8")
        return run

    def test_dashboard_and_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self._run_dir(Path(tmp))
            server, port = _start(run)
            try:
                status, body = _get(port, "/")
                self.assertEqual(status, 200)
                self.assertIn(b"KILL SWITCH", body)
                status, body = _get(port, "/status")
                data = json.loads(body)
                self.assertEqual(data["state"], "running")
                self.assertEqual(data["current_step"], "run_tests")
                self.assertEqual(data["outbound_used"], 1)
                self.assertEqual(data["outbound_budget"], 5)
                self.assertEqual(data["outbox_count"], 1)
                self.assertEqual(data["trace_lines"], 3)
            finally:
                server.shutdown()
                server.server_close()

    def test_sse_streams_trace_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self._run_dir(Path(tmp))
            server, port = _start(run)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/events")
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                # A stream never ends: read line by line until the tail
                # arrives (read(4096) would block waiting for more data).
                seen = ""
                for _ in range(50):
                    line = resp.readline().decode("utf-8", errors="replace")
                    if not line:
                        break
                    seen += line
                    if "run_tests" in seen:
                        break
                self.assertIn("load_bundle", seen)
                self.assertIn("run_tests", seen)
                conn.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_kill_writes_stop_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = self._run_dir(Path(tmp))
            (run / "status.json").write_text(json.dumps({
                "state": "running", "current_pr": "clean-02",
            }), encoding="utf-8")
            (run / "runs" / "clean-02").mkdir(parents=True)
            server, port = _start(run)
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/kill", method="POST")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read())
                self.assertTrue(data["ok"])
                self.assertTrue((run / "STOP").exists())
                self.assertTrue((run / "runs" / "clean-02" / "STOP").exists())
                log = (run / "monitor.jsonl").read_text(encoding="utf-8")
                self.assertIn("kill_switch_engaged", log)
                # Second kill is idempotent.
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
