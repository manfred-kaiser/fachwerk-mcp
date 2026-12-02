# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The few questions the server asks git. Git runs without a shell and with a time limit."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - git runs with a fixed argument list, never through a shell
from pathlib import Path

GIT_TIMEOUT_SECONDS = 10
_GIT_ENV_PREFIX = "GIT_"


def _git(directory: Path, *arguments: str) -> str | None:
    executable = shutil.which("git")
    if executable is None or not directory.is_dir():
        return None
    # A caller's GIT_DIR or GIT_WORK_TREE must not redirect the question to another repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith(_GIT_ENV_PREFIX)}
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603
            [executable, "-C", str(directory), *arguments],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def common_dir(directory: Path) -> Path | None:
    """Return the shared git directory of a checkout; all worktrees of one repository report the same."""
    answer = _git(directory, "rev-parse", "--git-common-dir")
    if not answer:
        return None
    path = Path(answer)
    return (path if path.is_absolute() else directory / path).resolve()


def current_branch(directory: Path) -> str | None:
    """Return the checked-out branch, or `None` on a detached head or outside a repository."""
    return _git(directory, "branch", "--show-current") or None
