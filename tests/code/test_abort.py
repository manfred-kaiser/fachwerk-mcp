# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""A cancelled call must not write afterwards: abandon before the first write, never cut off a commit."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import anyio
import pytest

from fachwerk_mcp.code import abort
from fachwerk_mcp.concurrency import run_cancellable

if TYPE_CHECKING:
    from pathlib import Path


class Writer:
    """Something that changes a file, guarded like the write paths of the file access."""

    def __init__(self, path: Path) -> None:
        """Remember the file."""
        self.path = path

    @abort.commit_guard
    def write(self, text: str) -> str:
        """Write a text and return it."""
        self.path.write_text(text, encoding="utf-8")
        return text


def test_outside_a_call_nothing_is_guarded(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "f.txt")
    abort.checkpoint()
    assert abort.cancel_event() is None
    assert abort.CALL_STATE.get() is None
    assert writer.write("a") == "a"


def test_a_call_that_is_not_cancelled_writes_and_commits(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "f.txt")
    with abort.call_scope(name="edit") as state:
        assert state.name == "edit"
        assert not state.committing
        abort.checkpoint()
        assert writer.write("one") == "one"
        assert state.committing
        assert writer.write("two") == "two"
    assert (tmp_path / "f.txt").read_text(encoding="utf-8") == "two"
    assert abort.CALL_STATE.get() is None, "the state ends with the block"


def test_a_call_cancelled_before_its_first_write_writes_nothing(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "f.txt")
    cancel = threading.Event()
    with abort.call_scope(cancel) as state:
        cancel.set()
        assert state.abandoned
        with pytest.raises(abort.CallCancelledError, match="nothing was written"):
            abort.checkpoint()
        with pytest.raises(abort.CallCancelledError):
            writer.write("late")
    assert not (tmp_path / "f.txt").exists()


def test_a_commit_is_never_cut_off(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "f.txt")
    cancel = threading.Event()
    with abort.call_scope(cancel) as state:
        writer.write("first")
        cancel.set()
        assert (
            not state.abandoned
        ), "after the first write a cancellation changes nothing"
        abort.checkpoint()
        assert abort.cancel_event() is None, "what waits is no longer told to give up"
        assert writer.write("second") == "second"
    assert (tmp_path / "f.txt").read_text(encoding="utf-8") == "second"


def test_abandon_succeeds_only_before_the_first_write(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "f.txt")
    with abort.call_scope() as fresh:
        assert fresh.abandon()
        assert fresh.cancelled.is_set()
        with pytest.raises(abort.CallCancelledError):
            writer.write("x")
    with abort.call_scope() as writing:
        writer.write("y")
        assert not writing.abandon()
        assert not writing.cancelled.is_set()
        writer.write("z")


def test_cancel_event_is_the_one_of_the_tool_layer() -> None:
    cancel = threading.Event()
    with abort.call_scope(cancel):
        assert abort.cancel_event() is cancel
    with abort.call_scope() as state:
        assert abort.cancel_event() is state.cancelled


def test_scopes_nest_and_each_thread_has_its_own_state() -> None:
    seen: dict[str, abort.CallState | None] = {}
    with abort.call_scope(name="outer") as outer:
        with abort.call_scope(name="inner") as inner:
            assert abort.CALL_STATE.get() is inner
        assert abort.CALL_STATE.get() is outer
        thread = threading.Thread(
            target=lambda: seen.update(other=abort.CALL_STATE.get())
        )
        thread.start()
        thread.join()
    assert seen["other"] is None


def test_the_state_counts_seconds() -> None:
    with abort.call_scope() as state:
        assert state.seconds() >= 0


def test_a_scope_is_closed_when_the_block_raises() -> None:
    with pytest.raises(RuntimeError), abort.call_scope():
        raise RuntimeError
    assert abort.CALL_STATE.get() is None


def work(cancel: threading.Event, started: threading.Event, outcome: list[str]) -> None:
    """Work like a tool call: wait in steps, give up when cancelled, else write."""
    with abort.call_scope(cancel, "slow"):
        started.set()
        while not cancel.is_set():
            cancel.wait(0.01)
        try:
            abort.checkpoint()
        except abort.CallCancelledError:
            outcome.append("gave up")
        else:  # pragma: no cover
            outcome.append("went on")


@pytest.mark.anyio
async def test_cancelling_the_awaiting_task_reaches_the_call_in_its_thread() -> None:
    started, outcome = threading.Event(), list[str]()
    with anyio.move_on_after(0.3):
        await run_cancellable(work, started, outcome)
    assert started.is_set()
    for _ in range(100):
        if outcome:
            break
        await anyio.sleep(0.02)
    assert outcome == ["gave up"]
