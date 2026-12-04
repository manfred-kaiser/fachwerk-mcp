# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The allow-list of project roots, worktrees included."""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projects.registry import ProjectError, ProjectRegistry
from fachwerk_mcp.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _registry(dirs: Dirs, *roots: Path) -> ProjectRegistry:
    return ProjectRegistry(Settings(roots=roots), dirs)


def test_single_root_needs_no_name(dirs: Dirs, project: Path) -> None:
    found = _registry(dirs, project).resolve(None)
    assert found.root == project.resolve()
    assert found.name == "demo"
    assert found.cache_dir == dirs.project_cache(project)


def test_same_project_is_the_same_object(dirs: Dirs, project: Path) -> None:
    registry = _registry(dirs, project)
    assert registry.resolve("demo") is registry.resolve(str(project))


def test_several_roots_need_a_name(dirs: Dirs, project: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    registry = _registry(dirs, project, other)
    with pytest.raises(ProjectError, match="demo, other"):
        registry.resolve(None)
    assert registry.resolve("other").root == other.resolve()


def test_unknown_and_foreign_paths_are_refused(
    dirs: Dirs, project: Path, tmp_path: Path
) -> None:
    registry = _registry(dirs, project)
    with pytest.raises(ProjectError, match="unknown project"):
        registry.resolve("nope")
    with pytest.raises(ProjectError, match="not an allowed project"):
        registry.resolve(str(tmp_path))


def test_the_refusal_names_the_allowed_roots_and_the_way_to_add_one(
    dirs: Dirs, project: Path, tmp_path: Path
) -> None:
    with pytest.raises(ProjectError) as caught:
        _registry(dirs, project).resolve(str(tmp_path))
    text = str(caught.value)
    assert f"allowed projects: {project.resolve()}" in text
    assert "--root <path> (repeatable)" in text
    assert "start your client in the project folder" in text


def test_a_token_narrows_the_allow_list(
    dirs: Dirs, project: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    registry = _registry(dirs, project, other)
    assert registry.resolve(None, narrowed_to=(other,)).root == other.resolve()
    with pytest.raises(ProjectError):
        registry.resolve("demo", narrowed_to=(other,))
    with pytest.raises(ProjectError, match="no project"):
        registry.resolve(None, narrowed_to=())


def test_vanished_root_is_reported(dirs: Dirs, project: Path) -> None:
    registry = _registry(dirs, project)
    registry.resolve(None)
    shutil.rmtree(project)
    with pytest.raises(ProjectError, match="no longer exists"):
        registry.resolve(None)


@needs_git
def test_worktree_of_an_allowed_repository_is_allowed(
    dirs: Dirs, project: Path, tmp_path: Path
) -> None:
    _git(project, "init", "-q")
    _git(project, "add", ".")
    _git(project, "commit", "-q", "-m", "init")
    worktree = tmp_path / "wt"
    _git(project, "worktree", "add", "-q", "-b", "feature", str(worktree))
    registry = _registry(dirs, project)
    found = registry.resolve(str(worktree))
    assert found.root == worktree.resolve()
    assert found is not registry.resolve(None)
    assert found.cache_dir != registry.resolve(None).cache_dir


@needs_git
def test_unrelated_repository_is_not_a_worktree(
    dirs: Dirs, project: Path, tmp_path: Path
) -> None:
    _git(project, "init", "-q")
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    _git(stranger, "init", "-q")
    with pytest.raises(ProjectError, match="not an allowed project"):
        _registry(dirs, project).resolve(str(stranger))
