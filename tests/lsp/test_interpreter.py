# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The interpreter of a project for the type server: its own environment, else the one of the main worktree."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.lsp import interpreter
from tests.lsp.support import git

if TYPE_CHECKING:
    from pathlib import Path


def make_env(folder: Path) -> str:
    """Create a fake virtual environment (a file that looks like the interpreter) and return its python."""
    python = folder / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    return str(python)


@pytest.fixture
def worktrees(tmp_path: Path) -> tuple[Path, Path]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    main = tmp_path / "work" / "main"
    main.mkdir(parents=True)
    (main / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(main, "init", "-q", "-b", "main")
    git(main, "add", ".")
    git(main, "commit", "-q", "-m", "first")
    other = tmp_path / "work" / "feature"
    git(main, "worktree", "add", "-q", "-b", "feature", str(other))
    return main.resolve(), other.resolve()


def resolve(root: Path, tmp_path: Path) -> interpreter.Interpreter:
    return interpreter.resolve(root, environ={}, home=tmp_path / "home")


def test_the_environment_of_the_project_wins(
    worktrees: tuple[Path, Path], tmp_path: Path
) -> None:
    main, other = worktrees
    make_env(main / ".venv")
    own = make_env(other / ".venv")
    answer = resolve(other, tmp_path)
    assert answer.python == own
    assert answer.borrowed_from is None
    assert "no environment of its own" not in answer.describe()


def test_a_worktree_without_an_environment_uses_the_one_of_the_main_worktree(
    worktrees: tuple[Path, Path], tmp_path: Path
) -> None:
    main, other = worktrees
    borrowed = make_env(main / ".venv")
    answer = resolve(other, tmp_path)
    assert answer.python == borrowed
    assert answer.borrowed_from == main
    assert str(main) in answer.describe()
    assert "no environment of its own" in answer.describe()


def test_the_main_worktree_is_not_a_linked_one(
    worktrees: tuple[Path, Path],
) -> None:
    main, other = worktrees
    assert interpreter.main_worktree(main) is None
    assert interpreter.main_worktree(other) == main


def test_without_any_environment_the_search_path_is_the_answer(
    worktrees: tuple[Path, Path], tmp_path: Path
) -> None:
    _main, other = worktrees
    answer = resolve(other, tmp_path)
    assert not answer.environment.found
    assert answer.borrowed_from is None


def test_a_folder_outside_a_repository_has_no_main_worktree(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert interpreter.main_worktree(folder) is None
    assert resolve(folder, tmp_path).borrowed_from is None


def test_the_setting_of_the_project_beats_the_environment(
    worktrees: tuple[Path, Path], tmp_path: Path
) -> None:
    main, other = worktrees
    make_env(main / ".venv")
    chosen = make_env(tmp_path / "chosen")
    answer = interpreter.resolve(
        other, setting=chosen, environ={}, home=tmp_path / "home"
    )
    assert answer.python == chosen
    assert answer.borrowed_from is None
