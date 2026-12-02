# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The sandbox of the commands: a bubblewrap (`bwrap`) command line and a function that runs a command in it.

Commands run in the sandbox or not at all; no function here or in `runner.py` starts a command without it. The sandbox gives:

- a file system that is read-only except the project folder (and what `[sandbox]` makes writable); `/tmp` is a private temporary folder, `/run` is empty;
- no network (an own, empty network namespace), no capabilities;
- a new process namespace with its own `/proc`: the commands do not see the processes of the server;
- the home folder of the user is replaced by an empty one, only the project folder is mounted back: no `~/.ssh`, no cloud credentials, no browser data;
- the `.git` folder inside the project is read only (`[sandbox] protect_git`, on by default): a command that may write in the project cannot plant a hook or
  change `.git/config`, which the own git of the user would run later;
- what else the commands see is the `[sandbox]` table (`config.py`: `paths_ro`, `paths_rw`, `programs`); the default is nothing, and an access outside is
  asked for (`access.py`).

Without a usable `bwrap` (not installed, user namespaces forbidden, switched off) `SandboxState.available` is false with a reason and every attempt to
run a command raises `SandboxUnavailableError`.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess  # nosec B404 - `bwrap` with fixed arguments, no shell
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.sandbox import config

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

PROBE_SECONDS = 8
POLL_SECONDS = 0.05
#: seconds a reader thread may take to finish after the process group is gone
JOIN_SECONDS = 2.0
#: the command is killed when it writes more than this (bytes), however small the limit of the answer is
HARD_OUTPUT_CAP = 32 * 1024 * 1024
READ_CHUNK = 65536
GIT_NAME = ".git"
DEFAULT_TIMEOUT = 120.0
DEFAULT_MAX_OUTPUT = 6000
TRUNCATION_MARK = b"\n[... output shortened ...]\n"
NOT_FOUND = (
    'There is no sandbox: the program "bwrap" (package bubblewrap) is not installed.'
)
NOT_USABLE = 'There is no sandbox: "bwrap" cannot be started (user namespaces are not allowed on this machine).'
DISABLED = "The sandbox is switched off in the settings."
INSTALL_HINT = 'Install the package "bubblewrap" (and allow user namespaces); until then commands are refused.'


class SandboxUnavailableError(RuntimeError):
    """A command was to run but there is no usable sandbox; the text says why. The command did not run."""


@dataclass(frozen=True)
class SandboxState:
    """Whether commands can run in a sandbox, the program and why not."""

    available: bool
    program: str = ""
    reason: str = ""


@dataclass(frozen=True)
class SandboxSpec:
    """What one sandbox shows: the project folder and the extras.

    `paths` are the `[sandbox]` lists, `grants` extra folders or files shown read only (the answer of the user to a question), `home` the home folder
    to hide (default: the one of the user), `hidden` names inside the project folder a command must not see (an empty file or folder is put over them)
    and `protected` more places that can never be shown (for example the folders of this server). `protect_git` makes the `.git` folder of the
    project read only.
    """

    work_dir: Path
    paths: config.SandboxPaths = field(default_factory=config.SandboxPaths)
    grants: tuple[Path, ...] = ()
    home: Path | None = None
    hidden: tuple[str, ...] = ()
    protected: tuple[Path, ...] = ()
    protect_git: bool = True


@dataclass(frozen=True)
class RunLimits:
    """How long a command may run, how much of its output is kept and the event that cancels it."""

    timeout: float = DEFAULT_TIMEOUT
    max_output: int = DEFAULT_MAX_OUTPUT
    cancel: threading.Event | None = None


@dataclass(frozen=True)
class RunResult:
    """The end of a command: exit code (-1 when it was killed), output (standard output and error together), and why it was killed, if it was."""

    exit_code: int
    output: str
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    output_cap_hit: bool = False


class _Cache:  # pylint: disable=too-few-public-methods
    """Holds the result of the probe (one process-wide value without a `global` statement)."""

    state: SandboxState | None = None


def base_arguments() -> list[str]:
    """Return the fixed part of the `bwrap` command line: read-only system, private `/tmp`, empty `/run`, no network, own process space."""
    return [
        "--unshare-user",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--cap-drop",
        "ALL",
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",  # noqa: S108  # nosec B108 - a path the sandbox mounts over, no temporary file is made
        "--tmpfs",
        "/run",
    ]


def forget_probe() -> None:
    """Forget the cached result of `probe` (the next call checks again)."""
    _Cache.state = None


