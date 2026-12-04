# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The server through the SDK's own client: tools, errors, access levels."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.access import AccessMiddleware, ToolLevels
from fachwerk_mcp.auth import Principal
from fachwerk_mcp.server import build_server
from fachwerk_mcp.settings import Settings
from tests.toolsets.support import text_of

pytestmark = pytest.mark.usefixtures("ty_ready")

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


async def _text(
    client: Client, name: str, arguments: dict[str, object]
) -> tuple[bool, str]:
    result = await client.call_tool(name, arguments)
    return result.is_error, text_of(result)


@pytest.mark.anyio
async def test_overview_of_the_single_project(dirs: Dirs, project: Path) -> None:
    server = build_server(Settings(roots=(project,)), dirs)
    async with Client(server) as client:
        failed, text = await _text(client, "code_project_overview", {})
    assert not failed
    assert "Files: 2 Python files" in text
    assert "pyproject: demo" in text
    assert ".env" not in text


@pytest.mark.anyio
async def test_foreign_project_is_an_error_the_model_can_read(
    dirs: Dirs, project: Path
) -> None:
    server = build_server(Settings(roots=(project,)), dirs)
    async with Client(server) as client:
        failed, text = await _text(client, "code_project_overview", {"project": "/etc"})
    assert failed
    assert "not an allowed project" in text


@pytest.mark.anyio
async def test_arguments_are_validated_by_the_sdk(dirs: Dirs, project: Path) -> None:
    server = build_server(Settings(roots=(project,)), dirs)
    async with Client(server) as client:
        failed, _ = await _text(client, "code_project_overview", {"project": 5.5})
    assert failed


@pytest.mark.anyio
async def test_nothing_is_written_into_the_project(dirs: Dirs, project: Path) -> None:
    before = sorted(p.relative_to(project) for p in project.rglob("*"))
    server = build_server(Settings(roots=(project,)), dirs)
    async with Client(server) as client:
        await _text(client, "code_project_overview", {})
    assert sorted(p.relative_to(project) for p in project.rglob("*")) == before


def test_levels_filter_and_refuse() -> None:
    levels = ToolLevels()
    levels.declare("read_it", "read")
    levels.declare("write_it", "write")
    reader = Principal("r", "read")
    assert levels.visible_to(reader, "read_it")
    assert not levels.visible_to(reader, "write_it")
    assert not levels.visible_to(reader, "undeclared")
    assert levels.visible_to(Principal("w", "write"), "write_it")


@pytest.mark.anyio
async def test_a_tool_above_the_level_is_neither_listed_nor_callable(
    dirs: Dirs, project: Path
) -> None:
    server = build_server(Settings(roots=(project,), level="read"), dirs)
    levels = next(
        m for m in server.middleware if isinstance(m, AccessMiddleware)
    ).levels

    @server.tool()
    def code_secret_write() -> str:
        """Write something (a tool registered by a test)."""
        return "written"

    levels.declare("code_secret_write", "write")
    async with Client(server) as client:
        listed = [t.name for t in (await client.list_tools()).tools]
        failed, text = await _text(client, "code_secret_write", {})
    assert "code_secret_write" not in listed
    assert "code_project_overview" in listed
    assert failed
    assert "needs level write" in text


@pytest.mark.anyio
async def test_an_undeclared_tool_is_refused(dirs: Dirs, project: Path) -> None:
    server = build_server(Settings(roots=(project,), level="write"), dirs)

    @server.tool()
    def forgotten() -> str:
        """Do something (a tool nobody gave a level)."""
        return "oops"

    async with Client(server) as client:
        failed, _ = await _text(client, "forgotten", {})
    assert failed


@pytest.mark.anyio
async def test_the_instructions_tell_the_client_to_write_python_only_through_the_tools(
    dirs: Dirs, project: Path
) -> None:
    server = build_server(Settings(roots=(project,)), dirs)
    async with Client(server) as client:
        text = client.instructions
    assert text
    assert len(text) < 1000
    assert "only .py and .pyi files" in text
    assert "must use the code_* write tools" in text[:200]
    assert "Do not change Python files with other tools" in text[:400]
    assert "Fix findings first; ignore one only if it cannot be fixed" in text
    assert "setup_status" in text
    assert "do not silently fall back" in text
    assert "Exception: files that are not Python" in text
