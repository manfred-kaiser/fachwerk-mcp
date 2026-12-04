# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What every tool set needs: registering a tool with its access level, running a call for a project."""

from __future__ import annotations

from typing import TYPE_CHECKING, Concatenate

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from fachwerk_mcp.auth import current_principal
from fachwerk_mcp.concurrency import run_cancellable
from fachwerk_mcp.projects.paths import PathNotAllowedError
from fachwerk_mcp.projects.registry import ProjectError

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from mcp.server.mcpserver import MCPServer

    from fachwerk_mcp.access import ToolLevels
    from fachwerk_mcp.projects.registry import Project
    from fachwerk_mcp.state import AppState


class Toolkit:
    """Registers tools on the server and runs their blocking work per project."""

    def __init__(self, server: MCPServer, state: AppState, levels: ToolLevels) -> None:
        """Bind the server, the shared state and the table of access levels."""
        self.server = server
        self.state = state
        self._levels = levels

    def tool(
        self, level: str = "read"
    ) -> Callable[[Callable[..., object]], Callable[..., object]]:
        """Register a tool that needs `level`; the access middleware enforces it on every call."""

        def register(function: Callable[..., object]) -> Callable[..., object]:
            name = getattr(function, "__name__", None)
            if not isinstance(name, str):
                msg = f"a tool needs a name: {function!r}"
                raise TypeError(msg)
            self._levels.declare(name, level)
            return self.server.tool()(function)

        return register

    def add(
        self,
        function: Callable[..., object],
        *,
        name: str,
        level: str,
        description: str,
        read_only: bool = False,
    ) -> None:
        """Register a tool under `name` with its access level; the answer is plain text (no second, structured copy of it), `read_only` becomes the hint clients use to skip a question."""
        self._levels.declare(name, level)
        self.server.add_tool(
            function,
            name=name,
            description=description,
            annotations=ToolAnnotations(read_only_hint=True) if read_only else None,
            structured_output=False,
        )

    async def in_project[**P, T](
        self,
        project: str | None,
        function: Callable[Concatenate[threading.Event, Project, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Run `function(cancel, project, ...)` for the named project, one call at a time per project."""
        principal = current_principal(
            self.state.settings, token_required=self.state.token_required
        )
        try:
            chosen = self.state.registry.resolve(project, principal.roots)
        except ProjectError as error:
            raise ToolError(str(error)) from error
        async with chosen.lock:
            try:
                return await run_cancellable(function, chosen, *args, **kwargs)
            except PathNotAllowedError as error:
                raise ToolError(str(error)) from error
