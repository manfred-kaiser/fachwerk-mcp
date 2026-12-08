# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The environments hatch keeps for a project: asked of hatch itself, never guessed.

Hatch can keep any number of environments for one project (a default one, one for the tests, one for the linters, one for the documentation, a matrix of Python
versions), in a folder of its own outside the project or inside it, and the names and the places are the choice of each project and each user. So nothing here
knows a name or a place: `hatch env show --json` lists the environments with their dependencies, `hatch env find NAME` prints the folder of one, and an environment
counts only when that folder holds an interpreter that can be run (hatch creates an environment when it is first needed, not when it is configured).

Which of them the checks of the server should read is the user's decision: it is the one that holds the packages the code and the tests import. `environments`
only says which exist.

Hatch is run only when the user asks or agrees. Measured with hatch 1.16.3: `hatch env show` runs the code of a custom environment collector that the project's own
configuration names (`[tool.hatch.env.collectors.custom]`), so listing the environments of a project that is not yours is running its code; it did not install `requires`
and did not run a custom metadata hook.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp import procs
from fachwerk_mcp.code.env import interpreter_in

if TYPE_CHECKING:
    from collections.abc import Mapping

SECONDS: Final = 15.0
#: the most environments asked for (a matrix can have many)
MOST: Final = 24
#: the dependencies listed per environment in a report
SHOWN_DEPENDENCIES: Final = 4
#: the programs of tools that manage environments: an environment that holds one of them may be the environment of the tool, not of a project
TOOL_PROGRAMS: Final = ("hatch", "poetry", "pipenv", "tox", "nox")


@dataclass(frozen=True)
class HatchEnv:
    """One environment of a hatch project that exists on disk."""

    name: str
    python: str
    dependencies: tuple[str, ...] = ()
    features: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        """Return what the environment holds, in a few words, for a list."""
        shown = ", ".join(self.dependencies[:SHOWN_DEPENDENCIES])
        if len(self.dependencies) > SHOWN_DEPENDENCIES:
            shown += f" and {len(self.dependencies) - SHOWN_DEPENDENCIES} more"
        parts = [
            *([f"extras {', '.join(self.features)}"] if self.features else []),
            *([shown] if shown else []),
        ]
        return "; ".join(parts) or "no extra dependencies"


def hatch_program(environ: Mapping[str, str] | None = None) -> str:
    """Return the `hatch` program: on the search path, else next to the activated virtual environment or the one that runs the server; empty when there is none."""
    found = shutil.which("hatch")
    if found:
        return found
    env = os.environ if environ is None else environ
    for base in (env.get("VIRTUAL_ENV", ""), sys.prefix):
        candidate = Path(base) / "bin" / "hatch" if base else None
        if (
            candidate is not None
            and candidate.is_file()
            and os.access(candidate, os.X_OK)
        ):
            return str(candidate)
    return ""


def _run(command: list[str], root: Path) -> str:
    """Run a command of hatch in the project folder and return its standard output (empty when it fails or takes too long)."""
    return procs.stdout_or_empty(command, timeout=SECONDS, cwd=root)


def runs_project_code(root: Path) -> str:
    """Return what the configuration of the project names that makes hatch run code of the project itself (a custom environment collector, plugins that hatch installs first), or an empty string when it names none; the question that asks the user to let hatch run says so."""
    reasons: list[str] = []
    for name, prefix in (("pyproject.toml", ("tool", "hatch")), ("hatch.toml", ())):
        try:
            held = tomllib.loads((root / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in prefix:
            held = held.get(key, {}) if isinstance(held, dict) else {}
        env = held.get("env", {}) if isinstance(held, dict) else {}
        if not isinstance(env, dict):
            continue
        collectors = env.get("collectors", {})
        if isinstance(collectors, dict) and "custom" in collectors:
            reasons.append(
                f"{name} names a custom environment collector (its code runs)"
            )
        if env.get("requires"):
            reasons.append(
                f"{name} names plugins that hatch installs first (`requires`)"
            )
    return "; ".join(reasons)


def environments(
    root: Path, program: str = "", *, allowed: bool = False
) -> list[HatchEnv]:
    """Return the environments of the hatch project in `root` that exist on disk. Hatch is run only when `allowed` (the user asked for it or agreed): it reads the configuration of the project and runs the code of the plugins the configuration names. Empty when it is not allowed, hatch is not there, the project is none of hatch's, or no environment was created yet."""
    hatch = program or hatch_program()
    if not allowed or not hatch:
        return []
    try:
        listed = json.loads(_run([hatch, "env", "show", "--json"], root))
    except ValueError:
        return []
    if not isinstance(listed, dict):
        return []
    found: list[HatchEnv] = []
    for name, info in list(listed.items())[:MOST]:
        lines = _run([hatch, "env", "find", str(name)], root).strip().splitlines()
        python = interpreter_in(Path(lines[0])) if lines else ""
        if not python:
            continue
        details = info if isinstance(info, dict) else {}
        found.append(
            HatchEnv(
                str(name),
                python,
                tuple(str(item) for item in details.get("dependencies", ())),
                tuple(str(item) for item in details.get("features", ())),
            )
        )
    return found


def holds_a_tool(python: str) -> str:
    """Return the name of the tool that manages environments and lives in the environment of `python` (`hatch`, `poetry`, ...), or an empty string: such an environment may be the one of the tool, not of a project."""
    folder = Path(python).parent
    for name in TOOL_PROGRAMS:
        if (folder / name).is_file():
            return name
    return ""
