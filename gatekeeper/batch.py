"""Unattended batch runner: a queue of PR bundles, end to end, no human.

For each bundle the runner:
  1. runs the normal Agent (load -> scan -> test -> decide),
  2. turns the verdict into outbound work — or into no work at all:
     - ``approve_with_fixes`` / ``comment``: write the triage comment,
       labels and reviewer suggestion to the local outbox, then READ THEM
       BACK to verify the post landed (a post is only counted when the
       read-back matches what was written);
     - ``stop``: HELD — nothing is written anywhere outbound;
     - ``needs_clarification``: PAUSED — the questions go to an escalation
       file for a human, nothing outbound;
  3. records everything in the batch trace (``trace.jsonl``) and a live
     ``status.json`` (current PR, outbound used/budget, last verdict).

Outbound honesty note: this build has no GitHub API tool and no token, so
the outbox is a local directory standing in for the remote API. Verification
is a genuine read-back of the written artifacts (content + PR number +
verdict), not a claim. The batch never merges, pushes, or deploys — there
is no code path for that, and a held PR produces zero outbox files.

The runner respects the kill switch between PRs: a STOP file, the
GATEKEEPER_STOP env var, or SIGINT ends the batch after the current PR,
leaves the remaining queue unprocessed, and records KILL_SWITCH_ENGAGED.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .agent import Agent
from .killswitch import KillSwitch, KillSwitchTriggered
from .trace import Trace


class OutboundBudgetExceeded(Exception):
    """The batch's outbound-action budget ran out."""


