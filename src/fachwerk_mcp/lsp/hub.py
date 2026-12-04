# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language servers of the whole process: one server per (project root, role), under one budget.

- **One server per (root, role).** A role is what the server is for: `types` (ty: navigation, hierarchies, rename, type diagnostics) or `lint` (ruff: diagnostics,
  fixes, format). A git worktree is its own root with its own servers and its own state; its interpreter is the one of its own virtual environment, else the one
  of the main worktree.
- **A global budget.** At most `max_servers` processes live at once (default 4); when a fifth is needed, the server that was used least recently and is not busy
  is stopped. If every server is busy, the newcomer is refused with a clear message instead of exceeding the budget.
- **A real idle timer.** A daemon thread stops servers that nobody used for `idle_seconds` (default 600) and servers above their memory limit; it also drops
  the state of a root that no longer exists (a deleted worktree). Nothing waits for the next call to notice.
- **Close.** `close` stops everything and the timer.

The hub is thread safe. Requests of one project run one after another (the lock of the client); different projects run in parallel.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp import interpreter
from fachwerk_mcp.lsp.client import Hooks, Limits, LspClient, LspUnavailableError
from fachwerk_mcp.lsp.operations import Operations

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Self

log = logging.getLogger(__name__)

ROLE_TYPES = lsp_config.ROLE_TYPES
ROLE_LINT = lsp_config.ROLE_LINT
DEFAULT_MAX_SERVERS = 4
DEFAULT_IDLE_SECONDS = 600.0
DEFAULT_TICK_SECONDS = 5.0
Key = tuple[Path, str]


