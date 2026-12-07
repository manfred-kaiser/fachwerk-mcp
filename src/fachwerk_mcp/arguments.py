# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Checks the names of the arguments of a tool call before the SDK looks at the values.

The SDK ignores an argument a tool does not have and answers a missing one with a long validation report that names the missing field last. A model that writes
`old_text` for `old_string` then gets an error it cannot act on, and a misspelt optional argument (`allow_multple`) silently does nothing. This middleware answers
such a call at once, in one short text: what was unknown (with the closest real name), what is missing, and the full list of the arguments of the tool. Values
are still validated by the SDK.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import mcp_types as types

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp.server.context import ServerRequestContext
    from mcp.server.mcpserver import MCPServer

#: how close an unknown name must be to a real one (0 to 1) to be offered as the one that was meant
CLOSE_ENOUGH = 0.5

#: names models use for an argument that has another name here; `difflib` finds the other typos
ALIASES = {
    "old_text": "old_string",
    "new_text": "new_string",
    "code": "new_source",
    "content": "new_source",
    "after": "where",
    "before": "where",
}


@dataclass(frozen=True)
class Rewrite:
    """How the arguments of the old interface of one tool become those of the new one: a name that was renamed, and a name that is made of several old ones (`target` from `path` and `symbol`)."""

    #: old name to new name
    renames: dict[str, str] = field(default_factory=dict)
    #: new name to (old names in order, the separator); the first old name must be given
    joins: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)


#: the rewrite of the arguments of a tool by the name of the tool (a tool that is not here is passed on as it is)
REWRITES: dict[str, Rewrite] = {}


@dataclass(frozen=True)
class Arguments:
    """The arguments of one tool: all names in order, and the ones without a default."""

    names: tuple[str, ...]
    required: frozenset[str]

    @classmethod
    def from_schema(cls, schema: dict[str, Any]) -> Arguments:
        """Take the arguments from the input schema of a tool (the one the client sees: what the SDK injects itself is not in it)."""
        properties = schema.get("properties")
        required = schema.get("required")
        return cls(
            tuple(properties) if isinstance(properties, dict) else (),
            frozenset(required) if isinstance(required, list) else frozenset(),
        )

    def listing(self) -> str:
        """Return the arguments as one line, a required one marked with `*`."""
        return ", ".join(
            f"{name}*" if name in self.required else name for name in self.names
        )

    def adapt(self, given: dict[str, Any], rewrite: Rewrite) -> dict[str, Any]:
        """Return `given` with the names of the old interface turned into the new ones: only a name this tool does not have, and only where the new name is free."""
        adapted = dict(given)
        for new, (olds, separator) in rewrite.joins.items():
            if new in self.names and new not in adapted and adapted.get(olds[0]):
                adapted[new] = separator.join(
                    str(adapted[old]) for old in olds if adapted.get(old)
                )
                for old in olds:
                    if old not in self.names:
                        adapted.pop(old, None)
        for old, new in rewrite.renames.items():
            if (
                old in adapted
                and old not in self.names
                and new in self.names
                and new not in adapted
            ):
                adapted[new] = adapted.pop(old)
        return adapted

    def problem(self, tool: str, given: dict[str, Any]) -> str:
        """Return the text that says what is wrong with the names in `given` (empty when they are right)."""
        unknown = [name for name in given if name not in self.names]
        missing = [
            name for name in self.names if name in self.required and name not in given
        ]
        if not unknown and not missing:
            return ""
        parts = []
        for name in unknown:
            close = self._closest(name)
            hint = f" (did you mean {close}?)" if close else ""
            parts.append(f"unknown argument {name}{hint}")
        if missing:
            parts.append(f"missing {', '.join(missing)}")
        return f"{tool}: {'; '.join(parts)}. Arguments: {self.listing()} (* required). Nothing was done."

    def _closest(self, name: str) -> str:
        """Return the argument that an unknown name most likely stands for (empty when none is close)."""
        alias = ALIASES.get(name, "")
        if alias in self.names:
            return alias
        close = difflib.get_close_matches(name, self.names, n=1, cutoff=CLOSE_ENOUGH)
        return close[0] if close else ""


class ArgumentCheck:
    """Server middleware: answer a call with unknown or missing argument names before the SDK validates it."""

    def __init__(self, rewrites: dict[str, Rewrite] | None = None) -> None:
        """Start unbound: until `bind` is called every call is passed on; `rewrites` is the table of old argument names (default: `REWRITES`)."""
        self._server: MCPServer[Any] | None = None
        self._tools: dict[str, Arguments] = {}
        self._on_refusal: Callable[[str, str], None] | None = None
        self._rewrites = REWRITES if rewrites is None else rewrites

    def bind(
        self,
        server: MCPServer[Any],
        on_refusal: Callable[[str, str], None] | None = None,
    ) -> None:
        """Read the arguments of the tools from `server`; `on_refusal(tool, text)` is told about every refused call (the call log)."""
        self._server = server
        self._on_refusal = on_refusal

    async def _arguments_of(self, name: str) -> Arguments | None:
        """Return the arguments of tool `name` (read from the server once; `None` for a tool it does not have)."""
        if name not in self._tools and self._server is not None:
            self._tools = {
                tool.name: Arguments.from_schema(tool.input_schema)
                for tool in await self._server.list_tools()
            }
        return self._tools.get(name)

    async def __call__(
        self,
        ctx: ServerRequestContext[Any],
        call_next: Callable[[ServerRequestContext[Any]], Awaitable[Any]],
    ) -> Any:  # noqa: ANN401
        """Check the names of a `tools/call`, then pass it on; the names of the old interface are turned into the new ones first."""
        if ctx.method != "tools/call":
            return await call_next(ctx)
        params = ctx.params or {}
        name = str(params.get("name", ""))
        given = params.get("arguments")
        known = await self._arguments_of(name)
        if known is None or not (given is None or isinstance(given, dict)):
            return await call_next(ctx)
        rewrite = self._rewrites.get(name)
        adapted = known.adapt(given or {}, rewrite) if rewrite else (given or {})
        text = known.problem(name, adapted)
        if not text:
            if adapted != (given or {}):
                ctx = replace(ctx, params={**params, "arguments": adapted})
            return await call_next(ctx)
        if self._on_refusal is not None:
            self._on_refusal(name, text)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], is_error=True
        )
