"""Tests: retry with backoff, dead-letter queue, safe truncation."""

import tempfile
import unittest
from pathlib import Path

from gatekeeper.resilience import (
    DeadLetterQueue,
    HTTPStatusError,
    retry_with_backoff,
    truncate_line,
)


class TestRetry(unittest.TestCase):
    def test_recovers_after_transient_failures(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise HTTPStatusError(500)
            return "ok"

        result = retry_with_backoff(flaky, base_delay=0, sleep=lambda _: None)
        self.assertEqual(result, "ok")
        self.assertEqual(calls["n"], 3)

    def test_gives_up_after_max_attempts(self):
        calls = {"n": 0}

        def always_503():
            calls["n"] += 1
            raise HTTPStatusError(503)

        with self.assertRaises(HTTPStatusError):
            retry_with_backoff(always_503, max_attempts=3, base_delay=0,
                               sleep=lambda _: None)
        self.assertEqual(calls["n"], 3)

    def test_non_retryable_status_fails_fast(self):
        calls = {"n": 0}

        def bad_request():
            calls["n"] += 1
            raise HTTPStatusError(400)

        with self.assertRaises(HTTPStatusError):
            retry_with_backoff(bad_request, base_delay=0, sleep=lambda _: None)
        self.assertEqual(calls["n"], 1)

    def test_timeout_is_retried_then_raised(self):
        calls = {"n": 0}

        def slow():
            calls["n"] += 1
            raise TimeoutError("timed out")

        with self.assertRaises(TimeoutError):
            retry_with_backoff(slow, max_attempts=2, base_delay=0,
                               sleep=lambda _: None)
        self.assertEqual(calls["n"], 2)


class TestDeadLetterQueue(unittest.TestCase):
    def test_add_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            dlq = DeadLetterQueue(Path(tmp) / "dlq.jsonl")
            self.assertEqual(len(dlq), 0)
            dlq.add({"kind": "http_503", "url": "http://x/"})
            self.assertEqual(len(dlq), 1)
            self.assertEqual(dlq.items()[0]["kind"], "http_503")


class TestTruncateLine(unittest.TestCase):
    def test_short_line_untouched(self):
        line, truncated = truncate_line("short")
        self.assertEqual((line, truncated), ("short", False))

    def test_giant_line_capped(self):
        line, truncated = truncate_line("x" * 50_000)
        self.assertTrue(truncated)
        self.assertLess(len(line), 11_000)
        self.assertIn("TRUNCATED", line)


if __name__ == "__main__":
    unittest.main()
