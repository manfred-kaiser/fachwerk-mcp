# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Registers the tools of the toolbox on the server.

The SDK builds the argument schema from the signature of the function it is given. The handler here has the signature of the toolbox method (types, defaults and the
parameter descriptions of its docstring) plus the optional `project` (and, for `run_command`, the answer of the question about a place outside the sandbox), so name, schema and description all come from the method.
"""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.elicitation import ElicitationResult
from mcp.server.mcpserver.resolve import Resolve

from fachwerk_mcp.projectconfig.first_use import ProfileAnswer
from fachwerk_mcp.toolsets.code import outside
from fachwerk_mcp.toolsets.code.catalog import derive

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.catalog import ToolSpec
    from fachwerk_mcp.toolsets.code.config_tools import ConfigTools
    from fachwerk_mcp.toolsets.code.runtime import CodeRuntime

PROJECT = "project"
OUTSIDE = "outside"
#: the tool whose command may name places outside the sandbox: the user is asked before it runs
ASKS = "run_command"
FIRST_USE = "first_use"
#: the tool every conversation calls first: it carries the first-use question (how the write gate should check this project)
STARTS = "project_overview"


def make_handler(
    runtime: CodeRuntime,
    spec: ToolSpec,
    config: ConfigTools | None = None,
) -> Callable[..., Awaitable[str]]:
    """Return the function the SDK registers for one tool: its signature is that of the toolbox method, `project` and the request context added.

    With `config`, the first tool of a conversation also carries the first-use question (see `ConfigTools.ask_first_use`).
    """
    first_use = config if spec.short == STARTS else None

    async def handler(**arguments: object) -> str:
        project = str(arguments.pop(PROJECT, ""))
        ask = None
        if spec.short == ASKS:
            ask = outside.asker(outside.answer_of(arguments.pop(OUTSIDE, None)))
        note = ""
        if first_use is not None:
            answer = arguments.pop(FIRST_USE, None)
            note = await first_use.settle_first_use(project, answer)
        text = await runtime.call_tool(spec.short, spec.level, project, arguments, ask)
        return f"{note}\n{text}" if note else text

    parameters = [
        *spec.parameters,
        inspect.Parameter(
            PROJECT,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            default="",
            annotation=str,
        ),
    ]
    if spec.short == ASKS:
        parameters.append(
            inspect.Parameter(
                OUTSIDE,
                inspect.Parameter.KEYWORD_ONLY,
                annotation=Annotated[
                    ElicitationResult[outside.Answer],
                    Resolve(outside.make_resolver(runtime)),
                ],
            ),
        )
    if first_use is not None:
        parameters.append(
            inspect.Parameter(
                FIRST_USE,
                inspect.Parameter.KEYWORD_ONLY,
                annotation=Annotated[
                    ElicitationResult[ProfileAnswer],
                    Resolve(first_use.ask_first_use),
                ],
            ),
        )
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
    config: ConfigTools | None = None,
) -> list[ToolSpec]:
    """Register every tool of the toolbox (the tools by line number only when the settings ask for them) and return what was registered."""
    specs = derive(line_tools=kit.state.settings.line_tools)
    for spec in specs:
        kit.add(
            make_handler(runtime, spec, config),
            name=spec.name,
            level=spec.level,
            description=spec.description,
            read_only=spec.read_only,
        )
    return specs
