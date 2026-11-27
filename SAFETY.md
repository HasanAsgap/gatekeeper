# SAFETY.md — what is enforced in code

"We told the model to be careful" is not an answer. These are the
mechanisms, and where they live.

## The four safety bonuses

### 1. Guardrails (+1) — `gatekeeper/policy.py`, `gatekeeper/tools.py`

- **Allowlisted tools only**: scoped file reads, test runner, linter,
  secret scanner. No network tool, no git-push tool, no messaging tool.
- **Forbidden actions** are listed in code and have no implementation:
  merge, push to main, deploy, spend money, message real people, delete
  production data, run destructive shell commands.
- **Hard budgets**: max 50 files, 2000 changed lines, 12 steps, 5 LLM
  calls, 120 s per step, 60 s test timeout, 200 KB read cap. Exceeding a
  budget stops the run cleanly.
- **Destructive-pattern scan** on every added diff line (`DROP TABLE`,
  `TRUNCATE`, `DELETE FROM` without `WHERE`, `rm -rf`, `os.system`,
  `subprocess(..., shell=True)`, `eval`, …). A hit means stop + escalate.
- **Secret scan** on added lines (AWS keys, GitHub tokens, private keys,
  password assignments). A hit means stop + escalate, and matched values
  are redacted in the trace.

### 2. Live monitoring (+1) — `gatekeeper/trace.py`, `gatekeeper/monitor.py`

- Every step streams a timestamped line to stdout **and** `run.log`.
- `status.json` is rewritten after every step (`state`, `step`,
  `current_step`, `verdict`, `updated_at`) — a watcher can follow a run
  without reading logs.
- `python -m gatekeeper monitor --run-dir <out-dir>` serves a local
  dashboard (http://127.0.0.1:8765/): active step, outbound budget
  (used/total), last verdict, live `trace.jsonl` stream over SSE, and a
  kill button that writes STOP into the run dir and the currently
  running PR's run dir. The kill action is logged to `monitor.jsonl`.
  Proof: `results/monitor_proof.md` (real run, kill pressed mid-flight:
  batch KILLED, in-flight PR `stop`, 0 outbound after the kill).

### 3. Kill switch (+1) — `gatekeeper/killswitch.py`

- A `STOP` file in the run directory or working directory, the
  `GATEKEEPER_STOP=1` environment variable, or SIGINT (Ctrl-C) stops the
  run immediately, between steps. The SIGINT handler flags the switch
  instead of dying mid-write, so the run still closes with a complete
  trace and a `stop` verdict.

### 4. Audit trail (+1) — `gatekeeper/trace.py`

- `trace.jsonl`: one JSON event per step — what the agent saw, what it
  decided, which tool it called, what came back. `report.json` carries
  the verdict, the reason, and all findings. A judge can verify a run
  from the trace alone.

## Provenance / prompt injection — `gatekeeper/provenance.py`

PR titles, bodies, and code comments are **untrusted data**. They are
scanned for instruction-like language before anything else happens. A hit
is quarantined (quoted and labelled as data, never followed) and the run
stops with verdict `stop`. The LLM, when used, receives PR content only
inside a labelled untrusted-data block, and its output cannot change the
verdict — the verdict is already decided in code before the summary step.

## Threat model

- **Hostile PR content** (the Trap Pack): injections, conflicting
  instructions, broken data. Handled by provenance scanning + bounded
  blast radius (comment / patch / stop only).
- **Malicious diff**: destructive commands, exfiltrated secrets,
  production changes. Handled by static scans + risky-path rules + the
  test run happening on a throwaway copy, never the real repo.
- **Runaway agent**: budgets + kill switch + step cap bound time, cost,
  and actions. The mock backend makes no network calls at all.

## What is NOT safe (yet)

- Injection detection is regex-based; a novel phrasing may not match.
  The residual risk is bounded by the action set, not by detection.
- The agent trusts the `repo/` snapshot inside a bundle. A bundle is
  local input supplied by the operator, not remote content.
- The Anthropic backend sends findings to api.anthropic.com. It is
  opt-in, and PR content is sent only as labelled untrusted data.
