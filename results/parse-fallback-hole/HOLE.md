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
