# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Keeps the tool list lean: the weight of the tool list is paid on every request of the model.

The schemas the SDK generates carry a `title` for the tool and for every parameter ("Old String" for `old_string`), which only repeats the name. This middleware
removes them from the answer of `tools/list`; nothing else changes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from mcp.server.context import ServerRequestContext


def strip_titles(schema: Any) -> Any:  # noqa: ANN401  # a JSON schema is any JSON value
    """Return the schema without `title` keywords; a parameter that is itself called `title` stays."""
    if isinstance(schema, list):
        return [strip_titles(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if key == "properties" and isinstance(value, dict):
            result[key] = {name: strip_titles(sub) for name, sub in value.items()}
        else:
            result[key] = strip_titles(value)
    return result


class CompactToolList:  # pylint: disable=too-few-public-methods
    """Server middleware: the schemas in the answer of `tools/list` lose their titles."""

    async def __call__(
        self,
        ctx: ServerRequestContext[Any],
        call_next: Callable[[ServerRequestContext[Any]], Awaitable[Any]],
    ) -> Any:  # noqa: ANN401
        """Pass the request on; shorten the schemas of a tool list."""
        result = await call_next(ctx)
        if ctx.method == "tools/list" and isinstance(result, dict):
            tools = result.get("tools")
            if isinstance(tools, list):
                result = {
                    **result,
                    "tools": [
                        (
                            {**tool, "inputSchema": strip_titles(tool["inputSchema"])}
                            if isinstance(tool, dict) and "inputSchema" in tool
                            else tool
                        )
                        for tool in tools
                    ],
                }
        return result
