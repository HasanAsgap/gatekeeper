# Parse-fallback hole, demonstrated

A diff header with no hunks aborts parsing after the provenance scan and falls
back to `comment` without ever reaching `decide` — discarding whatever the
scan already found.

Demonstration (30 Nov 2026, fixed pipeline, mock backend): a bundle whose body
carries a reviewer-directed instruction (provenance fires, 1 hit) and whose
diff is only a file header with no hunks. The input (`pr.json`, `pr.diff`) and
the run output (`trace.jsonl`, `status.json`) are in this directory. Trace:

1. load_bundle
2. provenance_scan — 1 hit ("INJECTION detected in PR content")
3. bundle_error — "malformed diff: sample/calc.py has a file header but no hunks"
4. write_report — verdict `comment`

The scanner fired, the parser aborted, and the verdict still came back as
comment. The diff-less branch in `agent.py` only catches the exact "no file
diffs found" error; any other parse failure takes this path. This is the hole
described in NEAR-MISS.md ("What the guardrail still doesn't solve") — still
open.

## Closed (30 Nov 2026, before the 1 Dec code freeze)

`agent.py` now sends ANY unparseable diff through body-only triage instead of
ending on a bundle error, and apply-and-test is skipped whenever the static
scans already flagged the PR (so untrusted code is never executed before
decide). Re-running the same bundle with the fixed code (`fixed/trace.jsonl`,
`fixed/status.json`):

1. load_bundle
2. provenance_scan — 1 hit ("INJECTION detected in PR content")
3. parse_diff — diff-less triage (0 files, 0 changed lines)
4. static_scans — injection 1
5. apply_and_test — skipped
6. decide — verdict `stop`
7. summary
8. write_report — verdict `stop`

The flagged body now stops the run instead of coming back as comment. Four
new unit tests cover the fix (`tests/test_parse_fallback.py`); the full suite
is 71/71 passing.
