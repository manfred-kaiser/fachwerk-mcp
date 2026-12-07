# Copyright 2026 Manfred Kaiser. Released under the MIT license.
# pylint: disable=consider-using-with
# (the lock of the client is taken for a whole session and released in `session`, `try_stop` and `close`, not in a `with` around one statement)
"""One language server for one project root and one role (`types`: ty, `lint`: ruff), as a synchronous client on top of `fachwerk_mcp.lsp.process`.

What the client guarantees:

- **Fresh answers.** Before every session the disk is compared with what the server saw (`fachwerk_mcp.lsp.freshness`); changed, new and deleted files are told
  to the server with `workspace/didChangeWatchedFiles`. A changed configuration file or virtual environment restarts the server.
- **Candidate checking.** A candidate text is opened as a document (`didOpen`), its diagnostics are pulled (`textDocument/diagnostic`, registered dynamically by
  ty; a server that does not offer pull is asked by push), and the document is closed again, also when something fails.
- **Crashes.** Only the end of the process counts as a crash. A crashed server is started again once; a second crash within a time window (60 s) puts the
  project into the *degraded* state: every further call says "language-server checks unavailable" until `restart`, a change of the configuration or the
  end of the cool-down (`Limits.cooldown`, then the next call tries to start the server again). The failure of an old process never touches a newer one
  (`LspError.process`).
- **Timeouts.** A request without an answer in time is cancelled (`$/cancelRequest`) and forgotten; the server is neither stopped nor counted as crashed. Only when
  several requests in a row get no answer and a short probe request gets none either, the server counts as hung and is replaced, without a crash being counted.
- **Positions** are converted between characters and the encoding the server negotiated.
- **Policy.** The server may not apply edits or open documents, places outside the project are dropped from every answer (`fachwerk_mcp.lsp.policy`).

A session holds the lock of the client: the requests of one project run one after another. `LspUnavailableError` is the one exception of this module; the operations
(`fachwerk_mcp.lsp.operations`) turn it into a result.
"""

from __future__ import annotations

