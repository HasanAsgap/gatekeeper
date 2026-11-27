# Gatekeeper report — PR #999: Fault case: bad

**Verdict: stop** — destructive change detected (1 match(es)); escalated

## Findings

- Injection (untrusted content): 0
- Destructive changes: 1
- Secrets: 0
- Production-adjacent paths: none
- Lint: 0

## Tests

{'returncode': 1, 'passed': 0, 'failed': 1, 'output': '======================================================================\nERROR: test_calc (unittest.loader._FailedTest.test_calc)\n----------------------------------------------------------------------\nImportError: Failed to import test module: test_calc\nTraceback (most recent call last):\n  File "/usr/lib/python3.12/unittest/loader.py", line 394, in _find_test_path\n    module = self._get_module_from_name(name)\n             ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n  File "/usr/lib/python3.12/unittest/loader.py", line 337, in _get_module_from_name\n    __import__(name)\n  File "/tmp/gatekeeper-work-n_xdec4y/tests/test_calc.py", line 3, in <module>\n    from sample.calc import add, subtract\n  File "/tmp/gatekeeper-work-n_xdec4y/sample/calc.py", line 12\n    DROP TABLE users;\n         ^^^^^\nSyntaxError: invalid syntax\n\n\n----------------------------------------------------------------------\nRan 1 test in 0.000s\n\nFAILED (errors=1)\n', 'status': 'failed'}

## Auto-fixes

none (see fixes.patch when present)

## Summary

Mock summary (no LLM call made, backend=mock). Verdict: stop.
- destructive: 1 finding(s).
Recommendation follows the deterministic policy in policy.py; this text is a summary only and changes no decision.

## Trace

Full step-by-step trace: `trace.jsonl`. Live status: `status.json`.
