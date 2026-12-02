# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Builds the `MCPServer` of the official SDK: registers the tool sets, sets the instructions, owns the lifespan."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from pydantic import AnyHttpUrl

from fachwerk_mcp import __version__
from fachwerk_mcp.access import AccessMiddleware, ToolLevels
from fachwerk_mcp.auth import StoredTokenVerifier
from fachwerk_mcp.compact import CompactToolList
from fachwerk_mcp.projects.registry import ProjectRegistry
from fachwerk_mcp.state import AppState
from fachwerk_mcp.toolsets import code
from fachwerk_mcp.toolsets.base import Toolkit

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fachwerk_mcp.auth import TokenStore
    from fachwerk_mcp.lsp.hub import LspHub
    from fachwerk_mcp.settings import Settings
    from fachwerk_mcp.storage.dirs import Dirs

INSTRUCTIONS = (
    "Tools for Python projects. Start with code_project_overview. "
    "Search and read symbols (code_find_symbol, code_read_symbol, code_grep) instead of whole files. "
    "Change code through the symbol tools and code_apply_changes (several changes, all or nothing); read the report after every change and fix what it names. "
    "Run tests with code_run_tests. "
    "Tool texts and messages name tools without the prefix code_. "
    "Every tool takes an optional `project` (folder name or absolute path). "
    "fachwerk_info is the manual, server_info shows what is degraded."
)


def build_server(
    settings: Settings,
    dirs: Dirs,
    *,
    token_store: TokenStore | None = None,
    public_url: str = "http://127.0.0.1",
    lsp_hub: LspHub | None = None,
) -> MCPServer[AppState]:
    """Assemble the server. With a `token_store`, every request needs a valid bearer token (HTTP); `lsp_hub` replaces the language servers of the configuration (tests)."""
    state = AppState(
        settings=settings,
        dirs=dirs,
        registry=ProjectRegistry(settings, dirs),
        token_required=token_store is not None,
    )
    levels = ToolLevels()

    @asynccontextmanager
    async def lifespan(_server: MCPServer[AppState]) -> AsyncIterator[AppState]:
        try:
            yield state
        finally:
            await state.aclose()

    access = AccessMiddleware(settings, levels, token_required=state.token_required)
    auth = verifier = None
    if token_store is not None:
        auth = AuthSettings(
            issuer_url=AnyHttpUrl(public_url),
            resource_server_url=AnyHttpUrl(public_url),
            validate_token_resource=False,
        )
        verifier = StoredTokenVerifier(token_store)
    server: MCPServer[AppState] = MCPServer(
        "fachwerk-mcp",
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
        auth=auth,
        token_verifier=verifier,
        middleware=[access, CompactToolList()],
    )
    runtime = code.register(Toolkit(server, state, levels), lsp_hub)
    access.on_refusal = runtime.refused
    return server
