# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The code tools with the real `ty` and `ruff` (skipped when one is missing).

Run them in a memory-limited scope, the servers are large:
`systemd-run --user --scope -p MemoryMax=3G -p MemorySwapMax=0 pytest tests/toolsets/test_real_servers.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.lsp import config as lsp_config
from tests.lsp.support import real_hub
from tests.toolsets.support import call, make_server, replace_net

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

pytestmark = pytest.mark.skipif(
    lsp_config.bundled("ty") is None or lsp_config.bundled("ruff") is None,
    reason="ty and ruff are not installed next to the interpreter or on PATH",
)
TYPE_ERROR_NET = 'def net(gross: int, rate: int = 20) -> int:\n    """Return the net price."""\n    return "a"\n'


@pytest.mark.anyio
async def test_real_servers_start_on_demand_and_find_a_type_error(
    dirs: Dirs, shop: Path
) -> None:
    hub = real_hub()
    async with Client(make_server(dirs, shop, hub=hub)) as client:
        _, text = await call(client, "server_info")
        assert "Language server for types (ty " in text
        assert "ready, starts at the first use" in text
        failed, text = await replace_net(client, TYPE_ERROR_NET)
        assert not failed, text
        assert "types: 1 open (ty)" in text
        assert "invalid-explicit-return" in text
        failed, text = await call(
            client, "code_lsp_diagnostics", path="shop/pricing.py"
        )
        assert not failed
        assert "1 error" in text
        assert "net (lines 4-6)" in text
        _, text = await call(client, "server_info")
        assert "Language server for types (ty " in text
        assert "): running" in text
    assert not hub.clients()


@pytest.mark.anyio
async def test_the_real_servers_report_a_clean_file_clean(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=real_hub())) as client:
        failed, text = await call(
            client, "code_lsp_diagnostics", path="shop/pricing.py"
        )
        assert not failed
        assert "no errors or warnings" in text
        failed, text = await call(client, "code_check", path="shop/pricing.py")
        assert not failed
        assert "types: 0 open" in text
        assert "lint: 0 open" in text
