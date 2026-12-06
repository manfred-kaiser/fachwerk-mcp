# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Builds the `MCPServer` of the official SDK: registers the tool sets, sets the instructions, owns the lifespan."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from pydantic import AnyHttpUrl

from fachwerk_mcp import __version__
from fachwerk_mcp.access import AccessMiddleware, ToolLevels
from fachwerk_mcp.arguments import ArgumentCheck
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
    "For every change to a Python file in a project this server serves, you must use the code_* write tools "
    "(code_edit_file, code_replace_symbol, code_apply_changes, code_rename_symbol, ...). "
    "Do not change Python files with other tools: not with an editor or write tool of the client, not with shell redirects, sed, heredocs or scripts. "
    "These tools check every change before it is written; a change made another way is not checked. "
    "They change only .py and .pyi files; change other files with the tools of your client. "
    "Read with code_project_overview, code_find_symbol, code_read_symbol and code_grep instead of whole files. "
    "Fix findings first; ignore one only if it cannot be fixed or the line already has a `# type: ignore`. "
    "If the server reports it is not usable (see setup_status), say so to the user and help with the setup (fachwerk_info, topic setup); do not silently fall back to other tools. "
    "Exception: files that are not Python. "
    "Every tool takes an optional `project`."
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
    check = ArgumentCheck()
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
        middleware=[access, check, CompactToolList()],
    )
    runtime = code.register(Toolkit(server, state, levels), lsp_hub)
    access.on_refusal = runtime.refused
    check.bind(server, runtime.refused)
    return server
