# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools are derived from the public methods of the toolbox: none is forgotten, none is exposed by accident, the weight of the list stays small."""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox
from fachwerk_mcp.code.toolbox.constants import (
    LINE_TOOLS,
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
)
from fachwerk_mcp.lsp.hub import LspHub
from fachwerk_mcp.toolsets.code import catalog
from fachwerk_mcp.toolsets.code.surface_read import READ_SURFACE_TOOLS
from fachwerk_mcp.toolsets.code.surface_write import WriteSurface
from tests.lsp.support import fake_config
from tests.toolsets.support import make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs

#: characters of the whole tool list as the client receives it (names, descriptions, schemas, hints as compact JSON), by whether the tools by line number are on;
#: measured 27,386 and 29,030 (47 and 50 tools, with the three config tools and `read_library_source`), with room for a few more words
WEIGHT_BUDGETS = {False: 27_500, True: 29_150}
#: the most characters one tool may weigh (name, description and schema); the heaviest, `code_grep`, measures 1,131
TOOL_BUDGET = 1_300


def test_every_public_method_is_a_tool_or_excluded_with_a_reason() -> None:
    public = set(catalog.public_methods())
    tools = {spec.short for spec in catalog.derive(line_tools=True)}
    assert public | set(READ_SURFACE_TOOLS) == tools | set(catalog.EXCLUDED)
    assert not tools & set(catalog.EXCLUDED)


def test_an_exclusion_names_a_method_that_exists() -> None:
    assert set(catalog.EXCLUDED) <= set(catalog.public_methods())
    assert all(reason.strip() for reason in catalog.EXCLUDED.values())


def test_a_new_public_method_nobody_classified_fails_loudly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forgotten(_self: Toolbox) -> str:
        return "new"

    monkeypatch.setattr(Toolbox, "forgotten", forgotten, raising=False)
    assert "forgotten" in catalog.public_methods()
    with pytest.raises(LookupError, match="forgotten"):
        catalog.derive()


def test_levels_follow_the_tables_of_the_toolbox() -> None:
    levels = {spec.short: spec.level for spec in catalog.derive(line_tools=True)}
    assert set(levels.values()) == {"read", "write"}
    merged = set(catalog.EXCLUDED)
    assert {n for n, level in levels.items() if level == "read"} == (
        set(READ_ONLY_TOOLS) - merged
    ) | set(READ_SURFACE_TOOLS)
    assert {n for n, level in levels.items() if level == "write"} == set(WRITE_TOOLS)


def test_the_tools_agree_with_the_toolbox_list_of_tools(shop: Path) -> None:
    box = Toolbox(
        FileAccess(shop),
        Index(shop),
        CodeGate.from_config(shop, None),
        lsp=LspHub({"ty": fake_config()}),
        line_tools=True,
    )
    offered = set(box.tool_names(write=True))
    tools = {spec.short for spec in catalog.derive(line_tools=True)}
    assert tools == (offered - {"note"} - set(catalog.EXCLUDED)) | set(
        READ_SURFACE_TOOLS
    )


def test_the_tools_by_line_number_are_only_offered_when_asked_for() -> None:
    plain = {spec.short for spec in catalog.derive()}
    assert not plain & set(LINE_TOOLS)
    assert set(LINE_TOOLS) <= {spec.short for spec in catalog.derive(line_tools=True)}


def test_the_parameters_are_those_of_the_method_with_their_descriptions() -> None:
    spec = next(s for s in catalog.derive() if s.short == "replace_in_symbol")
    method = inspect.signature(WriteSurface.replace_in_symbol, eval_str=True)
    assert [p.name for p in spec.parameters] == list(method.parameters)[1:]
    first = spec.parameters[0].annotation
    assert "path.py:Class.method" in repr(first.__metadata__[0])


def test_a_description_without_args_section_keeps_its_parameter_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        Toolbox.restart_language_server,
        "__doc__",
        "Restart the servers.\n\nThe parameter name picks the server.",
    )
    spec = next(s for s in catalog.derive() if s.short == "restart_language_server")
    assert "The parameter name picks the server." in spec.description
    other = next(s for s in catalog.derive() if s.short == "replace_symbol")
    assert "Args" not in other.description
    assert "\n\n" not in other.description


def test_split_docstring() -> None:
    text = "Do it.\n\nMore.\n\nArgs:\n    a: the first\n        continued\n    b: the second\n"
    head, docs = catalog.split_docstring(text)
    assert head == "Do it.\n\nMore."
    assert docs == {"a": "the first continued", "b": "the second"}


@pytest.mark.anyio
@pytest.mark.parametrize("line_tools", [False, True])
async def test_the_list_has_every_tool_and_stays_below_the_weight_budget(
    dirs: Dirs, shop: Path, *, line_tools: bool
) -> None:
    async with Client(make_server(dirs, shop, line_tools=line_tools)) as client:
        tools = (await client.list_tools()).tools
    registered = {t.name for t in tools}
    expected = {spec.name for spec in catalog.derive(line_tools=line_tools)}
    assert expected <= registered
    assert ("code_delete_lines" in registered) is line_tools
    assert all(n.startswith("code_") for n in expected)
    extras = registered - expected
    assert extras == {
        "server_info",
        "setup_status",
        "fachwerk_info",
        "config_get",
        "config_propose",
        "config_status",
    }
    weights = {
        t.name: len(
            json.dumps(
                t.model_dump(by_alias=True, exclude_none=True), separators=(",", ":")
            )
        )
        for t in tools
    }
    assert max(weights.values()) < TOOL_BUDGET, max(weights, key=weights.__getitem__)
    assert sum(weights.values()) < WEIGHT_BUDGETS[line_tools]


@pytest.mark.anyio
async def test_no_schema_carries_titles_or_a_second_structured_copy(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        tools = (await client.list_tools()).tools
    for tool in tools:
        assert tool.output_schema is None
        assert '"title"' not in json.dumps(tool.input_schema)
        assert tool.input_schema["properties"]["project"]["default"] == ""
