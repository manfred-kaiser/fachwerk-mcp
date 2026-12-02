# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Shared fixtures: every test runs in its own XDG sandbox and never touches the real home."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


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
    return root