class LspHub:
    """Hands out the clients of the projects and keeps them within the budget."""

    def __init__(  # noqa: PLR0913  # pylint: disable=too-many-arguments
        # the limits and hooks of the hub are all keyword options
        self,
        configs: Mapping[str, lsp_config.LspConfig] | None = None,
        *,
        max_servers: int = DEFAULT_MAX_SERVERS,
        idle_seconds: float = DEFAULT_IDLE_SECONDS,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        limits: Limits | None = None,
        python_for: Callable[[Path], str] | None = None,
        server_for: Callable[[Path, str], lsp_config.LspConfig | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Take the configured servers (default: the ones of the package, see `fachwerk_mcp.lsp.config.load`) and the limits.

        `idle_seconds` applies to the servers of the package; a table of the user configuration that sets `idle_stop_seconds` keeps its own value.
        `python_for(root)` names the interpreter of a project (default: `fachwerk_mcp.lsp.interpreter.resolve`, which also looks at the main worktree).
        `server_for(root, role)` names the server of a role for a project when it differs from the configured one (the ty of the project); None: the configured one.
        """
        self.configs = dict(lsp_config.load() if configs is None else configs)
        self.max_servers = max_servers
        self.idle_seconds = idle_seconds
        self.tick_seconds = tick_seconds
        self.limits = limits or Limits()
        self.python_for = python_for or self._resolve_python
        self.server_for = server_for
        self.clock = clock
        self._clients: dict[Key, LspClient] = {}
        self._lock = threading.RLock()
        self._starting: set[LspClient] = set()
        self._stop_timer = threading.Event()
        self._timer: threading.Thread | None = None
        self._closed = False
        self._told: set[Key] = set()
        self.hooks = Hooks(self._admit, self._released)

    # -- configuration ---------------------------------------------------------------

    @staticmethod
    def _resolve_python(root: Path) -> str:
        """Return the interpreter of a project (its environment, else the one of the main worktree)."""
        return interpreter.resolve(root).python

    def server(
        self, role: str, root: Path | None = None
    ) -> lsp_config.LspConfig | None:
        """Return the server of a role (for a project: the one the project names, else the configured one), None when there is none."""
        if root is not None and self.server_for is not None:
            named = self.server_for(Path(root).resolve(), role)
            if named is not None:
                return named
        return lsp_config.for_role(self.configs, role)

    def configured(self, role: str, root: Path | None = None) -> bool:
        """Tell whether there is a server for a role."""
        return self.server(role, root) is not None

    def problem(self, role: str, root: Path | None = None) -> str:
        """Return why the server of a role cannot be used (empty when it can): not set up, program not found."""
        server = self.server(role, root)
        if server is None:
            return (
                f"no language server for the role `{role}`: {lsp_config.setup_hint()}"
            )
        if not server.available():
            return f"the program `{server.program}` was not found"
        return ""

    def _idle_limit(self, server: lsp_config.LspConfig) -> float:
        """Return how long a server may idle: the setting of the user's table, else the hub's."""
        return (
            float(server.idle_stop)
            if server.source == lsp_config.SOURCE_USER
            else self.idle_seconds
        )

    # -- the clients ------------------------------------------------------------------------

    def client(self, root: Path, role: str = ROLE_TYPES) -> LspClient:
        """Return the client of a project folder and a role; `LspUnavailableError` with the reason when there is no server for the role or it is not installed.

        The same object comes back for the same (folder, role); the interpreter is looked up again each time, so a new virtual environment is noticed.
        """
        reason = self.problem(role, root)
        if reason:
            raise LspUnavailableError(reason)
        server = self.server(role, root)
        if server is None:  # pragma: no cover - `problem` has checked
            msg = f"no language server for the role `{role}`"
            raise LspUnavailableError(msg)
        folder = Path(root).resolve()
        if not folder.is_dir():
            msg = f"the project folder {folder} does not exist"
            raise LspUnavailableError(msg)
        key = (folder, role)
        python = self.python_for(folder)
        with self._lock:
            if self._closed:
                msg = "the language servers were shut down"
                raise LspUnavailableError(msg)
            found = self._clients.get(key)
            if found is None:
                found = LspClient(
                    server,
                    folder,
                    role=role,
                    python=python,
                    limits=self.limits,
                    hooks=self.hooks,
                    clock=self.clock,
                )
                self._clients[key] = found
                self._ensure_timer()
            found.python = python
            return found

    def tell_once(self, root: Path, role: str = ROLE_TYPES) -> bool:
        """Return True the first time it is called for a project and role (until `told_over`): the caller says the whole message then and a short one afterwards."""
        key = (Path(root).resolve(), role)
        with self._lock:
            if key in self._told:
                return False
            self._told.add(key)
            return True

    def told_over(self, root: Path, role: str = ROLE_TYPES) -> None:
        """Forget that a message was told, because the server works again: the next failure gets the whole message."""
        with self._lock:
            self._told.discard((Path(root).resolve(), role))

    def operations(self, root: Path, role: str = ROLE_TYPES) -> Operations:
        """Return the operations on the server of a project and a role."""
        return Operations(self.client(root, role))

    def clients(self) -> list[LspClient]:
        """Return all clients, in no particular order."""
        with self._lock:
            return list(self._clients.values())

    def live(self) -> list[LspClient]:
        """Return the clients whose server process runs."""
        return [c for c in self.clients() if c.live]

    def announce(self, root: Path, changes: Sequence[tuple[str, int]]) -> None:
        """Tell the servers of a project about writes the tool made itself: `(relative path, kind)`, kind 1 created, 2 changed, 3 deleted."""
        folder = Path(root).resolve()
        for found in self.clients():
            if found.root == folder:
                found.announce(changes)

    def drop(self, root: Path) -> None:
        """Stop the servers of a project and forget its state (the project was removed)."""
        folder = Path(root).resolve()
        with self._lock:
            gone = [key for key in self._clients if key[0] == folder]
            victims = [self._clients.pop(key) for key in gone]
        for victim in victims:
            victim.close()

    # -- the budget ---------------------------------------------------------------------------

    def _admit(self, wanted: LspClient) -> None:
        """Make room for a process that is about to start: stop the least recently used idle server when the budget is full, or refuse."""
        for _ in range(self.max_servers + len(self._clients) + 1):
            with self._lock:
                running = [
                    c
                    for c in self._clients.values()
                    if (c.live or c in self._starting) and c is not wanted
                ]
                if len(running) < self.max_servers:
                    self._starting.add(wanted)
                    return
                idle = sorted(
                    (c for c in running if c.live and c not in self._starting),
                    key=lambda c: c.last_use,
                )
            for candidate in idle:
                if candidate.try_stop(reason="stopped to make room for another server"):
                    log.info(
                        "stopped %s of %s to make room", candidate.name, candidate.root
                    )
                    break
            else:
                break
        msg = f"the budget of {self.max_servers} language servers is used up and every one is busy; try again in a moment"
        raise LspUnavailableError(msg)

    def _released(self, wanted: LspClient) -> None:
        """Take note that a start is over (it worked or it failed)."""
        with self._lock:
            self._starting.discard(wanted)

    # -- the timer ---------------------------------------------------------------------------------

    def _ensure_timer(self) -> None:
        """Start the timer thread when it does not run yet (the caller holds the lock)."""
        if self._timer is not None and self._timer.is_alive():
            return
        self._stop_timer.clear()
        self._timer = threading.Thread(
            target=self._run_timer, name="lsp-hub-timer", daemon=True
        )
        self._timer.start()

    def _run_timer(self) -> None:
        """Look at the servers every `tick_seconds` until the hub is closed."""
        while not self._stop_timer.wait(self.tick_seconds):
            try:
                self.tick()
            # the timer thread must go on
            except Exception:  # pylint: disable=broad-exception-caught
                log.exception("the tick of the language-server hub failed")

    def tick(self) -> None:
        """Do what the timer does: drop vanished roots, stop idle servers and servers above their memory limit (public so that tests need no waiting)."""
        for found in self.clients():
            if self._stop_timer.is_set():
                return
            if not found.root.is_dir():
                self.drop(found.root)
                continue
            if not found.live:
                continue
            if found.try_stop(
                if_idle_for=self._idle_limit(found.config), reason="idle"
            ):
                continue
            limit_kb = found.config.max_rss_mb * 1024
            process = found.process
            if process is not None and process.rss_kb() > limit_kb:
                found.try_stop(
                    reason=f"above its memory limit of {found.config.max_rss_mb} MB"
                )

    # -- ending -----------------------------------------------------------------------------------------

    def close(self) -> None:
        """Stop the timer and every server."""
        with self._lock:
            self._closed = True
            victims = list(self._clients.values())
            self._clients.clear()
        self._stop_timer.set()
        timer = self._timer
        if timer is not None and timer is not threading.current_thread():
            timer.join(timeout=5.0)
        for victim in victims:
            victim.close()

    def __enter__(self) -> Self:
        """Use the hub as a context manager: it is closed at the end."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the hub."""
        self.close()
