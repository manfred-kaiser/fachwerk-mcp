# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The interpreter of the project inside the sandbox: its environment variables and the folders that make it visible.

The sandbox hides the home folder. An interpreter that lives below it (uv: `~/.local/share/uv/python/...`, pyenv: `~/.pyenv/versions/...`) would
be invisible: the `python` of a virtual environment is then a dangling link, and a shell-like search of `PATH` silently runs another `python` of the
host. `interpreter_grants` names what to show read only so that it starts, or says why it can never be shown. `runner.run_project_command` and the
question about paths outside (`access.OutsideGate`) both use it, so no caller has to remember it. Standard library only.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.sandbox import bwrap, config

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: the names a command uses for the interpreter (`python`, `python3`, `python3.12`)
PYTHON_NAME = re.compile(r"python[0-9.]*")
#: what an installation prefix of an interpreter holds besides `bin` (a folder at this place makes `prefix/bin/python` an installation)
LIBRARY_FOLDERS = ("lib", "lib64", "Lib")


@dataclass(frozen=True)
class InterpreterAccess:
    """What the sandbox must show for the interpreter of the project: folders (read only) and a problem text when it can never be shown."""

    python: str = ""
    folders: tuple[Path, ...] = ()
    problem: str = ""


def command_environment(
    python: str,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return the environment of a command: clean, with the folder of the project interpreter first on `PATH`, so that `python` is the one of the project.

    For a virtual environment (an `activate` script next to the interpreter) `VIRTUAL_ENV` is set too. A folder that is on `PATH` already (the
    system interpreter in `/usr/bin`) is left where it is. A name that is no absolute path (`python3`) changes nothing.
    """
    env = bwrap.clean_environment(environ)
    if not python or not Path(python).is_absolute():
        return env
    python_dir = Path(python).parent
    folders = [item for item in env.get("PATH", "").split(os.pathsep) if item]
    if (python_dir / "activate").exists():
        env["VIRTUAL_ENV"] = str(python_dir.parent)
    elif str(python_dir) in folders:
        return env
    env["PATH"] = os.pathsep.join([str(python_dir), *folders])
    return env


def _prefix_folder(
    python: str,
    home: Path | None,
    protected: Sequence[Path],
) -> Path | None:
    """Return the installation prefix of the interpreter (`prefix/bin/python`) when the sandbox hides it and it may be shown, else None.

    A virtual environment names its base installation in `pyvenv.cfg` (`config.program_folders` shows it); an interpreter that is no
    virtual environment needs its whole installation (the standard library lies in `prefix/lib`), not just its `bin` folder. A prefix without a
    library folder is not an installation (a loose `~/work/bin/python`), and a prefix that is or holds a secret place is never shown.
    """
    prefix = Path(os.path.realpath(python)).parent.parent
    if (
        not config.masked(prefix, home)
        or config.forbidden_reason(prefix, home, protected)
        or not any((prefix / name).is_dir() for name in LIBRARY_FOLDERS)
    ):
        return None
    return prefix


def interpreter_grants(
    python: str,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> InterpreterAccess:
    """Return the folders to show read only so that the interpreter starts in the sandbox, and a problem text when it can never be shown.

    Only what the sandbox hides is named (the home folder, `/tmp`, `/run`); the system and the project are visible anyway. A secret place
    is never named: the problem says why instead. A name that is no absolute path (`python3`) is the interpreter of the system: nothing to show.
    """
    if not python or not Path(python).is_absolute():
        return InterpreterAccess(python)
    _program, folders, problem = config.program_folders(python, home, protected)
    if problem:
        return InterpreterAccess(python, (), problem)
    prefix = _prefix_folder(python, home, protected)
    if prefix is not None:
        folders.append(prefix)
    return InterpreterAccess(python, tuple(dict.fromkeys(folders)))


def is_python_name(program: str) -> bool:
    """Tell whether a program name is how a command names the interpreter (`python`, `python3`, `python3.12`; no path)."""
    return PYTHON_NAME.fullmatch(program) is not None


def not_shown_text(python: str, problem: str) -> str:
    """Return the plain sentence that says which interpreter cannot be shown in the sandbox and why."""
    return (
        f"The interpreter of the project ({python}) cannot be shown in the sandbox. {problem}"
        if problem
        else f"The interpreter of the project ({python}) is not visible in the sandbox."
    )
