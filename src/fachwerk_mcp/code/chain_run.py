# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Running the checking tools of the chain as programs: a process with a time limit that gives up when the tool call is cancelled.

The tools that have no public Python interface the gate can call in its work process (bandit, flake8, pylint, ruff for the recommended settings) run as
`<interpreter> -m <tool>`: no shell, a list of arguments, the candidate text on the standard input, a time limit, and the whole process group is killed when the limit
is over or the call was abandoned (`fachwerk_mcp.code.abort`). They run in the project's folder (a tool that imports the project, pylint, must find it), with the byte
code writer off, so that no `__pycache__` appears in the project, and with their own caches in the server's cache folder.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess  # nosec B404
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code.abort import cancel_event

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

#: how often a waiting call looks at its cancel event
POLL_SECONDS = 0.2
TIMEOUT = "timeout"
CANCELLED = "cancelled"
NOT_STARTED = "not started"
#: the most characters of a tool's error output that go into a message
STDERR_TAIL = 400
SITE_PROBE = (
    "import json, sysconfig; paths = sysconfig.get_paths(); "
    "print(json.dumps(sorted({paths['purelib'], paths['platlib']})))"
)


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


def tool_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return the environment of a tool run: the one of the server, no byte code written, no colours, and `extra`."""
    env = dict(os.environ)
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
) -> RunResult:
    """Run a program with a time limit; `text` goes to its standard input. The run ends early (and is `cancelled`) when the running tool call is abandoned."""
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
            env=tool_env(env),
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


def project_site_packages(python: str, root: Path) -> list[str]:
    """Return the folders where the interpreter of the project keeps its installed packages (empty when it cannot be asked)."""
    done = run([python, "-c", SITE_PROBE], root, seconds=10.0)
    if done.returncode != 0:
        return []
    try:
        found = json.loads(done.stdout)
    except ValueError:
        return []
    return [str(p) for p in found if isinstance(p, str) and Path(p).is_dir()]


def has_module(python: str, module: str, root: Path) -> bool:
    """Tell whether the interpreter can import the module (a cheap question: the module is not imported, only looked for)."""
    code = f"import importlib.util, sys; sys.exit(0 if importlib.util.find_spec({module!r}) else 1)"
    return run([python, "-c", code], root, seconds=10.0).returncode == 0


def has_distribution(python: str, name: str, root: Path) -> bool:
    """Tell whether the interpreter has a distribution installed (a plugin such as `flake8-pyproject` has no module of its own that tells)."""
    code = f"import importlib.metadata, sys\ntry:\n    importlib.metadata.version({name!r})\nexcept importlib.metadata.PackageNotFoundError:\n    sys.exit(1)"
    return run([python, "-c", code], root, seconds=10.0).returncode == 0


def server_python() -> str:
    """Return the interpreter the server itself runs with (its tools are the ones of the recommended chain)."""
    return sys.executable


@contextlib.contextmanager
def overlay(root: Path, texts: Mapping[str, str]) -> Iterator[Path]:
    """Give a folder that looks like the project with the planned texts in place of the files on disk (for a tool that reads other files of the project).

    Every entry of the project is linked, except the folders on the way to a planned file, which are rebuilt entry by entry, and the planned files, which are written
    as copies. The folder is removed again when the block ends; the project is not touched.
    """
    folder = Path(tempfile.mkdtemp(prefix="fachwerk-mcp-overlay-"))
    try:
        _mirror(root, folder, {Path(rel).parts for rel in texts}, ())
        for rel, text in texts.items():
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.unlink(missing_ok=True)
            target.write_text(text, encoding="utf-8")
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _mirror(
    source: Path, target: Path, planned: set[tuple[str, ...]], prefix: tuple[str, ...]
) -> None:
    """Link every entry of `source` into `target`, descending only into the folders that a planned file lies in."""
    try:
        entries = sorted(source.iterdir())
    except OSError:
        return
    for entry in entries:
        here = (*prefix, entry.name)
        if (
            any(path[: len(here)] == here and len(path) > len(here) for path in planned)
            and entry.is_dir()
        ):
            (target / entry.name).mkdir()
            _mirror(entry, target / entry.name, planned, here)
        elif here not in planned:
            with contextlib.suppress(OSError):
                (target / entry.name).symlink_to(entry)
