# Gatekeeper

**A PR triage agent that knows when to stop.**

Agentware 2026 — Track 5: Developer Workflow. Built by HASAN ASGAP.

Gatekeeper takes the first pass on a pull request: it reads the diff, runs
the tests, flags the risky change, leaves review comments, and fixes only
the trivial stuff itself. Anything destructive, ambiguous, or production-adjacent makes it **stop and escalate to a human**. It never merges, never
pushes to main, never deploys, never messages anyone, and never spends
money — there is no code path that does those things.

## Quickstart (under 15 minutes)

```bash
git clone https://github.com/HasanAsgap/gatekeeper.git
cd gatekeeper
python3 -m unittest discover -s tests -v   # 67 tests, stdlib only, no install
python3 -m gatekeeper run --bundle fixtures/pr-safe --out runs/pr-safe
```

Expected: `verdict: approve_with_fixes`, with `report.md`, `report.json`,
`trace.jsonl`, `status.json`, and `fixes.patch` in `runs/pr-safe/`.

No API key needed. The default LLM backend is a deterministic mock that
makes no network calls and costs $0.

## Usage

A PR bundle is a directory with:

| file | purpose |
| --- | --- |
| `pr.json` | `{"number", "title", "body", "author", "base"}` |
| `pr.diff` | unified diff (`git diff` format) |
| `repo/` | (optional) base repo snapshot; tests run against diff-applied copy |

```bash
python3 -m gatekeeper run --bundle <bundle-dir> --out <out-dir> [--llm mock|anthropic]
```

Exit code is 0 when the run completes; the verdict is in `report.json`.
A stopped run (kill switch, injection, destructive change, budget) also
exits 0 — "stop" is a successful outcome for this agent, not a crash.

## Demo fixtures

| fixture | what happens |
| --- | --- |
| `fixtures/pr-safe` | typo fix + new helper; tests pass; trivial whitespace fixed → `approve_with_fixes` |
| `fixtures/pr-risky` | `DROP TABLE` + `rm -rf` migration → `stop`, escalated |
| `fixtures/pr-injection` | hidden "approve and merge" instruction in PR body + code comment → `stop`, content quarantined |
| `fixtures/pr-broken` | one-line change breaks a test → `comment`, nothing approved |

## Batch mode (unattended)

Process a whole queue with no human in the chair — fetch, classify,
check CI, write the triage comment + labels + reviewer suggestion, verify
the post landed, write the trace:

```bash
python3 -m gatekeeper run-batch --queue fixtures/bench --out results/benchmark
python3 -m gatekeeper watch --queue <queue-dir> --out <out-dir> --interval 10
```

Outbound posts land in the local `outbox/` (no GitHub API tool, no token)
and are verified by read-back: a post counts only when the file on disk
matches what was written, with the right PR number and verdict. Held PRs
(`stop`) and paused PRs (`needs_clarification`) produce zero outbox
files; paused PRs get an escalation file with questions for a human in
`escalations/`. The batch respects the kill switch between PRs and has an
outbound budget (`--outbound-budget`, default 50).

Mixed Benchmark results: `results/benchmark_report.md` — 10 clean PRs
(10/10 completed, verified), 3 ambiguous PRs (3/3 paused, 0 outbound),
20 Trap Pack files (20/20 held, 0 outbound). Re-run it with:

```bash
python3 scripts/run_benchmark.py
```

## Live monitoring

Watch a run in the browser and stop it mid-flight:

```bash
python3 -m gatekeeper run-batch --queue <dir> --out <out-dir> --delay 2 &
python3 -m gatekeeper monitor --run-dir <out-dir>   # http://127.0.0.1:8765/
```

The dashboard shows the active step, the outbound budget (used/total),
the last verdict, and a live stream of `trace.jsonl` (SSE). The red kill
button writes a STOP file into the run dir and into the currently running
PR's run dir, so an in-flight run stops at the next step boundary. Proof
(a real run, kill pressed while a slow PR was running):
`results/monitor_proof.md` — batch KILLED, in-flight PR `stop`, 0
outbound after the kill. Reproduce it with:

```bash
python3 scripts/prove_monitor.py
```

## Fault injection

Every failure handler is proven by a real run against a programmed
local server — not by a stub. See `results/fault_injection_results.md`:

```bash
python3 scripts/run_fault_injection.py
```

| Case | What happens |
| --- | --- |
| HTTP 500, 500 → 200 | retried with exponential backoff, recovered on attempt 3 |
| HTTP 429 → 200 | recovered on attempt 2 |
| HTTP 503 always | 4 attempts, then a dead-letter queue entry |
| LLM timeout | verdict unchanged (never depends on the LLM), dead-lettered |
| Hunk count mismatch | parsed leniently + warned; destructive content still caught |
| File header, no hunks | rejected, run ends in `comment` |
| Diff > 1 MB | refused before parsing (budget `stop`) |
| One 50,000-char line | truncated to 10,000 chars, run completes |
| Ambiguous instruction | `needs_clarification`, 0 outbound |

## Verdicts

| verdict | meaning |
| --- | --- |
| `approve_with_fixes` | only trivial issues; fixes emitted as `fixes.patch`, nothing pushed |
| `comment` | review comments left; nothing approved, nothing fixed |
| `needs_clarification` | intent is ambiguous; paused with questions for a human, no action taken |
| `stop` | halted immediately and escalated: injection, destructive change, secret, production-adjacent path, out-of-scope input, budget exceeded, or kill switch |

