# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The contract of the tool interface: one vocabulary for the parameters, short first sentences, and every tool of 0.2 accounted for."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
from mcp.client import Client

from fachwerk_mcp.toolsets.code import catalog
from fachwerk_mcp.toolsets.code.vocabulary import EVERYWHERE, REQUIRED, VOCABULARY
from tests.toolsets.support import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.types import Tool

    from fachwerk_mcp.storage.dirs import Dirs

JSON_TYPES = {"string": "str", "integer": "int", "boolean": "bool"}
#: the longest first sentence of a description (the model reads it for every tool, every turn)
FIRST_SENTENCE = 200
#: the tools of 0.2 that are not tools any more, with the tool that has them now
REMOVED = {
    "outline": "code_read",
    "find_symbol": "code_find",
    "read_symbol": "code_read",
    "find_references": "code_read",
    "find_implementations": "code_read",
    "read_file": "code_read",
    "read_library_source": "code_read",
    "find_strings": "code_grep",
    "project_overview": "code_read",
    "check_changed": "code_check",
    "lsp_definition": "code_read",
    "lsp_references": "code_read",
    "lsp_hover": "code_read",
    "lsp_symbols": "code_find",
    "lsp_diagnostics": "code_check",
    "restart_language_server": "fachwerk",
    "server_info": "fachwerk",
    "setup_status": "fachwerk",
    "fachwerk_info": "fachwerk",
    "config_get": "fachwerk",
    "config_status": "fachwerk",
    "config_propose": "config",
}


async def listed(dirs: Dirs, shop: Path) -> list[Tool]:
    async with Client(make_server(dirs, shop, line_tools=True)) as client:
        return list((await client.list_tools()).tools)


def schema_type(schema: dict[str, Any]) -> str:
    """Return the type name of the schema of one parameter (`Any` for one without a single type)."""
    return JSON_TYPES.get(str(schema.get("type")), "Any")


@pytest.mark.anyio
async def test_every_parameter_is_in_the_vocabulary_with_its_type_and_default(
    dirs: Dirs, shop: Path
) -> None:
    for tool in await listed(dirs, shop):
        for name, schema in tool.input_schema["properties"].items():
            if name in EVERYWHERE:
                continue
            assert name in VOCABULARY, f"{tool.name}: {name} is not in the vocabulary"
            word = VOCABULARY[name]
            assert schema_type(schema) == word.type, f"{tool.name}.{name}: type"
            if "default" in schema and word.default is not REQUIRED:
                assert schema["default"] == word.default, f"{tool.name}.{name}: default"


@pytest.mark.anyio
async def test_every_name_of_the_vocabulary_is_used(dirs: Dirs, shop: Path) -> None:
    used = {
        name
        for tool in await listed(dirs, shop)
        for name in tool.input_schema["properties"]
    }
    assert set(VOCABULARY) <= used
    assert set(VOCABULARY) | EVERYWHERE >= used


@pytest.mark.anyio
async def test_every_tool_has_a_short_first_sentence(dirs: Dirs, shop: Path) -> None:
    for tool in await listed(dirs, shop):
        description = (tool.description or "").strip()
        assert description, tool.name
        first = re.split(r"(?<=[.:])\s", description, maxsplit=1)[0]
        assert len(first) <= FIRST_SENTENCE, f"{tool.name}: {len(first)} characters"


@pytest.mark.anyio
async def test_a_name_has_the_same_meaning_in_every_tool(
    dirs: Dirs, shop: Path
) -> None:
    """A name that two tools share has the same type in both (the vocabulary has one entry per name)."""
    seen: dict[str, tuple[str, str]] = {}
    for tool in await listed(dirs, shop):
        for name, schema in tool.input_schema["properties"].items():
            kind = schema_type(schema)
            assert seen.setdefault(name, (kind, tool.name))[0] == kind, (
                name,
                tool.name,
            )


def test_every_tool_of_0_2_is_replaced_by_a_tool_of_0_3() -> None:
    tools = {spec.name for spec in catalog.derive(line_tools=True)} | {
        "fachwerk",
        "config",
    }
    assert set(REMOVED.values()) <= tools
    for old in REMOVED:
        assert old not in tools
        assert f"code_{old}" not in tools


def test_the_methods_of_the_toolbox_that_are_not_tools_say_where_they_went() -> None:
    merged = {
        name
        for name, reason in catalog.EXCLUDED.items()
        if reason.startswith("merged into")
    }
    toolbox_methods = {name for name in REMOVED if name in catalog.public_methods()}
    assert toolbox_methods == merged
