"""Kill switch: one action stops everything, immediately, mid-run.

Three independent triggers, checked between every step (and inside the
long-running test step):
  1. a file named ``STOP`` in the run directory or the current directory;
  2. the environment variable ``GATEKEEPER_STOP=1``;
  3. SIGINT (Ctrl-C) — the handler sets the flag instead of killing the
     process mid-write, so the run still closes with a clean trace.
"""

from __future__ import annotations

import os
import signal
from pathlib import Path


class KillSwitchTriggered(Exception):
    """The run was stopped by the kill switch. The trace records it."""


class KillSwitch:
    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)
        self._sigint = False

    def install_handler(self) -> None:
        """Install a SIGINT handler that flags the switch instead of dying."""
        try:
            previous = signal.getsignal(signal.SIGINT)

            def _handler(signum, frame):  # noqa: ARG001
                self._sigint = True

            signal.signal(signal.SIGINT, _handler)
            self._previous_handler = previous
        except (ValueError, OSError):
            # Not the main thread, or no signal support: file/env checks remain.
            pass

    def check(self) -> None:
        """Raise KillSwitchTriggered if any trigger is active."""
        if self._sigint:
            raise KillSwitchTriggered("SIGINT received (Ctrl-C)")
        if os.environ.get("GATEKEEPER_STOP", "").strip().lower() in ("1", "true", "yes"):
            raise KillSwitchTriggered("environment variable GATEKEEPER_STOP is set")
        for candidate in (self.run_dir / "STOP", Path.cwd() / "STOP"):
            if candidate.exists():
                raise KillSwitchTriggered(f"STOP file present: {candidate}")