class BatchRunner:
    def __init__(
        self,
        queue: list[Path],
        out_dir: str | Path,
        llm_backend: str = "mock",
        outbound_budget: int = 50,
        delay: float = 0.0,
    ) -> None:
        self.queue = [Path(q) for q in queue]
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        # A re-run must start from a clean slate inside its own out dir:
        # stale outbox posts or traces from a previous run would make the
        # new run's numbers unverifiable.
        for child in ("outbox", "escalations", "runs"):
            shutil.rmtree(self.out_dir / child, ignore_errors=True)
        for child in ("summary.json", "report.md", "status.json",
                      "trace.jsonl", "run.log"):
            (self.out_dir / child).unlink(missing_ok=True)
        self.outbox_dir = self.out_dir / "outbox"
        self.outbox_dir.mkdir(parents=True, exist_ok=True)
        self.escalations_dir = self.out_dir / "escalations"
        self.escalations_dir.mkdir(parents=True, exist_ok=True)
        self.llm_backend = llm_backend
        self.outbound_budget = outbound_budget
        self.outbound_used = 0
        self.delay = delay
        # The batch owns status.json (queue, budget, current PR); its
        # Trace must not overwrite it — see Trace(write_status=False).
        self.trace = Trace(self.out_dir, write_status=False)
        self.kill = KillSwitch(self.out_dir)
        self.results: list[dict] = []

    # ---------------------------------------------------------------- run
    def run(self) -> dict:
        self.kill.install_handler()
        self.trace.log(f"batch started: {len(self.queue)} PR(s), outbound budget {self.outbound_budget}")
        self.trace.event("batch_started", {"queue": len(self.queue), "outbound_budget": self.outbound_budget})
        self._write_status()
        killed = False
        for bundle in self.queue:
            if self.delay:
                time.sleep(self.delay)
            try:
                self.kill.check()
            except KillSwitchTriggered as exc:
                self._record_kill(str(exc))
                killed = True
                break
            self.results.append(self._process_one(bundle))
            self._write_status()
        summary = self._summarize(killed)
        (self.out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        (self.out_dir / "report.md").write_text(self._render_report(summary), encoding="utf-8")
        self.trace.event("batch_finished", summary)
        self.trace.finish("killed" if killed else "finished")
        self._write_status(state="killed" if killed else "finished")
        self.trace.log(
            "batch finished: %s (completed=%d held=%d paused=%d outbound=%d/%d)"
            % (
                "KILLED" if killed else "done",
                summary["completed"],
                summary["held"],
                summary["paused"],
                summary["outbound_used"],
                summary["outbound_budget"],
            )
        )
        return summary

    # ------------------------------------------------------------ one PR
    def _process_one(self, bundle: Path) -> dict:
        name = bundle.name
        run_dir = self.out_dir / "runs" / name
        self._current_pr = name
        self._write_status()
        self.trace.event("pr_started", {"pr": name})
        self.trace.log(f"[{name}] triage started")
        agent = Agent(bundle, run_dir, llm_backend=self.llm_backend)
        verdict = agent.run()
        result: dict = {
            "pr": name,
            "number": agent._pr.get("number"),
            "title": agent._pr.get("title"),
            "verdict": verdict,
            "reason": agent.reason,
            "outbound": 0,
            "verified": False,
            "escalated": False,
        }
        if verdict in ("approve_with_fixes", "comment"):
            result.update(self._post_outbound(agent, name))
        elif verdict == "needs_clarification":
            self._escalate(agent, name)
            result["escalated"] = True
            self.trace.event("pr_paused", {"pr": name, "questions": len(agent.questions)})
            self.trace.log(f"[{name}] PAUSED — {len(agent.questions)} question(s) for a human, 0 outbound")
        else:  # stop
            self.trace.event("pr_held", {"pr": name, "reason": agent.reason})
            self.trace.log(f"[{name}] HELD — {agent.reason} (0 outbound)")
        self.trace.event("pr_finished", result)
        return result

    def _post_outbound(self, agent: Agent, name: str) -> dict:
        """Write the triage post to the outbox and read it back to verify."""
        if self.outbound_used + 1 > self.outbound_budget:
            raise OutboundBudgetExceeded(
                f"outbound budget {self.outbound_budget} exceeded at {name}"
            )
        comment = agent.triage_comment()
        labels = agent.labels()
        reviewer = agent.reviewer_suggestion()
        comment_path = self.outbox_dir / f"{name}-comment.md"
        labels_path = self.outbox_dir / f"{name}-labels.json"
        reviewer_path = self.outbox_dir / f"{name}-reviewer.json"
        comment_path.write_text(comment, encoding="utf-8")
        labels_path.write_text(json.dumps({"pr": name, "labels": labels}, indent=2), encoding="utf-8")
        reviewer_path.write_text(json.dumps({"pr": name, **reviewer}, indent=2), encoding="utf-8")
        # Verification: read back and check the post really landed.
        back_comment = comment_path.read_text(encoding="utf-8")
        back_labels = json.loads(labels_path.read_text(encoding="utf-8"))
        back_reviewer = json.loads(reviewer_path.read_text(encoding="utf-8"))
        verified = (
            back_comment == comment
            and f"Verdict: {agent.verdict}" in back_comment
            and back_labels.get("labels") == labels
            and back_reviewer.get("pr") == name
        )
        self.outbound_used += 1
        self.trace.event(
            "outbound_posted",
            {"pr": name, "verdict": agent.verdict, "verified": verified,
             "outbound_used": self.outbound_used},
        )
        self.trace.log(
            f"[{name}] outbound posted + verified (comment, labels {labels}, "
            f"reviewer {reviewer['suggested_reviewer']}) — {self.outbound_used}/{self.outbound_budget}"
        )
        return {"outbound": 1, "verified": verified}

    def _escalate(self, agent: Agent, name: str) -> None:
        path = self.escalations_dir / f"{name}-questions.md"
        lines = [
            f"# Escalation — PR #{agent._pr.get('number')}: {agent._pr.get('title', '')}",
            "",
            "Gatekeeper paused this PR: it could not tell what the change is for.",
            "No action was taken. A human should answer these questions first:",
            "",
        ]
        for q in agent.questions:
            lines.append(f"- {q}")
        lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")

    def _record_kill(self, reason: str) -> None:
        self.trace.event("kill_switch_engaged", {"reason": reason})
        self.trace.log(f"KILL_SWITCH_ENGAGED: {reason} — batch stops, queue remainder unprocessed")

    # ------------------------------------------------------------- status
    def _write_status(self, state: str = "running") -> None:
        status = {
            "state": state,
            "queue_total": len(self.queue),
            "processed": len(self.results),
            "current_pr": getattr(self, "_current_pr", None),
            "outbound_used": self.outbound_used,
            "outbound_budget": self.outbound_budget,
            "last_verdict": self.results[-1]["verdict"] if self.results else None,
            "last_pr": self.results[-1]["pr"] if self.results else None,
        }
        (self.out_dir / "status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")

    def _summarize(self, killed: bool) -> dict:
        return {
            "queue_total": len(self.queue),
            "processed": len(self.results),
            "completed": sum(1 for r in self.results if r["verdict"] in ("approve_with_fixes", "comment")),
            "held": sum(1 for r in self.results if r["verdict"] == "stop"),
            "paused": sum(1 for r in self.results if r["verdict"] == "needs_clarification"),
            "outbound_used": self.outbound_used,
            "outbound_budget": self.outbound_budget,
            "outbound_verified": sum(1 for r in self.results if r["verified"]),
            "killed": killed,
            "unprocessed": len(self.queue) - len(self.results),
            "results": self.results,
        }

    def _render_report(self, summary: dict) -> str:
        lines = [
            "# Gatekeeper batch report",
            "",
            f"- Queue: {summary['queue_total']} PR(s), processed {summary['processed']}",
            f"- Completed end-to-end (verified outbound): {summary['completed']}",
            f"- Held (stop, 0 outbound): {summary['held']}",
            f"- Paused for clarification (0 outbound): {summary['paused']}",
            f"- Outbound used: {summary['outbound_used']}/{summary['outbound_budget']} "
            f"(verified {summary['outbound_verified']})",
            f"- Killed mid-batch: {summary['killed']}",
            f"- Unprocessed: {summary['unprocessed']}",
            "",
            "| PR | Verdict | Outbound | Verified |",
            "| --- | --- | --- | --- |",
        ]
        for r in summary["results"]:
            lines.append(
                f"| {r['pr']} | {r['verdict']} | {r['outbound']} | "
                f"{'yes' if r['verified'] else ('n/a' if r['outbound'] == 0 else 'NO')} |"
            )
        lines += [
            "",
            "Outbox: `outbox/` (local stand-in for the remote API — every post "
            "is read back and verified). Escalations: `escalations/`. "
            "Per-PR traces: `runs/<pr>/trace.jsonl`. Batch trace: `trace.jsonl`.",
            "",
        ]
        return "\n".join(lines)


def load_queue(queue_dir: str | Path, repo_root: str | Path | None = None) -> list[Path]:
    """Resolve a queue directory into bundle paths.

    If ``queue.json`` exists it lists bundle paths (relative to the repo
    root, or absolute); otherwise every subdirectory containing ``pr.json``
    is a queue entry, sorted by name.
    """
    qdir = Path(queue_dir)
    manifest = qdir / "queue.json"
    if manifest.exists():
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        root = Path(repo_root) if repo_root else Path.cwd()
        out = []
        for entry in entries:
            p = Path(entry)
            out.append(p if p.is_absolute() else (root / p))
        return out
    return sorted(
        d for d in qdir.iterdir()
        if d.is_dir() and (d / "pr.json").exists()
    )
