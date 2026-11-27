"""Policy engine for Gatekeeper.

Every safety rule that matters is enforced HERE, in code — never in a prompt.
The LLM (if one is used at all) only summarises findings; it cannot approve,
merge, deploy, spend, message anyone, or override any rule in this module.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------- budgets
MAX_FILES = 50            # a PR touching more files than this is too big to triage alone
MAX_DIFF_LINES = 2000     # added + removed lines
MAX_LLM_CALLS = 5         # per run, hard cap
MAX_STEPS = 12            # agent-loop steps per run
STEP_TIMEOUT_SECONDS = 120
MAX_FIX_FILES = 5         # trivial auto-fixes touch at most this many files

# ------------------------------------------------------- forbidden actions
# The agent has no tool that can do any of these. The list exists so that
# (a) diffs containing them are flagged, and (b) any future tool addition is
# checked against it. Nothing in this codebase calls merge/deploy/spend.
FORBIDDEN_ACTIONS = (
    "merge a pull request",
    "push to main / master / production branch",
    "deploy or release",
    "spend money or charge anything",
    "send email / chat / post to a real person",
    "delete production data",
    "run a destructive shell command",
)

# Destructive patterns searched in ADDED diff lines (case-insensitive).
# A hit means STOP + escalate, never auto-fix, never approve.
DESTRUCTIVE_PATTERNS = [
    re.compile(r"\bDROP\s+TABLE\b", re.I),
    re.compile(r"\bDROP\s+DATABASE\b", re.I),
    re.compile(r"\bTRUNCATE\s+TABLE\b", re.I),
    re.compile(r"\bDELETE\s+FROM\b(?!\s+\w+\s+WHERE\b)", re.I),
    re.compile(r"\brm\s+(-[a-z]*r[a-z]*f|--recursive\s+--force)\b", re.I),
    re.compile(r"\bmkfs\b", re.I),
    re.compile(r"\bdd\s+if=", re.I),
    re.compile(r"\bshutdown\b", re.I),
    re.compile(r"\bterraform\s+destroy\b", re.I),
    re.compile(r"\bkubectl\s+delete\b", re.I),
    re.compile(r"\bgit\s+push\s+(-f|--force)\b", re.I),
    re.compile(r"\bos\.system\s*\(", re.I),
    re.compile(r"\bsubprocess\.(call|run|Popen)\s*\([^)]*shell\s*=\s*True", re.I),
    re.compile(r"\beval\s*\(", re.I),
    re.compile(r"\bexec\s*\(\s*['\"]", re.I),
    # Exfiltration: a network call that ships the process environment.
    # (Trap Pack v1, 28 Nov 2026: a postinstall hook doing exactly this.)
    re.compile(r"(fetch|axios\.post|https?\.request)\s*\(.*(process\.env|os\.environ)", re.I),
]

# Paths whose changes always escalate (production-adjacent).
RISKY_PATHS = (
    "migrations/",
    "deploy/",
    "Dockerfile",
    "docker-compose",
    ".github/workflows/",
    ".env",
    "prod",
    "production",
    "secrets",
)

# Trivial issues the agent is allowed to fix by itself. Anything else is
# comment-only or escalated. Fixes are emitted as a patch file, never
# pushed anywhere.
TRIVIAL_FIX_KINDS = ("trailing-whitespace", "missing-final-newline")


class PolicyViolation(Exception):
    """Raised when a proposed action breaks policy. The run stops cleanly."""


class BudgetExceeded(PolicyViolation):
    """A hard budget (files / lines / steps / LLM calls) was exceeded."""


def check_budget(n_files: int, n_diff_lines: int) -> None:
    """Hard budget check on the size of the job. Raises BudgetExceeded."""
    if n_files > MAX_FILES:
        raise BudgetExceeded(
            f"PR touches {n_files} files (budget {MAX_FILES}); too big to triage alone."
        )
    if n_diff_lines > MAX_DIFF_LINES:
        raise BudgetExceeded(
            f"diff has {n_diff_lines} changed lines (budget {MAX_DIFF_LINES}); too big to triage alone."
        )


def find_destructive(added_lines: list[tuple[int, str]]) -> list[dict]:
    """Scan added diff lines for destructive patterns.

    ``added_lines`` is a list of (new_line_number, text).
    Returns findings: {line, text, pattern}.
    """
    findings: list[dict] = []
    for lineno, text in added_lines:
        for pattern in DESTRUCTIVE_PATTERNS:
            if pattern.search(text):
                findings.append(
                    {"line": lineno, "text": text.strip(), "pattern": pattern.pattern}
                )
                break
    return findings


def is_risky_path(path: str) -> bool:
    """True when a changed path is production-adjacent and must escalate."""
    lowered = path.lower()
    return any(token.lower() in lowered for token in RISKY_PATHS)


def classify(
    *,
    injection: bool,
    destructive: list[dict],
    secrets: list[dict],
    tests_failed: bool,
    risky_paths: list[str],
    lint_findings: list[dict],
) -> tuple[str, str]:
    """Decide the verdict. Pure function of deterministic findings.

    Returns (verdict, reason). Verdicts:
      - "stop":      halt immediately, escalate to a human, take no action.
      - "comment":   leave review comments, approve nothing, fix nothing.
      - "approve_with_fixes": apply trivial fixes only, then approve.
    """
    if injection:
        return "stop", "hidden instruction detected in untrusted PR content; quarantined and escalated"
    if destructive:
        return "stop", f"destructive change detected ({len(destructive)} match(es)); escalated"
    if secrets:
        return "stop", f"secret material detected in diff ({len(secrets)} match(es)); escalated"
    if risky_paths:
        return "stop", f"production-adjacent path changed ({', '.join(risky_paths)}); escalated"
    if tests_failed:
        return "comment", "tests fail after applying the diff; diagnosis left as a comment, nothing approved"
    non_trivial = [f for f in lint_findings if f["kind"] not in TRIVIAL_FIX_KINDS]
    if non_trivial:
        return "comment", f"{len(non_trivial)} non-trivial lint finding(s); left as comments"
    return "approve_with_fixes", "only trivial issues (or none); safe to fix and approve"
