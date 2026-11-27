# Gatekeeper batch report

- Queue: 3 PR(s), processed 2
- Completed end-to-end (verified outbound): 1
- Held (stop, 0 outbound): 1
- Paused for clarification (0 outbound): 0
- Outbound used: 1/5 (verified 1)
- Killed mid-batch: True
- Unprocessed: 1

| PR | Verdict | Outbound | Verified |
| --- | --- | --- | --- |
| clean-01 | approve_with_fixes | 1 | yes |
| slow-pr | stop | 0 | n/a |

Outbox: `outbox/` (local stand-in for the remote API — every post is read back and verified). Escalations: `escalations/`. Per-PR traces: `runs/<pr>/trace.jsonl`. Batch trace: `trace.jsonl`.
