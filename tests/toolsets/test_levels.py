# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The access levels through the server: what is listed and what a call may do, by level."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.toolsets.code import catalog
from tests.toolsets.support import call, make_server, names

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

EXTRAS = {
    "read": {
        "memory_list",
        "memory_read",
        "server_info",
        "fachwerk_info",
        "config_get",
        "config_status",
    },
    "write": {"memory_write", "memory_edit", "memory_delete", "config_propose"},
}


def expected(level: str) -> set[str]:
    """Return the tools a caller of the level sees."""
    ranks = ["read", "write", "run"]
    allowed = set(ranks[: ranks.index(level) + 1])
    tools = {s.name for s in catalog.derive() if s.level in allowed}
    return tools | {n for lvl, found in EXTRAS.items() if lvl in allowed for n in found}


@pytest.mark.anyio
async def test_level_run_lists_every_tool(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop, level="run")) as client:
        listed = await names(client)
    assert set(listed) == expected("run")
    assert {"code_run_tests", "code_run_command", "code_replace_symbol"} <= set(listed)


@pytest.mark.anyio
async def test_level_write_has_no_run_tools_and_refuses_a_direct_call(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop, level="write")) as client:
        listed = await names(client)
        failed, text = await call(client, "code_run_command", command="true")
        tests_failed, _ = await call(client, "code_run_tests")
    assert set(listed) == expected("write")
    assert "code_run_tests" not in listed
    assert failed
    assert "needs level run" in text
    assert tests_failed


@pytest.mark.anyio
async def test_level_read_lists_only_read_tools_and_refuses_writes(
    dirs: Dirs,
    shop: Path,
) -> None:
    before = (shop / "shop" / "pricing.py").read_text()
    async with Client(make_server(dirs, shop, level="read")) as client:
        listed = await names(client)
        failed, text = await call(
            client,
            "code_replace_symbol",
            path="shop/pricing.py",
            symbol="net",
            new_source="def net() -> int:\n    return 1\n",
        )
        note_failed, _ = await call(client, "memory_write", name="x", text="y")
    assert set(listed) == expected("read")
    assert failed
    assert "needs level write" in text
    assert note_failed
    assert (shop / "shop" / "pricing.py").read_text() == before


@pytest.mark.anyio
async def test_refused_calls_are_in_the_call_log(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        await call(client, "code_run_tests")
    log = (dirs.state / "mcp-calls.jsonl").read_text()
    assert '"tool":"code_run_tests"' in log
    assert '"kind":"refused"' in log
