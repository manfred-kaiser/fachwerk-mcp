# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Registers the tools of the toolbox on the server.

The SDK builds the argument schema from the signature of the function it is given. The handler here has the signature of the toolbox method (types, defaults and the
parameter descriptions of its docstring) plus the optional `project`, so name, schema and description all come from the method.
"""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.toolsets.code.catalog import derive

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.catalog import ToolSpec
    from fachwerk_mcp.toolsets.code.runtime import CodeRuntime

PROJECT = "project"


def make_handler(
    runtime: CodeRuntime,
    spec: ToolSpec,
) -> Callable[..., Awaitable[str]]:
    """Return the function the SDK registers for one tool: its signature is that of the toolbox method, with `project` added."""

    async def handler(**arguments: object) -> str:
        project = str(arguments.pop(PROJECT, ""))
        return await runtime.call_tool(spec.short, spec.level, project, arguments)

    parameters = [
        *spec.parameters,
        inspect.Parameter(
            PROJECT,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            default="",
            annotation=str,
        ),
    ]
    signature = inspect.Signature(parameters, return_annotation=str)
    function: Any = handler
    function.__signature__ = signature
    function.__annotations__ = {
        **{p.name: p.annotation for p in parameters},
        "return": str,
    }
    function.__name__ = spec.name
    function.__doc__ = spec.description
    return handler


def register_toolbox(
    kit: Toolkit,
    runtime: CodeRuntime,
) -> list[ToolSpec]:
    """Register every tool of the toolbox (the tools by line number only when the settings ask for them) and return what was registered."""
    specs = derive(line_tools=kit.state.settings.line_tools)
    for spec in specs:
        kit.add(
            make_handler(runtime, spec),
            name=spec.name,
            level=spec.level,
            description=spec.description,
            read_only=spec.read_only,
        )
    return specs
