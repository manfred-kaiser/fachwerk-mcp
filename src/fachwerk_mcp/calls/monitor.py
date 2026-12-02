# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What the tools of the running process are doing right now and what they did last.

The call log (`fachwerk_mcp.calls.log`) is a file for the evaluation afterwards; this is the live picture in memory: the calls that run now with their
duration so far, the last finished calls with duration and result, and the counts since the start. No arguments and no results are kept, only the tool
name, the folder name of the project, the kind of ending and the time. Everything is lost with the process; nothing is written to disk.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

RECENT = 30


@dataclass
class _Running:
    tool: str
    project: str
    started: float


@dataclass
class Monitor:
    """The live state of the calls; all methods can be called from any thread."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    running: dict[int, _Running] = field(default_factory=dict)
    recent: deque[dict[str, object]] = field(
        default_factory=lambda: deque(maxlen=RECENT),
    )
    calls: int = 0
    errors: int = 0
    counter: int = 0

    def begin(self, tool: str, project: str) -> int:
        """Note that a call starts; return the number to give to `end`."""
        with self.lock:
            self.counter += 1
            self.running[self.counter] = _Running(tool, project, time.monotonic())
            return self.counter

    def end(self, ident: int, kind: str, seconds: float) -> None:
        """Note that a call is over (`kind` is the ending of the call log: ok, error, timeout, ...); an unknown number is ignored."""
        with self.lock:
            call = self.running.pop(ident, None)
            if call is None:
                return
            self.calls += 1
            if kind != "ok":
                self.errors += 1
            self.recent.appendleft(
                {
                    "tool": call.tool,
                    "project": call.project,
                    "kind": kind,
                    "seconds": round(seconds, 2),
                    "at": time.time(),
                },
            )

    def note(self, tool: str, project: str, kind: str) -> None:
        """Note a call that never started (for example it did not get the project in time)."""
        self.end(self.begin(tool, project), kind, 0.0)

    def snapshot(self) -> dict[str, Any]:
        """Return the picture as plain data: running calls (oldest first), the last finished ones (newest first) and the counts."""
        now = time.monotonic()
        with self.lock:
            running = [
                {
                    "tool": c.tool,
                    "project": c.project,
                    "seconds": round(now - c.started, 1),
                }
                for c in sorted(self.running.values(), key=lambda c: c.started)
            ]
            return {
                "running": running,
                "recent": list(self.recent),
                "calls": self.calls,
                "errors": self.errors,
            }


#: the monitor of this process (one stdio server or one HTTP daemon per process)
MONITOR = Monitor()
