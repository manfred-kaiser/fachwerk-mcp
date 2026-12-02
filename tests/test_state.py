# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The state of the running server: what tool sets register to be released when it stops."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from fachwerk_mcp.projects.registry import ProjectRegistry
from fachwerk_mcp.settings import Settings
from fachwerk_mcp.state import AppState

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs


@pytest.mark.anyio
async def test_closing_runs_the_registered_functions_newest_first_and_only_once(
    dirs: Dirs,
) -> None:
    settings = Settings()
    state = AppState(settings, dirs, ProjectRegistry(settings, dirs))
    order: list[str] = []
    state.on_close.append(lambda: order.append("first"))
    state.on_close.append(lambda: order.append("second"))
    await state.aclose()
    await state.aclose()
    assert order == ["second", "first"]
