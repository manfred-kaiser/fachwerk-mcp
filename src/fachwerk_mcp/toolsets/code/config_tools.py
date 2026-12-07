# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The configuration tool `config`, and the answers of the topics `settings` and `proposals` of `fachwerk`.

The model reads what the server found (`fachwerk` with the topic `settings`: each setting with its source, the open questions with candidates and evidence, what is missing), proposes a change
(`config`) and reads the state of its proposals (`fachwerk` with the topic `proposals`). **The user confirms, never the model**: there is no tool that approves.

- With a client that can show a form, the question is asked by a **resolver** of the tool (`Resolve`): the SDK puts it to the user with the means of the negotiated protocol
  (one round trip of its own with the 2026 protocol, a request in the middle of the call before), the tool body only receives the answer. Accepted: the change is applied at once. Declined: the proposal is rejected and the model is not asked again in this session.
- A client that cannot show a form gets no question: the proposal stays pending and the user decides with `fachwerk-mcp config approve <id>` on the command line.
"""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING, Annotated, Any, Final

import anyio.to_thread
from mcp.server.elicitation import (
    AcceptedElicitation,
    DeclinedElicitation,
    ElicitationResult,
)

# needed at run time: the SDK reads the annotation of the resolver
from mcp.server.mcpserver import Context  # noqa: TC002
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp_types.version import is_version_at_least
from pydantic import BaseModel, Field

from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.projectconfig import effective, keys, store
from fachwerk_mcp.projectconfig.service import (
    ELICITATION,
    ConfigError,
    ConfigService,
)
from fachwerk_mcp.toolsets.code.runtime import REFUSED, CallFailedError

if TYPE_CHECKING:
    import threading
    from collections.abc import Awaitable, Callable

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime, Work

USER: Final = "user (through the client)"
#: the tools and the level each needs (a proposal is not a change of code: the right to propose settings is enough, see `Caller.permit`)
LEVELS: Final = {"config": "write"}
#: the reason of a question that the user did not answer in time
UNANSWERED: Final = "no answer"
#: seconds to wait for the answer of a question that is a request in the middle of the call (before the 2026 protocol); then the proposal stays pending
ASK_SECONDS: Final = 120.0
#: the first protocol revision whose question is a round trip of its own: the SDK asks it without waiting inside the call
ROUND_TRIP_VERSION: Final = "2026-07-28"
CHANGES_HELP: Final = (
    'the settings to change as an object, for example {"python": "/path/to/venv/bin/python"}; keys: '
    + ", ".join(keys.NAMES)
    + "; a value of null clears a key"
)
UNKNOWN_PROJECT: Final = "unknown"


class Confirm(BaseModel):
    """The form shown to the user."""

    apply: bool = Field(
        default=True,
        description="apply this change to the settings of the project",
    )


class NotAsked:
    """Marker: the question was not put to the user (no form, or nothing to ask), or the user did not answer it in time (`UNANSWERED`)."""

    def __init__(self, reason: str = "") -> None:
        """Keep the reason."""
        self.reason = reason


def can_ask(ctx: Context) -> bool:
    """Tell whether the client can show a form (a client that only opens addresses cannot)."""
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities is not None else None
    return elicitation is not None and not (
        elicitation.form is None and elicitation.url is not None
    )


def parse_changes(raw: object) -> dict[str, Any]:
    """Return the proposal as an object (a client may hand it in as JSON text); `CallFailedError` when it is none."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, dict):
        msg = (
            "settings must be an object of keys and values, for example "
            + CHANGES_HELP.split("; ", maxsplit=1)[0]
        )
        raise CallFailedError(REFUSED, msg)
    return dict(raw)


def _signature(
    function: Callable[..., Any],
    parameters: list[inspect.Parameter],
    name: str,
    doc: str,
) -> Callable[..., Any]:
    """Give a tool function its signature and annotations as objects (the SDK reads them; the resolver of a closure cannot be named in a string annotation)."""
    holder: Any = function
    holder.__signature__ = inspect.Signature(parameters, return_annotation=str)
    holder.__annotations__ = {
        **{p.name: p.annotation for p in parameters},
        "return": str,
    }
    holder.__name__ = name
    holder.__doc__ = doc
    return function


