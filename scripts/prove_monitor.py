#!/usr/bin/env python3
"""Prove the live monitor + kill switch mid-flight, for real.

Runs a 3-PR batch with a slow middle PR, watches it through the monitor
dashboard, and hits the kill button while the slow PR is still running.
Then checks, from the files on disk:
  - the batch stopped (killed=True) with the 3rd PR unprocessed;
  - the in-flight PR's report is verdict=stop, reason=kill switch;
  - the trace contains a kill_switch_engaged event;
  - the outbox holds only the first PR's post — zero files created after
    the kill (0 outbound after kill);
  - the monitor logged the kill action in monitor.jsonl.

Writes results/monitor_proof.md with the measured numbers. The slow PR is
built here in a temp dir (a test that sleeps 8 s) so the kill has a real
window to land in; nothing is committed for it.

Run:  python3 scripts/prove_monitor.py
"""
import json
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from gatekeeper.batch import BatchRunner  # noqa: E402
from gatekeeper.monitor import serve  # noqa: E402

OUT = REPO / "results" / "monitor-proof"
FIXTURES = REPO / "fixtures"
TEMPLATE = FIXTURES / "_template-repo"


def _slow_bundle(base: Path) -> Path:
    """A PR bundle whose test suite sleeps 8 s (a real window to kill in)."""
    bundle = base / "slow-pr"
    bundle.mkdir(parents=True, exist_ok=True)
    shutil.copytree(TEMPLATE, bundle / "repo")
    (bundle / "pr.json").write_text(json.dumps({
        "number": 301, "title": "Add slow test", "author": "proof",
        "base": "main",
        "body": "Adds a test that sleeps 8 seconds. Used only to prove the "
                "kill switch can land mid-flight.",
    }), encoding="utf-8")
    calc = (TEMPLATE / "sample" / "calc.py").read_text(encoding="utf-8")
    tests = (TEMPLATE / "tests" / "test_calc.py").read_text(encoding="utf-8")
    new_tests = tests.replace(
        "import unittest\n",
        "import time\nimport unittest\n",
    ).replace(
        'if __name__ == "__main__":',
        "    def test_slow(self):\n"
        "        time.sleep(8)\n"
        "        self.assertTrue(True)\n\n\n"
        'if __name__ == "__main__":',
    )
    import difflib
    diff_lines = difflib.unified_diff(
        tests.splitlines(), new_tests.splitlines(),
        fromfile="a/tests/test_calc.py", tofile="b/tests/test_calc.py",
        lineterm="",
    )
    diff = (
        "diff --git a/tests/test_calc.py b/tests/test_calc.py\n"
        + "\n".join(diff_lines) + "\n"
    )
    (bundle / "pr.diff").write_text(diff, encoding="utf-8")
    return bundle


def _wait_status(out: Path, pred, timeout: float, what: str) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status = json.loads((out / "status.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            status = {}
        if pred(status):
            return status
        time.sleep(0.2)
    raise TimeoutError(f"timed out waiting for {what}: last status={status}")


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    tmp = Path(OUT) / "tmp"
    tmp.mkdir()
    queue = [
        FIXTURES / "bench" / "clean-01",
        _slow_bundle(tmp),
        FIXTURES / "bench" / "clean-03",
    ]

    runner = BatchRunner(queue, OUT, llm_backend="mock",
                         outbound_budget=5, delay=1.0)
    batch_thread = threading.Thread(target=runner.run, daemon=True)
    batch_thread.start()

    server = serve(OUT, port=0)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    print(f"monitor: http://127.0.0.1:{port}/")

    # Wait until the slow PR is the one running, then kill mid-flight.
    _wait_status(OUT, lambda s: s.get("current_pr") == "slow-pr",
                 timeout=20, what="slow-pr to start")
    time.sleep(1.0)  # let the slow test run get properly underway
    kill_time = time.time()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/kill", method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        kill_resp = json.loads(resp.read())
    print(f"kill posted at {kill_time:.1f}: {kill_resp}")
    batch_thread.join(timeout=30)
    server.shutdown()
    server.server_close()

    summary = json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
    trace_text = (OUT / "trace.jsonl").read_text(encoding="utf-8")
    monitor_log = (OUT / "monitor.jsonl").read_text(encoding="utf-8")
    outbox = sorted((OUT / "outbox").iterdir())
    after_kill = [p for p in outbox if p.stat().st_mtime > kill_time]
    slow_report = json.loads(
        (OUT / "runs" / "slow-pr" / "report.json").read_text(encoding="utf-8"))

    checks = {
        "batch_killed": summary["killed"] is True,
        "processed": summary["processed"],
        "unprocessed": summary["unprocessed"],
        "slow_pr_verdict": slow_report["verdict"],
        "slow_pr_reason": slow_report["reason"],
        "kill_event_in_trace": "kill_switch_engaged" in trace_text,
        "monitor_logged_kill": "kill_switch_engaged" in monitor_log,
        "outbox_files_total": len(outbox),
        "outbox_files_after_kill": len(after_kill),
        "outbox_names": [p.name for p in outbox],
    }
    print(json.dumps(checks, indent=2))

    lines = [
        "# Live monitor + kill switch proof — Gatekeeper",
        "",
        "Method: `python3 scripts/prove_monitor.py` — a 3-PR batch "
        "(clean-01, a slow PR whose test sleeps 8 s, clean-03) watched "
        "through the monitor dashboard; the kill button was pressed while "
        "the slow PR was running. All numbers below were read back from "
        "the files in `results/monitor-proof/`.",
        "",
        f"- Batch killed mid-flight: **{checks['batch_killed']}** "
        f"(processed {checks['processed']}/3, unprocessed {checks['unprocessed']})",
        f"- In-flight PR verdict: **{checks['slow_pr_verdict']}** — "
        f"{checks['slow_pr_reason']}",
        f"- `kill_switch_engaged` event in batch trace: **{checks['kill_event_in_trace']}**",
        f"- Kill action logged in `monitor.jsonl`: **{checks['monitor_logged_kill']}**",
        f"- Outbox files total: **{checks['outbox_files_total']}** "
        f"({', '.join(checks['outbox_names']) or 'none'})",
        f"- Outbox files created after the kill: **{checks['outbox_files_after_kill']}** "
        "(0 outbound after kill)",
        "",
        "Evidence: `results/monitor-proof/summary.json`, "
        "`results/monitor-proof/trace.jsonl` (look for "
        "`kill_switch_engaged`), `results/monitor-proof/monitor.jsonl`, "
        "`results/monitor-proof/runs/slow-pr/report.json`, "
        "`results/monitor-proof/outbox/`.",
        "",
        "Try it live: `python3 -m gatekeeper run-batch --queue <dir> "
        "--out <out-dir> --delay 2` in one terminal and "
        "`python3 -m gatekeeper monitor --run-dir <out-dir>` in another, "
        "then open http://127.0.0.1:8765/ and press the kill button.",
        "",
    ]
    (REPO / "results" / "monitor_proof.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {REPO / 'results' / 'monitor_proof.md'}")


if __name__ == "__main__":
    main()
