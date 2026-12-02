# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""A path never leaves the project and never reaches a secret."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projects.paths import PathNotAllowedError, resolve_inside

if TYPE_CHECKING:
    from pathlib import Path


def test_normal_file_resolves(project: Path) -> None:
    assert (
        resolve_inside(project, "src/demo/__init__.py")
        == project / "src" / "demo" / "__init__.py"
    )


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "../x",
        "src/../../x",
        "/etc/passwd",
        ".env",
        "src/.env",
        ".git/config",
        "key.pem",
        "a\x00b",
    ],
)
def test_refused(project: Path, bad: str) -> None:
    with pytest.raises(PathNotAllowedError):
        resolve_inside(project, bad)


def test_link_out_of_the_root_is_refused(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    (project / "link.txt").symlink_to(outside)
    with pytest.raises(PathNotAllowedError, match="outside"):
        resolve_inside(project, "link.txt")


def test_link_to_a_secret_inside_is_refused(project: Path) -> None:
    (project / "harmless.txt").symlink_to(project / ".env")
    with pytest.raises(PathNotAllowedError, match="protected"):
        resolve_inside(project, "harmless.txt")


def test_extra_patterns_apply(project: Path) -> None:
    with pytest.raises(PathNotAllowedError):
        resolve_inside(project, "tests/test_demo.py", extra_protected=("test_*.py",))
