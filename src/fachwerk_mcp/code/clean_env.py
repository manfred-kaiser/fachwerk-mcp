# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The environment for a program that runs in the interpreter of a project: nothing of the server's own installation may reach it.

The server runs from a virtual environment, a cache environment of `uvx` or `pipx`, the system Python or a source folder with `PYTHONPATH`. Whatever it is,
its variables must not cover the packages of the project. Removed are `PYTHONHOME` and `PYTHONSTARTUP`, the entries of `PYTHONPATH` that belong to the
installation of the server and a `VIRTUAL_ENV` that is not the one of the target interpreter. Own entries of the user in `PYTHONPATH` stay. `PYTHONNOUSERSITE`
is not set: without a virtual environment the packages of a project often lie in the user site.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping


def _package_folder() -> Path:
    """Return the folder the package lies in (`site-packages` when installed, the source folder otherwise)."""
    return Path(__file__).resolve().parents[2]


def _own_prefix() -> Path | None:
    """Return the virtual environment the server runs in (None when it runs in a system or a source installation)."""
    if sys.prefix == sys.base_prefix:
        return None
    return Path(sys.prefix).resolve()


def server_folders() -> tuple[Path, ...]:
    """Return the folders that belong to the installation of the server: the folder of the package and, in a virtual environment, its prefix (resolved)."""
    prefix = _own_prefix()
    return (_package_folder(), *(() if prefix is None else (prefix,)))


def _belongs_to_server(entry: str) -> bool:
    """Tell whether a `PYTHONPATH` entry is the folder of the package or lies below the prefix of the server's virtual environment."""
    try:
        path = Path(entry).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    if path == _package_folder():
        return True
    prefix = _own_prefix()
    return prefix is not None and path.is_relative_to(prefix)


def strip_server_paths(pythonpath: str) -> str:
    """Return a `PYTHONPATH` without the entries of the server's own installation (empty entries go too; an empty result is an empty text)."""
    kept = [
        entry
        for entry in pythonpath.split(os.pathsep)
        if entry and not _belongs_to_server(entry)
    ]
    return os.pathsep.join(kept)


def venv_folder(python: str) -> Path | None:
    """Return the virtual environment an interpreter belongs to (the folder with `pyvenv.cfg` above `bin/`), or None."""
    if not python or not Path(python).is_absolute():
        return None
    folder = Path(python).parent.parent
    return folder if (folder / "pyvenv.cfg").is_file() else None


def for_python(environ: Mapping[str, str], python: str) -> dict[str, str]:
    """Return a copy of the environment for a program that runs in the interpreter `python`."""
    env = dict(environ)
    clean_own_process(env)
    venv = venv_folder(python)
    if venv is None:
        env.pop("VIRTUAL_ENV", None)
    else:
        env["VIRTUAL_ENV"] = str(venv)
    return env


def clean_own_process(environ: MutableMapping[str, str] | None = None) -> None:
    """Remove the server's paths from the environment of this process, so that no child process inherits them (for the work process, whose `sys.path` is built)."""
    env = os.environ if environ is None else environ
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONSTARTUP", None)
    if "PYTHONPATH" in env:
        rest = strip_server_paths(env["PYTHONPATH"])
        if rest:
            env["PYTHONPATH"] = rest
        else:
            del env["PYTHONPATH"]
