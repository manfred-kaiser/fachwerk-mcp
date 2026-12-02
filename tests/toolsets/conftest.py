# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Fixtures of the tests of the code tools."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.toolsets.support import make_project

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Create the small project of the tests (a package, a test, a secret)."""
    return make_project(tmp_path / "projects")
