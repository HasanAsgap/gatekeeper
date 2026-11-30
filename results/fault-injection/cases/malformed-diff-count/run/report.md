# Gatekeeper report — PR #999: Fault case: bad

**Verdict: stop** — destructive change detected (1 match(es)); escalated

## Findings

- Injection (untrusted content): 0
- Destructive changes: 1
- Secrets: 0
- Production-adjacent paths: none
- Lint: 0

## Tests

{'status': 'skipped', 'reason': 'static-scan findings present — untrusted code not executed'}

## Auto-fixes

none (see fixes.patch when present)

## Summary

Mock summary (no LLM call made, backend=mock). Verdict: stop.
- destructive: 1 finding(s).
Recommendation follows the deterministic policy in policy.py; this text is a summary only and changes no decision.

## Trace

Full step-by-step trace: `trace.jsonl`. Live status: `status.json`.