def probe(*, enabled: bool = True, refresh: bool = False) -> SandboxState:
    """Return whether `bwrap` exists and can create the sandbox (checked once per process, `refresh` checks again).

    `enabled` is the switch of the configuration; it is read by the caller at each call, so a switch works without a restart.
    """
    if not enabled:
        return SandboxState(available=False, reason=DISABLED)
    if _Cache.state is not None and not refresh:
        return _Cache.state
    program = shutil.which("bwrap")
    if program is None:
        _Cache.state = SandboxState(available=False, reason=NOT_FOUND)
        return _Cache.state
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - fixed program, fixed arguments, no shell
            [program, *base_arguments(), "--", "true"],
            capture_output=True,
            timeout=PROBE_SECONDS,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        ok = done.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    _Cache.state = SandboxState(
        available=ok,
        program=program if ok else "",
        reason="" if ok else NOT_USABLE,
    )
    return _Cache.state


def command_path(working_dir: Path, base: str | None = None) -> str:
    """Return the `PATH` of the commands: the usual one without relative entries and without folders inside the project folder."""
    usual = (
        base
        if base is not None
        else os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    )
    parts = [
        p
        for p in usual.split(":")
        if p and Path(p).is_absolute() and not _inside(Path(p), working_dir)
    ]
    return ":".join(dict.fromkeys(parts))


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
    except (ValueError, OSError):
        return False
    return True


