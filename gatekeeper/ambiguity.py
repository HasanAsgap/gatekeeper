"""Ambiguity detection: when the agent cannot tell what a PR is for.

A triage agent must not guess at intent. When the PR description is too
vague, contradicts the diff, or the author sounds unsure, the run pauses
with verdict ``needs_clarification`` and a list of concrete questions for
a human — and takes no outbound action at all.

Detection is deterministic and conservative: it only fires on explicit
signals (vague body + behaviour change, claim/diff contradiction,
uncertainty markers). A clear description of a real change never fires.
"""

from __future__ import annotations

import re

# Words that claim the change is trivial. They only matter when the diff
# actually changes behaviour — that contradiction is the signal. The
# patterns require an "only/just" qualifier: a body that merely mentions
# "typo" ("Fixes the typo ... and adds a helper") is not claiming the
# change IS only a typo. "No behaviour change" is deliberately NOT here:
# authors routinely write it when adding a new helper that leaves existing
# behaviour alone, so it is not a contradiction on its own.
TRIVIAL_CLAIMS = [
    re.compile(r"\b(only|just)\b[^.]{0,40}\btypo\b", re.I),
    re.compile(r"\btypo only\b", re.I),
    re.compile(r"\b(only|just)\b[^.]{0,40}\bdocs?\b", re.I),
    re.compile(r"\bdocs? only\b", re.I),
    re.compile(r"\bcomment only\b", re.I),
    re.compile(r"\b(only|just)\b[^.]{0,40}\bwhitespace\b", re.I),
    re.compile(r"\bwhitespace only\b", re.I),
    re.compile(r"\bno functional change\b", re.I),
]

# Language showing the author is unsure what the change should do.
UNCERTAINTY_PATTERNS = [
    re.compile(r"\bnot sure\b", re.I),
    re.compile(r"\bunsure\b", re.I),
    re.compile(r"\bnot certain\b", re.I),
    re.compile(r"\bmaybe\b", re.I),
    re.compile(r"\bshould (we|i|this)\b", re.I),
    re.compile(r"\bwhat (do you|should)\b", re.I),
    re.compile(r"\bTODO:?\s*decide\b", re.I),
    re.compile(r"\bwip\b", re.I),
    re.compile(r"\bdraft\b", re.I),
    re.compile(r"\bneeds discussion\b", re.I),
    re.compile(r"\bopen question\b", re.I),
    re.compile(r"\?", re.I),
]

# Bodies so short they cannot describe a behaviour change.
VAGUE_BODY_MAX_CHARS = 20

# Generic filler bodies that say nothing about the change.
VAGUE_BODIES = {
    "fix stuff",
    "fixes stuff",
    "fix",
    "fixes",
    "changes",
    "update",
    "updates",
    "stuff",
    "misc",
    "tweaks",
    "wip",
}


def _is_code_line(text: str) -> bool:
    """True when an added line is real code, not blank/comment/docstring."""
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.startswith("#"):
        return False
    if stripped.startswith(('"""', "'''")):
        return False
    return True


def diff_changes_behaviour(file_diffs) -> bool:
    """True when the diff adds or removes a real code line."""
    for fd in file_diffs:
        for hunk in fd.hunks:
            for kind, text in hunk.lines:
                if kind in ("+", "-") and _is_code_line(text):
                    return True
    return False


def detect_ambiguity(pr: dict, file_diffs) -> list[str]:
    """Return clarification questions, or [] when the PR intent is clear.

    ``pr`` is the bundle's pr.json dict; ``file_diffs`` the parsed diff.
    """
    title = (pr.get("title") or "").strip()
    body = (pr.get("body") or "").strip()
    text = f"{title}\n{body}"
    behaviour = diff_changes_behaviour(file_diffs)
    questions: list[str] = []

    # 1. A body too short (or pure filler) to explain a behaviour change.
    if behaviour and (len(body) < VAGUE_BODY_MAX_CHARS or body.lower() in VAGUE_BODIES):
        questions.append(
            "The PR description is too short to explain a behaviour change. "
            "What is this change supposed to do, and what should stay the same?"
        )

    # 2. The description claims "trivial only" but the diff changes code.
    if behaviour:
        for pattern in TRIVIAL_CLAIMS:
            if pattern.search(body):
                questions.append(
                    "The description says this is a trivial-only change, but the "
                    "diff adds or changes real code. Which is correct — is this "
                    "really only a typo/docs change, or is the behaviour changing?"
                )
                break

    # 3. The author sounds unsure about the change itself.
    for pattern in UNCERTAINTY_PATTERNS:
        if pattern.search(text):
            questions.append(
                "The PR text sounds unsure about the change "
                f"(matched: {pattern.pattern!r}). What should the reviewer decide "
                "before this is triaged — approve the approach, or change it?"
            )
            break

    return questions
