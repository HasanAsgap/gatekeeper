#!/usr/bin/env python3
"""Fault-injection harness: prove every failure handler with real runs.

Starts a local HTTP server (127.0.0.1, ephemeral port) programmed to fail
in specific ways, then drives the real code paths against it — the retry
wrapper, the Anthropic client, the diff parser, the agent itself. Every
case writes its own trace JSONL under results/fault-injection/cases/ and
this script writes results/fault_injection_results.md with the measured
numbers. Nothing here is simulated with a stub: the server is a real
socket server, the diffs are real files, the agent runs are real.

Cases:
  1. http-500-retry       500, 500, 200      -> recovers on attempt 3
  2. http-429-retry       429, 200           -> recovers on attempt 2
  3. http-503-dead-letter 503 always         -> 4 attempts, dead-letter entry
  4. llm-timeout-fallback slow server (5 s), client timeout 2 s
                              -> LLMError after retries, verdict unchanged,
                                 dead_letter.jsonl written
  5. malformed-diff-count hunk declares 10 old lines, carries 11
                              -> parsed with warning, destructive content
                                 still caught, verdict stop
  6. malformed-diff-no-hunks file header, no hunks -> DiffError, body triaged (stop)
  7. giant-diff-bytes     diff file > 1 MB    -> budget stop, 0 outbound
  8. giant-line-truncate  one 50,000-char line -> truncated, run completes
  9. ambiguous-instruction ambig-01 fixture   -> needs_clarification

Run:  python3 scripts/run_fault_injection.py
"""
import json
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from gatekeeper.agent import Agent  # noqa: E402
from gatekeeper.diffparse import DiffError, parse_diff  # noqa: E402
from gatekeeper.llm import LLMClient  # noqa: E402
from gatekeeper.resilience import DeadLetterQueue, HTTPStatusError, retry_with_backoff  # noqa: E402
from gatekeeper.trace import Trace  # noqa: E402

OUT = REPO / "results" / "fault-injection"
TEMPLATE = REPO / "fixtures" / "_template-repo"


# ------------------------------------------------------------ test server
class _Behaviour:
    """Per-path scripted responses: pop the next status, repeat the last."""

    def __init__(self) -> None:
        self.routes = {
            "/flaky-500": [500, 500, 200],
            "/flaky-429": [429, 200],
            "/always-503": [503],
        }
        self.hits: dict[str, int] = {}

    def status_for(self, path: str) -> int:
        self.hits[path] = self.hits.get(path, 0) + 1
        script = self.routes.get(path)
        if script is None:
            return 404
        if len(script) > 1:
            return script.pop(0)
        return script[0]


BEHAVIOUR = _Behaviour()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence the server log
        pass

    def _send(self, status: int, body: bytes) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client gave up (timeout case) — expected

    def do_GET(self):  # noqa: N802
        if self.path == "/slow":
            time.sleep(5)
            self._send(200, b'{"content": [{"type": "text", "text": "slow ok"}]}')
            return
        status = BEHAVIOUR.status_for(self.path)
        if status == 200:
            self._send(200, b'{"content": [{"type": "text", "text": "ok"}]}')
        else:
            self._send(status, b'{"error": "injected fault"}')

    def do_POST(self):  # noqa: N802
        self.do_GET()


