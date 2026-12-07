# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Runs the calls of the code tools: who calls, which project, what the settings allow, one call at a time per project, in a worker thread, logged.

One `Toolbox` lives for each (project, caller), created on the first call (the index of a project is built then, not at the start of the server). Everything that
decides is checked again on every call: the level of the caller (the access middleware), the profile and the excluded tools of the project (here), the secret
file names (the toolbox). The language servers are one hub for the whole process under one budget.

A call never fails with a stack trace for the model: a refusal of the toolbox is the error text, a cancelled call says that nothing was written, any other
exception is logged on the server and answered with a short text. Every call, also a refused one, ends in the call log (`fachwerk_mcp.calls.log`: sizes and a
reason code, never contents) and in the live monitor.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

import anyio
from mcp.server.mcpserver.exceptions import ToolError

from fachwerk_mcp.auth import current_principal
from fachwerk_mcp.calls import log, toolbase
from fachwerk_mcp.calls.monitor import MONITOR
from fachwerk_mcp.code import profiles, project_settings, timing
from fachwerk_mcp.code.abort import CallCancelledError, call_scope
from fachwerk_mcp.code.env import project_environment
from fachwerk_mcp.code.gate import CodeGate
from fachwerk_mcp.code.index import Index
from fachwerk_mcp.code.replace import PREVIEW_MARK
from fachwerk_mcp.code.toolbox import FileAccess, Toolbox
from fachwerk_mcp.code.toolbox import ToolError as ToolboxError
from fachwerk_mcp.code.toolbox.constants import LSP_TOOLS, WRITE_TOOLS
from fachwerk_mcp.code.toolbox.helpers import clip
from fachwerk_mcp.code.ty_advice import TyAdvice
from fachwerk_mcp.code.ty_guide import (
    blocked_state,
    first_message,
    short_message,
)
from fachwerk_mcp.code.ty_setup import TyCache
from fachwerk_mcp.concurrency import run_cancellable
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.lsp import interpreter
from fachwerk_mcp.lsp.hub import ROLE_TYPES, LspHub
from fachwerk_mcp.projectconfig import effective, store, tool_versions
from fachwerk_mcp.projects.paths import DEFAULT_PROTECTED
from fachwerk_mcp.projects.registry import ProjectError
from fachwerk_mcp.toolsets.code.surface_write import bind

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from fachwerk_mcp.auth import Principal
    from fachwerk_mcp.calls.monitor import Monitor
    from fachwerk_mcp.code.abort import CallState
    from fachwerk_mcp.code.ty_setup import TySetup
    from fachwerk_mcp.projects.registry import Project
    from fachwerk_mcp.state import AppState

logger = logging.getLogger(__name__)

#: seconds a single call may run before it is abandoned
CALL_SECONDS: Final = 150.0
#: seconds a call waits for the project while another call runs there
LOCK_SECONDS: Final = 150.0
MESSAGE_LIMIT: Final = 200
#: how a call ends, as the call log names it
REFUSED: Final = "refused"
ERROR: Final = "error"
TIMEOUT: Final = "timeout"
ABANDONED: Final = "abandoned"
BUSY: Final = "busy"
#: the tools whose answer depends on an open question of the settings, and the keys of those questions: the answer says which assumption it used
ASSUMING: Final = {
    "read": ("python", "source_roots", "test_runner"),
    "check": ("python", "source_roots"),
}
#: the tools that show the state of the tool versions themselves: they do not carry the once-per-session warning
SHOWS_VERSIONS: Final = frozenset({"info"})
#: the tools that work without ty: the ones that tell what is missing and the ones that set up the interpreter (`fachwerk` is not run per project at all)
WITHOUT_TY: Final = frozenset({"config"})
#: the topics of `fachwerk` that work without ty (`start` and `servers` need it; the manual topics need no project)
TOPICS_WITHOUT_TY: Final = frozenset(
    {"info", "status", "setup", "settings", "proposals"}
)