def wide_folder(
    folder: Path,
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> str:
    """Return why a project folder is too wide to be mounted into the sandbox, or an empty string.

    Too wide: the home folder, `/`, a folder above the home folder, a folder that holds or lies in a secret place.
    """
    return config.forbidden_reason(folder.resolve(), home, protected)


def extra_arguments(
    resolved: config.Resolved,
    grants: Sequence[Path] = (),
) -> list[str]:
    """Return the mounts of the extra folders.

    Read only for `paths_ro`, the environment of the programs and the grants; writable for `paths_rw`; the deepest last.
    """
    mounts: dict[Path, str] = {}
    for path in (*resolved.ro, *resolved.program_folders, *grants):
        mounts.setdefault(path, "--ro-bind")
    for path in resolved.rw:
        mounts[path] = "--bind"
    args: list[str] = []
    for path in sorted(mounts, key=lambda p: (len(p.parts), str(p))):
        args += [mounts[path], str(path), str(path)]
    return args


def git_folder(spec: SandboxSpec) -> Path | None:
    """Return the `.git` folder (or file of a worktree) of the project when the sandbox shows it read only, else None."""
    folder = spec.work_dir.resolve()
    target = folder / GIT_NAME
    if (
        not spec.protect_git
        or wide_folder(folder, spec.home, spec.protected)
        or target.is_symlink()
        or not target.exists()
    ):
        return None
    return target


def sandbox_arguments(spec: SandboxSpec) -> list[str]:
    """Return the `bwrap` arguments that come after `base_arguments()`.

    An empty home, the extra folders of `[sandbox]` and the grants (read only unless `paths_rw`), the project folder mounted back
    (the only writable place besides the private temporary folder), `.git` of the project read only on top of it, the `hidden` names covered.

    A project folder that is too wide (the home folder, `/`, a folder that holds secrets) is not mounted: the commands then run in an
    empty, read-only place and cannot write.
    """
    folder = spec.work_dir.resolve()
    home_dir = (spec.home if spec.home is not None else Path.home()).resolve()
    args: list[str] = []
    if home_dir != Path("/") and home_dir.is_dir():
        args += ["--tmpfs", str(home_dir)]
    resolved = config.resolve(spec.paths, home_dir, spec.protected)
    extra = [
        p
        for p in spec.grants
        if not _inside(p, folder)
        and not config.forbidden_reason(p, home_dir, spec.protected)
    ]
    args += extra_arguments(resolved, extra)
    bound = not wide_folder(folder, home_dir, spec.protected)
    if bound:
        args += [
            "--bind",
            str(folder),
            str(folder),
        ]  # after the extras: the project folder stays writable whatever is mounted above it
    git = git_folder(spec)
    if git is not None:
        args += ["--ro-bind", str(git), str(git)]
    for name in spec.hidden if bound else ():
        target = folder / name
        if target.is_symlink():
            continue
        if target.is_dir():
            args += ["--tmpfs", str(target)]
        elif target.is_file():
            args += ["--ro-bind", "/dev/null", str(target)]
    return args


def build_command(
    state: SandboxState,
    spec: SandboxSpec,
    argv: Sequence[str],
) -> list[str]:
    """Return the complete command line that runs `argv` in the sandbox.

    Raises `SandboxUnavailableError` when the sandbox is not available: there is no command line without it.
    """
    _require(state)
    return [
        state.program,
        *base_arguments(),
        *sandbox_arguments(spec),
        "--chdir",
        str(spec.work_dir.resolve()),
        "--",
        *argv,
    ]


def _require(state: SandboxState) -> None:
    """Raise `SandboxUnavailableError` unless the state names a usable `bwrap`."""
    if not state.available or not state.program:
        raise SandboxUnavailableError(state.reason or NOT_USABLE)


def _kill_group(pid: int) -> None:
    """Kill the process group of a command (the command was started as the leader of its own group)."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


class _Capture:
    """Reads a pipe to its end and keeps the beginning and the end of the output within a limit; counts what it dropped."""

    def __init__(self, limit: int, on_cap: threading.Event) -> None:
        """Keep `limit` bytes at most (a third from the beginning, the rest from the end); set `on_cap` when the hard cap is passed."""
        self.head_size = max(limit // 3, 1)
        self.tail_size = max(limit - self.head_size, 1)
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0
        self.on_cap = on_cap

    def feed(self, chunk: bytes) -> None:
        """Take one piece of output."""
        self.total += len(chunk)
        room = self.head_size - len(self.head)
        if room > 0:
            self.head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self.tail += chunk
            if len(self.tail) > self.tail_size:
                del self.tail[: len(self.tail) - self.tail_size]
        if self.total > HARD_OUTPUT_CAP:
            self.on_cap.set()

    def read(self, descriptor: int) -> None:
        """Read the file descriptor of a pipe until it ends."""
        while True:
            chunk = os.read(descriptor, READ_CHUNK)
            if not chunk:
                return
            self.feed(chunk)

    @property
    def truncated(self) -> bool:
        """Tell whether something was dropped between the beginning and the end."""
        return self.total > len(self.head) + len(self.tail)

    def text(self) -> str:
        """Return the kept output as text, with a mark where something was dropped."""
        middle = TRUNCATION_MARK if self.truncated else b""
        return (bytes(self.head) + middle + bytes(self.tail)).decode(
            "utf-8",
            "replace",
        )


def _wait(
    process: subprocess.Popen[bytes],
    limits: RunLimits,
    cap_hit: threading.Event,
) -> tuple[bool, bool]:
    """Wait for the process; kill its group on timeout, cancellation or too much output. Return (timed_out, cancelled)."""
    deadline = time.monotonic() + limits.timeout
    while True:
        try:
            process.wait(timeout=POLL_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        else:
            return False, False
        if limits.cancel is not None and limits.cancel.is_set():
            _kill_group(process.pid)
            process.wait()
            return False, True
        if cap_hit.is_set():
            _kill_group(process.pid)
            process.wait()
            return False, False
        if time.monotonic() >= deadline:
            _kill_group(process.pid)
            process.wait()
            return True, False


def run_sandboxed(
    state: SandboxState,
    spec: SandboxSpec,
    argv: Sequence[str],
    limits: RunLimits | None = None,
    env: Mapping[str, str] | None = None,
) -> RunResult:
    """Run `argv` (no shell) in the sandbox and return how it ended.

    The command is the leader of its own process group; on timeout, cancellation (`limits.cancel`) or output beyond the hard cap
    the whole group is killed (the processes inside the sandbox end with it). Standard output and error come back together,
    limited to `limits.max_output` bytes (the beginning and the end are kept). `env` is the complete environment of the command
    (default: `clean_environment()`). Raises `SandboxUnavailableError` when there is no sandbox, `OSError` when `bwrap` cannot be started.
    """
    command = build_command(state, spec, argv)
    chosen = limits if limits is not None else RunLimits()
    cap_hit = threading.Event()
    capture = _Capture(chosen.max_output, cap_hit)
    environment = dict(env) if env is not None else clean_environment()
    if chosen.cancel is not None and chosen.cancel.is_set():
        return RunResult(-1, "", cancelled=True)
    with subprocess.Popen(  # noqa: S603  # nosec B603 - `bwrap` from `probe`, arguments built here, no shell
        command,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=environment,
        cwd=str(spec.work_dir),
    ) as process:
        assert process.stdout is not None  # noqa: S101  # nosec B101 - set by PIPE
        reader = threading.Thread(
            target=capture.read,
            args=(process.stdout.fileno(),),
            daemon=True,
        )
        reader.start()
        try:
            timed_out, cancelled = _wait(process, chosen, cap_hit)
        except BaseException:
            # the wait was interrupted: nothing of the command stays alive
            _kill_group(process.pid)
            raise
        reader.join(JOIN_SECONDS)
        if (
            reader.is_alive()
        ):  # something still holds the pipe open: the rest of the group
            _kill_group(process.pid)
            reader.join(JOIN_SECONDS)
    return RunResult(
        exit_code=(
            -1 if timed_out or cancelled or cap_hit.is_set() else process.returncode
        ),
        output=capture.text(),
        timed_out=timed_out,
        cancelled=cancelled,
        truncated=capture.truncated,
        output_cap_hit=cap_hit.is_set(),
    )


#: the variables a command gets from the environment of the server (no keys, no tokens, no proxy: there is no network anyway)
BASE_ENVIRONMENT = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TZ",
    "SHELL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


def clean_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return the environment of a command: the base variables only (no keys, no tokens)."""
    source = environ if environ is not None else os.environ
    return {
        **{k: source[k] for k in BASE_ENVIRONMENT if k in source},
        "PYTHONDONTWRITEBYTECODE": "1",
        "NO_COLOR": "1",
    }