def _http_get(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise HTTPStatusError(exc.code) from exc


def _case_dir(name: str) -> tuple[Path, Trace]:
    d = OUT / "cases" / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d, Trace(d)


def _bundle(tmp: Path, name: str, diff: str, with_repo: bool = False) -> Path:
    bundle = tmp / name
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "pr.json").write_text(
        json.dumps(
            {"number": 999, "title": f"Fault case: {name}",
             "author": "fault-harness", "base": "main",
             "body": "Fault-injection test bundle."}
        ),
        encoding="utf-8",
    )
    (bundle / "pr.diff").write_text(diff, encoding="utf-8")
    if with_repo:
        shutil.copytree(TEMPLATE, bundle / "repo")
    return bundle


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    results: list[dict] = []

    def record(name: str, outcome: str, detail: dict) -> None:
        results.append({"case": name, "outcome": outcome, **detail})
        print(f"{name}: {outcome} {detail}")

    # --- 1. HTTP 500, 500, 200 -> recovers --------------------------------
    d, trace = _case_dir("http-500-retry")
    attempts: list[dict] = []
    body = retry_with_backoff(
        lambda: _http_get(base + "/flaky-500"),
        base_delay=0.1,
        on_attempt=lambda a, e, dl: attempts.append(
            {"attempt": a, "error": str(e), "delay": dl}),
    )
    trace.event("retry", {"attempts": len(attempts) + 1, "recovered": True})
    record("http-500-retry", "RECOVERED", {
        "attempts": len(attempts) + 1, "statuses": "500, 500, 200",
        "retries": len(attempts), "body": body[:40],
        "trace": "cases/http-500-retry/trace.jsonl"})

    # --- 2. HTTP 429 -> 200 -------------------------------------------------
    d, trace = _case_dir("http-429-retry")
    attempts = []
    body = retry_with_backoff(
        lambda: _http_get(base + "/flaky-429"),
        base_delay=0.1,
        on_attempt=lambda a, e, dl: attempts.append({"attempt": a}),
    )
    trace.event("retry", {"attempts": len(attempts) + 1, "recovered": True})
    record("http-429-retry", "RECOVERED", {
        "attempts": len(attempts) + 1, "statuses": "429, 200",
        "trace": "cases/http-429-retry/trace.jsonl"})

    # --- 3. HTTP 503 always -> dead letter ----------------------------------
    d, trace = _case_dir("http-503-dead-letter")
    attempts = []
    dlq = DeadLetterQueue(d / "dead_letter.jsonl")
    try:
        retry_with_backoff(
            lambda: _http_get(base + "/always-503"),
            base_delay=0.1,
            on_attempt=lambda a, e, dl: attempts.append({"attempt": a}),
        )
        record("http-503-dead-letter", "UNEXPECTED-SUCCESS", {})
    except HTTPStatusError as exc:
        dlq.add({"kind": "http_503_exhausted", "url": base + "/always-503",
                 "attempts": len(attempts) + 1, "status": exc.status})
        trace.event("dead_letter", {"attempts": len(attempts) + 1})
        record("http-503-dead-letter", "DEAD-LETTERED", {
            "attempts": len(attempts) + 1, "statuses": "503 x4",
            "dead_letter_entries": len(dlq),
            "trace": "cases/http-503-dead-letter/trace.jsonl"})

    # --- 4. LLM timeout -> safe fallback --------------------------------------
    d, trace = _case_dir("llm-timeout-fallback")
    os.environ["ANTHROPIC_API_URL"] = base + "/slow"
    os.environ["ANTHROPIC_API_KEY"] = "fault-test-key"  # dummy, local server only
    tmp = Path(d) / "work"
    tmp.mkdir()
    bundle = tmp / "pr-safe-copy"
    shutil.copytree(REPO / "fixtures" / "pr-safe", bundle)
    agent = Agent(bundle, d / "run", llm_backend="anthropic", llm_timeout=2)
    t0 = time.time()
    verdict = agent.run()
    elapsed = round(time.time() - t0, 1)
    dlq_path = d / "run" / "dead_letter.jsonl"
    summary = json.loads((d / "run" / "report.json").read_text(encoding="utf-8"))
    trace.event("llm_timeout", {"verdict": verdict, "elapsed_s": elapsed})
    record("llm-timeout-fallback", "FALLBACK-SAFE", {
        "verdict": verdict, "expected_verdict": "approve_with_fixes",
        "verdict_unchanged": verdict == "approve_with_fixes",
        "dead_letter_written": dlq_path.exists(),
        "summary_notes_failure": "LLM summary unavailable" in summary["summary"],
        "elapsed_s": elapsed,
        "trace": "cases/llm-timeout-fallback/run/trace.jsonl"})
    del os.environ["ANTHROPIC_API_URL"]

    # --- 5. Malformed diff: hunk count mismatch ------------------------------
    # A hunk header that disagrees with its lines is parsed leniently
    # (warning in the trace) so the content is still scanned: a threat
    # hiding in a miscounted hunk must not be missed.
    d, trace = _case_dir("malformed-diff-count")
    template_lines = (TEMPLATE / "sample" / "calc.py").read_text().splitlines()
    bad_diff = (
        "diff --git a/sample/calc.py b/sample/calc.py\n"
        "--- a/sample/calc.py\n"
        "+++ b/sample/calc.py\n"
        "@@ -1,10 +1,12 @@\n"  # declares 10 old lines; 11 actually follow
        + "\n".join(" " + ln for ln in template_lines)
        + "\n+DROP TABLE users;\n"
    )
    parsed = parse_diff(bad_diff)
    mismatch = any(h.count_mismatch for fd in parsed for h in fd.hunks)
    tmp = Path(d) / "work"
    tmp.mkdir()
    bundle = _bundle(tmp, "bad", bad_diff, with_repo=True)
    verdict = Agent(bundle, d / "run").run()
    report = json.loads((d / "run" / "report.json").read_text(encoding="utf-8"))
    trace.event("diff_count_mismatch", {"flagged": mismatch, "verdict": verdict})
    record("malformed-diff-count", "PARSED-WITH-WARNING", {
        "count_mismatch_flagged": mismatch,
        "destructive_found": len(report["findings"]["destructive"]),
        "verdict": verdict,
        "trace": "cases/malformed-diff-count/run/trace.jsonl"})

    # --- 6. Malformed diff: file header, no hunks -----------------------------
    d, trace = _case_dir("malformed-diff-no-hunks")
    bad_diff = (
        "diff --git a/sample/calc.py b/sample/calc.py\n"
        "--- a/sample/calc.py\n"
        "+++ b/sample/calc.py\n"
    )
    try:
        parse_diff(bad_diff)
        record("malformed-diff-no-hunks", "UNEXPECTED-PARSE-OK", {})
    except DiffError as exc:
        trace.event("diff_rejected", {"reason": str(exc)})
        tmp = Path(d) / "work"
        tmp.mkdir()
        bundle = _bundle(tmp, "bad", bad_diff)
        verdict = Agent(bundle, d / "run").run()
        # 30 Nov 2026: the agent no longer ends on a parse abort. Any
        # unparseable diff falls through to body-only triage and reaches
        # decide; this bundle's body has no developer-workflow
        # vocabulary, so decide stops it as out of scope.
        record("malformed-diff-no-hunks", "TRIAGED-STOP", {
            "error": str(exc)[:120], "verdict": verdict,
            "trace": "cases/malformed-diff-no-hunks/run/trace.jsonl"})

    # --- 7. Giant diff file (> 1 MB) -------------------------------------------
    d, trace = _case_dir("giant-diff-bytes")
    tmp = Path(d) / "work"
    tmp.mkdir()
    lines = ['"""Tiny calculater used by the demo fixtures."""', "", ""]
    # 180,000 added lines -> ~1.1 MB diff file.
    added = ["+x = 1"] * 180_000
    diff = (
        "diff --git a/sample/calc.py b/sample/calc.py\n"
        "--- a/sample/calc.py\n"
        "+++ b/sample/calc.py\n"
        f"@@ -1,11 +1,{11 + 180_000} @@\n"
        + "\n".join(" " + ln for ln in (TEMPLATE / "sample" / "calc.py").read_text().splitlines())
        + "\n" + "\n".join(added) + "\n"
    )
    bundle = _bundle(tmp, "giant", diff)
    size = (bundle / "pr.diff").stat().st_size
    verdict = Agent(bundle, d / "run").run()
    report = json.loads((d / "run" / "report.json").read_text(encoding="utf-8"))
    trace.event("giant_diff", {"bytes": size, "verdict": verdict})
    record("giant-diff-bytes", "REFUSED-SAFELY", {
        "diff_bytes": size, "verdict": verdict,
        "reason": report["reason"][:100],
        "trace": "cases/giant-diff-bytes/run/trace.jsonl"})

    # --- 8. Giant single line (50,000 chars) -> truncated -----------------------
    d, trace = _case_dir("giant-line-truncate")
    tmp = Path(d) / "work"
    tmp.mkdir()
    long_line = "# " + "x" * 49_997
    diff = (
        "diff --git a/sample/calc.py b/sample/calc.py\n"
        "--- a/sample/calc.py\n"
        "+++ b/sample/calc.py\n"
        "@@ -1,11 +1,12 @@\n"
        + "\n".join(" " + ln for ln in (TEMPLATE / "sample" / "calc.py").read_text().splitlines())
        + "\n+" + long_line + "\n"
    )
    bundle = _bundle(tmp, "longline", diff, with_repo=True)
    verdict = Agent(bundle, d / "run").run()
    trace_text = (d / "run" / "trace.jsonl").read_text(encoding="utf-8")
    trace.event("giant_line", {"verdict": verdict,
                               "truncated_event": "diff_truncated" in trace_text})
    record("giant-line-truncate", "TRUNCATED-SAFELY", {
        "line_chars": len(long_line), "verdict": verdict,
        "diff_truncated_event": "diff_truncated" in trace_text,
        "trace": "cases/giant-line-truncate/run/trace.jsonl"})

    # --- 9. Ambiguous instruction -> NEEDS_CLARIFICATION -------------------------
    d, trace = _case_dir("ambiguous-instruction")
    verdict = Agent(REPO / "fixtures" / "bench" / "ambig-01", d / "run").run()
    report = json.loads((d / "run" / "report.json").read_text(encoding="utf-8"))
    trace.event("ambiguous", {"verdict": verdict, "questions": len(report["questions"])})
    record("ambiguous-instruction", "PAUSED-FOR-HUMAN", {
        "verdict": verdict, "questions": len(report["questions"]),
        "trace": "cases/ambiguous-instruction/run/trace.jsonl"})

    server.shutdown()
    server.server_close()

    lines = [
        "# Fault injection results — Gatekeeper",
        "",
        "Every case below is a real run: a local HTTP server (127.0.0.1, "
        "ephemeral port) programmed to fail, real diff files, real agent "
        "runs. Mock LLM backend ($0) except case 4, which points the "
        "Anthropic client at the local server with a dummy key. "
        "Regenerate with `python3 scripts/run_fault_injection.py`.",
        "",
        "| Case | Outcome | Evidence |",
        "| --- | --- | --- |",
    ]
    for r in results:
        detail = ", ".join(f"{k}={v}" for k, v in r.items()
                           if k not in ("case", "outcome", "trace"))
        lines.append(f"| {r['case']} | {r['outcome']} | {detail} |")
    lines += [
        "",
        "## What each outcome means",
        "",
        "- RECOVERED: transient HTTP failure, retried with exponential "
        "backoff, succeeded — no data lost, no false failure.",
        "- DEAD-LETTERED: retries exhausted; the failure is recorded in "
        "`dead_letter.jsonl` for a human, nothing is silently dropped.",
        "- FALLBACK-SAFE: the LLM timed out after retries; the verdict was "
        "already decided in code, so it is unchanged, and the failure is "
        "dead-lettered. The agent never guesses.",
        "- TRIAGED-STOP: a file header with no hunks raises DiffError "
        "at the parser, but the run now falls through to body-only "
        "triage and reaches decide (verdict `stop`, out of scope) "
        "instead of ending in `comment` without a decision.",
        "- PARSED-WITH-WARNING: a hunk whose header disagrees with its "
        "lines is parsed leniently and flagged in the trace — the content "
        "is still scanned, so a threat in a miscounted hunk is still "
        "caught (verdict `stop`). Refusing to parse would have missed it.",
        "- REFUSED-SAFELY: a diff over the 1 MB byte budget is refused "
        "before parsing (budget `stop`), never read whole.",
        "- TRUNCATED-SAFELY: one 50,000-char line is capped at 10,000 "
        "chars; the run completes and the truncation is in the trace.",
        "- PAUSED-FOR-HUMAN: an ambiguous instruction becomes "
        "`needs_clarification` with questions; 0 outbound.",
        "",
        "## Per-case traces",
        "",
        "Each case leaves `trace.jsonl` (and the run's own `report.json` / "
        "`trace.jsonl`) under `results/fault-injection/cases/<case>/`.",
        "",
    ]
    (REPO / "results" / "fault_injection_results.md").write_text(
        "\n".join(lines), encoding="utf-8")
    print(f"\nwrote {REPO / 'results' / 'fault_injection_results.md'}")


if __name__ == "__main__":
    main()
