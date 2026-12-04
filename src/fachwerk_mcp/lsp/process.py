# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""One language server as a child process over stdio: framing, reader, writer and stderr threads, JSON-RPC requests with timeout.

Independent of the concrete server. The command comes from the configuration only (never from a request).

Every failure is attributed to the process object that failed: an `LspError` carries `process`, so a caller that has replaced the process in the meantime
can tell a failure of the old process from one of the new one and never stops the wrong one.

Requests of the server to the client (`client/registerCapability`, `workspace/configuration`, `window/workDoneProgress/create`, ...) are answered here:
by a handler registered with `set_request_handler`, else by the defaults of `fachwerk_mcp.lsp.policy`. Handlers run on the reader thread and must not
wait for a response of the same server.
"""

from __future__ import annotations

import collections
import contextlib
import itertools
import logging
import os
import queue
import signal
import subprocess  # nosec B404 - fixed command from the configuration, no shell
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import clean_env
from fachwerk_mcp.lsp import framing, policy

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

ENV_KEEP = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "XDG_CACHE_HOME",
    "PYTHONPATH",
    "SYSTEMROOT",
)
Handler = Callable[[dict[str, Any]], None]
RequestHandler = Callable[[Any], object]
NotificationHandler = Callable[[Any], None]
ERR_STARTED = "already started"
ERR_TOO_LARGE = "message too large"
ERR_NOT_RUNNING = "server not running"
ERR_TIMEOUT = "timeout after {}s: {}"
ERR_CANCELLED = "cancelled: {}"
ERR_ENDED = "server ended"
ERR_HANDLER = "internal error in the handler of {}"
#: JSON-RPC error code of a request that was cut short because the process ended
CODE_ENDED = -32099
CODE_INTERNAL = -32603
#: a waiting request looks at its `cancel` event this often
CANCEL_POLL_SECONDS = 0.2
#: the last lines of stderr that are kept (for the diagnosis of a crash), and the longest line kept
STDERR_LINES = 200
STDERR_LINE_LIMIT = 4096
#: the pipe reads at most this many bytes per line, so a server without line breaks cannot fill the memory
_STDERR_READ = STDERR_LINE_LIMIT * 4

log = logging.getLogger(__name__)
_serials = itertools.count(1)


class LspErrorKind(StrEnum):
    """Why a request failed."""

    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    EXITED = "exited"
    NOT_RUNNING = "not_running"
    TOO_LARGE = "too_large"
    SERVER_ERROR = "server_error"
    STARTED = "started"


#: the kinds that say something is wrong with the process itself; an error answer of the server or a cancelled request does not
PROCESS_FAILURES = frozenset(
    {LspErrorKind.TIMEOUT, LspErrorKind.EXITED, LspErrorKind.NOT_RUNNING},
)


class LspError(RuntimeError):
    """A request failed (timeout, process gone, error response, too large); `process` is the process it failed on."""

    def __init__(
        self,
        message: str,
        *,
        kind: LspErrorKind = LspErrorKind.SERVER_ERROR,
        process: LspProcess | None = None,
        code: int | None = None,
    ) -> None:
        """Remember the kind, the process that failed and the JSON-RPC error code of an error response."""
        super().__init__(message)
        self.kind = kind
        self.process = process
        self.code = code

    @property
    def process_failed(self) -> bool:
        """True when the process itself is in doubt (timeout, gone, not running), false for an ordinary error answer."""
        return self.kind in PROCESS_FAILURES


@dataclass(frozen=True)
class Registration:
    """One dynamic registration of the server (`client/registerCapability`)."""

    id: str
    method: str
    options: object = None


class LspProcess:
    """Starts the server in its own process group and talks JSON-RPC with it."""

    def __init__(
        self,
        command: Sequence[str],
        root: Path,
        on_message: Handler | None = None,
        max_message: int = framing.MAX_MESSAGE,
        extra_env: Mapping[str, str] | None = None,
        on_exit: Callable[[], None] | None = None,
        settings: Mapping[str, Any] | None = None,
    ) -> None:
        """Remember the configured command.

        `on_message` gets the notifications of the server that have no handler (see `set_notification_handler`); `on_exit` is called once when the process is
        gone; `settings` answers `workspace/configuration` requests of the server.
        """
        self.serial = next(_serials)
        self.command = list(command)
        self.root = Path(root)
        self.on_message = on_message
        self.on_exit = on_exit
        self.max_message = max_message
        self.extra_env = dict(extra_env or {})
        self.settings: dict[str, Any] = dict(settings or {})
        self.proc: subprocess.Popen[bytes] | None = None
        self.error: str | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._out: queue.Queue[bytes | None] = queue.Queue()
        self._request_handlers: dict[str, RequestHandler] = {}
        self._notification_handlers: dict[str, NotificationHandler] = {}
        self._registrations: dict[str, Registration] = {}
        self._registered = threading.Condition()
        self._stderr: collections.deque[str] = collections.deque(maxlen=STDERR_LINES)
        self._stderr_lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    @staticmethod
    def filtered_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
        """Return a small environment: only whitelisted variables of this process plus `extra`."""
        env = {k: v for k, v in os.environ.items() if k in ENV_KEEP}
        if "PYTHONPATH" in env:
            rest = clean_env.strip_server_paths(env["PYTHONPATH"])
            if rest:
                env["PYTHONPATH"] = rest
            else:
                del env["PYTHONPATH"]
        env.update(extra or {})
        return env

    @property
    def running(self) -> bool:
        """True while the child process lives."""
        return self.proc is not None and self.proc.poll() is None

    @property
    def exit_code(self) -> int | None:
        """The exit code of the child (negative for a signal), or None while it runs or before it started."""
        return None if self.proc is None else self.proc.poll()

    def start(self) -> None:
        """Start the child process (cwd = root, new process group) and the reader, writer and stderr threads."""
        if self.proc is not None:
            raise LspError(ERR_STARTED, kind=LspErrorKind.STARTED, process=self)
        self.proc = subprocess.Popen(  # noqa: S603  # nosec B603  # pylint: disable=consider-using-with
            self.command,
            cwd=self.root,
            env=self.filtered_env(self.extra_env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        for target in (self._read_loop, self._write_loop, self._stderr_loop):
            thread = threading.Thread(
                target=target,
                daemon=True,
                name=f"lsp-{self.serial}-{target.__name__.strip('_')}",
            )
            thread.start()
            self._threads.append(thread)

    # -- handlers for what the server sends ---------------------------------

    def set_request_handler(self, method: str, handler: RequestHandler | None) -> None:
        """Answer requests of the server for `method` with `handler(params)` (its return value is the result); None removes the handler.

        An exception of the handler becomes an error response. Without a handler the defaults of `policy.answer_server_request` apply.
        """
        if handler is None:
            self._request_handlers.pop(method, None)
        else:
            self._request_handlers[method] = handler

    def set_notification_handler(
        self,
        method: str,
        handler: NotificationHandler | None,
    ) -> None:
        """Give notifications of the server for `method` to `handler(params)` instead of `on_message`; None removes the handler."""
        if handler is None:
            self._notification_handlers.pop(method, None)
        else:
            self._notification_handlers[method] = handler

    def registrations(self) -> list[Registration]:
        """Return the dynamic registrations the server has made and not withdrawn."""
        with self._registered:
            return list(self._registrations.values())

    def registered_methods(self) -> set[str]:
        """Return the methods the server has registered dynamically (for example `textDocument/diagnostic`)."""
        return {r.method for r in self.registrations()}

    def registration_options(self, method: str) -> list[object]:
        """Return the register options of every registration of `method`."""
        return [r.options for r in self.registrations() if r.method == method]

    def wait_for_registration(self, method: str, timeout: float = 5.0) -> bool:
        """Wait until the server has registered `method`; False on timeout or when the process ends first."""
        deadline = time.monotonic() + timeout
        with self._registered:
            while not any(r.method == method for r in self._registrations.values()):
                left = deadline - time.monotonic()
                if left <= 0 or (self.proc is not None and not self.running):
                    return any(r.method == method for r in self._registrations.values())
                self._registered.wait(min(left, CANCEL_POLL_SECONDS))
            return True

    def _track_registration(self, method: str, params: object) -> None:
        """Note what `client/registerCapability` and `client/unregisterCapability` say."""
        if not isinstance(params, dict):
            return
        with self._registered:
            for item in params.get("registrations") or []:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("id"), str)
                    and isinstance(item.get("method"), str)
                ):
                    self._registrations[item["id"]] = Registration(
                        item["id"],
                        item["method"],
                        item.get("registerOptions"),
                    )
            if method == "client/unregisterCapability":
                for item in params.get("unregisterations") or []:
                    if isinstance(item, dict):
                        self._registrations.pop(str(item.get("id")), None)
            self._registered.notify_all()

    # -- stderr --------------------------------------------------------------

    def stderr_text(self) -> str:
        """Return the last lines the server wrote to stderr (at most `STDERR_LINES`), oldest first."""
        with self._stderr_lock:
            return "\n".join(self._stderr)

    def describe_failure(self) -> str:
        """Return a text for the diagnosis of a failed process: the reason, the exit code and the end of stderr."""
        parts = [f"command: {self.command[0] if self.command else '?'}"]
        if self.error:
            parts.append(f"error: {self.error}")
        if self.exit_code is not None:
            parts.append(f"exit code: {self.exit_code}")
        tail = self.stderr_text()
        if tail:
            parts.append("stderr:\n" + tail)
        return "\n".join(parts)

    def _stderr_loop(self) -> None:
        """Keep the last lines of stderr in the ring buffer (the pipe must be drained, or a chatty server blocks)."""
        stream = self.proc.stderr if self.proc else None
        if stream is None:
            return
        try:
            while line := stream.readline(_STDERR_READ):
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                with self._stderr_lock:
                    self._stderr.append(text[:STDERR_LINE_LIMIT])
        except (OSError, ValueError):
            return

    # -- reading and writing -------------------------------------------------

    def _read_loop(self) -> None:
        """Read stdout, parse frames, route responses to the waiting request and everything else to the handlers."""
        stdout = self.proc.stdout if self.proc else None
        if stdout is None:
            return
        parser = framing.Parser(self.max_message)
        try:
            while chunk := os.read(stdout.fileno(), 65536):
                for msg in parser.feed(chunk):
                    self._route(msg)
                parser.feed(
                    b"",
                )  # raises a framing error that was deferred behind good messages
        except framing.FramingError as exc:
            self.error = str(exc)
            self._kill()
        except OSError as exc:
            self.error = self.error or str(exc)
        finally:
            self._fail_all()
            if self.on_exit is not None:
                try:
                    self.on_exit()
                # the reader thread must end cleanly
                except Exception:  # pylint: disable=broad-exception-caught
                    log.exception("on_exit of language server %d failed", self.serial)

    def _route(self, msg: dict[str, Any]) -> None:
        """Hand a response to its request; give requests and notifications to their handlers."""
        method = msg.get("method")
        if method is None:
            rid = msg.get("id")
            if isinstance(rid, int):
                with self._lock:
                    slot = self._pending.pop(rid, None)
                if slot is not None:
                    slot.put(msg)
            return
        if not isinstance(method, str):
            return
        if "id" in msg:
            self._answer_request(msg, method)
        else:
            self._dispatch_notification(msg, method)

    def _dispatch_notification(self, msg: dict[str, Any], method: str) -> None:
        """Give a notification to its handler, or to `on_message` when there is none; a failing handler is logged and does not stop the reader."""
        handler = self._notification_handlers.get(method)
        try:
            if handler is not None:
                handler(msg.get("params"))
            elif self.on_message is not None:
                self.on_message(msg)
        # a handler must not stop the reader thread
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("handler of %s failed", method)

    def _answer_request(self, msg: dict[str, Any], method: str) -> None:
        """Answer a request of the server: the registered handler, else the defaults (configuration, capabilities, progress; edits are refused)."""
        if method in ("client/registerCapability", "client/unregisterCapability"):
            self._track_registration(method, msg.get("params"))
        handler = self._request_handlers.get(method)
        reply: dict[str, Any]
        if handler is None:
            reply = policy.answer_server_request(msg, self.settings, str(self.root))
        else:
            reply = {"jsonrpc": "2.0", "id": msg.get("id")}
            try:
                reply["result"] = handler(msg.get("params"))
            # an error response beats a hung server
            except Exception:  # pylint: disable=broad-exception-caught
                log.exception("handler of %s failed", method)
                reply["error"] = {
                    "code": CODE_INTERNAL,
                    "message": ERR_HANDLER.format(method),
                }
        with contextlib.suppress(LspError):
            self.send(reply)

    def _fail_all(self) -> None:
        """Wake all waiting requests because the process is gone."""
        with self._lock:
            slots = list(self._pending.values())
            self._pending.clear()
        for slot in slots:
            slot.put(
                {"error": {"code": CODE_ENDED, "message": self.error or ERR_ENDED}},
            )
        self._out.put(None)
        with self._registered:
            self._registered.notify_all()

    def _write_loop(self) -> None:
        """Write queued frames to stdin until the sentinel arrives."""
        stdin = self.proc.stdin if self.proc else None
        if stdin is None:
            return
        while (data := self._out.get()) is not None:
            try:
                stdin.write(data)
                stdin.flush()
            except (OSError, ValueError):
                return

    # -- sending -------------------------------------------------------------

    def send(self, message: dict[str, Any]) -> None:
        """Queue a message for the server (size-limited)."""
        data = framing.encode(message)
        if len(data) > self.max_message + 64:
            raise LspError(ERR_TOO_LARGE, kind=LspErrorKind.TOO_LARGE, process=self)
        if not self.running:
            raise LspError(
                ERR_NOT_RUNNING,
                kind=LspErrorKind.NOT_RUNNING,
                process=self,
            )
        self._out.put(data)

    def notify(self, method: str, params: object = None) -> None:
        """Send a notification (no answer)."""
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def notify_watched_files(self, changes: Sequence[tuple[str, int]]) -> None:
        """Send `workspace/didChangeWatchedFiles` for `(uri, type)` pairs: type 1 created, 2 changed, 3 deleted.

        A server that does not watch the disk itself (ty) only sees changes made outside the client this way.
        """
        self.notify(
            "workspace/didChangeWatchedFiles",
            {"changes": [{"uri": uri, "type": kind} for uri, kind in changes]},
        )

    def request(
        self,
        method: str,
        params: object = None,
        timeout: float = 10.0,
        cancel: threading.Event | None = None,
    ) -> object:
        """Send a request and wait for the result.

        On timeout, or when `cancel` is set, a `$/cancelRequest` goes out and LspError is raised. The error names this process (`error.process`) and the
        reason (`error.kind`), but never stops anything: what to do about it is up to the caller, who may by then have another process.
        """
        slot: queue.Queue[dict[str, Any]] = queue.Queue(1)
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            self._pending[rid] = slot
        try:
            self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except LspError:
            with self._lock:
                self._pending.pop(rid, None)
            raise
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if cancel is not None and cancel.is_set():
                self._give_up(rid)
                raise LspError(
                    ERR_CANCELLED.format(method),
                    kind=LspErrorKind.CANCELLED,
                    process=self,
                )
            try:
                msg = slot.get(timeout=max(0.0, min(left, CANCEL_POLL_SECONDS)))
                break
            except queue.Empty:
                if left <= 0:
                    self._give_up(rid)
                    raise LspError(
                        ERR_TIMEOUT.format(timeout, method),
                        kind=LspErrorKind.TIMEOUT,
                        process=self,
                    ) from None
        if "error" in msg:
            code = msg["error"].get("code")
            raise LspError(
                str(msg["error"].get("message", "error")),
                kind=(
                    LspErrorKind.EXITED
                    if code == CODE_ENDED
                    else LspErrorKind.SERVER_ERROR
                ),
                process=self,
                code=code if isinstance(code, int) else None,
            )
        return msg.get("result")

    def _give_up(self, rid: int) -> None:
        """Forget a request that nobody waits for any more and tell the server to stop working on it."""
        with self._lock:
            self._pending.pop(rid, None)
        with contextlib.suppress(LspError):
            self.notify("$/cancelRequest", {"id": rid})

    # -- ending --------------------------------------------------------------

    def _kill(self) -> None:
        """Kill the whole process group."""
        if self.proc is None:
            return
        with contextlib.suppress(OSError):
            os.killpg(self.proc.pid, signal.SIGKILL)

    def abort(self, reason: str) -> None:
        """Declare this process failed (hung, answering nothing) and kill it at once; the reason is kept in `error` for the diagnosis.

        Only this process is touched.
        """
        self.error = self.error or reason
        self._kill()

    def rss_kb(self) -> int:
        """Return the memory (RSS, KiB) of this server and its helpers, 0 when it is not running."""
        if self.proc is None or not self.running:
            return 0
        return group_rss_kb(self.proc.pid)

    def stop(self, grace: float = 2.0) -> None:
        """Shut down politely (shutdown/exit), then end the process group. Safe to call twice."""
        if self.proc is None:
            return
        if self.running:
            with contextlib.suppress(LspError):
                self.request("shutdown", timeout=grace)
            with contextlib.suppress(LspError):
                self.notify("exit")
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(grace)
        self._kill()
        self.proc.wait()
        self._out.put(None)
        for thread in self._threads:
            thread.join(timeout=2.0)
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()


def group_rss_kb(pid: int) -> int:
    """Return the memory (RSS, KiB) of a process group: the server and its helpers (Linux `/proc`; 0 where there is none)."""
    total = 0
    try:
        names = os.listdir("/proc")  # noqa: PTH208 - plain names
    except OSError:
        return 0
    for name in names:
        if not name.isdigit():
            continue
        try:
            if os.getpgid(int(name)) != pid:
                continue
            with Path(f"/proc/{name}/status").open(
                encoding="utf-8",
                errors="replace",
            ) as handle:
                for line in handle:
                    if line.startswith("VmRSS:"):
                        total += int(line.split()[1])
                        break
        except (OSError, ValueError):
            continue
    return total
