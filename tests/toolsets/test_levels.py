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
        "server_info",
        "setup_status",
        "fachwerk_info",
        "config_get",
        "config_status",
    },
    "write": {"config_propose"},
}


def expected(level: str) -> set[str]:
    """Return the tools a caller of the level sees."""
    ranks = ["read", "write", "run"]
    allowed = set(ranks[: ranks.index(level) + 1])
    tools = {s.name for s in catalog.derive() if s.level in allowed}
    return tools | {n for lvl, found in EXTRAS.items() if lvl in allowed for n in found}


@pytest.mark.anyio
async def test_level_write_lists_every_tool(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop, level="write")) as client:
        listed = await names(client)
    assert set(listed) == expected("write")
    assert {"code_check_changed", "code_replace_symbol"} <= set(listed)


@pytest.mark.anyio
async def test_the_server_offers_37_tools_23_read_and_14_write(
    dirs: Dirs,
    shop: Path,
) -> None:
    async with Client(make_server(dirs, shop, level="write")) as client:
        listed = await names(client)
    async with Client(make_server(dirs, shop, level="read")) as client:
        readable = await names(client)
    assert len(listed) == len(set(listed)) == 37
    assert len(readable) == 23
    assert len(set(listed) - set(readable)) == 14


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
    assert set(listed) == expected("read")
    assert failed
    assert "needs level write" in text
    assert (shop / "shop" / "pricing.py").read_text() == before


@pytest.mark.anyio
async def test_refused_calls_are_in_the_call_log(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        await call(
            client,
            "code_replace_symbol",
            path="shop/pricing.py",
            symbol="net",
            new_source="def net() -> int:\n    return 1\n",
        )
    log = (dirs.state / "mcp-calls.jsonl").read_text()
    assert '"tool":"code_replace_symbol"' in log
    assert '"kind":"refused"' in log
