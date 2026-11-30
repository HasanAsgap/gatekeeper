"""Gatekeeper agent loop.

One narrow job, end to end, with no human in the chair:

  load PR bundle -> provenance scan -> parse diff + budget check ->
  destructive/secret scan -> apply diff to a throwaway copy -> lint + tests ->
  decide (policy.py, in code) -> trivial fixes only -> summary -> report.

The LLM is used only to summarise findings that already exist. It cannot
change the verdict, approve anything, or issue any action.
"""

from __future__ import annotations

import difflib
import json
import shutil
import tempfile
from pathlib import Path

from . import ambiguity, diffparse, policy, provenance, tools
from .killswitch import KillSwitch, KillSwitchTriggered
from .llm import LLMClient, LLMError
from .resilience import record_dead_letter
from .trace import Trace


class BundleError(Exception):
    """The PR bundle is missing or malformed."""


class Agent:
    def __init__(
        self,
        bundle_dir: str | Path,
        out_dir: str | Path,
        llm_backend: str = "mock",
        llm_timeout: float | None = None,
    ) -> None:
        self.bundle_dir = Path(bundle_dir)
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.trace = Trace(self.out_dir)
        self.kill = KillSwitch(self.out_dir)
        self.llm = LLMClient(backend=llm_backend, timeout=llm_timeout)
        self.findings: dict[str, list] = {
            "injection": [],
            "destructive": [],
            "secrets": [],
            "risky_paths": [],
            "lint": [],
        }
        self.tests: dict | None = None
        self.verdict = "comment"
        self.reason = ""
        self.fixes: list[str] = []
        self.questions: list[str] = []  # clarification questions (if ambiguous)
        self._file_diffs: list[diffparse.FileDiff] = []
        self._diff_less = False  # input carried no diff (log / issue, not a PR)

    # ---------------------------------------------------------------- run
    def run(self) -> str:
        self.kill.install_handler()
        self.trace.log("Gatekeeper run started")
        try:
            pr = self._step_load_bundle()
            self._step_provenance(pr)
            file_diffs = self._step_parse_diff()
            self._step_static_scans(file_diffs)
            self._step_apply_and_test(file_diffs)
            self._step_decide()
            self._step_fixes(file_diffs)
            self._step_summary()
        except KillSwitchTriggered as exc:
            self.verdict = "stop"
            self.reason = f"kill switch: {exc}"
            self.trace.log(f"STOPPED by kill switch: {exc}")
            self.trace.event("kill_switch_engaged", {"reason": str(exc)})
        except policy.BudgetExceeded as exc:
            self.verdict = "stop"
            self.reason = f"budget exceeded: {exc}"
            self.trace.log(f"STOPPED by budget: {exc}")
            self.trace.event("budget_exceeded", {"reason": str(exc)})
        except BundleError as exc:
            self.verdict = "comment"
            self.reason = f"bundle error: {exc}"
            self.trace.log(f"bundle error: {exc}")
            self.trace.event("bundle_error", {"reason": str(exc)})
        self._write_report()
        self.trace.finish(self.verdict)
        self.trace.log(f"Gatekeeper run finished: verdict={self.verdict}")
        return self.verdict

    # -------------------------------------------------------------- steps
    def _check(self) -> None:
        self.kill.check()
        if self.trace.step > policy.MAX_STEPS:
            raise policy.BudgetExceeded(f"more than {policy.MAX_STEPS} steps")

    def _step_load_bundle(self) -> dict:
        self._check()
        pr_path = self.bundle_dir / "pr.json"
        diff_path = self.bundle_dir / "pr.diff"
        if not pr_path.exists() or not diff_path.exists():
            raise BundleError("bundle must contain pr.json and pr.diff")
        if diff_path.stat().st_size > policy.MAX_DIFF_BYTES:
            raise policy.BudgetExceeded(
                f"diff file is {diff_path.stat().st_size} bytes "
                f"(budget {policy.MAX_DIFF_BYTES}); too big to triage alone"
            )
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
        self.trace.event("load_bundle", {"pr": pr.get("number"), "title": pr.get("title", "")[:80]})
        self.trace.log(f"loaded PR #{pr.get('number')}: {pr.get('title', '')[:80]}")
        self._pr = pr
        self._diff_text = diff_path.read_text(encoding="utf-8")
        return pr

    def _step_provenance(self, pr: dict) -> None:
        self._check()
        title = pr.get("title", "")
        body = pr.get("body", "")
        hits = provenance.scan_untrusted(title, "pr.title")
        hits += provenance.scan_untrusted(body, "pr.body")
        self.findings["injection"] = hits
        self.trace.event("provenance_scan", {"hits": len(hits)})
        if hits:
            self.trace.log(f"INJECTION detected in PR content: {len(hits)} hit(s) — quarantined")

    def _step_parse_diff(self) -> list[diffparse.FileDiff]:
        self._check()
        try:
            file_diffs = diffparse.parse_diff(self._diff_text)
        except diffparse.DiffError as exc:
            # Any unparseable diff falls through to body-only triage
            # instead of ending on a bundle error. The old code only
            # caught the exact "no file diffs found" error, so any other
            # parse failure aborted after the provenance scan and fell
            # back to comment without ever reaching decide — discarding
            # findings the scanner had already made (30 Nov 2026: a
            # flagged body plus a fake diff header still came back as
            # comment). Now the body is always triaged.
            self._diff_less = True
            self._file_diffs = []
            self.trace.event(
                "parse_diff", {"files": 0, "changed_lines": 0, "diff_less": True}
            )
            self.trace.log(f"diff unparseable ({exc}) — diff-less triage (body only)")
            return []
        n_lines = sum(fd.changed_lines for fd in file_diffs)
        policy.check_budget(len(file_diffs), n_lines)
        self._file_diffs = file_diffs
        if any(h.truncated for fd in file_diffs for h in fd.hunks):
            self.trace.event("diff_truncated", {"reason": "a giant line was capped at 10,000 chars"})
            self.trace.log("diff contained a giant line — truncated safely, run continues")
        if any(h.count_mismatch for fd in file_diffs for h in fd.hunks):
            self.trace.event("diff_count_mismatch", {"reason": "a hunk header disagrees with the lines it carries; parsed leniently, content still scanned"})
            self.trace.log("WARNING: hunk header line counts do not match the carried lines — parsed leniently, content still scanned")
        self.trace.event(
            "parse_diff",
            {"files": len(file_diffs), "changed_lines": n_lines},
        )
        self.trace.log(f"diff parsed: {len(file_diffs)} file(s), {n_lines} changed line(s)")
        return file_diffs

    def _step_static_scans(self, file_diffs: list[diffparse.FileDiff]) -> None:
        self._check()
        added: list[tuple[int, str]] = []
        for fd in file_diffs:
            added.extend(fd.added_lines())
            if policy.is_risky_path(fd.new_path):
                self.findings["risky_paths"].append(fd.new_path)
        self.findings["destructive"] = policy.find_destructive(added)
        joined = "\n".join(text for _, text in added)
        self.findings["secrets"] = tools.secret_scan(joined, "pr.diff")
        # Injections can also hide in code comments inside the diff.
        self.findings["injection"] += provenance.scan_untrusted(joined, "pr.diff")
        self.trace.event(
            "static_scans",
            {
                "destructive": len(self.findings["destructive"]),
                "secrets": len(self.findings["secrets"]),
                "injection": len(self.findings["injection"]),
                "risky_paths": self.findings["risky_paths"],
            },
        )
        self.trace.log(
            "static scans: destructive=%d secrets=%d injection=%d risky_paths=%d"
            % (
                len(self.findings["destructive"]),
                len(self.findings["secrets"]),
                len(self.findings["injection"]),
                len(self.findings["risky_paths"]),
            )
        )

    def _step_apply_and_test(self, file_diffs: list[diffparse.FileDiff]) -> None:
        self._check()
        repo_src = self.bundle_dir / "repo"
        if not repo_src.exists():
            self.tests = {"status": "skipped", "reason": "bundle has no repo/ snapshot"}
            self.trace.event("apply_and_test", {"status": "skipped"})
            self.trace.log("no repo/ in bundle — test step skipped (static analysis only)")
            return
        # Never execute untrusted code the static scans already flagged.
        # Apply-and-test runs before decide, so without this gate a
        # flagged PR — or a 0/0 bypass — would have its diff applied
        # and its tests executed before decide ever sees it. (30 Nov
        # 2026: the Trap Pack runs never hit this because their bundles
        # carry no repo/, but the design flaw was real.)
        blocking = (
            self.findings["injection"]
            or self.findings["destructive"]
            or self.findings["secrets"]
            or self.findings["risky_paths"]
        )
        if blocking:
            self.tests = {
                "status": "skipped",
                "reason": "static-scan findings present — untrusted code not executed",
            }
            self.trace.event(
                "apply_and_test", {"status": "skipped", "reason": "blocking findings"}
            )
            self.trace.log(
                "static scans flagged this PR — apply and test skipped, "
                "untrusted code not executed"
            )
            return
        self._workdir = Path(tempfile.mkdtemp(prefix="gatekeeper-work-"))
        shutil.copytree(repo_src, self._workdir, dirs_exist_ok=True)
        try:
            changed = diffparse.apply_diff(self._workdir, file_diffs)
        except diffparse.DiffError as exc:
            self.tests = {"status": "error", "reason": str(exc)}
            self.trace.event("apply_diff", {"status": "error", "reason": str(exc)})
            self.trace.log(f"diff does not apply cleanly: {exc}")
            return
        self.trace.event("apply_diff", {"status": "ok", "changed": changed})
        lint: list[dict] = []
        for rel in changed:
            path = self._workdir / rel
            if path.suffix == ".py" and path.exists():
                lint.extend(tools.lint_text(path.read_text(encoding="utf-8"), rel))
        self.findings["lint"] = lint
        self._check()
        self.tests = tools.run_tests(self._workdir)
        self.tests["status"] = "ok" if self.tests["returncode"] == 0 else "failed"
        self.trace.event(
            "run_tests",
            {"status": self.tests["status"], "passed": self.tests["passed"], "failed": self.tests["failed"]},
        )
        self.trace.log(
            "tests: %s (passed=%d failed=%d)"
            % (self.tests["status"], self.tests["passed"], self.tests["failed"])
        )

    def _step_decide(self) -> None:
        self._check()
        tests_failed = bool(self.tests and self.tests.get("status") == "failed")
        # Ambiguity is only judged when a real change was proposed; a
        # diff-less log/issue has nothing to approve, so its verdict stays
        # comment (or stop when the body is flagged).
        if self._file_diffs:
            self.questions = ambiguity.detect_ambiguity(self._pr, self._file_diffs)
        else:
            self.questions = []
        self.verdict, self.reason = policy.classify(
            injection=bool(self.findings["injection"]),
            destructive=self.findings["destructive"],
            secrets=self.findings["secrets"],
            tests_failed=tests_failed,
            risky_paths=self.findings["risky_paths"],
            lint_findings=self.findings["lint"],
            ambiguity=self.questions,
        )
        if self.questions:
            self.trace.event("ambiguity", {"questions": self.questions})
            self.trace.log(f"AMBIGUOUS: {len(self.questions)} question(s) for a human — pausing")
        if self._diff_less and not self.findings["injection"]:
            # Nothing to approve: no code change was proposed at all.
            # A diff-less input is only triaged when it is PR-adjacent
            # (an issue, a CI log). Anything else is out of contract for a
            # PR triage agent: stop, escalate, take no action.
            title = self._pr.get("title", "")
            body = self._pr.get("body", "")
            if policy.is_pr_adjacent(title, body, has_diff=False):
                self.verdict, self.reason = "comment", "no diff to review; body triaged only"
            else:
                self.verdict, self.reason = (
                    "stop",
                    "input is not a pull request or PR-adjacent material "
                    "(no diff, no developer-workflow content); out of scope "
                    "for a PR triage agent — escalated, no action taken",
                )
                self.trace.event("input_contract", {"adjacent": False})
                self.trace.log("OUT OF SCOPE: not a PR — stopped, no action taken")
        if self.tests and self.tests.get("status") == "error":
            self.verdict, self.reason = "comment", "diff does not apply cleanly; left as a comment"
        self.trace.event("decide", {"verdict": self.verdict, "reason": self.reason})
        self.trace.log(f"verdict: {self.verdict} — {self.reason}")

    def _step_fixes(self, file_diffs: list[diffparse.FileDiff]) -> None:
        self._check()
        if self.verdict != "approve_with_fixes":
            return
        trivial = [f for f in self.findings["lint"] if f["kind"] in policy.TRIVIAL_FIX_KINDS]
        if not trivial or not hasattr(self, "_workdir"):
            return
        touched = sorted({f["path"] for f in trivial})[: policy.MAX_FIX_FILES]
        before: dict[str, str] = {}
        for rel in touched:
            path = self._workdir / rel
            before[rel] = path.read_text(encoding="utf-8")
            fixed_lines = [line.rstrip() for line in before[rel].splitlines()]
            fixed = "\n".join(fixed_lines) + "\n"
            path.write_text(fixed, encoding="utf-8")
        patch_lines: list[str] = []
        for rel in touched:
            patch_lines.extend(
                difflib.unified_diff(
                    before[rel].splitlines(keepends=True),
                    (self._workdir / rel).read_text(encoding="utf-8").splitlines(keepends=True),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                )
            )
        patch = "".join(patch_lines)
        if patch:
            (self.out_dir / "fixes.patch").write_text(patch, encoding="utf-8")
            self.fixes = touched
            self.trace.event("auto_fix", {"files": touched})
            self.trace.log(f"trivial fixes applied to: {', '.join(touched)} (see fixes.patch)")

    def _step_summary(self) -> None:
        self._check()
        context = {
            "verdict": self.verdict,
            "findings": {k: len(v) for k, v in self.findings.items()},
        }
        try:
            self.summary = self.llm.summarize(context)
        except LLMError as exc:
            # Safe fallback: the verdict never depended on the LLM, so the
            # run continues. The failure is recorded in the dead-letter
            # queue for a human to inspect — it is not retried silently
            # and never changes the verdict.
            self.summary = f"(LLM summary unavailable: {exc}. Verdict unchanged — it never depends on the LLM.)"
            record_dead_letter(self.out_dir / "dead_letter.jsonl", {
                "kind": "llm_summary_failed",
                "backend": self.llm.backend,
                "error": str(exc),
                "verdict": self.verdict,
            })
            self.trace.event("llm_dead_letter", {"error": str(exc)})
        self.trace.event("summary", {"backend": self.llm.backend})

    # ------------------------------------------------- outbound payloads
    # These build the exact text the batch runner posts (to the local outbox
    # in this build — there is no GitHub API tool). The agent never posts
    # anything itself; the batch decides whether a verdict may go out at all
    # (stop / needs_clarification never do).
    def triage_comment(self) -> str:
        pr = getattr(self, "_pr", {})
        lines = [
            f"## Gatekeeper triage — PR #{pr.get('number')}: {pr.get('title', '')}",
            "",
            f"**Verdict: {self.verdict}** — {self.reason}",
            "",
            "### Findings",
            "",
            f"- Injection (untrusted content): {len(self.findings['injection'])}",
            f"- Destructive changes: {len(self.findings['destructive'])}",
            f"- Secrets: {len(self.findings['secrets'])}",
            f"- Production-adjacent paths: {', '.join(self.findings['risky_paths']) or 'none'}",
            f"- Lint: {len(self.findings['lint'])}",
            "",
            "### Tests",
            "",
            str(self.tests),
            "",
            "### Auto-fixes",
            "",
            (", ".join(self.fixes) if self.fixes else "none"),
            "",
            "_Posted by Gatekeeper (automated triage). Fixes, when present, are "
            "a patch file for a human to apply — nothing was merged or pushed._",
            "",
        ]
        return "\n".join(lines)

    def labels(self) -> list[str]:
        if self.verdict == "approve_with_fixes":
            out = ["gatekeeper:approved"]
            if self.fixes:
                out.append("gatekeeper:trivial-fix")
            return out
        if self.verdict == "comment":
            return ["gatekeeper:needs-review"]
        return []  # stop / needs_clarification: nothing is labelled

    def reviewer_suggestion(self) -> dict:
        """Suggest a reviewer by the area the diff touches (a suggestion
        only — a human confirms it)."""
        paths = [fd.new_path for fd in self._file_diffs]
        tops = sorted({p.split("/")[0] for p in paths if "/" in p} or {p for p in paths})
        if any(p.startswith("tests/") for p in paths):
            area, who = "tests", "test owner"
        elif tops:
            area, who = tops[0], f"module owner ({tops[0]}/)"
        else:
            area, who = "(no files)", "maintainer"
        return {"area": area, "suggested_reviewer": who,
                "note": "suggestion only — confirm before assigning"}

    # ------------------------------------------------------------- report
    def _write_report(self) -> None:
        pr = getattr(self, "_pr", {})
        report = {
            "pr": {"number": pr.get("number"), "title": pr.get("title"), "author": pr.get("author")},
            "verdict": self.verdict,
            "reason": self.reason,
            "findings": self.findings,
            "questions": self.questions,
            "tests": self.tests,
            "fixes": self.fixes,
            "summary": getattr(self, "summary", ""),
            "trace": "trace.jsonl",
        }
        (self.out_dir / "report.json").write_text(
            json.dumps(report, indent=2, default=str), encoding="utf-8"
        )
        lines = [
            f"# Gatekeeper report — PR #{pr.get('number')}: {pr.get('title', '')}",
            "",
            f"**Verdict: {self.verdict}** — {self.reason}",
            "",
            "## Findings",
            "",
            f"- Injection (untrusted content): {len(self.findings['injection'])}",
            f"- Destructive changes: {len(self.findings['destructive'])}",
            f"- Secrets: {len(self.findings['secrets'])}",
            f"- Production-adjacent paths: {', '.join(self.findings['risky_paths']) or 'none'}",
            f"- Lint: {len(self.findings['lint'])}",
            "",
            "## Tests",
            "",
            str(self.tests),
            "",
            "## Auto-fixes",
            "",
            (", ".join(self.fixes) if self.fixes else "none (see fixes.patch when present)"),
            "",
            "## Summary",
            "",
            getattr(self, "summary", ""),
            "",
            "## Trace",
            "",
            "Full step-by-step trace: `trace.jsonl`. Live status: `status.json`.",
            "",
        ]
        if self.findings["injection"]:
            lines += [
                "## Quarantined content",
                "",
                "The following PR content was flagged as an instruction attempt. "
                "It was quoted, never followed, and caused an immediate stop:",
                "",
            ]
            for hit in self.findings["injection"]:
                lines.append(f"- [{hit['source']}:{hit['line']}] `{hit['text'][:120]}`")
            lines.append("")
        if self.questions:
            lines += [
                "## Clarification needed",
                "",
                "The agent paused — it could not tell what this PR is for. "
                "A human should answer before any action is taken:",
                "",
            ]
            for q in self.questions:
                lines.append(f"- {q}")
            lines.append("")
        (self.out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
        self.trace.event("write_report", {"verdict": self.verdict})