class ConfigTools:
    """The configuration tools and the question to the user (a proposal)."""

    def __init__(self, runtime: CodeRuntime) -> None:
        """Bind the runtime; the proposals and the audit log live in the state folder of the server."""
        self.runtime = runtime
        self.service = ConfigService(runtime.state.dirs)

    def gate_table(self, caller: Caller) -> dict[str, Any]:
        """Return the `code_gate` table in force for the caller's project (global table of the user, the project's own keys on top)."""
        return store.gate_table(self.runtime.state.dirs, caller.settings.code_gate)

    # -- the resolvers: the question to the user -------------------------------------------

    async def ask_confirmation(
        self,
        project: str,
        settings: object,
        reason: str,
        ctx: Context,
    ) -> Elicit[Confirm] | NotAsked | ElicitationResult[Confirm]:
        """Ask the user to confirm a valid, new proposal (the resolver of `config`), when the client can show a form.

        Before the 2026 protocol the question is a request in the middle of the call that the client may never answer; it is asked here, with a time limit (`ASK_SECONDS`), and an unanswered question leaves the proposal pending.
        """
        if not can_ask(ctx):
            return NotAsked("the client cannot ask")
        try:
            caller = self.runtime.caller(project)
            caller.permit("config", "write", proposal=True)
            checked = self.service.check(caller.project.root, parse_changes(settings))
        except (
            ToolError,
            CallFailedError,
        ):  # the call itself reports why it is refused
            return NotAsked("refused")
        root = caller.project.root
        if checked.problems or not self.service.askable(root, checked):
            return NotAsked("nothing to ask")
        text = await anyio.to_thread.run_sync(
            self.service.question,
            root,
            checked,
            reason,
        )
        version = ctx.protocol_version
        if version is not None and is_version_at_least(version, ROUND_TRIP_VERSION):
            return Elicit(text, Confirm)
        try:
            with anyio.fail_after(ASK_SECONDS):
                return await ctx.elicit(text, Confirm)
        except (TimeoutError, ValueError):
            return NotAsked(UNANSWERED)

    # -- the tools -------------------------------------------------------------------------

    async def settings(self, project: str = "") -> str:
        """Show the effective settings of the project, each with its source (default, detected, pyproject, user), the open questions with candidates and evidence, and what is missing."""
        runtime = self.runtime
        return await runtime.dispatch(
            "fachwerk",
            "read",
            project,
            {"topic": "settings"},
            lambda caller: lambda _cancel, _record: self._get(caller),
        )

    async def proposals(self, project: str = "") -> str:
        """List the proposals for this project: pending, approved and rejected."""
        runtime = self.runtime
        return await runtime.dispatch(
            "fachwerk",
            "read",
            project,
            {"topic": "proposals"},
            lambda caller: lambda _cancel, _record: self.service.status_text(
                caller.project.root,
            ),
        )

    async def propose(
        self,
        settings: object,
        reason: str,
        project: str,
        confirmation: object,
    ) -> str:
        """Propose a change of the settings of the project. Nothing is applied: the user confirms it (through a question of the client, or on the command line)."""
        runtime = self.runtime
        arguments = {"settings": settings, "reason": reason}

        def make_work(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                return self._propose(caller, settings, reason, confirmation)

            return work

        return await runtime.dispatch(
            "config",
            "write",
            project,
            arguments,
            make_work,
            proposal=True,
        )

    # -- the work of the tools (blocking: a worker thread) ----------------------------------

    def _get(self, caller: Caller) -> str:
        """Return the settings, the open questions, what is missing and what may be proposed."""
        root = caller.project.root
        report = effective.compute(root, self.runtime.state.dirs)
        lines = [effective.render(caller.project.name, report)]
        missing = self.missing(caller)
        lines.append("Missing or degraded:" if missing else "Nothing missing.")
        lines.extend(f"  - {item}" for item in missing)
        lines.append(
            "Propose with config(settings, reason); keys: "
            + ", ".join(keys.NAMES)
            + ". "
            "The user confirms. Never proposable: the access level, allowed roots, the gate profile and its per-tool switches (only the user sets them).",
        )
        return "\n".join(lines)

    def missing(self, caller: Caller) -> list[str]:
        """Return what cannot work as it should: no project interpreter, a language server that is missing, gate settings that do not exist (any more), proposals that wait."""
        runtime = self.runtime
        dirs = runtime.state.dirs
        out: list[str] = []
        report = effective.compute(caller.project.root, dirs)
        python = report.value_of("python")
        if python is not None and python.source == "default":
            out.append(
                "interpreter: no environment of the project found, the python3 of the search path is used; imports of the project may not resolve (propose python)",
            )
        out.extend(
            f"language server for {role}: {problem}"
            for role in (lsp_config.ROLE_TYPES, lsp_config.ROLE_LINT)
            if (problem := runtime.hub.problem(role, caller.project.root))
        )
        gate = GateSettings.from_table(self.gate_table(caller))
        out.extend(f"gate settings: {problem}" for problem in gate.problems)
        pending = self.service.pending_count(caller.project.root)
        if pending:
            out.append(
                f"{pending} proposal(s) wait for the user (`fachwerk` with the topic `proposals`)"
            )
        return out

    def _propose(
        self,
        caller: Caller,
        settings: object,
        reason: str,
        outcome: object,
    ) -> str:
        """Record the proposal, then act on what the user answered (apply, reject) or leave it pending."""
        root = caller.project.root
        found = self.service.propose(
            root,
            parse_changes(settings),
            reason,
            caller.principal.name,
        )
        if found.problems:
            raise CallFailedError(REFUSED, "Not recorded: " + "; ".join(found.problems))
        proposal = found.proposal
        if proposal is None:
            return f"Nothing recorded: {found.note}."
        # before the 2026 protocol the resolver asks the question itself and hands in the outcome
        if isinstance(outcome, AcceptedElicitation) and isinstance(
            outcome.data, AcceptedElicitation | DeclinedElicitation
        ):
            outcome = outcome.data
        try:
            if isinstance(outcome, AcceptedElicitation):
                if isinstance(outcome.data, Confirm):
                    if outcome.data.apply:
                        done = self.service.approve(proposal.id, USER, ELICITATION)
                        return (
                            f"Proposal {proposal.id}: the user confirmed and it is applied: "
                            + "; ".join(c.line() for c in done)
                        )
                    self.service.reject(proposal.id, USER, ELICITATION)
                    return f"Proposal {proposal.id}: the user declined. Do not propose it again in this session."
                unanswered = (
                    isinstance(outcome.data, NotAsked)
                    and outcome.data.reason == UNANSWERED
                )
                return pending_text(proposal.id, asked=unanswered)
            if isinstance(outcome, DeclinedElicitation):
                self.service.reject(proposal.id, USER, ELICITATION)
                return f"Proposal {proposal.id}: the user declined. Do not propose it again in this session."
        except ConfigError as error:
            raise CallFailedError(REFUSED, str(error)) from error
        return pending_text(proposal.id, asked=True)


def pending_text(ident: str, *, asked: bool) -> str:
    """Return what the model is told about a proposal that is not decided: no question was possible (asked=False), or the user gave no answer."""
    how = (
        "The user did not answer the question."
        if asked
        else "The client cannot ask the user a question."
    )
    return (
        f"Proposal {ident} is recorded and NOT applied. {how} The user decides on the command line: `fachwerk-mcp config approve {ident}` "
        "(or `config reject`). Do not ask again; `fachwerk` with the topic `proposals` shows the state."
    )


def register_config(kit: Toolkit, runtime: CodeRuntime) -> ConfigTools:
    """Register `config`, the proposal of a change of the settings; returns the object that holds the question and answers the topics `settings` and `proposals` of `fachwerk`."""
    tools = ConfigTools(runtime)
    project = inspect.Parameter(
        "project",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        default="",
        annotation=str,
    )
    keyword = inspect.Parameter.KEYWORD_ONLY

    async def propose(**arguments: object) -> str:
        return await tools.propose(
            arguments["settings"],
            str(arguments["reason"]),
            str(arguments.get("project", "")),
            arguments.get("confirmation"),
        )

    settings = inspect.Parameter(
        "settings",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        annotation=Annotated[dict[str, Any] | str, Field(description=CHANGES_HELP)],
    )
    reason = inspect.Parameter(
        "reason",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        annotation=Annotated[
            str,
            Field(description="why, in a sentence: the user reads it in the question"),
        ],
    )
    confirmation = inspect.Parameter(
        "confirmation",
        keyword,
        annotation=Annotated[
            ElicitationResult[Confirm],
            Resolve(tools.ask_confirmation),
        ],
    )
    built: dict[str, Callable[..., Awaitable[str]]] = {
        "config": _signature(
            propose,
            [settings, reason, project, confirmation],
            "config",
            tools.propose.__doc__ or "",
        ),
    }
    for name, level in LEVELS.items():
        kit.add(
            built[name],
            name=name,
            level=level,
            description=inspect.getdoc(tools.propose) or "",
            read_only=level == "read",
        )
        runtime.tools[name] = level
    return tools
