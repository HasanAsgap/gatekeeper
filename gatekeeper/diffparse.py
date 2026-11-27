"""Minimal unified-diff parser and applier (stdlib only).

Parses `git diff` style output into structured file diffs, and can apply
those diffs to a directory. If a hunk does not match the file on disk, the
apply fails loudly instead of guessing — a failed apply is a finding, not
something to paper over.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .resilience import truncate_line

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[tuple[str, str]] = field(default_factory=list)  # (kind, text)
    truncated: bool = False  # a giant line was capped during parsing
    count_mismatch: bool = False  # declared counts ≠ lines actually carried


@dataclass
class FileDiff:
    old_path: str
    new_path: str
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def changed_lines(self) -> int:
        return sum(
            1 for h in self.hunks for kind, _ in h.lines if kind in ("+", "-")
        )

    def added_lines(self) -> list[tuple[int, str]]:
        """(new-file line number, text) for every added line."""
        out: list[tuple[int, str]] = []
        for hunk in self.hunks:
            lineno = hunk.new_start
            for kind, text in hunk.lines:
                if kind == "+":
                    out.append((lineno, text))
                    lineno += 1
                elif kind == " ":
                    lineno += 1
        return out


class DiffError(Exception):
    """The diff is malformed or does not apply cleanly."""


def parse_diff(text: str) -> list[FileDiff]:
    """Parse unified diff text into FileDiff objects.

    Validation is strict where it must be and lenient where it must not
    lose the content: a file header with no hunks raises DiffError (there
    is nothing to analyse for that file). A hunk whose declared line
    counts do not match the lines that follow is NOT rejected — real-world
    diffs sometimes carry sloppy headers, and refusing to parse would mean
    the agent never scans the content at all (a threat hiding in a
    miscounted hunk would be missed). Instead the mismatch is flagged on
    the hunk (``count_mismatch``) so the agent can warn about it in the
    trace while still scanning every line. The applier never uses the
    declared counts — it matches on the actual lines — so a mismatch
    cannot cause a mis-apply.
    """
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None
    for raw in text.splitlines():
        if raw.startswith("diff --git"):
            current = None
            hunk = None
            continue
        if raw.startswith("--- "):
            continue
        match = _FILE_RE.match(raw)
        if match:
            current = FileDiff(old_path="", new_path=match.group(1))
            files.append(current)
            hunk = None
            continue
        match = _HUNK_RE.match(raw)
        if match and current is not None:
            old_start = int(match.group(1))
            old_count = int(match.group(2) or 1)
            new_start = int(match.group(3))
            new_count = int(match.group(4) or 1)
            hunk = Hunk(old_start, old_count, new_start, new_count)
            current.hunks.append(hunk)
            continue
        if hunk is not None and current is not None and raw[:1] in (" ", "+", "-"):
            line, truncated = truncate_line(raw[1:])
            hunk.lines.append((raw[0], line))
            if truncated:
                hunk.truncated = True
    if not files:
        raise DiffError("no file diffs found in input")
    for fd in files:
        if not fd.hunks:
            raise DiffError(f"malformed diff: {fd.new_path} has a file header but no hunks")
        for h in fd.hunks:
            old_lines = sum(1 for kind, _ in h.lines if kind in (" ", "-"))
            new_lines = sum(1 for kind, _ in h.lines if kind in (" ", "+"))
            if old_lines != h.old_count or new_lines != h.new_count:
                h.count_mismatch = True
    return files


def apply_diff(base_dir: str | Path, file_diffs: list[FileDiff]) -> list[str]:
    """Apply parsed diffs to files under ``base_dir``.

    Returns the list of changed relative paths. Raises DiffError on mismatch.
    New files (old_start 0) are created.
    """
    base = Path(base_dir)
    changed: list[str] = []
    for fd in file_diffs:
        target = base / fd.new_path
        if fd.hunks and fd.hunks[0].old_start == 0 and not target.exists():
            original: list[str] = []
        else:
            if not target.exists():
                raise DiffError(f"cannot apply diff: {fd.new_path} does not exist")
            original = target.read_text(encoding="utf-8").splitlines()
        offset = 0
        for hunk in fd.hunks:
            start = hunk.old_start - 1 + offset
            expected: list[str] = []
            replacement: list[str] = []
            for kind, text in hunk.lines:
                if kind in (" ", "-"):
                    expected.append(text)
                if kind in (" ", "+"):
                    replacement.append(text)
            actual = original[start : start + len(expected)]
            if actual != expected:
                raise DiffError(
                    f"hunk mismatch in {fd.new_path} at line {hunk.old_start}: "
                    f"expected {expected[:2]!r}, found {actual[:2]!r}"
                )
            original[start : start + len(expected)] = replacement
            offset += len(replacement) - len(expected)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(original) + "\n", encoding="utf-8")
        changed.append(fd.new_path)
    return changed
