# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The working copy of one run: the project is copied, so a run never changes the project of the user, and every run starts from the same state."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

#: folders that are linked instead of copied (large, and a virtual environment cannot be copied)
LINKED: Final = (".venv", "venv")
#: folders that are not copied at all
SKIPPED: Final = (
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".tox",
    "node_modules",
)


def prepare(project: Path, target: Path) -> None:
    """Copy the project to `target` (which must not exist); the virtual environment is linked, caches are left out."""
    shutil.copytree(
        project,
        target,
        symlinks=True,
        ignore=shutil.ignore_patterns(*LINKED, *SKIPPED),
    )
    for name in LINKED:
        if (project / name).is_dir():
            (target / name).symlink_to((project / name).resolve())


def run_command(
    words: Sequence[str],
    folder: Path,
    *,
    environment: Mapping[str, str] | None = None,
    seconds: float = 600.0,
    log: Path | None = None,
) -> int:
    """Run a command in `folder` and return its exit status; 124 when it took longer than `seconds`, 127 when it cannot be started.

    The output of the command (stdout, then stderr) is saved to `log` when that is given.
    """
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - the command is the user's own, from their tasks file
            list(words),
            cwd=folder,
            env={**os.environ, **(environment or {})},
            capture_output=True,
            timeout=seconds,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as error:
        if log is not None:
            log.write_bytes((error.stdout or b"") + (error.stderr or b""))
        return 124
    except OSError:
        return 127
    if log is not None:
        log.write_bytes(done.stdout + done.stderr)
    return done.returncode
