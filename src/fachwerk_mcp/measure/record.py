# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The record of a run: what is needed to read a run again later (command, change, final state, server state), kept next to the results."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess  # nosec B404
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING

import fachwerk_mcp
from fachwerk_mcp.measure import workspace

if TYPE_CHECKING:
    from collections.abc import Sequence

#: names that are not part of a record: the linked environment and the caches
LEFT_OUT = (*workspace.LINKED, *workspace.SKIPPED)


def diff(original: Path, changed: Path) -> str:
    """Return what the agent changed as a unified diff of the project against the working copy (empty when `diff` cannot be started)."""
    words = [
        "diff",
        "-ruN",
        *(f"--exclude={name}" for name in LEFT_OUT),
        str(original),
        str(changed),
    ]
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - fixed program with paths of this run
            words,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except OSError:
        return ""
    return done.stdout


def archive(folder: Path, target: Path) -> None:
    """Pack the working copy into the tar.gz file `target`, without the linked environment and the caches."""

    def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        return None if any(part in LEFT_OUT for part in Path(info.name).parts) else info

    with tarfile.open(target, "w:gz") as handle:
        handle.add(folder, arcname="project", filter=keep)


def save(
    record: Path,
    *,
    words: Sequence[str],
    original: Path,
    target: Path,
    server_state: Path,
) -> None:
    """Save the command, the change of the agent, the final working copy and the state folders of the server into `record`."""
    record.mkdir(parents=True, exist_ok=True)
    (record / "command.json").write_text(
        json.dumps({"words": list(words), "folder": str(target)}, indent=2) + "\n",
        encoding="utf-8",
    )
    (record / "diff.patch").write_text(diff(original, target), encoding="utf-8")
    archive(target, record / "project.tar.gz")
    if server_state.is_dir():
        shutil.copytree(server_state, record / "server-state", dirs_exist_ok=True)


def write_environment(
    path: Path, *, project: Path, model: str, server: str = ""
) -> None:
    """Write what the measurement ran with: the versions of this program and of Python, the project and the model, and the server of the arms with the server when one was named.

    The version of Claude Code is in the first event of every raw stream.
    """
    facts = {
        "fachwerk_mcp": fachwerk_mcp.__version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "project": str(project),
        "model": model,
    }
    if server:
        facts["server_command"] = server
        try:
            done = subprocess.run(  # noqa: S603  # nosec B603 - the program the user named, asked for its version
                [server, "--version"],
                capture_output=True,
                text=True,
                check=False,
                stdin=subprocess.DEVNULL,
            )
            facts["server_version"] = done.stdout.strip()
        except OSError:
            facts["server_version"] = ""
    path.write_text(json.dumps(facts, indent=2) + "\n", encoding="utf-8")
