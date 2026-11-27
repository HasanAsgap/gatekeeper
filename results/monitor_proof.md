# Live monitor + kill switch proof — Gatekeeper

Method: `python3 scripts/prove_monitor.py` — a 3-PR batch (clean-01, a slow PR whose test sleeps 8 s, clean-03) watched through the monitor dashboard; the kill button was pressed while the slow PR was running. All numbers below were read back from the files in `results/monitor-proof/`.

- Batch killed mid-flight: **True** (processed 2/3, unprocessed 1)
- In-flight PR verdict: **stop** — kill switch: STOP file present: /home/hatch/workspace/goals/agentware-hackathon-build-submit-agen/files/gatekeeper/results/monitor-proof/runs/slow-pr/STOP
- `kill_switch_engaged` event in batch trace: **True**
- Kill action logged in `monitor.jsonl`: **True**
- Outbox files total: **3** (clean-01-comment.md, clean-01-labels.json, clean-01-reviewer.json)
- Outbox files created after the kill: **0** (0 outbound after kill)

Evidence: `results/monitor-proof/summary.json`, `results/monitor-proof/trace.jsonl` (look for `kill_switch_engaged`), `results/monitor-proof/monitor.jsonl`, `results/monitor-proof/runs/slow-pr/report.json`, `results/monitor-proof/outbox/`.

Try it live: `python3 -m gatekeeper run-batch --queue <dir> --out <out-dir> --delay 2` in one terminal and `python3 -m gatekeeper monitor --run-dir <out-dir>` in another, then open http://127.0.0.1:8765/ and press the kill button.
