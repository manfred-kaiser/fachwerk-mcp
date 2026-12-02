# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""A tool call that was cancelled must not write afterwards.

The SDK reports a cancelled request to the client at once, so the client believes the change failed, but the worker thread of the call goes on: the SDK
cannot stop a thread. This module makes the end of a call clear-cut: until its first write a call can be abandoned (every later write is refused, nothing is
changed); from the first write on it is a commit that is never cut off (the call finishes instead of reporting a failure).

The tool layer wraps each call in `call_scope`, handing it the `threading.Event` of `fachwerk_mcp.concurrency.run_cancellable`. The state lives in a context
variable of the worker thread: code that runs outside of such a call (tests, library use) has no state and is not affected. Everything that waits (a language
server request, a work process, a command) asks `cancel_event()` and gives up when it is set; the gate calls `checkpoint()` between its steps; the write paths
of the file access are decorated with `commit_guard`.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

ABANDONED = "The call was cancelled; nothing was written."


class CallCancelledError(Exception):
    """The call that runs in this thread was cancelled (or ran into its time limit): nothing was written, and whoever waits or works in steps gives up with this.

    The toolbox maps it to the error answer of the tool.
    """


class CallState:
    """The state of one tool call: not yet writing (it can be abandoned), writing (it is finished, never cut off) or abandoned (no write is allowed).

    `cancelled` is the event that is set from outside when the call is cancelled; it can also be set by `abandon`. Once the call has started to write, the event
    is no longer offered to the code that waits (`cancel_event` returns None), because a commit must run to its end.
    """

    def __init__(self, cancel: threading.Event | None = None, name: str = "") -> None:
        """Start a call that has not written anything; `cancel` is the event of the tool layer (a new one when None)."""
        self._lock = threading.Lock()
        self.name = name
        self.started = time.monotonic()
        self.committing = False
        self.cancelled = cancel if cancel is not None else threading.Event()

    @property
    def abandoned(self) -> bool:
        """Tell whether the call was cancelled before it wrote anything (after the first write a cancellation changes nothing)."""
        return self.cancelled.is_set() and not self.committing

    def enter_commit(self) -> None:
        """Refuse a write or delete when the call was abandoned, otherwise mark the call as writing from now on."""
        with self._lock:
            if self.cancelled.is_set() and not self.committing:
                raise CallCancelledError(ABANDONED)
            self.committing = True

    def abandon(self) -> bool:
        """Give up on the call: return True when nothing was written (and nothing will be), False when the call already writes."""
        with self._lock:
            if self.committing:
                return False
            self.cancelled.set()
            return True

    def seconds(self) -> float:
        """Return how long the call has been running."""
        return time.monotonic() - self.started


#: the state of the call that the current thread runs (None: no call of the tool layer)
CALL_STATE: contextvars.ContextVar[CallState | None] = contextvars.ContextVar(
    "fachwerk_mcp_call_state",
    default=None,
)


@contextlib.contextmanager
def call_scope(
    cancel: threading.Event | None = None,
    name: str = "",
) -> Iterator[CallState]:
    """Run a block as one tool call: the state is bound to the current thread until the block ends."""
    state = CallState(cancel, name)
    token = CALL_STATE.set(state)
    try:
        yield state
    finally:
        CALL_STATE.reset(token)


def commit_guard[Method: Callable[..., Any]](method: Method) -> Method:
    """Decorate a method that changes a file: it first asks the state of the running call (if there is one)."""

    @functools.wraps(method)
    def guarded(*args: object, **kwargs: object) -> object:
        state = CALL_STATE.get()
        if state is not None:
            state.enter_commit()
        return method(*args, **kwargs)

    return guarded  # type: ignore[return-value]  # functools.wraps keeps the signature


def checkpoint() -> None:
    """Stop the work of an abandoned call (a no-op outside a call of the tool layer); called between the steps of the gate and while waiting."""
    state = CALL_STATE.get()
    if state is not None and state.abandoned:
        raise CallCancelledError(ABANDONED)


def cancel_event() -> threading.Event | None:
    """Return the event that is set when the running call is cancelled; None outside a call and once the call has started to write."""
    state = CALL_STATE.get()
    if state is None or state.committing:
        return None
    return state.cancelled
