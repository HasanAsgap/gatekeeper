# Stranger test — clean-clone verification

A stranger (or a judge) with only this repo, no API key, no install, no
prior context, should be able to verify every claim in under 15 minutes.
This file records the actual test of that path.

## Test performed

- **When:** 28 Nov 2026 ~03:23 WIB (20:23 UTC)
- **How:** `git clone https://github.com/HasanAsgap/gatekeeper.git` into
  `/tmp/fresh-test/gatekeeper` (fresh directory, nothing copied from the
  author's machine), then `make judge-demo` — the only command needed.
- **HEAD tested:** `22d6180` ("Milestone 5 (part 1): tool matrix +
  least-privilege principles in README, make judge-demo")

## Results (all measured, from the fresh clone)

| Check | Result |
|---|---|
| `make judge-demo` total time | **28.8 s** (clone excluded; README <15 min target met) |
| Test suite (`python3 -m unittest discover -s tests`) | **67/67 pass, OK** (2.4 s) |
| Mixed Benchmark | **10/10 clean** verified, **3/3 paused**, **20/20 Trap Pack held**, outbound 10/50, 10 verified |
| Fault injection (9 cases) | **9/9 proven** — 500/429 recovered, 503 dead-lettered, LLM timeout fallback-safe, malformed diff handled, giant diff refused/truncated, ambiguous paused |
| Monitor proof | **Batch KILLED** mid-flight, in-flight PR `stop`, **0 outbound after kill** |
| API key / install / network needed | **None** — stdlib only, mock LLM backend, $0 |

## Notes

- `make judge-demo` regenerates the evidence files under `results/`
  (same numbers, new timestamps). In the fresh clone this showed as 56
  modified files in `git status` — all timestamp churn inside trace
  files and run logs; the headline numbers in `summary.json` and the
  `.md` reports are identical to the committed ones.
- The monitor proof binds an ephemeral port, so it works on any machine
  without port conflicts.
