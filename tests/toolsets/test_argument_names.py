# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""A call with wrong argument names is answered in one short text, through the real server."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp import Client

from tests.toolsets.support import call, make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.mark.anyio
async def test_wrong_names_are_named_and_nothing_is_written(
    dirs: Dirs, shop: Path
) -> None:
    before = (shop / "shop" / "pricing.py").read_text(encoding="utf-8")
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "code_edit_file",
            path="shop/pricing.py",
            old_text="gross",
            new_text="total",
        )
        assert failed
        assert "unknown argument old_text (did you mean old_string?)" in text
        assert "path*, old_string*, new_string*, mode, allow_multiple, project" in text
        assert "validation error" not in text
    assert (shop / "shop" / "pricing.py").read_text(encoding="utf-8") == before


@pytest.mark.anyio
async def test_an_unknown_optional_name_is_refused_on_a_read_tool(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_read_symbol", symbol="net", name="x")
        assert failed
        assert "unknown argument name" in text
        failed, text = await call(client, "code_read_symbol", symbol="net")
        assert not failed
        assert "def net" in text


@pytest.mark.anyio
async def test_a_value_of_the_wrong_type_is_still_the_task_of_the_sdk(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_edit_file", path=5, old_string="a", new_string="b"
        )
        assert failed
        assert "valid string" in text
