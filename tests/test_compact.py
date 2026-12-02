# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The compact tool list: titles of the schemas are dropped, nothing else."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.compact import strip_titles
from tests.toolsets.support import make_project, make_server

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def test_titles_are_removed_at_every_depth() -> None:
    schema = {
        "title": "Tool",
        "type": "object",
        "properties": {
            "old_string": {"title": "Old String", "type": "string"},
            "items": {
                "title": "Items",
                "type": "array",
                "items": {"title": "Item", "type": "string"},
            },
        },
        "required": ["old_string"],
    }
    assert strip_titles(schema) == {
        "type": "object",
        "properties": {
            "old_string": {"type": "string"},
            "items": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["old_string"],
    }


def test_a_parameter_called_title_stays() -> None:
    schema = {
        "type": "object",
        "properties": {"title": {"title": "Title", "type": "string"}},
        "required": ["title"],
    }
    assert strip_titles(schema) == {
        "type": "object",
        "properties": {"title": {"type": "string"}},
        "required": ["title"],
    }


def test_values_that_are_no_schema_pass_through() -> None:
    assert strip_titles("text") == "text"
    assert strip_titles(None) is None
    assert strip_titles([{"title": "x", "a": 1}]) == [{"a": 1}]


@pytest.mark.anyio
async def test_no_tool_schema_of_the_server_carries_a_title(
    tmp_path: Path, dirs: Dirs
) -> None:
    root = make_project(tmp_path / "p")
    async with Client(make_server(dirs, root)) as client:
        tools = (await client.list_tools()).tools
    assert tools
    for tool in tools:
        assert "title" not in tool.input_schema
        assert all(
            "title" not in sub
            for sub in tool.input_schema.get("properties", {}).values()
        )
