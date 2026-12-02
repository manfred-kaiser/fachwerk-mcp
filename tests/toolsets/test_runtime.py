# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""How a call runs: the settings of the project, time limits, a busy project, failures nobody planned for, the question about a path outside the sandbox, the call log."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

import anyio
import pytest
from mcp.client import Client
from mcp_types import ElicitResult

from fachwerk_mcp.calls.monitor import Monitor
from fachwerk_mcp.code import abort
from fachwerk_mcp.code.toolbox import Toolbox
from fachwerk_mcp.sandbox import bwrap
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

    from mcp.client.context import ClientRequestContext
    from mcp_types import ElicitRequestParams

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
        run_failed, run_text = await call(client, "code_run_tests")
        read_failed, _ = await call(client, "code_read_file", path="shop/pricing.py")
        info_failed, info = await call(client, "server_info")
    assert failed
    assert "read only" in text
    assert run_failed
    assert "do not allow running commands" in run_text
    assert not read_failed
    assert not info_failed
    assert "read only" in info
    assert (shop / "shop" / "pricing.py").read_text() == PRICING


@pytest.mark.anyio
async def test_an_excluded_tool_is_refused_and_named_by_the_server_info(
    dirs: Dirs, shop: Path
) -> None:
    configure(dirs, shop, exclude_tools=["run_command", "delete_file"])
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_run_command", command="true")
        _, info = await call(client, "server_info")
    assert failed
    assert "switched off for this project" in text
    assert "code_run_command" not in info.split("Tools (")[1].split("\n")[0]
    assert "excluded tools: delete_file, run_command" in info


