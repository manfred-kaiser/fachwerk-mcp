# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tools beside the toolbox: `server_info` (with the self test) and the manual on demand."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp import __version__
from fachwerk_mcp.toolsets.code import manual
from tests.lsp.support import make_hub, missing_server_hub
from tests.toolsets.support import (
    PRICING,
    SECRET,
    call,
    make_server,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.mark.anyio
async def test_server_info_names_the_profile_the_tools_and_the_limits(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=make_hub())) as client:
        failed, text = await call(client, "fachwerk", topic="info")
    assert not failed
    assert "project shop" in text
    assert f"fachwerk-mcp {__version__}: " in text
    assert "Level write" in text
    assert "Tools (19)" in text
    assert "code_replace_symbol" in text
    assert "Checking tool: ruff " in text
    assert "Gate profile: light (the only profile)" in text
    assert "target version" in text
    assert "Language server for types (ty): ready" in text
    assert "Answers are cut at" in text
    assert SECRET not in text


@pytest.mark.anyio
async def test_server_info_names_an_environment_of_the_project_that_is_passed_over(
    dirs: Dirs, shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for folder in (shop / ".venv", tmp_path / "activated"):
        python = folder / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\n", encoding="utf-8")
        python.chmod(0o755)
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / "activated"))
    monkeypatch.delenv("FACHWERK_MCP_PYTHON")  # the suite sets one for the other tests
    async with Client(make_server(dirs, shop, hub=make_hub())) as client:
        failed, text = await call(client, "fachwerk", topic="info")
    assert not failed
    assert "which is passed over because another one is activated" in text
    assert ".venv/bin/python" in text
    assert "propose `python` with `config`" in text


@pytest.mark.anyio
async def test_server_info_without_a_name_lists_the_projects_when_there_are_several(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    async with Client(make_server(dirs, shop, other)) as client:
        failed, text = await call(client, "fachwerk", topic="info")
        named_failed, named = await call(
            client, "fachwerk", topic="info", project="other"
        )
    assert not failed
    assert "2 projects are available; name one with `project`" in text
    assert f"- shop ({shop.resolve()}): ty is" in text
    assert f"- other ({other.resolve()}): ty is" in text
    assert not named_failed
    assert "project other" in named


@pytest.mark.anyio
async def test_server_info_at_level_read_lists_only_what_can_be_called(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        _, text = await call(client, "fachwerk", topic="info")
    assert "code_read" in text
    assert "code_write_file" not in text
    assert "Tools (5)" in text


@pytest.mark.anyio
async def test_server_info_says_in_plain_words_that_a_language_server_is_missing(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=missing_server_hub())) as client:
        _, text = await call(client, "fachwerk", topic="info")
    line = next(
        row for row in text.splitlines() if row.startswith("Language server for types")
    )
    assert "NOT AVAILABLE" in line
    assert "Effect:" in line
    assert "code_read" in line


@pytest.mark.anyio
async def test_server_info_names_a_degraded_server_with_its_effect(
    dirs: Dirs, shop: Path
) -> None:
    hub = make_hub()
    async with Client(make_server(dirs, shop, hub=hub)) as client:
        await call(client, "code_check", target="shop/pricing.py", severity="warning")
        for running in hub.clients():
            running.degraded = True
            running.degraded_reason = "it kept crashing."
        _, text = await call(client, "fachwerk", topic="info")
    assert "DEGRADED for this project, it kept crashing." in text
    assert "Effect:" in text


@pytest.mark.anyio
async def test_the_self_test_works_in_a_copy_and_leaves_the_project_alone(
    dirs: Dirs, shop: Path
) -> None:
    before = {
        p.relative_to(shop): p.read_bytes() for p in shop.rglob("*") if p.is_file()
    }
    async with Client(make_server(dirs, shop, hub=make_hub())) as client:
        failed, text = await call(client, "fachwerk", topic="info", self_test=True)
    assert not failed
    assert "Result: YES" in text
    for check in (
        "checking tool",
        "index",
        "write gate (copy)",
        "change from outside",
    ):
        assert check in text
    assert {
        p.relative_to(shop): p.read_bytes() for p in shop.rglob("*") if p.is_file()
    } == before
    assert (shop / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_the_self_test_says_no_with_the_reason_for_an_empty_folder(
    dirs: Dirs, tmp_path: Path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    async with Client(make_server(dirs, empty, hub=make_hub())) as client:
        _, text = await call(client, "fachwerk", topic="info", self_test=True)
    assert "Result: NO. index:" in text
    assert "no Python files" in text


@pytest.mark.anyio
async def test_the_manual_lists_its_topics_and_answers_each(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, listing = await call(client, "fachwerk")
        assert "Topics of `fachwerk`" in listing
        for topic in manual.TOPICS:
            assert topic in listing
            failed, text = await call(client, "fachwerk", topic=topic)
            assert not failed
            assert text
            assert "Topics of `fachwerk`" not in text
        _, unknown = await call(client, "fachwerk", topic="nonsense")
    assert "Unknown topic 'nonsense'" in unknown
    assert "Topics of `fachwerk`" in unknown


@pytest.mark.anyio
async def test_the_start_topic_carries_the_overview_of_the_project(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, text = await call(client, "fachwerk", topic="start")
    assert text.startswith(
        "For every change to a Python file, use the code_* write tools"
    )
    assert "Getting to know a project" in text
    assert "Files: 4 Python files" in text
    assert SECRET not in text


@pytest.mark.anyio
async def test_the_manual_names_the_limit_in_force(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "12345")
    async with Client(make_server(dirs, shop)) as client:
        _, text = await call(client, "fachwerk", topic="limits")
    assert "12,345 characters" in text
