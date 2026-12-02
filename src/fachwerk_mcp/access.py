# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Access levels per tool, enforced on every call and when listing.

The level of a tool is declared where the tool is registered. A middleware of the SDK
checks it before the handler runs and hides the tools above the caller's level from
`tools/list`, both derived from the same caller identity.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import mcp_types as types

from fachwerk_mcp.auth import current_principal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp.server.context import ServerRequestContext

    from fachwerk_mcp.auth import Principal
    from fachwerk_mcp.settings import Settings


class ToolLevels:
    """The access level each registered tool needs; tools nobody declared are refused."""

    def __init__(self) -> None:
        """Start with no tools."""
        self._levels: dict[str, str] = {}

    def declare(self, name: str, level: str) -> None:
        """Record that tool `name` needs `level`."""
        self._levels[name] = level

    def required(self, name: str) -> str | None:
        """Return the level of tool `name`, or `None` if it was never declared."""
        return self._levels.get(name)

    def visible_to(self, principal: Principal, name: str) -> bool:
        """Whether `principal` may see and call tool `name`."""
        level = self._levels.get(name)
        return level is not None and principal.allows(level)


class AccessMiddleware:
    """Server middleware: refuse calls above the caller's level, filter the tool list."""

    def __init__(
        self,
        settings: Settings,
        levels: ToolLevels,
        *,
        token_required: bool,
        on_refusal: Callable[[str, str], None] | None = None,
    ) -> None:
        """Bind the settings (for the stdio default) and the declared levels; `on_refusal(tool, text)` is told about every refused call (the call log)."""
        self._settings = settings
        self._levels = levels
        self._token_required = token_required
        #: told about every refused call: `(tool, text)`; set by the tool set that logs calls
        self.on_refusal = on_refusal

    @property
    def levels(self) -> ToolLevels:
        """The table of declared tool levels."""
        return self._levels

    async def __call__(
        self,
        ctx: ServerRequestContext[Any],
        call_next: Callable[[ServerRequestContext[Any]], Awaitable[Any]],
    ) -> Any:  # noqa: ANN401
        """Check the call, then pass it on; filter the answer of `tools/list`."""
        if ctx.method not in {"tools/call", "tools/list"}:
            return await call_next(ctx)
        principal = current_principal(
            self._settings, token_required=self._token_required
        )
        if ctx.method == "tools/call":
            name = str((ctx.params or {}).get("name", ""))
            if not self._levels.visible_to(principal, name):
                needed = self._levels.required(name)
                hint = f" (needs level {needed})" if needed else ""
                text = f"tool {name!r} is not available to this caller{hint}"
                if self.on_refusal is not None:
                    self.on_refusal(name, text)
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=text)], is_error=True
                )
            return await call_next(ctx)
        result = await call_next(ctx)
        # The handler's answer is the wire form: a dict with a `tools` list of dicts.
        if isinstance(result, dict) and isinstance(result.get("tools"), list):
            result = {
                **result,
                "tools": [
                    tool
                    for tool in result["tools"]
                    if self._levels.visible_to(principal, str(tool.get("name")))
                ],
            }
        return result
