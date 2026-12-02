# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The code tools with language servers: a scripted fake server (a line with `TYPE_ERROR` is an error), a missing server and the hub of the process.

The tests with the real `ty` and `ruff` are in `test_real_servers.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from tests.lsp.support import make_hub, missing_server_hub
from tests.toolsets.support import call, make_project, make_server, replace_net

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

TYPE_ERROR_NET = 'def net(gross: int, rate: int = 20) -> int:\n    """Return the net price."""\n    value = "TYPE_ERROR"\n    return gross * 100 // (100 + rate)\n'


@pytest.mark.anyio
async def test_the_language_server_reports_what_the_gate_and_the_tool_both_see(
    dirs: Dirs, shop: Path
) -> None:
    hub = make_hub()
    async with Client(make_server(dirs, shop, hub=hub)) as client:
        failed, text = await replace_net(client, TYPE_ERROR_NET)
        assert not failed, text
        # ruff runs as a program now (the fake ruff server no longer answers for it), so the one finding is ty's alone
        assert "types: 1 open (ty)" in text
        assert 'value = "TYPE_ERROR"' in text
        failed, text = await call(
            client, "code_lsp_diagnostics", path="shop/pricing.py"
        )
        assert not failed
        assert "1 error" in text
        assert "net (lines 4-7)" in text
        failed, text = await call(
            client, "code_lsp_hover", path="shop/pricing.py", line=4, column=5
        )
        assert not failed
        assert "pos=3:0" in text


@pytest.mark.anyio
async def test_a_file_without_findings_is_reported_clean(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=make_hub())) as client:
        _, text = await call(client, "code_lsp_diagnostics", path="shop/pricing.py")
    assert "no errors or warnings" in text


@pytest.mark.anyio
async def test_a_missing_server_is_said_never_reported_as_no_errors(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=missing_server_hub())) as client:
        _, text = await call(client, "code_lsp_diagnostics", path="shop/pricing.py")
        assert "no errors or warnings" not in text
        assert "not available" in text.lower() or "not found" in text.lower()
        # the gate does not stand still without the server: it writes with the other checks and says what did not run
        failed, text = await replace_net(client, TYPE_ERROR_NET)
    assert not failed
    assert "shop/pricing.py written" in text


@pytest.mark.anyio
async def test_two_projects_share_one_hub_and_stopping_the_server_stops_the_servers(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    other = make_project(tmp_path / "second", "blog")
    hub = make_hub()
    async with Client(make_server(dirs, shop, other, hub=hub)) as client:
        await call(
            client, "code_lsp_diagnostics", path="shop/pricing.py", project="shop"
        )
        await call(
            client, "code_lsp_diagnostics", path="shop/pricing.py", project="blog"
        )
        roots = {running.root for running in hub.clients()}
        assert roots == {shop.resolve(), other.resolve()}
    assert not hub.clients()
