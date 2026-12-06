# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Shared fixtures: every test runs in its own XDG folders and never touches the real home."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.settings import warn_deprecated
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _fresh_level_warnings() -> None:
    """Let every test see the warning about a deprecated level name again (it is printed once per process)."""
    warn_deprecated.cache_clear()


@pytest.fixture(autouse=True)
def _no_active_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the virtual environment the suite was started from: a test that looks for the environment of a project must not find that of the caller."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)


@pytest.fixture
def dirs(tmp_path: Path) -> Dirs:
    base = tmp_path / "xdg"
    return Dirs.from_environment(
        {
            "XDG_CONFIG_HOME": str(base / "config"),
            "XDG_STATE_HOME": str(base / "state"),
            "XDG_CACHE_HOME": str(base / "cache"),
        }
    )


#: the ty configuration of the projects of the tests (the server needs one: the ty of the project, see `fachwerk_mcp.code.ty_setup`)
TY_TOML = '[rules]\nmissing-argument = "error"\n'


@pytest.fixture
def ty_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """Name the interpreter of this suite as the interpreter of the projects: its environment has the ty program."""
    monkeypatch.setenv("FACHWERK_MCP_PYTHON", sys.executable)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Create a small Python project: `demo/` with a package, a test and a secret."""
    root = tmp_path / "work" / "demo"
    (root / "src" / "demo").mkdir(parents=True)
    (root / "src" / "demo" / "__init__.py").write_text("VALUE = 1\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_demo.py").write_text(
        "def test_it() -> None:\n    assert True\n"
    )
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    (root / ".env").write_text("SECRET=1\n")
    (root / "ty.toml").write_text(TY_TOML)
    return root