#: what a refusal starts with in the text the model sees (the call log keeps the message without it)
REFUSED_PREFIX: Final = "Refused: "


def refusal_text(kind: str, message: str) -> str:
    """Return the text the model sees for a failed call: a refusal starts with `Refused: ` (once), any other failure is as it is."""
    if kind != REFUSED or message.startswith(REFUSED_PREFIX):
        return message
    return REFUSED_PREFIX + message


def _states_assumptions(short: str, arguments: dict[str, object]) -> bool:
    """Return whether the answer of this call names the assumptions of the settings: `code_read` only where it shows the project overview, which depends on them."""
    if short != "read":
        return True
    target = str(arguments.get("target", "")).strip()
    view = str(arguments.get("view", "auto")).strip().lower()
    return view == "overview" or (not target and view in {"", "auto"})


class CallFailedError(Exception):
    """A call that ends with an error text for the model; `kind` is the ending of the call log (`refused`, `error`, `timeout`, `abandoned`, `busy`)."""

    def __init__(self, kind: str, message: str) -> None:
        """Keep the ending and the text."""
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass
class Caller:
    """Who calls which project, with what the settings of the project allow."""

    principal: Principal
    project: Project
    settings: project_settings.ProjectSettings
    rights: profiles.Rights
    #: what the server acts on besides `settings`: the test command, the protected patterns, the language server on or off
    applied: effective.Applied = field(default_factory=effective.Applied)

    @property
    def fingerprint(self) -> str:
        """A text that changes when a setting changes that the toolbox of the project is built from (it is built again then)."""
        return repr(
            (
                self.settings.python,
                sorted(self.settings.code_gate.items()),
                self.applied.fingerprint,
            )
        )

    def permit(self, short: str, level: str, *, proposal: bool = False) -> None:
        """Refuse (`CallFailedError`) a tool that the profile or the settings of the project switch off; the level of the caller was checked before."""
        rights = self.rights
        if short in rights.excluded:
            msg = f"The tool {short} is switched off for this project (exclude_tools in the project settings)."
            raise CallFailedError(REFUSED, msg)
        allowed = {
            "read": True,
            "write": rights.propose if proposal else rights.write,
        }[level]
        if not allowed:
            what = "proposing settings" if proposal else "changing code"
            notes = " ".join(rights.notes)
            msg = f"The tool {short} is not available: the profile and settings of this project ({rights.name}) do not allow {what}. {notes}".rstrip()
            raise CallFailedError(REFUSED, msg)


@dataclass
class Work:
    """What the worker thread of one call tells the caller."""

    state: CallState | None = None
    changed: bool | None = None
    #: the seconds per step of the call (see `fachwerk_mcp.code.timing`)
    timings: timing.Timings | None = None


def normalize_arguments(short: str, arguments: dict[str, object]) -> dict[str, object]:
    """Return the arguments the tool expects: `apply_changes` takes its changes as `ops` with the names of its tools without the prefix `code_` (a model often writes it)."""
    if short != "apply_changes":
        return arguments
    raw = arguments.get("ops")
    if raw is None:
        return arguments
    rest = {name: value for name, value in arguments.items() if name != "ops"}
    text = raw if isinstance(raw, str) else json.dumps(raw, default=str)
    try:
        data = json.loads(text)
    except ValueError:
        return {**rest, "ops": text}
    if not isinstance(data, list):
        return {**rest, "ops": text}
    fixed = [
        (
            {**item, "tool": item["tool"].removeprefix("code_")}
            if isinstance(item, dict) and isinstance(item.get("tool"), str)
            else item
        )
        for item in data
    ]
    return {**rest, "ops": json.dumps(fixed)}


