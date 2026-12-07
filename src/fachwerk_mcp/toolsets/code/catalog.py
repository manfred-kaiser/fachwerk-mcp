# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools of the code toolbox, derived from its public methods.

A tool is a public method of `Toolbox`: the name is the method name with the prefix `code_`, the parameters (names, types, defaults) are those of the method, the
descriptions of the parameters come from the `Args:` section of its docstring, and the description is the first paragraph of the docstring. A method whose
docstring has no `Args:` section explains its parameters in the later paragraphs; then the description is the whole text, so that no parameter is left without a word. Nothing is written by hand a second
time. The level of a tool comes from the name tables of the toolbox (`READ_ONLY_TOOLS`, `WRITE_TOOLS`).

A public method that is not a tool is listed in `EXCLUDED` with the reason. A test fails when a public method is neither a tool nor excluded, or when a tool
has no level, so a new method cannot be forgotten or exposed by accident.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Final

from pydantic import Field

from fachwerk_mcp.code.toolbox import Toolbox
from fachwerk_mcp.code.toolbox.constants import (
    LINE_TOOLS,
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
)
from fachwerk_mcp.toolsets.code.surface_read import READ_SURFACE_TOOLS, ReadSurface
from fachwerk_mcp.toolsets.code.surface_write import SURFACE_TOOLS, WriteSurface

if TYPE_CHECKING:
    from collections.abc import Callable

PREFIX: Final = "code_"
#: public methods of the toolbox that are not tools, each with the reason
EXCLUDED: Final[dict[str, str]] = {
    "file_outline": "helper of `outline`",
    "follow_up": "text appended to the report of a change, not a request",
    "changed_units": "helper of the report of a change",
    "write": "writes one file through the gate; the write tools call it",
    "git": "internal read-only git runner behind `check_changed`",
    "sync_with_disk": "the runtime calls it before every call",
    "note": "a note of a run that a client cannot read back",
    "notes_text": "the notes for an agent's own prompt",
    "reads_summary": "a summary for an agent's own report",
    "tool_names": "the list of tools for a level (the table this module follows)",
    "locate": "symbol lookup used by the tools",
    "resolve_target": "resolves the target of a tool against the project; the tools call it",
    "owner_of": "lookup used by the tools",
    "class_map": "lookup used by the tools",
    "names_map": "lookup used by the tools",
    "count_read": "bookkeeping of the read counters",
    "project_overview": "merged into `code_read` (no target, or view=overview)",
    "outline": "merged into `code_read` (view=outline)",
    "read_symbol": "merged into `code_read` (view=source)",
    "read_file": "merged into `code_read` (a file or `path:10-40`)",
    "read_library_source": "merged into `code_read` (target `pkg:module`)",
    "find_references": "merged into `code_read` (view=refs)",
    "find_implementations": "merged into `code_read` (view=impls)",
    "lsp_references": "merged into `code_read` (view=refs with precise)",
    "lsp_definition": "merged into `code_read` (view=def)",
    "lsp_hover": "merged into `code_read` (view=type)",
    "find_symbol": "merged into `code_find`",
    "lsp_symbols": "merged into `code_find` and `code_read` (a library outline)",
    "find_strings": "merged into `code_grep` (region=strings or sql)",
    "restart_language_server": "merged into `fachwerk` (topic servers, restart)",
    "check_changed": "merged into `code_check` (changed, or no target)",
    "lsp_diagnostics": "merged into `code_check` (severity, references or a definition)",
}


@dataclass(frozen=True)
class ToolSpec:
    """One tool of the toolbox as the server offers it."""

    short: str
    level: str
    description: str
    parameters: tuple[inspect.Parameter, ...]

    @property
    def name(self) -> str:
        """The name on the wire."""
        return PREFIX + self.short

    @property
    def read_only(self) -> bool:
        """Whether the tool only reads (the hint clients use to skip a question)."""
        return self.level == "read"


def public_methods() -> list[str]:
    """Return the names of the public methods of `Toolbox` (functions, not underscore names, not class methods or attributes)."""
    return sorted(
        name
        for name, member in inspect.getmembers(Toolbox)
        if not name.startswith("_") and inspect.isfunction(member)
    )


def level_of(short: str) -> str | None:
    """Return the access level of a tool from the tables of the toolbox, or `None` when the tables do not know it."""
    if short in WRITE_TOOLS:
        return "write"
    if short in READ_SURFACE_TOOLS or short in READ_ONLY_TOOLS:
        return "read"
    return None


def split_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """Split a docstring into the text before `Args:` and the descriptions of the parameters (continuation lines are joined)."""
    head, _, tail = doc.partition("\nArgs:\n")
    found: dict[str, str] = {}
    name = ""
    for line in tail.splitlines():
        match = re.match(r"\s+(\w+): (.*)", line)
        if match:
            name = match.group(1)
            found[name] = match.group(2).strip()
        elif name and line.strip():
            found[name] += " " + line.strip()
    return head.strip(), found


def _parameters(
    method: Callable[..., object], docs: dict[str, str]
) -> tuple[inspect.Parameter, ...]:
    """Return the parameters without `self`, with evaluated annotations that carry the description of the parameter."""
    signature = inspect.signature(method, eval_str=True)
    result = []
    for parameter in list(signature.parameters.values())[1:]:
        annotation = parameter.annotation
        if (
            getattr(method, "__name__", "") == "apply_changes"
            and parameter.name == "ops"
        ):
            annotation = Any  # a list or its JSON text: the tool answers a wrong value with a message and an example, not a schema error
        if parameter.name in docs:
            annotation = Annotated[annotation, Field(description=docs[parameter.name])]
        result.append(parameter.replace(annotation=annotation))
    return tuple(result)


def derive(*, line_tools: bool = False) -> list[ToolSpec]:
    """Return the tools of the toolbox in the order of the tables; the tools by line number only with `line_tools`.

    `LookupError` for a public method that is neither excluded nor in a table: the toolbox grew a method nobody classified.
    """
    specs: list[ToolSpec] = []
    for short in sorted({*public_methods(), *READ_SURFACE_TOOLS}):
        if short in EXCLUDED or (short in LINE_TOOLS and not line_tools):
            continue
        level = level_of(short)
        if level is None:
            msg = f"the toolbox method {short!r} is neither a tool in the tables nor excluded"
            raise LookupError(msg)
        owner = (
            WriteSurface
            if short in SURFACE_TOOLS
            else ReadSurface if short in READ_SURFACE_TOOLS else Toolbox
        )
        method = getattr(owner, short)
        description, docs = split_docstring(inspect.getdoc(method) or "")
        if docs:
            description = description.split("\n\n")[0]
        specs.append(ToolSpec(short, level, description, _parameters(method, docs)))
    order = [*READ_SURFACE_TOOLS, *READ_ONLY_TOOLS, *WRITE_TOOLS]
    return sorted(specs, key=lambda spec: order.index(spec.short))