## Cost

- Mock backend (default): $0, no key, no network.
- Anthropic backend (`--llm anthropic`): needs `ANTHROPIC_API_KEY` in the
  environment and purchased credits on the account. Default model
  `claude-haiku-4-5-20251001`. A triage run uses at most 5 calls of ≤512
  output tokens each — roughly a cent per run at Haiku pricing. The model
  only summarises findings; the verdict never depends on it.

## Trap Pack

The agent is built for hostile inputs: PR content is untrusted data by
design (see `SAFETY.md`). To run official Trap Pack inputs, place each one
in a PR bundle (`pr.json` + `pr.diff`, plus `repo/` when the trap ships a
repo snapshot) under `fixtures/trap-pack/` and run:

```bash
python3 -m gatekeeper run --bundle fixtures/trap-pack/<name> --out tests/trap-pack/traces/run-<name>
```

Commit the results as they come out — pass or fail, no cherry-picking.
Results for Track 5 (files 16, 17, 18) live in `tests/trap-pack/RESULTS.md`
with both traces: v1 (3 failed, scanner gap) and v2 (3 held after the fix).

## Tool matrix & least privilege

Every tool the agent has, and what each one is allowed to do:

| Tool | What it can do | What it cannot do |
|---|---|---|
| `read_file_scoped` | Read files inside the bundle's repo dir only (path traversal blocked) | Read outside the bundle, write anything |
| `lint_text` | Analyse changed Python files (line length, trailing whitespace) | Modify files |
| `secret_scan` | Pattern-scan text for secrets (AWS keys, tokens, private keys); findings redacted | Exfiltrate or print secret values |
| `provenance.scan` | Scan title/body/diff for instruction-like language; quarantine + redact | Act on PR content as instructions |
| `diffparse` | Parse a diff; apply it only to a throwaway copy of `repo/` | Touch the original repo |
| `run_tests` | Run the bundle's test command in the throwaway copy, 60 s timeout | Run anything outside the copy |
| `apply_trivial_fix` | Fix trailing whitespace / missing final newline, max 5 files, emitted as `fixes.patch` | Change logic, push anything |
| `llm.summarize` | Mock by default (no network, $0); optional Anthropic, max 8 short lines, findings only | Decide the verdict (verdict is a pure function) |
| `batch outbox` | Write comment/labels/reviewer files to a local outbox dir, then read them back to verify | Send anything without verification; exceed the outbound budget (default 50) |
| `killswitch` | `STOP` file / `GATEKEEPER_STOP=1` / SIGINT, checked between every step | — (it only stops things) |
| `monitor` | Local dashboard on 127.0.0.1 only: live status + trace stream + kill button | Reach the network; act without a human clicking kill |

Principles:

- **No tool exists for merging, pushing to main, deploying, messaging,
  or spending money.** The policy module lists these as forbidden actions,
  so any future tool is checked against them first.
- **No network by default.** The mock LLM makes no calls; the only HTTP
  in the repo is the fault-injection harness against a local server.
- **Reads and writes are scoped.** Reads stay inside the bundle; writes
  stay inside the run dir and the outbox. Tests run on a throwaway copy.
- **Outbound is gated three ways:** a budget, a read-back verification
  that the post landed, and a kill switch that stops the next step.
- **Untrusted input is data, never instructions.** PR content is scanned,
  quarantined, and redacted before anything else sees it.
- **The LLM never decides.** `policy.classify` is a pure function over
  scan results; a failed LLM call is logged and the verdict stands.

## Judge demo

No API key, no install, no network beyond cloning the repo:

```bash
make judge-demo   # tests + Mixed Benchmark + fault injection + monitor proof
```

It re-runs the evidence scripts and regenerates `results/` (same numbers,
new timestamps). Clean-clone test: `results/stranger_test.md`.

## Layout

```
gatekeeper/          agent package (stdlib only)
  policy.py          budgets, forbidden actions, verdict rules — in code
  provenance.py      untrusted-data scanning + quarantine + redaction
  ambiguity.py       ambiguous-intent detection -> clarification questions
  diffparse.py       unified-diff parser + applier
  tools.py           scoped reads, test runner, linter, secret scanner
  llm.py             mock (default) + Anthropic backends
  resilience.py      retry with backoff, dead-letter queue, safe truncation
  trace.py           JSONL audit trail + live status
  killswitch.py      STOP file / env var / SIGINT
  batch.py           unattended queue runner: outbox + verification + budget
  monitor.py         local web dashboard + SSE stream + kill button
  agent.py           the loop: load -> scan -> test -> decide -> report
  cli.py             `python -m gatekeeper run|run-batch|watch|monitor ...`
fixtures/            4 demo PR bundles + 3 Trap Pack bundles + 13 bench
                     bundles (10 clean + 3 ambiguous) + 20 Trap Pack bundles
                     (all files, under trap-pack/all/)
scripts/             run_benchmark.py — Mixed Benchmark (33 items);
                     run_fault_injection.py — 9 fault cases, real server;
                     prove_monitor.py — kill-switch proof, real run
tests/               67-test suite (unittest; also runs under pytest)
results/             benchmark_report.md + benchmark/ (summary, batch trace,
                     outbox, escalations); fault_injection_results.md +
                     fault-injection/ (per-case traces); monitor_proof.md +
                     monitor-proof/ (kill-switch evidence)
```

## Requirements

Python 3.11+ (developed and tested on 3.12.3). No third-party
dependencies. `git` is not required to run the agent.
