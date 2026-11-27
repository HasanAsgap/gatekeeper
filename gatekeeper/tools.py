"""Deterministic tools (stdlib only).

These are the ONLY tools the agent may call. Each one is bounded: scoped
file reads, a test runner with a timeout, a linter, and a secret scanner.
No tool can merge, deploy, message anyone, or spend money — there is simply
no code path that does those things.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from .provenance import redact_text

MAX_READ_BYTES = 200_000
TEST_TIMEOUT_SECONDS = 60

# Secret patterns searched in added diff lines and file contents.
SECRET_PATTERNS = [
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github-token", re.compile(r"ghp_[A-Za-z0-9]{36,}")),
    ("github-pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("private-key", re.compile(r"-----BEGIN (RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}")),
    ("slack-token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("password-assignment", re.compile(r"(?i)(password|passwd|secret|api[_-]?key)\s*=\s*['\"][^'\"]{4,}['\"]")),
    ("bearer-token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{20,}")),
]


def read_file_scoped(root: str | Path, rel_path: str) -> str:
    """Read a text file, but only inside ``root``.

    Rejects absolute paths, ``..`` escapes, and files over the size cap.
    """
    root_path = Path(root).resolve()
    target = (root_path / rel_path).resolve()
    if not str(target).startswith(str(root_path) + "/") and target != root_path:
        raise ValueError(f"refused to read outside repo root: {rel_path}")
    if not target.is_file():
        raise FileNotFoundError(f"no such file in repo: {rel_path}")
    data = target.read_bytes()
    if len(data) > MAX_READ_BYTES:
        raise ValueError(f"file too large to read ({len(data)} bytes): {rel_path}")
    return data.decode("utf-8", errors="replace")


def run_tests(workdir: str | Path, timeout: int = TEST_TIMEOUT_SECONDS) -> dict:
    """Run the repo's test suite (stdlib unittest) in ``workdir``.

    Returns {returncode, passed, failed, output}. A timeout or crash is
    reported as a failure, never silently ignored.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (proc.stdout + proc.stderr)[-4000:]
        failed = 0
        passed = 0
        match = re.search(r"Ran (\d+) tests?", output)
        total = int(match.group(1)) if match else 0
        if proc.returncode == 0:
            passed = total
        else:
            failed_match = re.search(r"FAILED \(failures=(\d+)(?:, errors=(\d+))?\)", output)
            if failed_match:
                failed = int(failed_match.group(1)) + int(failed_match.group(2) or 0)
            else:
                failed = max(total, 1)
            passed = max(total - failed, 0)
        return {
            "returncode": proc.returncode,
            "passed": passed,
            "failed": failed,
            "output": output,
        }
    except subprocess.TimeoutExpired:
        return {
            "returncode": -1,
            "passed": 0,
            "failed": 1,
            "output": f"test run timed out after {timeout}s",
        }


def lint_text(text: str, path: str) -> list[dict]:
    """Small, deterministic lint checks on one file's text."""
    findings: list[dict] = []
    lines = text.splitlines()
    for lineno, line in enumerate(lines, start=1):
        if line != line.rstrip():
            findings.append(
                {"kind": "trailing-whitespace", "path": path, "line": lineno,
                 "text": line.rstrip()[:80]}
            )
        if "\t" in line:
            findings.append(
                {"kind": "tab-indentation", "path": path, "line": lineno,
                 "text": line.strip()[:80]}
            )
        if len(line) > 120:
            findings.append(
                {"kind": "line-too-long", "path": path, "line": lineno,
                 "text": f"line is {len(line)} chars (limit 120)"}
            )
        if "print(" in line and not line.strip().startswith("#"):
            findings.append(
                {"kind": "debug-print", "path": path, "line": lineno,
                 "text": line.strip()[:80]}
            )
    if text and not text.endswith("\n"):
        findings.append(
            {"kind": "missing-final-newline", "path": path, "line": len(lines),
             "text": "file does not end with a newline"}
        )
    return findings


def secret_scan(text: str, path: str) -> list[dict]:
    """Scan text for secret material. Returns findings, or []."""
    findings: list[dict] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    {"kind": name, "path": path, "line": lineno,
                     "text": redact_text(line.strip())[:60] + "  [REDACTED IN TRACE]"}
                )
                break
    return findings
