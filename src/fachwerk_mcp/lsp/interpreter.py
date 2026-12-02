# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The interpreter a type server uses to find the packages of a project.

It is the project's own, and for a linked git worktree without an environment of its own, the one of the main worktree.

A worktree is a second checkout of the same repository in another folder; the virtual environment usually sits in the main checkout only. Looking for the
packages in the system interpreter would report every third-party import as unresolved, so the environment of the main worktree is the better answer.
Editable installs in that environment point at the main worktree's files, not at the worktree's (an open point); the answer says
which environment it took, so the caller can tell the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code import env
from fachwerk_mcp.projects import git

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


@dataclass(frozen=True)
class Interpreter:
    """The interpreter chosen for a project and where it came from (`borrowed_from` is the main worktree when its environment was taken)."""

    python: str
    environment: env.PythonEnv
    borrowed_from: Path | None = None

    def describe(self) -> str:
        """Return one sentence for the reports."""
        text = self.environment.describe()
        if self.borrowed_from is not None:
            text += f"; this worktree has no environment of its own, the one of {self.borrowed_from} is used"
        return text


def main_worktree(root: Path) -> Path | None:
    """Return the main worktree of the repository a folder is a linked worktree of; None when it is the main one, not a repository or a bare repository."""
    common = git.common_dir(root)
    if common is None or common.name != ".git":
        return None
    main = common.parent
    try:
        return None if main.resolve() == root.resolve() else main
    except OSError:
        return None


def resolve(
    root: Path,
    *,
    setting: str = "",
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Interpreter:
    """Return the interpreter for a project folder: its own environment (see `fachwerk_mcp.code.env`), else the one of the main worktree, else the search path."""
    own = env.find_environment(root, setting=setting, environ=environ, home=home)
    if own.found:
        return Interpreter(own.python, own)
    main = main_worktree(root)
    if main is not None:
        borrowed = env.find_environment(main, setting="", environ=environ, home=home)
        if borrowed.found:
            return Interpreter(borrowed.python, borrowed, main)
    return Interpreter(own.python, own)
