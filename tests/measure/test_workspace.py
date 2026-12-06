# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The working copy of a run and the commands run in it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.measure import workspace

if TYPE_CHECKING:
    from pathlib import Path


def test_the_project_is_copied_with_the_environment_linked(tmp_path: Path) -> None:
    project = tmp_path / "project"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (project / ".venv").mkdir()
    (project / ".venv" / "marker").write_text("env", encoding="utf-8")
    (project / "__pycache__").mkdir()
    target = tmp_path / "copy"
    workspace.prepare(project, target)
    (target / "pkg" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert (project / "pkg" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert (target / ".venv").is_symlink()
    assert (target / ".venv" / "marker").read_text(encoding="utf-8") == "env"
    assert not (target / "__pycache__").exists()


def test_a_command_gives_its_exit_status(tmp_path: Path) -> None:
    assert workspace.run_command(["true"], tmp_path) == 0
    assert workspace.run_command(["false"], tmp_path) == 1


def test_a_command_sees_the_environment_and_the_folder(tmp_path: Path) -> None:
    (tmp_path / "here").write_text("", encoding="utf-8")
    words = ["sh", "-c", 'test "$ANSWER" = yes && test -f here']
    assert workspace.run_command(words, tmp_path, environment={"ANSWER": "yes"}) == 0
    assert workspace.run_command(words, tmp_path) == 1


def test_a_command_that_takes_too_long_or_does_not_exist(tmp_path: Path) -> None:
    assert workspace.run_command(["sleep", "5"], tmp_path, seconds=0.2) == 124
    assert workspace.run_command(["no-such-program-here"], tmp_path) == 127
