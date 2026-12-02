# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The tools beside the toolbox: notes, `server_info` (with the self test) and the manual on demand."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from mcp.client import Client

from fachwerk_mcp.toolsets.code import manual
from tests.lsp.support import make_hub, missing_server_hub
from tests.toolsets.support import (
    PRICING,
    SECRET,
    call,
    make_project,
    make_server,
    names,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


@pytest.mark.anyio
async def test_a_note_can_be_written_listed_read_changed_and_removed(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        assert (await call(client, "memory_list")) == (False, "No notes yet.")
        failed, text = await call(
            client, "memory_write", name="plan", text="Step one.\n"
        )
        assert not failed, text
        _, listing = await call(client, "memory_list")
        assert "plan" in listing
        assert (await call(client, "memory_read", name="plan")) == (
            False,
            "Step one.\n",
        )
        failed, text = await call(
            client, "memory_edit", name="plan", old="one", new="two"
        )
        assert not failed, text
        assert (await call(client, "memory_read", name="plan"))[1] == "Step two.\n"
        failed, text = await call(client, "memory_delete", name="plan")
        assert not failed, text
        assert (await call(client, "memory_list"))[1] == "No notes yet."


@pytest.mark.anyio
async def test_notes_live_outside_the_project_and_global_ones_reach_every_project(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    other = make_project(tmp_path / "second", "blog")
    before = sorted(p.relative_to(shop) for p in shop.rglob("*"))
    async with Client(make_server(dirs, shop, other)) as client:
        await call(
            client, "memory_write", name="local", text="only shop", project="shop"
        )
        await call(
            client, "memory_write", name="global/style", text="for all", project="shop"
        )
        _, in_shop = await call(client, "memory_list", project="shop")
        _, in_blog = await call(client, "memory_list", project="blog")
    assert "local" in in_shop
    assert "global/style" in in_shop
    assert "local" not in in_blog
    assert "global/style" in in_blog
    assert sorted(p.relative_to(shop) for p in shop.rglob("*")) == before


@pytest.mark.anyio
async def test_a_note_with_a_secret_is_refused_and_not_kept(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client,
            "memory_write",
            name="keys",
            text=f"password = {SECRET}\napi_key = sk-abcdefghijklmnopqrstuvwxyz123456\n",
        )
        assert failed
        assert SECRET not in text
        assert (await call(client, "memory_list"))[1] == "No notes yet."


@pytest.mark.anyio
async def test_a_wrong_note_name_and_a_missing_note_are_errors_for_the_model(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "memory_read", name="../../etc/passwd")
        assert failed
        assert "root:" not in text
        failed, _ = await call(client, "memory_read", name="nothing")
        assert failed


@pytest.mark.anyio
async def test_at_level_read_notes_can_be_read_but_not_written(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        listed = await names(client)
        assert "memory_list" in listed
        assert "memory_write" not in listed
        failed, text = await call(client, "memory_write", name="x", text="y")
        assert failed
        assert "level" in text


@pytest.mark.anyio
async def test_server_info_names_the_profile_the_tools_and_the_limits(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=make_hub())) as client:
        failed, text = await call(client, "server_info")
    assert not failed
    assert "project shop" in text
    assert "Level run" in text
    assert "code_run_tests" in text
    assert "Checking tools in the library worker" in text
    assert "black " in text
    assert "Language server for types (ty): ready" in text
    assert "Sandbox:" in text
    assert "Answers are cut at" in text
    assert SECRET not in text


@pytest.mark.anyio
async def test_server_info_at_level_read_lists_only_what_can_be_called(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, level="read")) as client:
        _, text = await call(client, "server_info")
    assert "code_read_file" in text
    assert "code_write_file" not in text
    assert "code_run_tests" not in text


@pytest.mark.anyio
async def test_server_info_says_in_plain_words_that_a_language_server_is_missing(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop, hub=missing_server_hub())) as client:
        _, text = await call(client, "server_info")
    line = next(
        row for row in text.splitlines() if row.startswith("Language server for types")
    )
    assert "NOT AVAILABLE" in line
    assert "Effect:" in line
    assert "mypy only" in line


@pytest.mark.anyio
async def test_server_info_names_a_degraded_server_with_its_effect(
    dirs: Dirs, shop: Path
) -> None:
    hub = make_hub()
    async with Client(make_server(dirs, shop, hub=hub)) as client:
        await call(client, "code_lsp_diagnostics", path="shop/pricing.py")
        for running in hub.clients():
            running.degraded = True
            running.degraded_reason = "it kept crashing."
        _, text = await call(client, "server_info")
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
        failed, text = await call(client, "server_info", self_test=True)
    assert not failed
    assert "Result: YES" in text
    for check in (
        "checking tools",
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
        _, text = await call(client, "server_info", self_test=True)
    assert "Result: NO. index:" in text
    assert "no Python files" in text


@pytest.mark.anyio
async def test_the_manual_lists_its_topics_and_answers_each(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, listing = await call(client, "fachwerk_info")
        assert "Topics of fachwerk_info" in listing
        for topic in manual.TOPICS:
            assert topic in listing
            failed, text = await call(client, "fachwerk_info", topic=topic)
            assert not failed
            assert text
            assert "Topics of fachwerk_info" not in text
        _, unknown = await call(client, "fachwerk_info", topic="nonsense")
    assert "Unknown topic 'nonsense'" in unknown
    assert "Topics of fachwerk_info" in unknown


@pytest.mark.anyio
async def test_the_start_topic_carries_the_overview_of_the_project(
    dirs: Dirs, shop: Path
) -> None:
    async with Client(make_server(dirs, shop)) as client:
        _, text = await call(client, "fachwerk_info", topic="start")
    assert "Getting to know a project" in text
    assert "Files: 4 Python files" in text
    assert SECRET not in text


@pytest.mark.anyio
async def test_the_manual_names_the_limit_in_force(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "12345")
    async with Client(make_server(dirs, shop)) as client:
        _, text = await call(client, "fachwerk_info", topic="limits")
    assert "12,345 characters" in text
