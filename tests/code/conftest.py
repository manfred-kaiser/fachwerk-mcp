# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Fixtures of the tests of the code package."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.code import ty_setup

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def no_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Make PATH hold nothing and hide the ty installed with the server (the ty of the test environment is not found)."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setattr(ty_setup, "server_python", lambda: "")
