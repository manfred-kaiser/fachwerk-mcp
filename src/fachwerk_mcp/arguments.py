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
    "old_text": "old",
    "new_text": "new",
    "code": "new",
    "content": "new",
    "after": "where",
    "before": "where",
}


@dataclass(frozen=True)
class Rewrite:
    """How the arguments of the old interface of one tool become those of the new one: a name that was renamed (its value may change with it), and a name that is made of several old ones (`target` from `path` and `symbol`)."""

    #: old name to new name
    renames: dict[str, str] = field(default_factory=dict)
    #: new name to (old names in order, the separator); the first old name must be given
    joins: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)
    #: old name to (new name, the function that turns the old value into the new one): `mode="regex"` becomes `regex=True`
    converts: dict[str, tuple[str, Callable[[Any], Any]]] = field(default_factory=dict)


#: the rewrite of the arguments of a tool by the name of the tool (a tool that is not here is passed on as it is)
REWRITES: dict[str, Rewrite] = {}


def _regex_mode(value: Any) -> bool:  # noqa: ANN401
    """Turn the old `mode` (`literal` or `regex`) into the flag `regex`."""
    return bool(value == "regex")


def _by_name_mode(value: Any) -> bool:  # noqa: ANN401
    """Turn the old `mode` (`symbol` or `by_name`) of `rename_symbol` into the flag `by_name`."""
    return bool(value == "by_name")


def _negated(value: Any) -> bool:  # noqa: ANN401
    """Turn the old `substring` into the flag `exact`: the opposite."""
    return not bool(value)


def _code_region(value: Any) -> str:  # noqa: ANN401
    """Turn the old flag `only_code` into the `region` of `code_grep`."""
    return "code" if value else "all"


_TARGET_OF_PATH: dict[str, tuple[tuple[str, ...], str]] = {"target": (("path",), ":")}
_TARGET_OF_PATH_AND_SYMBOL: dict[str, tuple[tuple[str, ...], str]] = {
    "target": (("path", "symbol"), ":")
}
_TEXT_NAMES: dict[str, str] = {
    "old_string": "old",
    "new_string": "new",
    "allow_multiple": "all_matches",
}
REWRITES.update(
    {
        "code_replace_symbol": Rewrite(
            renames={"new_source": "new"}, joins=_TARGET_OF_PATH_AND_SYMBOL
        ),
        "code_replace_in_symbol": Rewrite(
            renames=_TEXT_NAMES,
            joins=_TARGET_OF_PATH_AND_SYMBOL,
            converts={"mode": ("regex", _regex_mode)},
        ),
        "code_add_code": Rewrite(
            renames={"new_source": "new"}, joins=_TARGET_OF_PATH_AND_SYMBOL
        ),
        "code_edit_file": Rewrite(
            renames=_TEXT_NAMES,
            joins=_TARGET_OF_PATH,
            converts={"mode": ("regex", _regex_mode)},
        ),
        "code_write_file": Rewrite(renames={"content": "new"}, joins=_TARGET_OF_PATH),
        "code_delete_symbol": Rewrite(joins=_TARGET_OF_PATH_AND_SYMBOL),
        "code_delete_file": Rewrite(joins=_TARGET_OF_PATH),
        "code_move_file": Rewrite(
            renames={"new_path": "new"}, joins=_TARGET_OF_PATH_AND_SYMBOL
        ),
        "code_rename_symbol": Rewrite(
            renames={"new_name": "new", "path": "scope"},
            joins={"target": (("old_name",), ":")},
            converts={"mode": ("by_name", _by_name_mode)},
        ),
        "code_replace_in_files": Rewrite(
            renames={
                "pattern": "old",
                "replacement": "new",
                "glob": "scope",
                "expected_count": "expected",
            },
            converts={"mode": ("regex", _regex_mode)},
        ),
        "code_apply_changes": Rewrite(renames={"changes": "ops"}),
        "code_read": Rewrite(
            renames={"symbol": "target", "name": "target"},
            joins=_TARGET_OF_PATH_AND_SYMBOL,
        ),
        "code_find": Rewrite(
            renames={
                "name": "query",
                "pattern": "query",
                "max_matches": "limit",
                "path": "scope",
            },
            converts={"substring": ("exact", _negated)},
        ),
        "code_grep": Rewrite(
            renames={"pattern": "query", "path": "scope", "exclude_glob": "exclude"},
            converts={"only_code": ("region", _code_region)},
        ),
        "code_check": Rewrite(
            renames={"path": "target", "min_severity": "severity"},
        ),
    }
)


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
            self._join(adapted, new, olds, separator)
        for old, new in rewrite.renames.items():
            if self._replaceable(adapted, old, new):
                adapted[new] = adapted.pop(old)
        for old, (new, convert) in rewrite.converts.items():
            if self._replaceable(adapted, old, new):
                adapted[new] = convert(adapted.pop(old))
        return adapted

    def _join(
        self,
        adapted: dict[str, Any],
        new: str,
        olds: tuple[str, ...],
        separator: str,
    ) -> None:
        """Make the name `new` of the old names `olds` (the first must be given), in `adapted`.

        Several old values become one only when all are strings; one value of another type is passed on as it is, for the SDK to refuse, and several that do not fit are left, so that the check names them.
        """
        if new not in self.names or new in adapted or not adapted.get(olds[0]):
            return
        parts = [adapted[old] for old in olds if adapted.get(old)]
        if len(parts) == 1:
            adapted[new] = parts[0]
        elif all(isinstance(part, str) for part in parts):
            adapted[new] = separator.join(parts)
        else:
            return
        for old in olds:
            if old not in self.names:
                adapted.pop(old, None)

    def _replaceable(self, given: dict[str, Any], old: str, new: str) -> bool:
        """Tell whether the old name may become the new one: it is given, the tool does not have it, the tool has the new one and it is free."""
        return (
            old in given
            and old not in self.names
            and new in self.names
            and new not in given
        )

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
