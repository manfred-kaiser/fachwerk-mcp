# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Running a checking tool as a program: a process with a time limit that gives up when the tool call is cancelled.

The tool (ruff) runs as `<interpreter> -m <tool>`: no shell, a list of arguments, the candidate text on the standard input, a time limit, and the whole process group is killed
when the limit is over or the call was abandoned (`fachwerk_mcp.code.abort`). It runs in the project's folder with the byte code writer off, so that no `__pycache__`
appears in the project.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess  # nosec B404
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code import clean_env
from fachwerk_mcp.code.abort import cancel_event

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

#: how often a waiting call looks at its cancel event
POLL_SECONDS = 0.2
TIMEOUT = "timeout"
CANCELLED = "cancelled"
NOT_STARTED = "not started"
#: the most characters of a tool's error output that go into a message
STDERR_TAIL = 400


@dataclass
class RunResult:
    """What a run gave: the exit status (None when it did not finish), both outputs, and why it did not finish (empty when it did)."""

    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    error: str = ""
    seconds: float = 0.0

    def tail(self) -> str:
        """Return the last lines of the error output, for a message."""
        lines = [line for line in self.stderr.strip().splitlines() if line.strip()]
        return " | ".join(lines[-3:])[-STDERR_TAIL:]


def tool_env(
    extra: Mapping[str, str] | None = None, python: str = ""
) -> dict[str, str]:
    """Return the environment of a tool run: the one of the server (cleaned for `python` when given), no byte code written, no colours, and `extra`."""
    env = clean_env.for_python(os.environ, python) if python else dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NO_COLOR"] = "1"
    env.pop("PYTHONSTARTUP", None)
    env.update(extra or {})
    return env


def _kill(process: subprocess.Popen[str]) -> None:
    """End the process group of a run."""
    with contextlib.suppress(OSError, ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        process.wait(2)


def run(
    argv: Sequence[str],
    cwd: Path,
    *,
    text: str | None = None,
    seconds: float = 30.0,
    env: Mapping[str, str] | None = None,
    python: str = "",
) -> RunResult:
    """Run a program with a time limit (`python` is the interpreter it runs in: the environment of the server is cleaned for it); `text` goes to its standard input. The run ends early (and is `cancelled`) when the running tool call is abandoned."""
    started = time.monotonic()
    try:
        process = subprocess.Popen(  # pylint: disable=consider-using-with  # noqa: S603 - arguments built by the server, no shell, ended below  # nosec B603
            list(argv),
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tool_env(env, python),
            start_new_session=True,
        )
    except OSError as exc:
        return RunResult(None, error=f"{NOT_STARTED}: {exc}")
    cancel = cancel_event()
    pending = text if text is not None else ""
    while True:
        try:
            out, err = process.communicate(pending, timeout=POLL_SECONDS)
        except subprocess.TimeoutExpired:
            pending = ""  # the text was handed over with the first call
            if cancel is not None and cancel.is_set():
                _kill(process)
                return RunResult(
                    None, error=CANCELLED, seconds=time.monotonic() - started
                )
            if time.monotonic() - started >= seconds:
                _kill(process)
                return RunResult(
                    None, error=TIMEOUT, seconds=time.monotonic() - started
                )
            continue
        except (OSError, ValueError) as exc:
            _kill(process)
            return RunResult(
                None,
                error=f"failed: {type(exc).__name__}",
                seconds=time.monotonic() - started,
            )
        return RunResult(
            process.returncode, out, err, seconds=time.monotonic() - started
        )
