# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The work process of the write gate: black, isort and mypy are called through their public Python interfaces in a process of their own.

The server never runs these tools as programs (no command line, no shell): `black.format_file_contents`, `isort.api.sort_code_string` and `mypy.api.run` are
called in a child process (this module run with the interpreter of the server, JSON lines over its pipes), so that a crash, an endless loop or a memory hog of a
tool cannot touch the server. The process lives on between calls (mypy keeps its cache warm), has a limit on its address space and is killed and started anew
after a time limit. The packages are the ones of the environment of the server (they are regular dependencies); a package that is missing is a result
(`not_installed`), never an error of the server. The module imports nothing of the tools at the top.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import os
import re
import resource
import select
import signal
import subprocess  # nosec B404
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from fachwerk_mcp.code.abort import cancel_event

if TYPE_CHECKING:
    from collections.abc import Callable

MEMORY_LIMIT = 4 * 1024**3
DEFAULT_SECONDS = 60.0
NOT_INSTALLED = "not_installed"
TIMEOUT = "timeout"
CRASHED = "crashed"
CANCELLED = "cancelled"
#: how often a waiting call looks at its cancel event
POLL_SECONDS = 0.2
#: how much of the standard error of a crashed work process goes into the message
STDERR_TAIL = 400


# --------------------------------------------------------------------------------------------------------------------------- inside the work process
def _version(module: str) -> str:
    """Return the version of an installed package, empty when it is not there (`?` when it names none)."""
    try:
        package = importlib.import_module(module)
    except ImportError:
        return ""
    found = getattr(package, "__version__", "")
    if not found:  # mypy keeps its version in `mypy.version`
        try:
            found = importlib.import_module(f"{module}.version").__version__
        except (ImportError, AttributeError):
            found = "?"
    return str(found)


def op_versions() -> dict[str, str]:
    """Return the versions of the tools in this environment."""
    return {name: _version(name) for name in ("black", "isort", "mypy")}


def op_black(text: str, root: str, rel: str, config_file: str = "") -> dict[str, Any]:
    """Format source with `black` and the configuration of the project (`pyproject.toml`: line length, target versions, string normalization, magic trailing comma, preview); `config_file` replaces it (the recommended policy)."""
    try:
        black = importlib.import_module("black")
        files = importlib.import_module("black.files")
    except ImportError:
        return {"error": NOT_INSTALLED}
    config: dict[str, Any] = {}
    # the `pyproject.toml` nearest to the file (a monorepo part has its own), else the one of the project
    found = config_file or files.find_pyproject_toml((str(Path(root) / rel),))
    if found:
        config = files.parse_pyproject_toml(found)
    kwargs: dict[str, Any] = {"is_pyi": rel.endswith(".pyi")}
    if isinstance(config.get("line_length"), int):
        kwargs["line_length"] = config["line_length"]
    if config.get("target_version"):
        with contextlib.suppress(KeyError, TypeError):
            kwargs["target_versions"] = {
                black.TargetVersion[str(v).upper()] for v in config["target_version"]
            }
    if config.get("skip_string_normalization"):
        kwargs["string_normalization"] = False
    if config.get("skip_magic_trailing_comma"):
        kwargs["magic_trailing_comma"] = False
    if config.get("preview"):
        kwargs["preview"] = True
    try:
        done = black.format_file_contents(text, fast=False, mode=black.Mode(**kwargs))
    except black.NothingChanged:
        return {"text": text, "version": black.__version__}
    except black.InvalidInput as exc:
        return {"error": f"black: {exc}"}
    return {"text": done, "version": black.__version__}


def op_isort(text: str, root: str, rel: str, config_file: str = "") -> dict[str, Any]:
    """Sort the imports with `isort.api` and the configuration of the project; `config_file` replaces it (the recommended policy)."""
    try:
        isort = importlib.import_module("isort")
        api = importlib.import_module("isort.api")
        skipped = importlib.import_module("isort.exceptions").FileSkipped
    except ImportError:
        return {"error": NOT_INSTALLED}
    config = (
        isort.Config(settings_file=config_file)
        if config_file
        else isort.Config(settings_path=root)
    )
    path = Path(root) / rel
    try:
        # isort skips a file that is not on disk; a new file (a candidate before the write) is sorted all the same
        done = api.sort_code_string(
            text,
            config=config,
            file_path=path,
            disregard_skip=not path.exists(),
        )
    except skipped:
        done = text  # the project lists this file in `skip` or `skip_glob`
    return {"text": done, "version": isort.__version__}


INSTALL_LINE = re.compile(r"^\s*(install_types|non_interactive)\s*=.*\n", re.MULTILINE)
#: exit status of mypy for a run that could not check (a broken configuration or plugin), not for errors in the code
MYPY_FAILED = 2
#: the `plugins` setting of a mypy configuration (a list may span lines)
PLUGINS_LINE = re.compile(r"^\s*plugins\s*=\s*(\[[^\]]*\]|[^\n]*)\n", re.MULTILINE)