class CodeRuntime:
    """The toolboxes of the projects, the language-server hub and the way a call is run."""

    def __init__(
        self,
        state: AppState,
        *,
        hub: LspHub | None = None,
        monitor: Monitor | None = None,
        call_seconds: float | None = None,
    ) -> None:
        """Take the state of the server; `hub` is the language-server hub (default: the servers of the configuration, under the budget of the settings)."""
        self.state = state
        settings = state.settings
        #: the ty of each project (`fachwerk_mcp.code.ty_setup`), looked at again when one of its files changes
        self.ty_cache = TyCache()
        #: per (project, caller): the blocked state whose full message was given in this session (memory only)
        self.blocked_seen: dict[tuple[Path, str], tuple[str, ...]] = {}
        self.hub = hub or LspHub(
            lsp_config.load(state.dirs.config_file),
            max_servers=settings.max_language_servers,
            idle_seconds=settings.language_server_idle_seconds,
            server_for=self._project_server,
            python_for=self._project_python,
        )
        self.monitor = MONITOR if monitor is None else monitor
        self.call_seconds = CALL_SECONDS if call_seconds is None else call_seconds
        self.boxes: dict[tuple[Path, str], Toolbox] = {}
        #: the settings each toolbox was built from (`Caller.fingerprint`)
        self.prints: dict[tuple[Path, str], str] = {}
        #: the tools the server offers and the level each needs (filled by the registration)
        self.tools: dict[str, str] = {}
        #: the warning about a changed version of the checking tool, once per session for each project and caller
        self.versions = tool_versions.SessionWarnings(state.dirs)
        state.on_close.append(self.hub.close)

    # -- ty, the requirement ------------------------------------------------------

    def ty_setup(self, root: Path) -> TySetup:
        """Return what the project has of the requirement (ty program, configuration, environment, rules)."""
        dirs = self.state.dirs
        env = project_environment(
            root, global_file=dirs.config_file, project_file=dirs.project_config(root)
        )
        return self.ty_cache.get(root, env, dirs.state / "ty")

    def _project_server(self, root: Path, role: str) -> lsp_config.LspConfig | None:
        """Return the type server of a project: the ty set up there (the hub asks for it before it uses the configured one)."""
        if role != ROLE_TYPES:
            return None
        setup = self.ty_setup(root)
        if not setup.program:
            return None
        return lsp_config.project_server(setup.program, setup.version, setup.defaults)

    def _project_python(self, root: Path) -> str:
        """Return the interpreter the language servers of a project use: the setting `python` of the project (an environment outside the project folder), else what the project has."""
        dirs = self.state.dirs
        setting = project_settings.load(
            root, dirs.config_file, dirs.project_config(root)
        ).python
        return interpreter.resolve(root, setting=setting).python

    # -- who and what ------------------------------------------------------------

    def projects_text(self) -> str:
        """Return the projects this caller may use, one line each with the state of ty (empty when there is at most one: then no name is needed)."""
        principal = current_principal(
            self.state.settings, token_required=self.state.token_required
        )
        roots = self.state.registry.available(principal.roots)
        if len(roots) < 2:  # noqa: PLR2004 - one project needs no listing
            return ""
        lines = [
            f"{len(roots)} projects are available; name one with `project` (the folder name or the full path):"
        ]
        for root in sorted(roots, key=lambda path: path.name):
            state = (
                "ty is set up"
                if self.ty_setup(root).ready
                else "ty is NOT set up (`fachwerk` with the topic `status` with this project says what is missing)"
            )
            lines.append(f"- {root.name} ({root}): {state}")
        return "\n".join(lines)

    def caller(self, project: str) -> Caller:
        """Return the caller, the project (an empty name is the single project of the server) and what the settings of the project allow."""
        principal = current_principal(
            self.state.settings, token_required=self.state.token_required
        )
        try:
            chosen = self.state.registry.resolve(project or None, principal.roots)
        except ProjectError as error:
            raise ToolError(str(error)) from error
        dirs = self.state.dirs
        settings = project_settings.load(
            chosen.root, dirs.config_file, dirs.project_config(chosen.root)
        )
        applied = effective.applied(store.layers(chosen.root, dirs), settings)
        settings = replace(settings, ignore=applied.ignore)
        rights = profiles.effective(
            principal.level,
            profile=settings.profile,
            read_only=settings.read_only,
            exclude=(
                settings.exclude_tools
                if applied.language_server
                else settings.exclude_tools | frozenset(LSP_TOOLS)
            ),
        )
        return Caller(principal, chosen, settings, rights, applied)

    def box(self, caller: Caller) -> Toolbox:
        """Return the toolbox of (project, caller): built on the first call, set to the rights of this call, in sync with the disk."""
        key = (caller.project.root, caller.principal.name)
        found = self.boxes.get(key)
        stamp = caller.fingerprint + repr(self.ty_setup(caller.project.root))
        if found is not None and self.prints.get(key) != stamp:
            found = None  # a setting changed (a confirmed proposal, a hand edit): build again from the new settings
        if found is None:
            with timing.step("toolbox build"):
                found = self._build(caller)
            self.boxes[key] = found
            self.prints[key] = stamp
        found.test_override = caller.applied.test_command
        found.can_write = caller.rights.write
        found.line_tools = self.state.settings.line_tools and caller.rights.write
        found.sync_with_disk()
        return found

    def _build(self, caller: Caller) -> Toolbox:
        """Build the toolbox of a project: the files with the protected names, the index, the write gate and the language servers."""
        dirs = self.state.dirs
        root = caller.project.root
        config_file = dirs.config_file
        project_file = dirs.project_config(root)
        files = FileAccess(
            root,
            (
                *DEFAULT_PROTECTED,
                *self.state.settings.protected_names,
                *caller.applied.protected,
            ),
        )
        ignored = project_settings.matcher(caller.applied.ignore)
        index = Index(
            root,
            cache_dir=caller.project.cache_dir,
            skip=lambda rel: files.is_secret(rel) or ignored(rel),
        )
        python = project_environment(
            root, global_file=config_file, project_file=project_file
        ).python
        hub = self.hub if caller.applied.language_server else None
        setup = self.ty_setup(root)
        ty = (
            TyAdvice(hub, setup, root)
            if hub is not None and setup.ready and not hub.problem(ROLE_TYPES, root)
            else None
        )
        gate = CodeGate.from_config(
            root, config_file, overrides=caller.settings.code_gate, ty=ty
        )
        return Toolbox(files, index, gate, python=python, lsp=hub)

    # -- running a call ---------------------------------------------------------------

    async def execute(
        self,
        name: str,
        caller: Caller,
        arguments: Mapping[str, object],
        work: Callable[[threading.Event, Work], str],
    ) -> str:
        """Run `work(cancel, record)` in a worker thread for the project: one call at a time, under the time limit, logged; the answer is clipped.

        `ToolError` (the SDK's, shown to the model as the error result) for every refusal and failure.
        """
        project = caller.project
        queued = time.monotonic()
        kind, message, text = ERROR, "", ""
        waited = seconds_run = 0.0
        record = Work()
        with anyio.move_on_after(LOCK_SECONDS) as scope:
            await project.lock.acquire()
        if scope.cancelled_caught:
            msg = "Another call still holds this project (it has been running for a long time). Try again in a minute."
            self._finish(
                name,
                project.root,
                arguments,
                ("busy", msg),
                0,
                (time.monotonic() - queued, 0.0),
            )
            raise ToolError(msg)
        waited = time.monotonic() - queued
        ident = self.monitor.begin(name, project.name)
        started = time.monotonic()
        try:
            text = await self._in_thread(name, work, record)
            kind = "ok"
            return clip(text, toolbase.max_chars())
        except CallFailedError as failure:
            kind, message = failure.kind, failure.message
            raise ToolError(refusal_text(kind, message)) from None
        except anyio.get_cancelled_exc_class():
            kind = ABANDONED
            raise
        finally:
            project.lock.release()
            seconds_run = time.monotonic() - started
            self.monitor.end(ident, kind, seconds_run)
            self._finish(
                name,
                project.root,
                arguments,
                (kind, message),
                len(text),
                (waited, seconds_run),
                record.timings,
            )

    def _finish(
        self,
        name: str,
        root: Path | str,
        arguments: Mapping[str, object],
        ending: tuple[str, str],
        result_chars: int,
        times: tuple[float, float],
        timings: timing.Timings | None = None,
    ) -> None:
        """Write the call log line of a call (sizes and a reason code, never contents); `ending` is (how it ended, message), `times` (seconds waited, seconds run), `timings` the steps of the call."""
        kind, message = ending
        waited, seconds = times
        log.record(
            name,
            log.Outcome(
                kind,
                seconds,
                waited,
                message,
                args_chars=sum(len(str(value)) for value in arguments.values()),
                result_chars=result_chars,
                args_key=log.args_digest(arguments),
                steps=timings.logged(seconds) if timings is not None else None,
            ),
            state_dir=self.state.dirs.state,
            root=root,
        )

    async def _in_thread(
        self, name: str, work: Callable[[threading.Event, Work], str], record: Work
    ) -> str:
        """Run the work in a worker thread under the call scope and the time limit; map what it raises to `CallFailedError`."""

        def job(cancel: threading.Event) -> str:
            with call_scope(cancel, name) as state, timing.scope() as timings:
                record.state = state
                record.timings = timings
                return work(cancel, record)

        with anyio.move_on_after(self.call_seconds) as scope:
            try:
                return await run_cancellable(job)
            except CallFailedError:
                raise
            except ToolboxError as error:
                raise CallFailedError(REFUSED, str(error)) from None
            except CallCancelledError:
                if scope.cancel_called:
                    raise self._timeout() from None
                msg = "The call was cancelled; nothing was written."
                raise CallFailedError(ABANDONED, msg) from None
            except Exception as error:
                raise self._unexpected(name, error, record) from error
        raise self._timeout()

    def _timeout(self) -> CallFailedError:
        """Return the failure of a call that ran out of time (nothing was written: a call that already writes is never cut off)."""
        msg = f"The call ran out of time after {self.call_seconds:g} s and was abandoned; nothing was written. Narrow the request (a more exact name, a narrower path) and try again."
        return CallFailedError(TIMEOUT, msg)

    @staticmethod
    def _unexpected(name: str, error: Exception, record: Work) -> CallFailedError:
        """Log an exception nobody planned for and return the short text for the model (never a stack trace)."""
        logger.error("tool %s failed", name, exc_info=error)
        state = record.state
        short = toolbase.scrub(str(error))[:MESSAGE_LIMIT]
        if state is not None and state.committing:
            msg = f"The tool failed after it had written ({type(error).__name__}); the change is already on the disk. Check with code_check_changed, take it back with code_undo_changes."
        else:
            msg = f"The tool failed unexpectedly ({type(error).__name__}: {short}). The details are in the log of the server."
        return CallFailedError(ERROR, msg)

    # -- the tools of the toolbox ---------------------------------------------------------

    async def dispatch(
        self,
        name: str,
        level: str,
        project: str,
        arguments: Mapping[str, object],
        make_work: Callable[[Caller], Callable[[threading.Event, Work], str]],
        *,
        proposal: bool = False,
    ) -> str:
        """Run the tool `name` for a project: find the caller, check what the settings of the project allow, then run `make_work(caller)` as one call (see `execute`)."""
        try:
            caller = self.caller(project)
        except ToolError as error:
            self._log_refusal(name, str(error), project=None)
            raise
        try:
            caller.permit(name.removeprefix("code_"), level, proposal=proposal)
        except CallFailedError as failure:
            self._log_refusal(name, failure.message, project=caller.project)
            raise ToolError(failure.message) from None
        topic = str(arguments.get("topic", "")).strip().lower()
        works_without_ty = name in WITHOUT_TY or (
            name == "fachwerk" and topic in TOPICS_WITHOUT_TY
        )
        if not works_without_ty:
            setup = self.ty_setup(caller.project.root)
            key = (caller.project.root, caller.principal.name)
            if setup.ready:
                self.blocked_seen.pop(key, None)
            else:
                state = blocked_state(setup)
                full = self.blocked_seen.get(key) != state
                self.blocked_seen[key] = state
                text = first_message(setup) if full else short_message(setup)
                self._log_refusal(name, "ty is not set up", project=caller.project)
                raise ToolError(text)
        work = make_work(caller)
        if not (name == "fachwerk" and topic in SHOWS_VERSIONS):
            work = self._with_version_warning(caller, work)
        return await self.execute(name, caller, arguments, work)

    def _with_version_warning(
        self, caller: Caller, work: Callable[[threading.Event, Work], str]
    ) -> Callable[[threading.Event, Work], str]:
        """Return the work with the warning about changed tool versions in front of its answer (also of a refusal), when this session has not shown it yet."""
        root, who = caller.project.root, caller.principal.name

        def warned(cancel: threading.Event, record: Work) -> str:
            note = self.versions.pending(root, who)
            if not note:
                return work(cancel, record)
            try:
                text = work(cancel, record)
            except CallFailedError as failure:
                self.versions.shown(root, who)
                raise CallFailedError(
                    failure.kind, f"{note}\n\n{failure.message}"
                ) from None
            self.versions.shown(root, who)
            return f"{note}\n\n{text}"

        return warned

    async def call_tool(
        self,
        short: str,
        level: str,
        project: str,
        arguments: dict[str, object],
    ) -> str:
        """Run the tool `short` of the toolbox for a project and return its text."""
        wanted = normalize_arguments(short, arguments)

        def make_work(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, record: Work) -> str:
                box = self.box(caller)
                version = box.version
                try:
                    text = str(getattr(bind(short, box), short)(**wanted))
                    record.changed = bool(box.changes) or box.version != version
                finally:
                    box.changes.clear()
                if (
                    short in WRITE_TOOLS
                    and not record.changed
                    and not text.startswith(PREVIEW_MARK)
                ):
                    # a refusal of the write gate is an error for the client, not a success that changed nothing
                    raise CallFailedError(REFUSED, text)
                if short in ASSUMING and _states_assumptions(short, wanted):
                    report = effective.compute(caller.project.root, self.state.dirs)
                    text = "\n".join(
                        [text, *effective.assumptions(report, ASSUMING[short])]
                    )
                return text

            return work

        return await self.dispatch(
            "code_" + short, level, project, arguments, make_work
        )

    def plain_call(
        self,
        name: str,
        arguments: Mapping[str, object],
        body: Callable[[], str],
    ) -> str:
        """Run a cheap call that needs no project (the manual) and log it like the others."""
        started = time.monotonic()
        kind, text = "ok", ""
        try:
            text = body()
        except Exception:
            kind = ERROR
            raise
        finally:
            self.monitor.note(name, "-", kind)
            self._finish(
                name,
                "-",
                arguments,
                (kind, ""),
                len(text),
                (0.0, time.monotonic() - started),
            )
        return text

    def _log_refusal(self, name: str, message: str, *, project: Project | None) -> None:
        """Log a call that was refused before it ran (no project, a tool the settings switch off)."""
        self.monitor.note(name, project.name if project else "-", "refused")
        log.record(
            name,
            log.Outcome("refused", 0.0, message=message),
            state_dir=self.state.dirs.state,
            root=project.root if project else "-",
        )

    def refused(self, name: str, message: str) -> None:
        """Log a call the access middleware refused (the level of the caller): the tool and the reason code only."""
        self._log_refusal(name, message, project=None)
