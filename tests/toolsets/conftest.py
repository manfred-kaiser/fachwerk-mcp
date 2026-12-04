# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Fixtures of the tests of the code tools."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from tests.toolsets.support import make_project

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Create the small project of the tests (a package, a test, a secret)."""
    return make_project(tmp_path / "projects")


@pytest.fixture(autouse=True)
def _interpreter_of_the_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the tests of the projects with the interpreter that runs this suite.

    The projects of these tests have no environment of their own. Without this, the tests of a project would run with whatever `python3` the PATH of the machine
    names, and that has no pytest on every machine.
    """
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", sys.executable)