def _mypy_config_without_install(
    root: Path,
    folder: Path,
    *,
    plugins: bool = True,
) -> Path | None:
    """Write a copy of the mypy configuration of the project without `install_types` and `non_interactive` (mypy refuses them when it runs as a library; with `plugins=False` also without `plugins`) and return it; None when the project has none."""
    for name in ("mypy.ini", ".mypy.ini", "pyproject.toml"):
        source = root / name
        if not source.is_file():
            continue
        text = source.read_text(encoding="utf-8")
        if name == "pyproject.toml" and "[tool.mypy" not in text:
            continue
        target = folder / name
        text = INSTALL_LINE.sub("", text)
        target.write_text(
            text if plugins else PLUGINS_LINE.sub("", text),
            encoding="utf-8",
        )
        return target
    return None


def _mypy_cache_folder(
    root: Path, base: Path | None = None, *, ignore_project: bool = False
) -> Path | None:
    """Return a cache folder outside the project, so that the gate leaves no `.mypy_cache` in the workspace; None when the project names its own `cache_dir`.

    `base` is the folder that holds the caches of the server (one sub folder per project); without it the temporary folder is used.
    """
    for name in (
        ()
        if ignore_project
        else ("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg")
    ):
        try:
            text = (root / name).read_text(encoding="utf-8")
        except OSError:
            continue
        if "cache_dir" in text:
            return None
    digest = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:12]
    if base is not None:
        return base / f"mypy-{digest}"
    return Path(tempfile.gettempdir()) / f"fachwerk-mcp-mypy-cache-{digest}"


def op_mypy(
    paths: list[str],
    root: str,
    python: str,
    shadow: dict[str, str] | None = None,
    cache_base: str = "",
    config_file: str = "",
) -> dict[str, Any]:
    """Check files with `mypy.api.run` and the configuration of the project; `python` is the interpreter of the project (so that its packages are found).

    `config_file` replaces the configuration of the project (the recommended policy, which carries over only what the check cannot do without).

    `shadow` maps a file of the project (relative path) to a candidate text: mypy sees that text instead of the file on disk (`--shadow-file`), so a change can be checked before it is written.
    """
    try:
        api = importlib.import_module("mypy.api")
    except ImportError:
        return {"error": NOT_INSTALLED}
    os.chdir(root)
    arguments = [
        "--show-column-numbers",
        "--show-error-codes",
        "--no-error-summary",
        "--no-pretty",
        "--no-color-output",
    ]
    if python:
        arguments += ["--python-executable", python]
    cache = _mypy_cache_folder(
        Path(root),
        Path(cache_base) if cache_base else None,
        ignore_project=bool(config_file),
    )
    if cache is not None:
        arguments += ["--cache-dir", str(cache)]
    with tempfile.TemporaryDirectory(prefix="fachwerk-mcp-mypy-") as folder:
        for number, (rel, text) in enumerate(sorted((shadow or {}).items())):
            target = Path(folder) / "shadow" / str(number) / Path(rel).name
            target.parent.mkdir(parents=True)
            target.write_text(text, encoding="utf-8")
            arguments += ["--shadow-file", rel, str(target)]
        config = (
            Path(config_file)
            if config_file
            else _mypy_config_without_install(Path(root), Path(folder))
        )
        extra = ["--config-file", str(config)] if config else []
        out, err, status = api.run([*arguments, *extra, *paths])
        without_plugins = False
        if (
            status >= MYPY_FAILED
            and "plugin" in (err + out).lower()
            and not config_file
        ):
            # a plugin of the project (for example the Django one) is not installed where this mypy runs: check without it
            config = _mypy_config_without_install(
                Path(root), Path(folder), plugins=False
            )
            extra = ["--config-file", str(config)] if config else []
            out, err, status = api.run([*arguments, *extra, *paths])
            without_plugins = True
    return {
        "out": out,
        "err": err[-2000:],
        "status": status,
        "version": _version("mypy"),
        "without_plugins": without_plugins,
    }


OPS: dict[str, Callable[..., dict[str, Any]]] = {
    "versions": op_versions,
    "black": op_black,
    "isort": op_isort,
    "mypy": op_mypy,
}


def serve() -> None:
    """Answer one request per line (JSON) on stdin with one line on stdout until the server closes the pipe; what a tool prints goes to stderr, not into the answer."""
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    for line in sys.stdin:
        try:
            request = json.loads(line)
            answer = OPS[request["op"]](**request["args"])
        except Exception as exc:  # noqa: BLE001  # pylint: disable=W0718
            answer = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        try:
            answers.write(json.dumps(answer) + "\n")
            answers.flush()
        except (OSError, ValueError):
            return


# --------------------------------------------------------------------------------------------------------------------------- in the server
def _why_ended(returncode: int | None, errors: IO[bytes] | None) -> str:
    """Return why a work process ended (for the notice of the gate): signal or exit status, and the last line of its standard error."""
    parts: list[str] = []
    if returncode is not None and returncode < 0:
        try:
            name = signal.Signals(-returncode).name
        except ValueError:
            name = str(-returncode)
        hint = " (usually out of memory)" if name == "SIGKILL" else ""
        parts.append(f"ended by signal {name}{hint}")
    elif returncode:
        parts.append(f"ended with status {returncode}")
    if errors is not None:
        with contextlib.suppress(OSError, ValueError):
            errors.seek(0, os.SEEK_END)
            size = errors.tell()
            errors.seek(max(0, size - STDERR_TAIL))
            lines = errors.read().decode("utf-8", "replace").strip().splitlines()
            if lines:
                parts.append(f"last output: {lines[-1][:200]}")
        with contextlib.suppress(OSError):
            errors.close()
    return ", ".join(parts)