@pytest.mark.anyio
async def test_the_plan_profile_writes_notes_but_no_code(
    dirs: Dirs, shop: Path
) -> None:
    configure(dirs, shop, profile="plan")
    async with Client(make_server(dirs, shop)) as client:
        code_failed, _ = await replace_net(client, NEW_NET)
        note_failed, note = await call(
            client, "memory_write", name="plan", text="first the tests"
        )
    assert code_failed
    assert not note_failed, note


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

    monkeypatch.setattr(Toolbox, "git_status", explode)
    with caplog.at_level(logging.ERROR, logger=runtime_module.__name__):
        async with Client(make_server(dirs, shop)) as client:
            failed, text = await call(client, "code_git_status")
            again, _ = await call(client, "code_project_overview")
    assert failed
    assert "RuntimeError" in text
    assert "Traceback" not in text
    assert "/home/someone" not in text
    assert "see the log" in text or "log of the server" in text
    assert not again  # the next call works
    assert any(
        "code_git_status" in r.getMessage() and r.exc_info for r in caplog.records
    )
    line = next(r for r in records(dirs) if r["tool"] == "code_git_status")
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
    monkeypatch.setattr(Toolbox, "git_status", slow)
    async with Client(make_server(dirs, shop)) as client:
        started = time.monotonic()
        failed, text = await call(client, "code_git_status")
        waited = time.monotonic() - started
        again, _ = await call(client, "code_project_overview")
    assert failed
    assert "ran out of time" in text
    assert "nothing was written" in text
    assert waited < 3
    assert not again
    assert (
        next(r for r in records(dirs) if r["tool"] == "code_git_status")["kind"]
        == "timeout"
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
    monkeypatch.setattr(Toolbox, "git_status", hold)
    async with Client(make_server(dirs, shop)) as client:
        results: list[tuple[bool, str]] = []

        async def first() -> None:
            results.append(await call(client, "code_git_status"))

        async with anyio.create_task_group() as group:
            group.start_soon(first)
            await anyio.to_thread.run_sync(started.wait, 5)
            busy_failed, busy_text = await call(client, "code_project_overview")
            release.set()
        assert results == [(False, "held")]
    assert busy_failed
    assert "still holds this project" in busy_text
    assert (
        next(r for r in records(dirs) if r["tool"] == "code_project_overview")["kind"]
        == "busy"
    )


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

    monkeypatch.setattr(Toolbox, "git_status", work)
    async with (
        Client(make_server(dirs, shop)) as client,
        anyio.create_task_group() as group,
    ):
        for _ in range(3):
            group.start_soon(call, client, "code_git_status")
    assert not overlap


@pytest.mark.anyio
async def test_a_long_answer_is_clipped_with_a_note(
    dirs: Dirs, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACHWERK_MCP_MAX_CHARS", "2000")
    monkeypatch.setattr(Toolbox, "git_status", lambda _self: "line of text\n" * 1000)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(client, "code_git_status")
    assert not failed
    assert len(text) < 2200
    assert "Output shortened" in text


# -- the call log and the monitor ---------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_every_call_is_logged_without_contents(dirs: Dirs, shop: Path) -> None:
    async with Client(make_server(dirs, shop)) as client:
        await call(client, "code_read_symbol", symbol="shop/pricing.py:net")
        await call(client, "code_read_file", path=".env")
        await replace_net(client, NEW_NET)
        await call(
            client, "memory_write", name="n", text="a note about hunter2 handling"
        )
        await call(client, "fachwerk_info", topic="tools")
        await call(client, "server_info")
    raw = (dirs.state / "mcp-calls.jsonl").read_text()
    rows = records(dirs)
    assert [r["tool"] for r in rows] == [
        "code_read_symbol",
        "code_read_file",
        "code_replace_symbol",
        "memory_write",
        "fachwerk_info",
        "server_info",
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
        await call(client, "code_project_overview")
        await call(client, "code_read_symbol", symbol="nothing_like_it")
    snapshot = monitor.snapshot()
    assert snapshot["calls"] == 2
    assert snapshot["errors"] == 1
    assert snapshot["running"] == []
    assert [c["tool"] for c in snapshot["recent"]] == [
        "code_read_symbol",
        "code_project_overview",
    ]


# -- the question about a path outside the sandbox -----------------------------------------------------------------------

needs_bwrap = pytest.mark.skipif(
    not bwrap.probe().available, reason="bubblewrap is not usable here"
)


def outside_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "data.txt").write_text("outside data\n")
    return folder


@needs_bwrap
@pytest.mark.anyio
async def test_a_path_outside_the_sandbox_is_refused_when_the_client_cannot_ask(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    folder = outside_folder(tmp_path)
    async with Client(make_server(dirs, shop)) as client:
        failed, text = await call(
            client, "code_run_command", command=f"cat {folder}/data.txt"
        )
    assert "outside data" not in text
    assert "did not allow access" in text or failed


@needs_bwrap
@pytest.mark.anyio
@pytest.mark.parametrize(
    ("choice", "shown"), [("once", True), ("session", True), ("no", False)]
)
async def test_the_user_is_asked_through_the_client_before_a_path_outside_is_shown(
    dirs: Dirs, shop: Path, tmp_path: Path, *, choice: str, shown: bool
) -> None:
    folder = outside_folder(tmp_path)
    asked: list[str] = []

    async def answer(
        context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult:
        del context  # the protocol of the callback names it
        asked.append(params.message)
        return ElicitResult(action="accept", content={"choice": choice})

    async with Client(make_server(dirs, shop), elicitation_callback=answer) as client:
        _, text = await call(
            client, "code_run_command", command=f"cat {folder}/data.txt"
        )
        _, again = await call(
            client, "code_run_command", command=f"cat {folder}/data.txt"
        )
    assert len(asked) >= 1
    assert "outside the sandbox" in asked[0]
    assert ("outside data" in text) is shown
    # "session" is asked once; "once" and "no" every time
    assert len(asked) == (1 if choice == "session" else 2)
    assert ("outside data" in again) is (shown)


@needs_bwrap
@pytest.mark.anyio
async def test_declining_the_question_refuses_the_command(
    dirs: Dirs, shop: Path, tmp_path: Path
) -> None:
    folder = outside_folder(tmp_path)

    async def decline(
        context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult:
        del context, params  # the protocol of the callback names them
        return ElicitResult(action="decline")

    async with Client(make_server(dirs, shop), elicitation_callback=decline) as client:
        _, text = await call(
            client, "code_run_command", command=f"cat {folder}/data.txt"
        )
    assert "outside data" not in text
    assert "did not allow" in text


def test_the_arguments_of_apply_changes_lose_the_prefix_of_the_tool_names() -> None:
    raw = json.dumps(
        [{"tool": "code_edit_file", "path": "a.py"}, {"tool": "write_file"}]
    )
    fixed = runtime_module.normalize_arguments("apply_changes", {"changes": raw})
    assert [c["tool"] for c in json.loads(str(fixed["changes"]))] == [
        "edit_file",
        "write_file",
    ]
    other: dict[str, object] = {"changes": raw}
    assert runtime_module.normalize_arguments("edit_file", other) is other
    broken: dict[str, object] = {"changes": "not json"}
    assert runtime_module.normalize_arguments("apply_changes", broken) == broken
