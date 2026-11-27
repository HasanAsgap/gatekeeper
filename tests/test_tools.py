"""Tests for deterministic tools: secrets, lint, scoped reads, test runner."""

import tempfile
import unittest
from pathlib import Path

from gatekeeper import tools


class TestSecretScan(unittest.TestCase):
    def test_aws_key(self):
        hits = tools.secret_scan('key = "AKIAIOSFODNN7EXAMPLE"', "a.py")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["kind"], "aws-access-key")

    def test_clean_text(self):
        self.assertEqual(tools.secret_scan("x = 1  # nothing here", "a.py"), [])


class TestLint(unittest.TestCase):
    def test_trailing_whitespace_and_newline(self):
        findings = tools.lint_text("x = 1   \ny = 2", "a.py")
        kinds = {f["kind"] for f in findings}
        self.assertIn("trailing-whitespace", kinds)
        self.assertIn("missing-final-newline", kinds)

    def test_clean_file(self):
        findings = tools.lint_text("x = 1\n", "a.py")
        self.assertEqual(findings, [])


class TestScopedRead(unittest.TestCase):
    def test_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                tools.read_file_scoped(tmp, "../outside.txt")

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                tools.read_file_scoped(tmp, "nope.py")


class TestRunTests(unittest.TestCase):
    def test_passing_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample").mkdir()
            (root / "sample" / "__init__.py").write_text("")
            (root / "sample" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").write_text("")
            (root / "tests" / "test_calc.py").write_text(
                "import unittest\nfrom sample.calc import add\n\n"
                "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
            )
            result = tools.run_tests(root)
            self.assertEqual(result["returncode"], 0)
            self.assertEqual(result["passed"], 1)
            self.assertEqual(result["failed"], 0)


if __name__ == "__main__":
    unittest.main()
