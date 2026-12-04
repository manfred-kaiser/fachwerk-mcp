# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Time spent per step of one tool call: which step of a write takes how long.

The tool layer opens a `scope` around the work of a call (the collector is bound to the worker thread by a context variable, like the state of `abort.py`); the code
of the call wraps its steps in `step(name)`. Code that runs outside of a scope (tests, library use) records nothing and pays almost nothing.

A step is measured **exclusively**: the time of the steps nested in it is not counted in it, so the times add up to at most the time of the call; what is not in any
step is the "rest". A `phase` puts a prefix on the names of the steps inside (`old pylint`: the tool ran on the text before the change). Only names and seconds are
kept, never contents.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import re
import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: steps from this duration on are named in the answer of a write; the others are part of "rest"
SHOWN_SECONDS = 0.3
#: a call shorter than this gets no timing line
LINE_SECONDS = 1.0
#: the most steps written to the call log per call
LOGGED_STEPS = 12
#: steps shorter than this are not written to the call log
LOGGED_SECONDS = 0.05
REST = "rest"
_NAME = re.compile(r"[a-z0-9][a-z0-9 _:.+()-]{0,39}")


class Timings:
    """The seconds per step name of one call (thread-safe); `started` is when the call began."""

    def __init__(self) -> None:
        """Start an empty collector."""
        self.started = time.monotonic()
        self._lock = threading.Lock()
        self._seconds: dict[str, float] = {}
        self._counts: dict[str, int] = {}

    def add(self, name: str, seconds: float) -> None:
        """Add the seconds of one run of a step."""
        with self._lock:
            self._seconds[name] = self._seconds.get(name, 0.0) + max(0.0, seconds)
            self._counts[name] = self._counts.get(name, 0) + 1

    def seconds(self) -> dict[str, float]:
        """Return a copy of the seconds per step."""
        with self._lock:
            return dict(self._seconds)

    def counts(self) -> dict[str, int]:
        """Return a copy of how often each step ran."""
        with self._lock:
            return dict(self._counts)

    def elapsed(self) -> float:
        """Return the seconds since the call began."""
        return time.monotonic() - self.started

    def rest(self, total: float | None = None) -> float:
        """Return the time of the call that is in no step (`total`: the seconds of the call, default: until now)."""
        whole = self.elapsed() if total is None else total
        return max(0.0, whole - sum(self.seconds().values()))

    def line(self) -> str:
        """Return the one line for the answer of a write (`Time: 9.4 s (pylint 6.8, mypy 1.0, rest 0.4)`); empty for a call under `LINE_SECONDS`."""
        total = self.elapsed()
        if total < LINE_SECONDS:
            return ""
        counts = self.counts()
        big = {n: s for n, s in self.seconds().items() if s >= SHOWN_SECONDS}
        parts = []
        for name, seconds in sorted(big.items(), key=lambda item: -item[1]):
            again = f" x{counts[name]}" if counts.get(name, 1) > 1 else ""
            parts.append(f"{name} {seconds:.1f}{again}")
        parts.append(f"{REST} {max(0.0, total - sum(big.values())):.1f}")
        return f"Time: {total:.1f} s ({', '.join(parts)})"

    def logged(self, total: float) -> dict[str, float]:
        """Return the steps for the call log: the longest ones (at least `LOGGED_SECONDS`) and the rest, in seconds with two decimals."""
        found = {
            name: seconds
            for name, seconds in self.seconds().items()
            if seconds >= LOGGED_SECONDS and _NAME.fullmatch(name)
        }
        top = dict(sorted(found.items(), key=lambda item: -item[1])[:LOGGED_STEPS])
        top[REST] = max(0.0, total - sum(top.values()))
        return {name: round(seconds, 2) for name, seconds in top.items()}


#: the collector of the call that the current thread runs (None: no call of the tool layer)
CURRENT: contextvars.ContextVar[Timings | None] = contextvars.ContextVar(
    "fachwerk_mcp_timings",
    default=None,
)
#: the prefix the steps inside a `phase` get
_PHASE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "fachwerk_mcp_timing_phase",
    default="",
)
#: the time the finished steps nested in the running step took (to measure the running one exclusively)
_NESTED: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
    "fachwerk_mcp_timing_nested",
    default=None,
)


@contextlib.contextmanager
def scope() -> Iterator[Timings]:
    """Collect the steps of the work of one call in this thread until the block ends."""
    timings = Timings()
    tokens = (CURRENT.set(timings), _NESTED.set(None), _PHASE.set(""))
    try:
        yield timings
    finally:
        _PHASE.reset(tokens[2])
        _NESTED.reset(tokens[1])
        CURRENT.reset(tokens[0])


@contextlib.contextmanager
def phase(prefix: str) -> Iterator[None]:
    """Prefix the names of the steps in the block (`old` gives `old pylint`)."""
    token = _PHASE.set(prefix)
    try:
        yield
    finally:
        _PHASE.reset(token)


@contextlib.contextmanager
def step(name: str) -> Iterator[None]:
    """Measure a block as the step `name` (without the time of the steps inside it); nothing happens outside a `scope`."""
    timings = CURRENT.get()
    if timings is None:
        yield
        return
    label = f"{_PHASE.get()} {name}".strip()
    inner: list[float] = []
    parent = _NESTED.get()
    token = _NESTED.set(inner)
    started = time.monotonic()
    try:
        yield
    finally:
        _NESTED.reset(token)
        took = time.monotonic() - started
        timings.add(label, took - sum(inner))
        if parent is not None:
            parent.append(took)


def timed[Method: Callable[..., Any]](name: str) -> Callable[[Method], Method]:
    """Decorate a method so that each call is the step `name`."""

    def decorate(method: Method) -> Method:
        @functools.wraps(method)
        def wrapper(*args: object, **kwargs: object) -> object:
            with step(name):
                return method(*args, **kwargs)

        return wrapper  # type: ignore[return-value]  # functools.wraps keeps the signature

    return decorate


def current_line() -> str:
    """Return the timing line of the running call (empty outside a call, or when it is short)."""
    timings = CURRENT.get()
    return timings.line() if timings is not None else ""


__all__ = [
    "CURRENT",
    "LINE_SECONDS",
    "LOGGED_SECONDS",
    "LOGGED_STEPS",
    "REST",
    "SHOWN_SECONDS",
    "Timings",
    "current_line",
    "phase",
    "scope",
    "step",
    "timed",
]
