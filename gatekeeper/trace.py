"""Audit trail + live monitoring.

Every run leaves a trace: one JSONL event per step (what the agent saw, what
it decided, which tool it called, what came back), a machine-readable
status.json updated after every step, and a human-readable run.log streamed
live to stdout. A judge can read the trace instead of trusting the README.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Trace:
    def __init__(self, run_dir: str | Path, write_status: bool = True) -> None:
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.trace_path = self.run_dir / "trace.jsonl"
        self.status_path = self.run_dir / "status.json"
        self.log_path = self.run_dir / "run.log"
        self.step = 0
        self.state = "started"
        self.verdict: str | None = None
        # A batch runner owns status.json itself (richer fields: queue,
        # outbound budget, current PR). Its Trace must not overwrite it
        # on every event — pass write_status=False there.
        self._write_status_enabled = write_status
        self._write_status()

    def event(self, step_name: str, detail: dict | None = None) -> None:
        """Append one trace event and update the live status file."""
        self.step += 1
        record = {
            "ts": _now(),
            "step": self.step,
            "name": step_name,
            "detail": detail or {},
        }
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        self._write_status(current_step=step_name)

    def log(self, message: str) -> None:
        """Stream a line to stdout and to run.log (live monitoring)."""
        line = f"[{_now()}] {message}"
        print(line, flush=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def finish(self, verdict: str) -> None:
        self.state = "finished"
        self.verdict = verdict
        self._write_status()

    def _write_status(self, current_step: str | None = None) -> None:
        if not self._write_status_enabled:
            return
        status = {
            "state": self.state,
            "step": self.step,
            "current_step": current_step,
            "verdict": self.verdict,
            "updated_at": _now(),
        }
        self.status_path.write_text(json.dumps(status, indent=2), encoding="utf-8")
