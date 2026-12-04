# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The warning about a changed version of the checking tool in a real session: in the first answer only, in `server_info`, and no tool to accept them."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.projectconfig import tool_versions
from tests.toolsets.support import call, make_server, names

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def record_old_ruff(dirs: Dirs, root: Path) -> None:
    """Record the version the gate runs with now, but an older ruff."""
    tool_versions.write(
        dirs,
        root,
        tool_versions.Recorded({"ruff": "0.0.1"}, "2026-11-01T10:00:00+00:00", "test"),
    )


@pytest.mark.anyio
async def test_the_first_answer_of_a_session_carries_the_warning_and_no_other(
    dirs: Dirs, shop: Path
) -> None:
    record_old_ruff(dirs, shop)
    async with Client(make_server(dirs, shop)) as client:
        _, first = await call(client, "code_project_overview")
        _, second = await call(client, "code_project_overview")
        _, info = await call(client, "server_info")
    assert first.startswith("WARNING: the checking tool of the write gate differs")
    assert "- ruff: 0.0.1 -> " in first
    assert "recorded 2026-11-01T10:00:00+00:00, test" in first
    assert "WARNING" not in second
    # server_info always shows the state
    assert "DIFFERENT now" in info
    assert "- ruff: 0.0.1 -> " in info


@pytest.mark.anyio
async def test_server_info_first_counts_as_the_warning_of_the_session(
    dirs: Dirs, shop: Path
) -> None:
    record_old_ruff(dirs, shop)
    async with Client(make_server(dirs, shop)) as client:
        _, info = await call(client, "server_info")
        _, later = await call(client, "code_project_overview")
    assert "DIFFERENT now" in info
    assert "What this means" in info
    assert "WARNING" not in later


@pytest.mark.anyio
async def test_a_first_session_records_the_versions_and_warns_about_nothing(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, first = await call(client, "code_project_overview")
        _, info = await call(client, "server_info")
        offered = await names(client)
    assert "WARNING" not in first
    found = tool_versions.read(dirs, shop)
    assert found is not None
    assert found.reason == tool_versions.FIRST_USE
    assert "the gate runs with them" in info
    # nothing the model can call accepts new versions
    assert not [n for n in offered if "version" in n or "accept" in n]
