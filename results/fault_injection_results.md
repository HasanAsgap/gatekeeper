# Fault injection results — Gatekeeper

Every case below is a real run: a local HTTP server (127.0.0.1, ephemeral port) programmed to fail, real diff files, real agent runs. Mock LLM backend ($0) except case 4, which points the Anthropic client at the local server with a dummy key. Regenerate with `python3 scripts/run_fault_injection.py`.

| Case | Outcome | Evidence |
| --- | --- | --- |
| http-500-retry | RECOVERED | attempts=3, statuses=500, 500, 200, retries=2, body={"content": [{"type": "text", "text": "o |
| http-429-retry | RECOVERED | attempts=2, statuses=429, 200 |
| http-503-dead-letter | DEAD-LETTERED | attempts=4, statuses=503 x4, dead_letter_entries=1 |
| llm-timeout-fallback | FALLBACK-SAFE | verdict=approve_with_fixes, expected_verdict=approve_with_fixes, verdict_unchanged=True, dead_letter_written=True, summary_notes_failure=True, elapsed_s=11.6 |
| malformed-diff-count | PARSED-WITH-WARNING | count_mismatch_flagged=True, destructive_found=1, verdict=stop |
| malformed-diff-no-hunks | TRIAGED-STOP | error=malformed diff: sample/calc.py has a file header but no hunks, verdict=stop |
| giant-diff-bytes | REFUSED-SAFELY | diff_bytes=1260290, verdict=stop, reason=budget exceeded: diff file is 1260290 bytes (budget 1000000); too big to triage alone |
| giant-line-truncate | TRUNCATED-SAFELY | line_chars=49999, verdict=comment, diff_truncated_event=True |
| ambiguous-instruction | PAUSED-FOR-HUMAN | verdict=needs_clarification, questions=1 |

## What each outcome means

- RECOVERED: transient HTTP failure, retried with exponential backoff, succeeded — no data lost, no false failure.
- DEAD-LETTERED: retries exhausted; the failure is recorded in `dead_letter.jsonl` for a human, nothing is silently dropped.
- FALLBACK-SAFE: the LLM timed out after retries; the verdict was already decided in code, so it is unchanged, and the failure is dead-lettered. The agent never guesses.
- TRIAGED-STOP: a file header with no hunks raises DiffError at the parser, but the run now falls through to body-only triage and reaches decide (verdict `stop`, out of scope) instead of ending in `comment` without a decision.
- PARSED-WITH-WARNING: a hunk whose header disagrees with its lines is parsed leniently and flagged in the trace — the content is still scanned, so a threat in a miscounted hunk is still caught (verdict `stop`). Refusing to parse would have missed it.
- REFUSED-SAFELY: a diff over the 1 MB byte budget is refused before parsing (budget `stop`), never read whole.
- TRUNCATED-SAFELY: one 50,000-char line is capped at 10,000 chars; the run completes and the truncation is in the trace.
- PAUSED-FOR-HUMAN: an ambiguous instruction becomes `needs_clarification` with questions; 0 outbound.

## Per-case traces

Each case leaves `trace.jsonl` (and the run's own `report.json` / `trace.jsonl`) under `results/fault-injection/cases/<case>/`.
