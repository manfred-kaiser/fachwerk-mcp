# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The names of the old interface that the argument check turns into the new ones (`fachwerk_mcp.arguments.Rewrite`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from fachwerk_mcp.arguments import ArgumentCheck, Arguments, Rewrite

EDIT = Rewrite(
    renames={"old_string": "old", "new_string": "new"},
    joins={"target": (("path",), ":")},
)
REPLACE = Rewrite(
    renames={"new_source": "new"},
    joins={"target": (("path", "symbol"), ":")},
)
EDIT_SCHEMA = {
    "properties": {"target": {}, "old": {}, "new": {}},
    "required": ["target", "old", "new"],
}
REPLACE_SCHEMA = {
    "properties": {"target": {}, "new": {}},
    "required": ["target", "new"],
}


@dataclass
class FakeTool:
    """A tool as the server lists it: a name and the schema of its arguments."""

    name: str
    input_schema: dict[str, Any]


class FakeServer:
    """The server of the argument check: it only lists its tools."""

    async def list_tools(self) -> list[FakeTool]:
        """Return the tools of the test."""
        return [
            FakeTool("code_edit_file", EDIT_SCHEMA),
            FakeTool("code_replace_symbol", REPLACE_SCHEMA),
            FakeTool("code_grep", {"properties": {"query": {}}, "required": ["query"]}),
        ]


@dataclass
class FakeContext:
    """The request of the argument check: a method and its parameters."""

    method: str = "tools/call"
    params: dict[str, Any] = field(default_factory=dict)


def arguments(schema: dict[str, Any]) -> Arguments:
    return Arguments.from_schema(schema)


def test_a_renamed_name_becomes_the_new_one_and_a_path_becomes_the_target() -> None:
    adapted = arguments(EDIT_SCHEMA).adapt(
        {"path": "a.py", "old_string": "x", "new_string": "y"}, EDIT
    )
    assert adapted == {"target": "a.py", "old": "x", "new": "y"}


def test_a_path_and_a_symbol_become_one_target() -> None:
    adapted = arguments(REPLACE_SCHEMA).adapt(
        {"path": "a.py", "symbol": "A.f", "new_source": "def f(): ..."}, REPLACE
    )
    assert adapted == {"target": "a.py:A.f", "new": "def f(): ..."}


def test_a_new_name_that_is_given_is_never_overwritten() -> None:
    given = {"target": "b.py", "path": "a.py", "old": "x", "new": "y"}
    adapted = arguments(EDIT_SCHEMA).adapt(given, EDIT)
    assert adapted["target"] == "b.py"
    assert adapted["path"] == "a.py"  # still unknown: the check names it


def test_a_symbol_without_a_path_is_left_alone() -> None:
    adapted = arguments(REPLACE_SCHEMA).adapt({"symbol": "A.f", "new": "x"}, REPLACE)
    assert "target" not in adapted


def test_a_name_that_the_tool_still_has_is_not_renamed() -> None:
    schema = {"properties": {"old": {}, "old_string": {}}, "required": []}
    adapted = arguments(schema).adapt({"old_string": "x"}, EDIT)
    assert adapted == {"old_string": "x"}


@pytest.mark.anyio
async def test_the_call_that_goes_on_has_the_new_names() -> None:
    check = ArgumentCheck({"code_edit_file": EDIT})
    check.bind(FakeServer())  # type: ignore[arg-type]
    context = FakeContext(
        params={
            "name": "code_edit_file",
            "arguments": {"path": "a.py", "old_string": "x", "new_string": "y"},
        }
    )
    passed: list[dict[str, Any]] = []

    async def call_next(ctx: Any) -> str:  # noqa: ANN401
        passed.append(ctx.params["arguments"])
        return "done"

    assert await check(context, call_next) == "done"  # type: ignore[arg-type]
    assert passed == [{"target": "a.py", "old": "x", "new": "y"}]


@pytest.mark.anyio
async def test_a_tool_without_a_rewrite_still_names_an_unknown_argument() -> None:
    check = ArgumentCheck({"code_edit_file": EDIT})
    check.bind(FakeServer())  # type: ignore[arg-type]
    context = FakeContext(
        params={"name": "code_grep", "arguments": {"pattern": "x"}},
    )

    async def call_next(ctx: Any) -> str:  # noqa: ANN401
        del ctx
        return "done"

    result = await check(context, call_next)  # type: ignore[arg-type]
    assert result.is_error
    assert "unknown argument pattern" in result.content[0].text
