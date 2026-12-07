# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""How a call runs: the settings of the project, time limits, a busy project, failures nobody planned for, the call log."""

from __future__ import annotations

import json
import logging
import threading
import time
import venv
from typing import TYPE_CHECKING, Any

import anyio
import pytest
from mcp.client import Client

from fachwerk_mcp.calls.monitor import Monitor
from fachwerk_mcp.code import abort
from fachwerk_mcp.code.toolbox import Toolbox
from fachwerk_mcp.projects.registry import ProjectRegistry
from fachwerk_mcp.settings import Settings
from fachwerk_mcp.state import AppState
from fachwerk_mcp.toolsets.code import runtime as runtime_module
from tests.toolsets.support import (
    NEW_NET,
    PRICING,
    SECRET,
    call,
    make_server,
    replace_net,
)

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.storage.dirs import Dirs


def configure(dirs: Dirs, root: Path, **table: object) -> None:
    """Write the user configuration of one project (`[projects."<root>"]`)."""
    dirs.config.mkdir(parents=True, exist_ok=True)
    lines = [f'[projects."{root}"]']
    for key, value in table.items():
        lines.append(f"{key} = {json.dumps(value)}")
    dirs.config_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def records(dirs: Dirs) -> list[dict[str, Any]]:
    path = dirs.state / "mcp-calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


# -- what the settings of the project allow -------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_read_only_project_refuses_every_write(dirs: Dirs, shop: Path) -> None:
    configure(dirs, shop, read_only=True)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await replace_net(client, NEW_NET)
        new_failed, new_text = await call(
            client, "code_write_file", target="shop/new.py", new="X = 1\n"
        )
        read_failed, _ = await call(
            client, "code_read", view="source", target="shop/pricing.py"
        )
        info_failed, info = await call(client, "fachwerk", topic="info")
    assert failed
    assert "read only" in text
    assert new_failed
    assert "do not allow changing code" in new_text
    assert not (shop / "shop" / "new.py").exists()
    assert not read_failed
    assert not info_failed
    assert "read only" in info
    assert (shop / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_an_excluded_tool_is_refused_and_named_by_the_server_info(
    dirs: Dirs, shop: Path
) -> None:
    configure(dirs, shop, exclude_tools=["write_file", "delete_file"])
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_write_file", target="shop/new.py", new="X = 1\n"
        )
        _, info = await call(client, "fachwerk", topic="info")
    assert failed
    assert "switched off for this project" in text
    assert not (shop / "shop" / "new.py").exists()
    assert "code_write_file" not in info.split("Tools (")[1].split("\n")[0]
    assert "excluded tools: delete_file, write_file" in info


@pytest.mark.anyio
async def test_the_plan_profile_proposes_settings_but_changes_no_code(
    dirs: Dirs, shop: Path
) -> None:
    configure(dirs, shop, profile="plan")
    async with Client(make_server(dirs, shop)) as client:
        code_failed, _ = await replace_net(client, NEW_NET)
        proposal_failed, proposal = await call(
            client, "config", settings={"ignore": ["gen/"]}, reason="x"
        )
    assert code_failed
    assert not proposal_failed, proposal


# -- failures ------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_an_unexpected_exception_is_a_short_text_and_logged(
    dirs: Dirs,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def explode(_self: Toolbox) -> str:
        msg = f"broke at /home/someone/project with {SECRET}"
        raise RuntimeError(msg)

    monkeypatch.setattr(Toolbox, "check_changed", explode)
    with caplog.at_level(logging.ERROR, logger=runtime_module.__name__):
        async with Client(make_server(dirs, shop)) as client:
            failed, text = await call(client, "code_check")
            again, _ = await call(client, "code_read")
    assert failed
    assert "RuntimeError" in text
    assert "Traceback" not in text
    assert "/home/someone" not in text
    assert "see the log" in text or "log of the server" in text
    assert not again  # the next call works
    assert any("code_check" in r.getMessage() and r.exc_info for r in caplog.records)
    line = next(r for r in records(dirs) if r["tool"] == "code_check")
    assert line["kind"] == "error"
    assert SECRET not in json.dumps(line)


