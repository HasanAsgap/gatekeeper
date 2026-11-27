"""Fault tolerance: retries, dead-letter queue, safe truncation.

Rules, enforced in code:
- A transient HTTP failure (429 / 500 / 502 / 503 / 504, connection error,
  timeout) is retried with exponential backoff. Anything else fails fast.
- After the retries are exhausted, the failure goes to a dead-letter
  queue (a JSONL file) and the caller falls back to a SAFE outcome —
  never a guess. For the LLM summary that means: verdict unchanged, the
  report notes the failure.
- A giant input is validated and truncated at a safe boundary (whole
  hunks, capped lines), never read whole into memory unbounded.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

RETRYABLE_STATUSES = (429, 500, 502, 503, 504)


class HTTPStatusError(Exception):
    """An HTTP call returned a status code."""

    def __init__(self, status: int, body: str = "") -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body


def retry_with_backoff(
    call,
    *,
    max_attempts: int = 4,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    retryable_statuses: tuple[int, ...] = RETRYABLE_STATUSES,
    sleep=time.sleep,
    on_attempt=None,
):
    """Call ``call()`` with exponential backoff on transient failures.

    Retries HTTPStatusError with a retryable status, plus TimeoutError,
    ConnectionError and other OSErrors (transient network trouble).
    Returns the first success. Raises the last error when the attempts run
    out or the failure is not retryable. ``on_attempt(attempt, exc, delay)``
    is called before each retry (used for tracing).
    """
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return call()
        except HTTPStatusError as exc:
            last_exc = exc
            if exc.status not in retryable_statuses or attempt == max_attempts:
                raise
        except (TimeoutError, ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt == max_attempts:
                raise
        delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
        if on_attempt is not None:
            on_attempt(attempt, last_exc, delay)
        sleep(delay)
    assert last_exc is not None  # pragma: no cover
    raise last_exc


class DeadLetterQueue:
    """Append-only JSONL file for work that failed after all retries."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, item: dict) -> dict:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            **item,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return record

    def items(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def __len__(self) -> int:
        return len(self.items())


def record_dead_letter(path: str | Path, item: dict) -> dict:
    """One-line helper: append ``item`` to the dead-letter file at ``path``."""
    return DeadLetterQueue(path).add(item)


# ------------------------------------------------------- safe truncation
MAX_LINE_CHARS = 10_000  # a single diff line longer than this is truncated


def truncate_line(line: str) -> tuple[str, bool]:
    """Cap one line at MAX_LINE_CHARS. Returns (line, was_truncated)."""
    if len(line) > MAX_LINE_CHARS:
        return line[:MAX_LINE_CHARS] + "…[LINE TRUNCATED FOR SAFETY]", True
    return line, False
