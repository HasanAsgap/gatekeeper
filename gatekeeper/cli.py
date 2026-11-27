"""Command line interface for Gatekeeper.

Usage:
    python -m gatekeeper run --bundle fixtures/pr-safe --out runs/pr-safe
    python -m gatekeeper run --bundle fixtures/pr-risky --out runs/pr-risky --llm anthropic

Exit codes: 0 = run completed (verdict is in report.json), 1 = hard error.
"""

from __future__ import annotations

import argparse
import sys

from .agent import Agent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gatekeeper", description="PR triage agent that knows when to stop.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="triage one PR bundle")
    run.add_argument("--bundle", required=True, help="directory with pr.json, pr.diff and optional repo/")
    run.add_argument("--out", required=True, help="output directory for report, trace and status")
    run.add_argument("--llm", default="mock", choices=["mock", "anthropic"],
                     help="summary backend (default: mock, no key, no cost)")
    args = parser.parse_args(argv)
    if args.command == "run":
        agent = Agent(args.bundle, args.out, llm_backend=args.llm)
        try:
            agent.run()
        except Exception as exc:  # hard error: bad bundle, unreadable files
            print(f"gatekeeper: error: {exc}", file=sys.stderr)
            return 1
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