@pytest.mark.anyio
async def test_a_call_that_runs_out_of_time_is_abandoned_and_writes_nothing(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(_self: Toolbox) -> str:
        for _ in range(500):
            abort.checkpoint()
            time.sleep(0.01)
        return "finished"

    monkeypatch.setattr(runtime_module, "CALL_SECONDS", 0.3)
    monkeypatch.setattr(Toolbox, "check_changed", slow)
    async with Client(make_server(dirs, shop)) as client:
        started = time.monotonic()
        failed, text = await call(client, "code_check")
        waited = time.monotonic() - started
        again, _ = await call(client, "code_read")
    assert failed
    assert "ran out of time" in text
    assert "nothing was written" in text
    assert waited < 3
    assert not again
    assert (
        next(r for r in records(dirs) if r["tool"] == "code_check")["kind"] == "timeout"
    )


@pytest.mark.anyio
async def test_a_second_call_waits_for_the_project_and_gives_up_when_it_stays_busy(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    started = threading.Event()

    def hold(_self: Toolbox) -> str:
        started.set()
        release.wait(5)
        return "held"

    monkeypatch.setattr(runtime_module, "LOCK_SECONDS", 0.3)
    monkeypatch.setattr(Toolbox, "check_changed", hold)
    async with Client(make_server(dirs, shop)) as client:
        results: list[tuple[bool, str]] = []

        async def first() -> None:
            results.append(await call(client, "code_check"))

        async with anyio.create_task_group() as group:
            group.start_soon(first)
            await anyio.to_thread.run_sync(started.wait, 5)
            busy_failed, busy_text = await call(client, "code_read")
            release.set()
        assert results == [(False, "held")]
    assert busy_failed
    assert "still holds this project" in busy_text
    assert next(r for r in records(dirs) if r["tool"] == "code_read")["kind"] == "busy"


@pytest.mark.anyio
async def test_calls_of_one_project_run_one_at_a_time(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = []
    overlap = []

    def work(_self: Toolbox) -> str:
        running.append(1)
        if len(running) > 1:
            overlap.append(1)
        time.sleep(0.1)
        running.pop()
        return "ok"

    monkeypatch.setattr(Toolbox, "check_changed", work)
    async with (
        Client(make_server(dirs, shop)) as client,
        anyio.create_task_group() as group,
    ):
        for _ in range(3):
            group.start_soon(call, client, "code_check")
    assert not overlap


@pytest.mark.anyio
async def test_a_long_answer_is_clipped_with_a_note(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "2000")
    monkeypatch.setattr(Toolbox, "check_changed", lambda _self: "line of text\n" * 1000)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_check")
    assert not failed
    assert len(text) < 2200
    assert "Output shortened" in text


# -- the call log and the monitor ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_every_call_is_logged_without_contents(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop)) as client:
        await call(client, "code_read", target="shop/pricing.py:net")
        await call(client, "code_read", view="source", target=".env")
        await replace_net(client, NEW_NET)
        await call(client, "code_read")
        await call(client, "fachwerk", topic="tools")
        await call(client, "fachwerk", topic="info")
    raw = (dirs.state / "mcp-calls.jsonl").read_text()
    rows = records(dirs)
    assert [r["tool"] for r in rows] == [
        "code_read",
        "code_read",
        "code_replace_symbol",
        "code_read",
        "fachwerk",
        "fachwerk",
    ]
    assert [r["kind"] for r in rows] == ["ok", "refused", "ok", "ok", "ok", "ok"]
    assert rows[1]["reason"] == "secret"
    for forbidden in ("pricing", "hunter2", "gross", "net(", ".env", str(shop)):
        assert forbidden not in raw
    assert all(len(r["root"]) <= 8 for r in rows)
    assert (dirs.state / "mcp-calls.jsonl").stat().st_mode & 0o777 == 0o600


@pytest.mark.anyio
async def test_the_monitor_counts_calls_and_errors(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monitor = Monitor()
    monkeypatch.setattr(runtime_module, "MONITOR", monitor)
    async with Client(make_server(dirs, shop)) as client:
        await call(client, "code_read")
        await call(client, "code_read", target="nothing_like_it")
    snapshot = monitor.snapshot()
    assert snapshot["calls"] == 2
    assert snapshot["errors"] == 1
    assert snapshot["running"] == []
    assert [c["tool"] for c in snapshot["recent"]] == [
        "code_read",
        "code_read",
    ]


def test_the_arguments_of_apply_changes_lose_the_prefix_of_the_tool_names() -> None:
    raw = json.dumps(
        [{"tool": "code_edit_file", "target": "a.py"}, {"tool": "write_file"}]
    )
    fixed = runtime_module.normalize_arguments("apply_changes", {"ops": raw})
    assert [c["tool"] for c in json.loads(str(fixed["ops"]))] == [
        "edit_file",
        "write_file",
    ]
    other: dict[str, object] = {"ops": raw}
    assert runtime_module.normalize_arguments("edit_file", other) is other
    broken: dict[str, object] = {"ops": "not json"}
    assert runtime_module.normalize_arguments("apply_changes", broken) == {
        "ops": "not json"
    }


def test_the_language_server_runs_with_the_python_setting_of_the_project(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    venv.create(tmp_path / "outside", with_pip=False)
    python = tmp_path / "outside" / "bin" / "python"
    configure(dirs, shop.resolve(), python=str(python))
    settings = Settings(roots=(shop,))
    runtime = runtime_module.CodeRuntime(
        AppState(settings, dirs, ProjectRegistry(settings, dirs))
    )
    try:
        assert runtime.hub.python_for(shop.resolve()) == str(python)
    finally:
        runtime.hub.close()