class ToolWorker:
    """The work process as seen from the server: started on the first call, kept, killed after a time limit and started anew on the next call."""

    def __init__(self) -> None:
        """Nothing runs yet."""
        self.process: subprocess.Popen[str] | None = None
        self.lock = threading.Lock()
        #: the standard error of the running process (a temporary file: the reason of a crash is read from it)
        self.errors: IO[bytes] | None = None
        #: requests the running process has answered (a crash after that may be a stale process, a crash right at the start is not)
        self.served = 0

    def _start(self) -> None:
        self.errors = tempfile.TemporaryFile()  # noqa: SIM115 - closed in `_kill`
        self.served = 0
        # the process must find this package whatever its working folder is (the server may run from anywhere)
        source = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [source, *filter(None, [env.get("PYTHONPATH")])],
        )
        self.process = subprocess.Popen(  # pylint: disable=consider-using-with  # noqa: S603  # nosec B603
            [sys.executable, "-m", __name__],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.errors,
            text=True,
            encoding="utf-8",
            start_new_session=True,
            env=env,
        )

    def close(self) -> None:
        """End the work process."""
        with self.lock:
            self._kill()

    def _kill(self) -> str:
        """End the process and return why it ended (empty when nothing ran): the exit status or signal and the last line of its standard error."""
        process, self.process = self.process, None
        errors, self.errors = self.errors, None
        if process is None:
            return ""
        with contextlib.suppress(OSError, ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            process.wait(2)
        for pipe in (process.stdin, process.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()
        return _why_ended(process.returncode, errors)

    def call(
        self,
        op: str,
        seconds: float = DEFAULT_SECONDS,
        **arguments: Any,  # noqa: ANN401 - JSON-like arguments of the operation
    ) -> dict[str, Any]:
        """Run one operation in the work process. The answer has `error` (a text, or `not_installed`, `timeout`, `crashed`, `cancelled`) or the result of the operation; a crash has `detail` (why).

        A process that died after it had answered before (killed from outside, for example) is replaced once and the operation is tried again; a process that
        dies right at its start is a crash.
        """
        with self.lock:
            answer = self._exchange(op, seconds, arguments)
            if answer.pop("stale", False):
                answer = self._exchange(op, seconds, arguments)
            answer.pop("stale", None)
            return answer

    def _exchange(
        self,
        op: str,
        seconds: float,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Send one request and wait for its line; the caller holds the lock. `stale` in the answer: the process was a used one that is gone."""
        stale = False
        try:
            if self.process is None or self.process.poll() is not None:
                stale = self.process is not None and self.served > 0
                self._kill()
                self._start()
            process = self.process
            if process is None or process.stdin is None or process.stdout is None:
                return {"error": CRASHED, "detail": "the work process does not start"}
            process.stdin.write(json.dumps({"op": op, "args": arguments}) + "\n")
            process.stdin.flush()
            stopped = self._wait(process.stdout, seconds)
            if stopped:
                self._kill()
                return {"error": stopped, "seconds": seconds}
            line = process.stdout.readline()
            used = self.served > 0
            answer = json.loads(line) if line else None
        except (OSError, ValueError) as exc:
            used = self.served > 0
            reason = self._kill() or type(exc).__name__
            return {"error": CRASHED, "detail": reason, "stale": stale or used}
        if not isinstance(answer, dict):
            return {"error": CRASHED, "detail": self._kill(), "stale": used}
        self.served += 1
        return answer

    @staticmethod
    def _wait(pipe: IO[str], seconds: float) -> str:
        """Wait until the pipe has data: return "" then, `timeout` after `seconds`, `cancelled` when the running call is abandoned (checked every `POLL_SECONDS`)."""
        cancel = cancel_event()
        deadline = time.monotonic() + seconds
        while True:
            left = deadline - time.monotonic()
            if cancel is not None and cancel.is_set():
                return CANCELLED
            ready, _, _ = select.select(
                [pipe],
                [],
                [],
                max(0.0, min(left, POLL_SECONDS)),
            )
            if ready:
                return ""
            if left <= 0:
                return TIMEOUT


class _Shared:  # pylint: disable=too-few-public-methods
    """One work process per server process (a class attribute instead of a global)."""

    worker: ToolWorker | None = None


def shared_worker() -> ToolWorker:
    """Return the work process of the server (created on the first use)."""
    if _Shared.worker is None:
        _Shared.worker = ToolWorker()
    return _Shared.worker


def close_shared() -> None:
    """End the shared work process (tests, shutdown of the server)."""
    if _Shared.worker is not None:
        _Shared.worker.close()
        _Shared.worker = None


if __name__ == "__main__":
    serve()
