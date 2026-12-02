# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Cancelling a call reaches the worker thread at once."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import anyio
import pytest

from fachwerk_mcp.concurrency import run_cancellable

if TYPE_CHECKING:
    import threading


def _work(cancel: threading.Event, seconds: float, seen: list[str]) -> str:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cancel.is_set():
            seen.append("stopped")
            return "stopped"
        time.sleep(0.01)
    seen.append("finished")
    return "finished"


@pytest.mark.anyio
async def test_result_is_returned() -> None:
    seen: list[str] = []
    assert await run_cancellable(_work, 0.05, seen) == "finished"


@pytest.mark.anyio
async def test_cancelling_sets_the_event_while_the_thread_runs() -> None:
    seen: list[str] = []
    started = time.monotonic()
    with anyio.move_on_after(0.2):
        await run_cancellable(_work, 10.0, seen)
    assert time.monotonic() - started < 2.0
    assert seen == ["stopped"]


def _fail(cancel: threading.Event) -> str:
    del cancel
    msg = "the function failed"
    raise ValueError(msg)


@pytest.mark.anyio
async def test_an_exception_of_the_function_arrives_as_itself() -> None:
    with pytest.raises(ValueError, match="the function failed"):
        await run_cancellable(_fail)
