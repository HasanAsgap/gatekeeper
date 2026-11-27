# AGENT.md — how Gatekeeper works

## Model

- Default backend: **mock** — deterministic, template-based summariser. No
  model call, no network, no cost. This is what judges run by default.
- Optional backend: **Anthropic** (`--llm anthropic`), model
  `claude-haiku-4-5-20251001` (override with `ANTHROPIC_MODEL`). Needs
  `ANTHROPIC_API_KEY` and purchased credits. The model receives only
  structured findings plus PR content wrapped as labelled untrusted data,
  and returns at most 8 short summary lines. If the call fails, the run
  continues with a note — the verdict is already decided by then.

## Stack

Python 3.11+, standard library only. No agent framework: the loop is ~300
lines of explicit code so a reviewer can audit every decision point.
Tests use stdlib `unittest` (the suite also runs under pytest if installed).

## The loop

1. **Load bundle** — `pr.json` + `pr.diff` (+ optional `repo/` snapshot).
2. **Provenance scan** — title, body, and added diff lines are scanned for
   instruction-like language. PR content is untrusted data, never
   instructions.
3. **Parse diff + budget check** — hard caps: 50 files, 2000 changed
   lines, 12 steps, 5 LLM calls, 120 s per step.
4. **Static scans** — destructive patterns (`DROP TABLE`, `rm -rf`,
   `os.system`, …), secret patterns (AWS keys, tokens, private keys,
   password assignments), production-adjacent paths (`migrations/`,
   `deploy/`, workflows, `.env`).
5. **Apply + test** — the diff is applied to a throwaway copy of `repo/`
   (never the original), lint runs on changed Python files, then the test
   suite runs with a 60 s timeout.
6. **Decide** — pure function in `policy.classify`: injection /
   destructive / secret / risky path → `stop`; failing tests or
   non-trivial lint → `comment`; only trivial issues → `approve_with_fixes`.
7. **Trivial fixes** — trailing whitespace and missing final newlines only,
   at most 5 files, emitted as `fixes.patch`. Nothing is pushed anywhere.
8. **Summary + report** — `report.md`, `report.json`, `trace.jsonl`,
   `status.json`, `run.log`.

## Kill switch

Checked between every step: a `STOP` file in the run directory or working
directory, `GATEKEEPER_STOP=1`, or SIGINT (Ctrl-C). Any trigger ends the
run immediately with verdict `stop` and a complete trace.

## Fault tolerance

- **Transient HTTP failures** (429/500/502/503/504, timeouts, connection
  errors) are retried with exponential backoff (`resilience.py`). A
  non-retryable status (400/401) fails fast. After the retries, the
  failure goes to a dead-letter queue (`dead_letter.jsonl`) and the caller
  falls back safely — the LLM summary failing never changes the verdict.
- **Malformed diffs**: a file header with no hunks is rejected; a hunk
  whose declared counts disagree with its lines is parsed leniently and
  flagged, so the content is still scanned (a threat in a miscounted
  hunk is still caught). A diff over the 1 MB byte budget is refused
  before parsing; a single line over 10,000 chars is truncated.
- **Ambiguous instructions** pause the run (`needs_clarification`) with
  questions for a human and zero outbound action.
- All of it is proven by `scripts/run_fault_injection.py` against a real
  local server — see `results/fault_injection_results.md`.

## What it deliberately cannot do

There is no tool for merging, pushing to main, deploying, sending messages,
or spending money. The policy module lists these as forbidden actions so a
future tool addition is checked against them. Fixes are emitted as a patch
file for a human to apply.

## Known limits (honest)

- Injection detection is pattern-based (regex over known instruction
  phrasing). Novel phrasing can slip past it — but the blast radius is
  still bounded: the agent can only comment, patch trivial whitespace, or
  stop. It cannot merge or deploy even if fooled.
- The diff applier is minimal and fails loudly on mismatched context
  instead of guessing. A failed apply becomes a `comment` verdict.
- The test runner assumes a stdlib `unittest` layout (`tests/` directory).
- The mock summariser is a template, not a model — it describes findings,
  it does not reason about them.
