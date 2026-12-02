# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The process-wide state shared by all tool calls (there is no per-connection state)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from fachwerk_mcp.projects.registry import ProjectRegistry
    from fachwerk_mcp.settings import Settings
    from fachwerk_mcp.storage.dirs import Dirs


@dataclass
class AppState:
    """Settings, directories and the project registry of one running server."""

    settings: Settings
    dirs: Dirs
    registry: ProjectRegistry
    token_required: bool = False
    #: functions that release what a tool set holds (language servers, work processes); run when the server stops, newest first
    on_close: list[Callable[[], None]] = field(default_factory=list)

    async def aclose(self) -> None:
        """Release everything the server holds; called when the server stops."""
        while self.on_close:
            self.on_close.pop()()
