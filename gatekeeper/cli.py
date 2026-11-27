"""Command line interface for Gatekeeper.

Usage:
    python -m gatekeeper run --bundle fixtures/pr-safe --out runs/pr-safe
    python -m gatekeeper run --bundle fixtures/pr-risky --out runs/pr-risky --llm anthropic

Exit codes: 0 = run completed (verdict is in report.json), 1 = hard error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import Agent
from .batch import BatchRunner, load_queue
from .killswitch import KillSwitch, KillSwitchTriggered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gatekeeper", description="PR triage agent that knows when to stop.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="triage one PR bundle")
    run.add_argument("--bundle", required=True, help="directory with pr.json, pr.diff and optional repo/")
    run.add_argument("--out", required=True, help="output directory for report, trace and status")
    run.add_argument("--llm", default="mock", choices=["mock", "anthropic"],
                     help="summary backend (default: mock, no key, no cost)")
    batch = sub.add_parser("run-batch", help="triage a queue of PR bundles unattended")
    batch.add_argument("--queue", required=True,
                       help="directory with bundle subdirs, or with queue.json listing bundle paths")
    batch.add_argument("--out", required=True, help="output directory for batch report, outbox and traces")
    batch.add_argument("--llm", default="mock", choices=["mock", "anthropic"])
    batch.add_argument("--outbound-budget", type=int, default=50,
                       help="max outbound posts for the whole batch (default 50)")
    batch.add_argument("--delay", type=float, default=0.0,
                       help="seconds to wait between PRs (lets a human watch / kill mid-flight)")
    watch = sub.add_parser("watch", help="daemon: keep triaging new bundles as they land in the queue")
    watch.add_argument("--queue", required=True, help="queue directory (bundle subdirs appear here)")
    watch.add_argument("--out", required=True, help="output directory")
    watch.add_argument("--llm", default="mock", choices=["mock", "anthropic"])
    watch.add_argument("--outbound-budget", type=int, default=50)
    watch.add_argument("--interval", type=float, default=10.0, help="seconds between queue scans")
    monitor = sub.add_parser("monitor", help="live dashboard + SSE stream + kill switch for a run")
    monitor.add_argument("--run-dir", required=True, help="run or batch output directory to watch")
    monitor.add_argument("--host", default="127.0.0.1")
    monitor.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.command == "run":
        agent = Agent(args.bundle, args.out, llm_backend=args.llm)
        try:
            agent.run()
        except Exception as exc:  # hard error: bad bundle, unreadable files
            print(f"gatekeeper: error: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "run-batch":
        queue = load_queue(args.queue)
        runner = BatchRunner(queue, args.out, llm_backend=args.llm,
                             outbound_budget=args.outbound_budget, delay=args.delay)
        try:
            runner.run()
        except Exception as exc:
            print(f"gatekeeper: batch error: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "watch":
        return _watch(args)
    if args.command == "monitor":
        from .monitor import serve
        server = serve(args.run_dir, host=args.host, port=args.port)
        print(
            f"gatekeeper monitor: http://{args.host}:{server.server_address[1]}/ "
            f"(run dir: {args.run_dir}) — Ctrl-C to stop",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("gatekeeper monitor stopped", flush=True)
        return 0
    return 1


def _watch(args) -> int:
    """Poll the queue directory; triage each new bundle once, until killed."""
    import time

    out_dir = args.out
    processed_path = Path(out_dir) / "processed.json"
    processed: set[str] = set()
    if processed_path.exists():
        processed = set(json.loads(processed_path.read_text(encoding="utf-8")))
    kill = KillSwitch(out_dir)
    kill.install_handler()
    print(f"gatekeeper watch: queue={args.queue} out={out_dir} interval={args.interval}s", flush=True)
    try:
        while True:
            kill.check()
            queue = [q for q in load_queue(args.queue) if str(q) not in processed]
            if queue:
                runner = BatchRunner(queue, out_dir, llm_backend=args.llm,
                                     outbound_budget=args.outbound_budget)
                runner.run()
                processed.update(str(q) for q in queue)
                processed_path.parent.mkdir(parents=True, exist_ok=True)
                processed_path.write_text(json.dumps(sorted(processed), indent=2), encoding="utf-8")
            time.sleep(args.interval)
    except KillSwitchTriggered as exc:
        print(f"gatekeeper watch stopped by kill switch: {exc}", flush=True)
        return 0
    except KeyboardInterrupt:
        print("gatekeeper watch stopped (Ctrl-C)", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
