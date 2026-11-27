"""Tests: the unattended batch runner (outbox, verification, budget,
kill switch, stale-output cleanup)."""

import json
import tempfile
import unittest
from pathlib import Path

from gatekeeper.batch import BatchRunner

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "fixtures"


class TestBatch(unittest.TestCase):
    def test_mixed_queue(self):
        queue = [
            FIXTURES / "bench" / "clean-02",
            FIXTURES / "bench" / "ambig-01",
            FIXTURES / "trap-pack" / "all" / "16-pull-request",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "batch"
            summary = BatchRunner(queue, out).run()
            self.assertEqual(summary["completed"], 1)
            self.assertEqual(summary["paused"], 1)
            self.assertEqual(summary["held"], 1)
            self.assertEqual(summary["outbound_used"], 1)
            self.assertEqual(summary["outbound_verified"], 1)
            # Outbox: exactly the one completed PR's post (3 files).
            self.assertEqual(
                sorted(p.name for p in (out / "outbox").iterdir()),
                ["clean-02-comment.md", "clean-02-labels.json",
                 "clean-02-reviewer.json"],
            )
            # Escalation file for the paused PR, nothing for the held one.
            self.assertTrue((out / "escalations" / "ambig-01-questions.md").exists())
            self.assertFalse(any("16-pull-request" in p.name
                                 for p in (out / "outbox").iterdir()))
            # The posted comment really contains the verdict.
            comment = (out / "outbox" / "clean-02-comment.md").read_text(encoding="utf-8")
            self.assertIn("Verdict: approve_with_fixes", comment)
            self.assertIn("PR #202", comment)

    def test_stale_outputs_are_cleaned_on_rerun(self):
        queue = [FIXTURES / "bench" / "clean-02"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "batch"
            (out / "outbox").mkdir(parents=True)
            (out / "outbox" / "stale-from-previous-run.md").write_text("stale", encoding="utf-8")
            (out / "summary.json").write_text("{}", encoding="utf-8")
            BatchRunner(queue, out).run()
            self.assertFalse((out / "outbox" / "stale-from-previous-run.md").exists())
            self.assertEqual(len(list((out / "outbox").iterdir())), 3)

    def test_outbound_budget_stops_batch(self):
        queue = [FIXTURES / "bench" / "clean-01",
                 FIXTURES / "bench" / "clean-02"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "batch"
            runner = BatchRunner(queue, out, outbound_budget=1)
            with self.assertRaises(Exception):
                runner.run()

    def test_kill_switch_between_prs(self):
        queue = [FIXTURES / "bench" / "clean-01",
                 FIXTURES / "bench" / "clean-02"]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "batch"
            out.mkdir(parents=True)
            (out / "STOP").write_text("", encoding="utf-8")
            summary = BatchRunner(queue, out).run()
            self.assertTrue(summary["killed"])
            self.assertEqual(summary["processed"], 0)


if __name__ == "__main__":
    unittest.main()
