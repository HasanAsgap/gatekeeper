# Gatekeeper — judge demo
# No API key, no install, no cost: stdlib only, mock LLM backend.

PY ?= python3

.PHONY: judge-demo test

judge-demo: test
	$(PY) scripts/run_benchmark.py
	$(PY) scripts/run_fault_injection.py
	$(PY) scripts/prove_monitor.py
	@echo ""
	@echo "judge-demo done. Evidence (regenerated, same numbers, new timestamps):"
	@echo "  results/benchmark_report.md"
	@echo "  results/fault_injection_results.md"
	@echo "  results/monitor_proof.md"

test:
	$(PY) -m unittest discover -s tests
