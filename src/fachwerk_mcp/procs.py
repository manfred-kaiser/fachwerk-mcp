# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Run a program once, with a time limit, and read what it printed: the one place that starts a helper program for a probe."""

from __future__ import annotations

import subprocess  # nosec B404
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def run_text(
    command: Sequence[str], *, timeout: float, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run `command` with no input, in `cwd`, and return the finished process with its output as text; the callers name the errors they expect (`OSError`, `subprocess.SubprocessError`, `subprocess.TimeoutExpired`)."""
    return subprocess.run(  # noqa: S603  # nosec B603 - a program found by the caller (the search path of the user, an environment of the project), arguments fixed by the caller
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
    )


def stdout_or_empty(
    command: Sequence[str], *, timeout: float, cwd: Path | None = None
) -> str:
    """Return what `command` printed, or an empty string when it cannot be started, takes longer than `timeout` or fails."""
    try:
        done = run_text(command, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""