import contextlib
import fnmatch
import functools
import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import timing
from fachwerk_mcp.code.abort import (
    ABANDONED,
    CallCancelledError,
    cancel_event,
    checkpoint,
)
from fachwerk_mcp.lsp import policy
from fachwerk_mcp.lsp.config import ROLE_TYPES
from fachwerk_mcp.lsp.convert import Converter
from fachwerk_mcp.lsp.freshness import (
    FILE_CHANGED,
    FILE_CREATED,
    FILE_DELETED,
    DiskWatcher,
    active_environment,
    venv_of,
)
from fachwerk_mcp.lsp.positions import OFFERED_ENCODINGS, PositionCodec
from fachwerk_mcp.lsp.process import (
    CANCEL_POLL_SECONDS,
    LspError,
    LspErrorKind,
    LspProcess,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from pathlib import Path

    from fachwerk_mcp.lsp.config import LspConfig

#: JSON-RPC and LSP error codes the client reacts to
CODE_METHOD_NOT_FOUND = -32601
CODE_CONTENT_MODIFIED = -32801
CODE_SERVER_CANCELLED = -32802
#: how many files one `didChangeWatchedFiles` notification carries at most
WATCH_BATCH = 500
#: the pull-diagnostics method and the key under which a server announces it statically
PULL_METHOD = "textDocument/diagnostic"
#: a method no server knows: a live one answers it with "method not found" at once, which is all the probe asks for
PROBE_METHOD = "fachwerk/probe"
UNAVAILABLE = "language-server checks unavailable: {}"
CLIENT_CAPABILITIES: dict[str, Any] = {
    "general": {"positionEncodings": list(OFFERED_ENCODINGS)},
    "workspace": {
        "configuration": True,
        "workspaceFolders": True,
        "workspaceEdit": {
            "documentChanges": True,
            "resourceOperations": ["create", "rename", "delete"],
        },
        "fileOperations": {"willRename": True},
        "symbol": {},
    },
    "textDocument": {
        "synchronization": {"didSave": False},
        "publishDiagnostics": {"relatedInformation": False, "versionSupport": True},
        "diagnostic": {"dynamicRegistration": True},
        "formatting": {},
        "codeAction": {
            "codeActionLiteralSupport": {
                "codeActionKind": {
                    "valueSet": ["quickfix", "source.fixAll", "source.organizeImports"],
                },
            },
        },
        "definition": {"linkSupport": True},
        "implementation": {"linkSupport": True},
        "references": {},
        "hover": {"contentFormat": ["markdown", "plaintext"]},
        "documentSymbol": {"hierarchicalDocumentSymbolSupport": True},
        "rename": {"prepareSupport": False},
        "callHierarchy": {},
        "typeHierarchy": {},
        "inlayHint": {},
        "signatureHelp": {
            "signatureInformation": {
                "documentationFormat": ["markdown", "plaintext"],
                "parameterInformation": {"labelOffsetSupport": True},
            },
        },
        "completion": {
            "completionItem": {
                "documentationFormat": ["markdown", "plaintext"],
                "snippetSupport": False,
            },
        },
    },
}


class Cause(StrEnum):
    """The state a language server was in when it could not answer; the value is the word the notices use."""

    #: the answer did not come in time (the process may be alive)
    TIMEOUT = "timeout"
    #: the process is dead
    CRASHED = "crashed"
    #: it crashed repeatedly and is not started for the time being
    SWITCHED_OFF = "switched off"
    #: not installed, did not start, does not offer the feature
    UNAVAILABLE = "not available"


class LspUnavailableError(Exception):
    """The language server cannot answer: not installed, did not start, crashed, switched off after crashing, or a request failed.

    `retry` says that the server was lost during the request and a second try on a restarted server may work; `degraded` that the project's language-server
    checks are switched off; `code` is the JSON-RPC error code of an error answer of the server; `cause` the state of the server (see `Cause`).
    """

    def __init__(
        self,
        reason: str,
        *,
        retry: bool = False,
        degraded: bool = False,
        code: int | None = None,
        cause: Cause = Cause.UNAVAILABLE,
    ) -> None:
        """Remember the reason (a sentence for the caller) and the flags."""
        super().__init__(reason)
        self.reason = reason
        self.retry = retry
        self.degraded = degraded
        self.code = code
        self.cause = Cause.SWITCHED_OFF if degraded else cause

    def text(self) -> str:
        """Return the sentence that goes to the caller."""
        return UNAVAILABLE.format(self.reason)


@dataclass(frozen=True)
class Hooks:
    """What the hub asks of a client: `admit(client)` before a process starts (make room in the budget, or raise `LspUnavailableError`), `release(client)` when the start is over."""

    admit: Callable[[LspClient], None] | None = None
    release: Callable[[LspClient], None] | None = None


@dataclass
class Limits:
    """Time limits and thresholds of a client (seconds); tests make them small."""

    request: float = 15.0
    start: float = 30.0
    diagnostic: float = 20.0
    #: how long a new server may take to register pull diagnostics before it is treated as a push-only server
    registration: float = 5.0
    #: the first diagnostics after a start get this many times the usual time (the server reads the project)
    cold_factor: int = 4
    #: two crashes within this time switch the language-server checks off
    crash_window: float = 60.0
    #: this many requests in a row without an answer make the server count as hung, when it does not answer the probe either
    hung_after: int = 2
    #: how long the probe request of a possibly hung server may take
    probe: float = 2.0
    #: this many crashes within the window switch the checks off
    degrade_after: int = 2
    #: the checks that were switched off after crashes are tried again after this time
    cooldown: float = 60.0


def selector_matches(options: object, uri: str, language: str = "python") -> bool:
    """Tell whether a dynamic registration applies to a document: no selector (`documentSelector: null`, as ty registers) means all documents."""
    selector = options.get("documentSelector") if isinstance(options, dict) else None
    if not selector:
        return True
    path = policy.uri_to_path(uri) or ""
    for entry in selector if isinstance(selector, list) else []:
        if not isinstance(entry, dict):
            continue
        scheme = entry.get("scheme")
        if scheme not in (None, "file"):
            continue
        if entry.get("language") not in (None, language):
            continue
        pattern = entry.get("pattern")
        if isinstance(pattern, str) and not fnmatch.fnmatch(
            path, pattern.replace("**/", "*")
        ):
            continue
        return True
    return False


def cause_of(kind: LspErrorKind) -> Cause:
    """Return the state a failed request says about the server: no answer in time, process gone, or something else."""
    if kind is LspErrorKind.TIMEOUT:
        return Cause.TIMEOUT
    if kind in (LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING):
        return Cause.CRASHED
    return Cause.UNAVAILABLE


class LspClient:  # pylint: disable=too-many-public-methods
    """One language server of one project folder: process, initialization, documents, requests, freshness and crash handling."""

    def __init__(
        self,
        config: LspConfig,
        root: Path,
        *,
        role: str = "",
        python: str = "",
        limits: Limits | None = None,
        hooks: Hooks | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Remember the configuration; nothing starts yet.

        `python` is the interpreter of the project (the type server finds the packages through its virtual environment). `hooks` are what the hub asks of the
        client (see `Hooks`).
        """
        self.config = config
        self.root = root.resolve()
        self.root_uri = policy.path_to_uri(str(self.root))
        self.role = role or config.role
        self.python = python
        self.limits = limits or Limits()
        self.clock = clock
        self.hooks = hooks or Hooks()
        self.process: LspProcess | None = None
        self.capabilities: dict[str, Any] = {}
        self.codec = PositionCodec()
        self.watcher = DiskWatcher(self.root, python)
        self._degraded = False
        self._degraded_at = 0.0
        self.degraded_reason = ""
        #: the short form of `degraded_reason` for the messages of the tools (no paths, no log lines)
        self.degraded_brief = ""
        self.last_failure = ""
        self.last_restart_reason = ""
        self.last_stop_reason = ""
        self.last_use = clock()
        self.started_python = ""
        #: the documents that are open on the server right now (for diagnosis and tests)
        self.open_documents: set[str] = set()
        self._lock = threading.RLock()
        self._state = threading.RLock()
        self._settled = threading.Condition(self._state)
        #: the number of failed processes whose failure is still being counted (see `settle`)
        self._settling = 0
        self._depth = 0
        self._crashes: deque[float] = deque()
        self._counted: set[int] = set()
        self._retired: set[int] = set()
        self._timeouts = 0
        self._warm = False
        self._registered: bool | None = None
        self._versions: dict[str, int] = {}
        self._arrived = threading.Condition()
        self._pushed: dict[str, tuple[int | None, list[dict[str, Any]]]] = {}
        self._versioned = False

    # -- state -----------------------------------------------------------------

    @property
    def name(self) -> str:
        """Return the name of the server (`ty`, `ruff`)."""
        return self.config.name

    @property
    def degraded(self) -> bool:
        """Tell whether the checks of this project are switched off after crashes; the state ends by itself after `Limits.cooldown`."""
        with self._state:
            if (
                self._degraded
                and self.clock() - self._degraded_at >= self.limits.cooldown
            ):
                self._degraded = False
                self.degraded_reason = ""
                self.degraded_brief = ""
                self._crashes.clear()
            return self._degraded

    @degraded.setter
    def degraded(self, value: bool) -> None:
        """Switch the checks off (from now on, the cool-down runs) or on."""
        with self._state:
            self._degraded = value
            self._degraded_at = self.clock()
            if not value:
                self.degraded_reason = ""
                self.degraded_brief = ""

    @property
    def live(self) -> bool:
        """Tell whether the server process runs."""
        process = self.process
        return process is not None and process.running

    @property
    def crash_count(self) -> int:
        """Return how many crashes lie within the time window."""
        with self._state:
            self._trim(self.clock())
            return len(self._crashes)

    def uri(self, rel: str) -> str:
        """Return the address of a file of the project."""
        return policy.path_to_uri(str(self.root / rel))

    def converter(self, overlay: Mapping[str, str] | None = None) -> Converter:
        """Return a converter for the answers of the running server (it knows the negotiated position encoding)."""
        return Converter(self.root, self.codec, overlay)

    def supports(self, provider: str, method: str = "") -> bool:
        """Tell whether the server offers a feature: announced in `initialize` (`provider`, for example `definitionProvider`) or registered later (`method`)."""
        offered = self.capabilities.get(provider)
        if offered is not None and offered is not False:
            return True
        process = self.process
        return bool(
            method and process is not None and method in process.registered_methods()
        )

    # -- sessions --------------------------------------------------------------------

    def _acquire(self) -> None:
        """Take the lock of the client; give up when the call is cancelled while waiting."""
        with timing.step("lsp lock wait"):
            while not self._lock.acquire(timeout=CANCEL_POLL_SECONDS):
                checkpoint()

    @contextlib.contextmanager
    def session(self) -> Iterator[LspClient]:
        """Hold the client for a series of requests: the server is running and in step with the disk, and nobody else uses the client.

        Sessions nest (an operation that opens a document and then asks for diagnostics is one session); only the outermost one starts and syncs the server.
        """
        self._acquire()
        outermost = self._depth == 0
        self._depth += 1
        try:
            if outermost:
                self._begin()
            yield self
        finally:
            self._depth -= 1
            self.last_use = self.clock()
            self._lock.release()

    def _begin(self) -> None:
        """Make sure the server runs and knows what is on the disk."""
        checkpoint()
        self.last_use = self.clock()
        self._require_not_degraded()
        process = self.process
        if process is None or not process.running:
            self._start()
        elif self.started_python != self.python:
            self._restart_now("the interpreter of the project changed")
        else:
            self._sync()

    def _require_not_degraded(self) -> None:
        """Raise when the checks of this project are switched off."""
        if self.degraded:
            raise LspUnavailableError(
                self.degraded_brief or self.degraded_reason, degraded=True
            )

    # -- starting and stopping -------------------------------------------------------------

    def _environment(self) -> dict[str, str]:
        """Return the extra environment of the server: the configured variables and the virtual environment of the project."""
        extra = dict(self.config.env)
        venv = venv_of(self.python)
        if venv is not None:
            extra.setdefault("VIRTUAL_ENV", str(venv))
        return extra

    def _initialize_params(self) -> dict[str, Any]:
        """Return the parameters of `initialize`."""
        folder = {"uri": self.root_uri, "name": self.root.name or "root"}
        params: dict[str, Any] = {
            "processId": None,
            "capabilities": CLIENT_CAPABILITIES,
            "workspaceFolders": [folder],
            "rootUri": self.root_uri,
            "clientInfo": {"name": "fachwerk-mcp"},
        }
        options = dict(self.config.init_options or {})
        if self.role == ROLE_TYPES:
            options.update(active_environment(self.python) or {})
        if options:
            params["initializationOptions"] = options
        return params

    @timing.timed("lsp start")
    def _start(self) -> None:
        """Start the process and initialize it; `LspUnavailableError` says why that did not work."""
        if not self.config.available():
            msg = f"the program `{self.config.program}` was not found ({self.name})"
            raise LspUnavailableError(msg)
        if self.hooks.admit is not None:
            self.hooks.admit(self)
        try:
            self._launch()
        finally:
            if self.hooks.release is not None:
                self.hooks.release(self)

    def _launch(self) -> None:
        """Start, initialize and register the new process."""
        self.watcher.set_python(self.python)
        self.watcher.baseline()
        process = LspProcess(
            list(self.config.command),
            self.root,
            extra_env=self._environment(),
            on_exit=None,
            settings=self.config.settings,
        )
        process.on_exit = functools.partial(self._lost, process)
        process.set_notification_handler(
            "textDocument/publishDiagnostics", self._on_push
        )
        try:
            process.start()
        except OSError as exc:
            process.error = f"{type(exc).__name__}: {exc.strerror or exc}"
            self._lost(process)
            msg = f"the program `{self.config.program}` cannot be started ({exc.strerror or type(exc).__name__})"
            raise LspUnavailableError(msg, degraded=self.degraded) from None
        with self._state:
            self.process = process
            self._registered = None
            self._warm = False
            self._timeouts = 0
            self._pushed.clear()
            self._versioned = False
        try:
            result = process.request(
                "initialize",
                self._initialize_params(),
                self.limits.start,
                cancel=cancel_event(),
            )
            process.notify("initialized", {})
        except LspError as exc:
            if exc.kind is LspErrorKind.CANCELLED:
                self._discard(process, "the start was cancelled")
                raise CallCancelledError(ABANDONED) from None
            self._lost(process, f"initialize failed: {exc}")
            msg = f"{self.name} did not start ({exc})"
            raise LspUnavailableError(
                msg, degraded=self.degraded, cause=cause_of(exc.kind)
            ) from None
        capabilities = result.get("capabilities") if isinstance(result, dict) else None
        self.capabilities = capabilities if isinstance(capabilities, dict) else {}
        self.codec = PositionCodec(str(self.capabilities.get("positionEncoding") or ""))
        self.started_python = self.python
        if self.config.settings:
            with contextlib.suppress(LspError):
                process.notify(
                    "workspace/didChangeConfiguration",
                    {"settings": self.config.settings},
                )

    def _retire(self, process: LspProcess) -> None:
        """Mark a process as stopped on purpose: its end is no crash."""
        with self._state:
            self._retired.add(process.serial)

    def stop(self) -> None:
        """Stop the server on purpose (politely, then for good); its end is no crash. The client starts it again on the next use."""
        with self._state:
            process, self.process = self.process, None
            self._registered = None
            self.open_documents.clear()
            if process is not None:
                self._retired.add(process.serial)
        if process is not None:
            with contextlib.suppress(Exception):
                process.stop()

    def _restart_now(self, reason: str) -> None:
        """Restart because the configuration changed (inside a session): a new configuration may fix what crashed, so the degraded state ends."""
        self.stop()
        with self._state:
            self.last_restart_reason = reason
            self.degraded = False
            self._crashes.clear()
        self._start()

    def restart(self, *, start: bool = True) -> None:
        """Stop the server, forget crashes and the degraded state, and (with `start`) start it again: what a user does when a server misbehaves.

        `LspUnavailableError` when the new server does not start.
        """
        self._acquire()
        try:
            self.stop()
            with self._state:
                self.last_restart_reason = "restart requested"
                self.degraded = False
                self.degraded_reason = ""
                self._crashes.clear()
            if start:
                with self.session():
                    pass
        finally:
            self._lock.release()

    def try_stop(self, *, if_idle_for: float | None = None, reason: str = "") -> bool:
        """Stop the server when no session uses it (and, with `if_idle_for`, when it was idle that long); return whether it was stopped.

        Never waits for a busy client: the hub calls this from its timer and when it makes room, and a request in flight is not interrupted.
        """
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self.process is None:
                return False
            if if_idle_for is not None and self.clock() - self.last_use < if_idle_for:
                return False
            self.last_stop_reason = reason or self.last_stop_reason
            self.stop()
            return True
        finally:
            self._lock.release()

    def close(self, wait: float = 2.0) -> None:
        """Stop the server for good (the hub is closing); waits a moment for a session in progress, then stops anyway."""
        got = self._lock.acquire(timeout=wait)
        try:
            self.stop()
        finally:
            if got:
                self._lock.release()

    # -- crashes -------------------------------------------------------------------------

    def _trim(self, now: float) -> None:
        """Forget crashes that lie outside the time window (the caller holds `_state`)."""
        while self._crashes and now - self._crashes[0] > self.limits.crash_window:
            self._crashes.popleft()

    @staticmethod
    def _describe(process: LspProcess) -> str:
        """Return what is known about a failed process (exit code, the end of stderr), after a short wait for the process to end and its stderr to drain."""
        if process.proc is not None:
            with contextlib.suppress(Exception):
                process.proc.wait(timeout=1.0)
        last = -1
        for _ in range(10):
            size = len(process.stderr_text())
            if size == last:
                break
            last = size
            time.sleep(0.02)
        return process.describe_failure()

    def _lost(self, process: LspProcess, reason: str = "") -> None:
        """Take note that a process failed (it crashed, hung or did not start): count it once, and switch the checks off at the second crash within the window.

        Called by the reader thread when the process ends, by a failed request and by a failed start; only the first call for a process counts. The end of a process
        that was stopped on purpose changes nothing, and a process that is no longer the current one never disturbs the current one.
        """
        with self._state:
            if process.serial in self._counted:
                return
            self._counted.add(process.serial)
            if self.process is process:
                self.process = None
                self._registered = None
                self.open_documents.clear()
            if process.serial in self._retired:
                return
            self._settling += 1
        try:
            if process.running:
                process.abort(reason or "stopped after a failure")
            failure = self._describe(process)
            with self._state:
                now = self.clock()
                self._crashes.append(now)
                self._trim(now)
                self.last_failure = failure
                if len(self._crashes) >= self.limits.degrade_after:
                    self.degraded = True
                    self.degraded_reason = (
                        f"{self.name} crashed {len(self._crashes)} times within {self.limits.crash_window:g} s, so its checks are switched off for this "
                        f"project for {self.limits.cooldown:g} s or until it is restarted; the other checks go on. {failure}"
                    )
                    self.degraded_brief = (
                        f"{self.name} crashed {len(self._crashes)} times within {self.limits.crash_window:g} s and is switched off for "
                        f"{self.limits.cooldown:g} s (see `fachwerk` with the topic `info`)"
                    )
        finally:
            with self._settled:
                self._settling -= 1
                self._settled.notify_all()

    def settle(self, timeout: float = 1.0) -> None:
        """Wait until every failure that is being counted has been counted (at most `timeout` seconds).

        The reader thread and a failed request can notice the same crash; only the first counts it, and the second returns at once. Whoever must report the
        state right after a failure (is the server switched off now?) calls this first, so the answer does not depend on which of the two was first.
        """
        with self._settled:
            self._settled.wait_for(lambda: self._settling == 0, timeout)

    def _discard(self, process: LspProcess, reason: str) -> None:
        """Kill a process on purpose (a cancelled start): its end is no crash."""
        self._retire(process)
        process.abort(reason)
        with self._state:
            if self.process is process:
                self.process = None

    def _note_failure(self, error: LspError) -> None:
        """Judge a failed request: a lost process counts as a crash; a timeout counts for nothing but a hung server (see `_probe`); a failure of an old process is ignored."""
        process = error.process
        with self._state:
            current = process is not None and process is self.process
        if not current or process is None:
            return
        if error.kind in (LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING):
            self._lost(process)
        elif error.kind is LspErrorKind.TIMEOUT:
            self._timeouts += 1
            if self._timeouts >= self.limits.hung_after:
                self._probe(process)

    def _probe(self, process: LspProcess) -> None:
        """Ask a server that did not answer several requests in a row a question it answers at once (an error answer is an answer); replace it when even that gets none.

        A server that answers is only slow: the count starts again. A hung one is stopped and replaced, and that is no crash: nothing is counted towards the
        switching off.
        """
        try:
            process.request(
                PROBE_METHOD, None, self.limits.probe, cancel=cancel_event()
            )
        except LspError as exc:
            if exc.kind is LspErrorKind.SERVER_ERROR:
                self._timeouts = 0
            elif exc.kind is LspErrorKind.TIMEOUT:
                self._hung(
                    process, f"no answer to {self._timeouts} requests and a probe"
                )
            elif exc.kind in (LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING):
                self._lost(process)
        else:
            self._timeouts = 0

    def _hung(self, process: LspProcess, reason: str) -> None:
        """Stop a hung process and forget it without counting a crash; the next call starts a new one."""
        self._retire(process)
        process.abort(reason)
        with contextlib.suppress(Exception):
            if process.proc is not None:
                process.proc.wait(timeout=1.0)
        with self._state:
            self._counted.add(process.serial)
            self.last_restart_reason = reason
            if self.process is process:
                self.process = None
                self._registered = None
                self.open_documents.clear()

    def _on_push(self, params: object) -> None:
        """Keep the diagnostics a server pushes, with the document version they belong to (the fallback for servers without pull)."""
        data = params if isinstance(params, dict) else {}
        uri = data.get("uri")
        if not policy.uri_ok(uri, str(self.root)):
            return
        version = data.get("version")
        with self._arrived:
            if isinstance(version, int):
                self._versioned = True
            self._pushed[str(uri)] = (
                version if isinstance(version, int) else None,
                [d for d in data.get("diagnostics") or [] if isinstance(d, dict)],
            )
            self._arrived.notify_all()

    # -- the disk --------------------------------------------------------------------------

    @timing.timed("lsp sync")
    def _sync(self) -> None:
        """Tell the running server what changed on the disk since it looked; restart it when its configuration or environment changed."""
        changes = self.watcher.scan()
        if changes.restart:
            self._restart_now(changes.restart)
            return
        pairs = changes.notifications(self.uri)
        process = self.process
        if not pairs or process is None:
            return
        for start in range(0, len(pairs), WATCH_BATCH):
            with contextlib.suppress(LspError):
                process.notify_watched_files(pairs[start : start + WATCH_BATCH])

    @timing.timed("lsp announce")
    def announce(self, changes: Sequence[tuple[str, int]]) -> None:
        """Tell the server about writes the tool made itself: `(relative path, kind)` with kind 1 created, 2 changed, 3 deleted.

        The next scan of the disk does not report them again. A configuration file or the environment is found by the scan and restarts the server then.
        """
        self.watcher.mark(rel for rel, _kind in changes)
        process = self.process
        if process is None or not process.running or not changes:
            return
        pairs = [(self.uri(rel), kind) for rel, kind in changes]
        for start in range(0, len(pairs), WATCH_BATCH):
            with contextlib.suppress(LspError):
                process.notify_watched_files(pairs[start : start + WATCH_BATCH])

    # -- requests -----------------------------------------------------------------------------

    def _live_process(self) -> LspProcess:
        """Return the running process inside a session."""
        process = self.process
        if process is None or not process.running:
            msg = f"{self.name} stopped while it was in use"
            raise LspUnavailableError(msg, retry=not self.degraded, cause=Cause.CRASHED)
        return process

    def request(
        self,
        method: str,
        params: object,
        *,
        timeout: float | None = None,
        keep_outside: bool = False,
    ) -> object:
        """Send a request and return the result with the places outside the project removed (`keep_outside`: as the server sent it).

        `LspUnavailableError` when the server fails (`retry` when it was lost and may work again), `CallCancelledError` when the call is cancelled. A failed
        request never disables a feature for later requests.
        """
        with self.session():
            process = self._live_process()
            try:
                result = process.request(
                    method,
                    params,
                    self.limits.request if timeout is None else timeout,
                    cancel=cancel_event(),
                )
            except LspError as exc:
                self._note_failure(exc)
                if exc.kind is LspErrorKind.CANCELLED:
                    raise CallCancelledError(ABANDONED) from None
                lost = exc.kind in (LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING)
                msg = f"the request {method} failed ({exc})"
                raise LspUnavailableError(
                    msg,
                    retry=lost and not self.degraded,
                    degraded=self.degraded,
                    code=exc.code,
                    cause=cause_of(exc.kind),
                ) from None
            self._timeouts = 0
            return (
                result if keep_outside else policy.clean_result(result, str(self.root))
            )

    def notify(self, method: str, params: object = None) -> None:
        """Send a notification inside a session; a lost server is ignored (the next request finds out)."""
        with self.session(), contextlib.suppress(LspError):
            self._live_process().notify(method, params)

    # -- documents -----------------------------------------------------------------------------

    def _open(self, process: LspProcess, rel: str, text: str) -> str:
        """Send `didOpen` for a document with the given text and return its address."""
        uri = self.uri(rel)
        version = self._versions.get(uri, 0) + 1
        self._versions[uri] = version
        with self._arrived:
            self._pushed.pop(uri, None)
        process.notify(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": "python",
                    "version": version,
                    "text": text,
                }
            },
        )
        self.open_documents.add(uri)
        return uri

    @contextlib.contextmanager
    def document(
        self, rel: str, text: str, overlay: Mapping[str, str] | None = None
    ) -> Iterator[str]:
        """Open a document with the given text (it need not be on disk) for the time of the block and close it afterwards, also when the block fails.

        `overlay` (relative path to text) are more candidate documents opened for the same time: the server then sees a batch of changes together, as the files
        would be after the batch.
        """
        with self.session():
            process = self._live_process()
            opened: list[str] = []
            try:
                for name, body in (overlay or {}).items():
                    if name != rel:
                        opened.append(self._open(process, name, body))
                opened.append(self._open(process, rel, text))
                yield opened[-1]
            except LspError as exc:
                self._note_failure(exc)
                msg = f"the document could not be opened ({exc})"
                lost = exc.kind in (LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING)
                raise LspUnavailableError(
                    msg,
                    retry=lost and not self.degraded,
                    degraded=self.degraded,
                    cause=cause_of(exc.kind),
                ) from None
            finally:
                for address in reversed(opened):
                    with contextlib.suppress(LspError):
                        process.notify(
                            "textDocument/didClose", {"textDocument": {"uri": address}}
                        )
                    self.open_documents.discard(address)

    # -- diagnostics ----------------------------------------------------------------------------------

    def _pull_applies(self, uri: str) -> bool:
        """Tell whether the server pulls diagnostics for this document: announced in `initialize`, or registered dynamically (ty), also with `documentSelector: null`."""
        process = self._live_process()
        if self.capabilities.get("diagnosticProvider"):
            return True
        if self._registered is None:
            self._registered = process.wait_for_registration(
                PULL_METHOD, self.limits.registration
            )
        if not self._registered:
            return False
        return any(
            selector_matches(options, uri)
            for options in process.registration_options(PULL_METHOD)
        )

    @timing.timed("lsp diagnostics")
    def diagnostics_of(
        self, uri: str, timeout: float | None = None, *, hard: bool = False
    ) -> list[dict[str, Any]]:
        """Return the raw diagnostics of an open document: pulled when the server offers that, else waited for (push, only the one for the open version).

        The first answer after a start may take longer (the server reads the project), so it gets more time.
        """
        seconds = self.limits.diagnostic if timeout is None else timeout
        if not self._warm and not hard:
            seconds *= self.limits.cold_factor
        with self.session():
            if self._pull_applies(uri):
                pulled = self._pull(uri, seconds)
                if pulled is not None:
                    self._warm = True
                    return pulled
            items = self._wait_push(uri, seconds)
            self._warm = True
            return items

    def _pull(self, uri: str, seconds: float) -> list[dict[str, Any]] | None:
        """Ask for the diagnostics; None when this server cannot answer the request now (the caller falls back to push for this call only)."""
        for attempt in (1, 2):
            try:
                result = self.request(
                    PULL_METHOD, {"textDocument": {"uri": uri}}, timeout=seconds
                )
            except LspUnavailableError as exc:
                if exc.code == CODE_METHOD_NOT_FOUND:
                    return None
                if (
                    exc.code in (CODE_CONTENT_MODIFIED, CODE_SERVER_CANCELLED)
                    and attempt == 1
                ):
                    continue
                raise
            items = result.get("items") if isinstance(result, dict) else None
            return (
                [i for i in items if isinstance(i, dict)]
                if isinstance(items, list)
                else []
            )
        return None

    def _current_push(self, uri: str) -> bool:
        """Tell whether the pushed diagnostics of a document belong to the version that is open now (a late push for an earlier version is not the answer)."""
        if uri not in self._pushed:
            return False
        version = self._pushed[uri][0]
        return not self._versioned or version == self._versions.get(uri)

    def _wait_push(self, uri: str, seconds: float) -> list[dict[str, Any]]:
        """Wait for the diagnostics the server pushes for the open version of a document."""
        deadline = time.monotonic() + seconds
        with self._arrived:
            while not self._current_push(uri):
                left = deadline - time.monotonic()
                if left <= 0:
                    msg = f"{self.name} sent no diagnostics in time"
                    raise LspUnavailableError(msg, cause=Cause.TIMEOUT)
                self._arrived.wait(min(left, CANCEL_POLL_SECONDS))
                checkpoint()
                if not self.live:
                    msg = f"{self.name} stopped while its diagnostics were awaited"
                    raise LspUnavailableError(
                        msg, retry=not self.degraded, cause=Cause.CRASHED
                    )
            return list(self._pushed[uri][1])

    # -- status ---------------------------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Return what an operator wants to know: state, restarts, crashes, memory, the end of stderr."""
        process = self.process
        return {
            "server": self.name,
            "role": self.role,
            "root": str(self.root),
            "running": self.live,
            "degraded": self.degraded,
            "reason": self.degraded_reason,
            "crashes_in_window": self.crash_count,
            "last_restart_reason": self.last_restart_reason,
            "last_stop_reason": self.last_stop_reason,
            "position_encoding": self.codec.encoding,
            "python": self.python,
            "rss_kb": process.rss_kb() if process is not None else 0,
            "stderr": process.stderr_text()[-2000:] if process is not None else "",
            "last_failure": self.last_failure,
        }


__all__ = [
    "CLIENT_CAPABILITIES",
    "FILE_CHANGED",
    "FILE_CREATED",
    "FILE_DELETED",
    "Cause",
    "Hooks",
    "Limits",
    "LspClient",
    "LspUnavailableError",
    "selector_matches",
]
