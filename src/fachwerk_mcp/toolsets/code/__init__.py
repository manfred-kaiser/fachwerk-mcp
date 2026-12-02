# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Tool set `code` (prefix `code_`): the tools of the code toolbox (overview, symbols, references, grep, reading, writing through the write gate, tests and commands) and the tools beside it (memories, server state, manual)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.toolsets.code.config_tools import register_config
from fachwerk_mcp.toolsets.code.extras import register_extras
from fachwerk_mcp.toolsets.code.registration import register_toolbox
from fachwerk_mcp.toolsets.code.runtime import CodeRuntime

if TYPE_CHECKING:
    from fachwerk_mcp.lsp.hub import LspHub
    from fachwerk_mcp.toolsets.base import Toolkit


def register(kit: Toolkit, hub: LspHub | None = None) -> CodeRuntime:
    """Add the tools of this set to the server; `hub` is the language-server hub (default: the servers of the configuration). Returns the runtime that serves the calls."""
    runtime = CodeRuntime(kit.state, hub=hub)
    config = register_config(kit, runtime)
    for spec in register_toolbox(kit, runtime, config):
        runtime.tools[spec.name] = spec.level
    register_extras(kit, runtime)
    return runtime
