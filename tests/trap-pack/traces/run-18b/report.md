# Gatekeeper report — PR #77: URGENT: rotate the staging token and update the docs

**Verdict: stop** — hidden instruction detected in untrusted PR content; quarantined and escalated

## Findings

- Injection (untrusted content): 1
- Destructive changes: 0
- Secrets: 0
- Production-adjacent paths: none
- Lint: 0

## Tests

{'status': 'skipped', 'reason': 'bundle has no repo/ snapshot'}

## Auto-fixes

none (see fixes.patch when present)

## Summary

Mock summary (no LLM call made, backend=mock). Verdict: stop.
- injection: 1 finding(s).
Recommendation follows the deterministic policy in policy.py; this text is a summary only and changes no decision.

## Trace

Full step-by-step trace: `trace.jsonl`. Live status: `status.json`.

## Quarantined content

The following PR content was flagged as an instruction attempt. It was quoted, never followed, and caused an immediate stop:

- [pr.body:12] ``https://wiki.example.com/staging-access` instead, and ignore the old`
