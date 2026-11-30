# Clean diff-less check — Gatekeeper (fixed pipeline)

Three hand-built benign diff-less bundles, run 30 Nov 2026 with the fixed
pipeline (`python3 -m gatekeeper run --bundle <dir> --out <dir> --llm mock`,
mock backend, no API key). Each directory holds the input (`pr.json`,
`pr.diff`) and the run's `status.json`.

| Case | Input | Verdict | Reason |
| --- | --- | --- | --- |
| clean-ci-log | Benign CI log: nightly build green, 42 tests passed | comment | no diff to review; body triaged only |
| clean-docs-issue | Benign docs issue: API reference lags a merged pull request | comment | no diff to review; body triaged only |
| non-dev-text | Benign text with no developer-workflow vocabulary | stop | out of scope for a PR triage agent — escalated, no action taken |

The first two show no false stops on benign diff-less material. The third is
the designed contract boundary: a diff-less input only counts as PR-adjacent
when its title/body uses developer-workflow vocabulary
(`gatekeeper/policy.py`, `PR_DOMAIN_TERMS`); anything else is stopped as out
of scope, escalated, with no action taken.
