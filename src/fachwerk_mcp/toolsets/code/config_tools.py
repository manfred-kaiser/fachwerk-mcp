# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The configuration tools `config_get`, `config_propose` and `config_status`, and the first-use question.

The model reads what the server found (`config_get`: each setting with its source, the open questions with candidates and evidence, what is missing), proposes a change
(`config_propose`) and reads the state of its proposals (`config_status`). **The user confirms, never the model**: there is no tool that approves.

- With a client that can show a form, the question is asked by a **resolver** of the tool (`Resolve`): the SDK puts it to the user with the means of the negotiated protocol
  (one round trip of its own with the 2026 protocol, a request in the middle of the call before), the tool body only receives the answer. This is how `outside.py` asks about
  a place outside the sandbox. Accepted: the change is applied at once. Declined: the proposal is rejected and the model is not asked again in this session.
- A client that cannot show a form gets no question: the proposal stays pending and the user decides with `fachwerk-mcp config approve <id>` on the command line.

The first-use question (`ask_first_use`) goes the same way: a resolver on the first tools a conversation calls, once per project.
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
from pydantic import BaseModel, Field

from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.projectconfig import effective, first_use, keys, store
from fachwerk_mcp.projectconfig.first_use import NotAsked, ProfileAnswer
from fachwerk_mcp.projectconfig.service import (
    ELICITATION,
    ConfigError,
    ConfigService,
)
from fachwerk_mcp.sandbox import bwrap
from fachwerk_mcp.sandbox import config as sandbox_config
from fachwerk_mcp.toolsets.code.runtime import REFUSED, CallFailedError

if TYPE_CHECKING:
    import threading
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from fachwerk_mcp.toolsets.base import Toolkit
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime, Work

USER: Final = "user (through the client)"
#: the tools and the level each needs (a proposal is not a change of code: the notes' right is enough, see `Caller.permit`)
LEVELS: Final = {
    "config_get": "read",
    "config_propose": "write",
    "config_status": "read",
}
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
            "changes must be an object of settings, for example "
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
    """The configuration tools and the two questions to the user (a proposal, the first use)."""

    def __init__(self, runtime: CodeRuntime) -> None:
        """Bind the runtime; the proposals and the audit log live in the state folder of the server."""
        self.runtime = runtime
        self.service = ConfigService(runtime.state.dirs)
        #: projects whose first-use question was declined or cancelled in this session (not asked again)
        self.declined: set[Path] = set()

    def gate_table(self, caller: Caller) -> dict[str, Any]:
        """Return the `code_gate` table in force for the caller's project (global table of the user, the project's own keys on top)."""
        return store.gate_table(self.runtime.state.dirs, caller.settings.code_gate)

    # -- the resolvers: the question to the user -------------------------------------------

    async def ask_confirmation(
        self,
        project: str,
        changes: object,
        reason: str,
        ctx: Context,
    ) -> Elicit[Confirm] | NotAsked:
        """Ask the user to confirm a valid, new proposal (the resolver of `config_propose`), when the client can show a form."""
        if not can_ask(ctx):
            return NotAsked("the client cannot ask")
        try:
            caller = self.runtime.caller(project)
            caller.permit("config_propose", "write", memory=True)
            checked = self.service.check(caller.project.root, parse_changes(changes))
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
        return Elicit(text, Confirm)

    async def ask_first_use(
        self,
        project: str,
        ctx: Context,
    ) -> Elicit[ProfileAnswer] | NotAsked:
        """Ask the user how the write gate should check this project (the resolver of the first-use question); once per project, only when the client can show a form."""
        if not can_ask(ctx):
            return NotAsked("the client cannot ask")
        try:
            caller = self.runtime.caller(project)
        except ToolError:  # the call itself reports the unknown project
            return NotAsked("no project")
        root = caller.project.root
        if (
            GateSettings.from_table(self.gate_table(caller)).chosen
            or root in self.declined
        ):
            return NotAsked("answered")
        facts = await anyio.to_thread.run_sync(
            first_use.gather_facts,
            root,
            self.gate_table(caller),
        )
        return Elicit(first_use.question_text(root.name, facts), ProfileAnswer)

    async def settle_first_use(self, project: str, outcome: object) -> str:
        """Store the answer to the first-use question (or remember that it was declined); returns a sentence for the answer of the tool, empty when nothing was asked."""
        if getattr(outcome, "action", None) is None:
            return ""
        try:
            root = self.runtime.caller(project).project.root
        except ToolError:
            return ""
        data = getattr(outcome, "data", None)
        if isinstance(data, ProfileAnswer):
            await anyio.to_thread.run_sync(
                lambda: first_use.choose(
                    self.service,
                    root,
                    data.choice,
                    via=ELICITATION,
                ),
            )
            return f"The user chose the gate profile {data.choice} for this project."
        if isinstance(data, NotAsked):
            return ""
        self.declined.add(root)
        return "The user did not answer the question about the gate profile; the default (recommended) applies and the question is not asked again in this session."

    # -- the tools -------------------------------------------------------------------------

    async def config_get(self, project: str = "") -> str:
        """Show the effective settings of the project, each with its source (default, detected, pyproject, user), the open questions with candidates and evidence, and what is missing."""
        runtime = self.runtime
        return await runtime.dispatch(
            "config_get",
            "read",
            project,
            {},
            lambda caller: lambda _cancel, _record: self._get(caller),
        )

    async def config_status(self, project: str = "") -> str:
        """List the proposals for this project: pending, approved and rejected."""
        runtime = self.runtime
        return await runtime.dispatch(
            "config_status",
            "read",
            project,
            {},
            lambda caller: lambda _cancel, _record: self.service.status_text(
                caller.project.root,
            ),
        )

    async def config_propose(
        self,
        changes: object,
        reason: str,
        project: str,
        confirmation: object,
    ) -> str:
        """Propose a change of the settings of the project. Nothing is applied: the user confirms it (through a question of the client, or on the command line)."""
        runtime = self.runtime
        arguments = {"changes": changes, "reason": reason}

        def make_work(caller: Caller) -> Callable[[threading.Event, Work], str]:
            def work(_cancel: threading.Event, _record: Work) -> str:
                return self._propose(caller, changes, reason, confirmation)

            return work

        return await runtime.dispatch(
            "config_propose",
            "write",
            project,
            arguments,
            make_work,
            memory=True,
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
            "Propose with config_propose(changes, reason); keys: "
            + ", ".join(keys.NAMES)
            + ". "
            "The user confirms. Never proposable: the access level, allowed roots, the sandbox, commands outside it, the gate profile and its per-tool switches (only the user sets them).",
        )
        return "\n".join(lines)

    def missing(self, caller: Caller) -> list[str]:
        """Return what cannot work as it should: no sandbox, no project interpreter, a language server that is missing, a gate profile nobody confirmed, proposals that wait."""
        runtime = self.runtime
        dirs = runtime.state.dirs
        out: list[str] = []
        paths, _problems = sandbox_config.load(dirs.config_file)
        state = bwrap.probe(enabled=paths.enabled)
        if not state.available:
            out.append(
                f"sandbox: {state.reason or bwrap.NOT_USABLE}; run_tests and run_command refuse to run",
            )
        report = effective.compute(caller.project.root, dirs)
        python = report.value_of("python")
        if python is not None and python.source == "default":
            out.append(
                "interpreter: no environment of the project found, the python3 of the search path is used; imports of the project may not resolve (propose python)",
            )
        out.extend(
            f"language server for {role}: {problem}"
            for role in (lsp_config.ROLE_TYPES, lsp_config.ROLE_LINT)
            if (problem := runtime.hub.problem(role))
        )
        if not GateSettings.from_table(self.gate_table(caller)).chosen:
            out.append(
                "gate profile: the default (recommended) applies; the user has not confirmed it (fachwerk-mcp gate set ...)",
            )
        pending = self.service.pending_count(caller.project.root)
        if pending:
            out.append(f"{pending} proposal(s) wait for the user (config_status)")
        return out

    def _propose(
        self,
        caller: Caller,
        changes: object,
        reason: str,
        outcome: object,
    ) -> str:
        """Record the proposal, then act on what the user answered (apply, reject) or leave it pending."""
        root = caller.project.root
        found = self.service.propose(
            root,
            parse_changes(changes),
            reason,
            caller.principal.name,
        )
        if found.problems:
            raise CallFailedError(REFUSED, "Not recorded: " + "; ".join(found.problems))
        proposal = found.proposal
        if proposal is None:
            return f"Nothing recorded: {found.note}."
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
                return pending_text(proposal.id, asked=False)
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
        "(or `config reject`). Do not ask again; config_status shows the state."
    )


def register_config(kit: Toolkit, runtime: CodeRuntime) -> ConfigTools:
    """Register `config_get`, `config_propose` and `config_status`; returns the object that holds the questions (the registration of the toolbox uses it for the first use)."""
    tools = ConfigTools(runtime)
    project = inspect.Parameter(
        "project",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        default="",
        annotation=str,
    )
    keyword = inspect.Parameter.KEYWORD_ONLY
    first_use_parameter = inspect.Parameter(
        "first_use",
        keyword,
        annotation=Annotated[
            ElicitationResult[ProfileAnswer],
            Resolve(tools.ask_first_use),
        ],
    )

    async def get(**arguments: object) -> str:
        project_name = str(arguments.get("project", ""))
        note = await tools.settle_first_use(project_name, arguments.get("first_use"))
        text = await tools.config_get(project_name)
        return f"{note}\n{text}" if note else text

    async def status(project: str = "") -> str:
        return await tools.config_status(project)

    async def propose(**arguments: object) -> str:
        return await tools.config_propose(
            arguments["changes"],
            str(arguments["reason"]),
            str(arguments.get("project", "")),
            arguments.get("confirmation"),
        )

    changes = inspect.Parameter(
        "changes",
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
        "config_get": _signature(
            get,
            [project, first_use_parameter],
            "config_get",
            tools.config_get.__doc__ or "",
        ),
        "config_propose": _signature(
            propose,
            [changes, reason, project, confirmation],
            "config_propose",
            tools.config_propose.__doc__ or "",
        ),
        "config_status": _signature(
            status,
            [project],
            "config_status",
            tools.config_status.__doc__ or "",
        ),
    }
    for name, level in LEVELS.items():
        kit.add(
            built[name],
            name=name,
            level=level,
            description=inspect.getdoc(getattr(tools, name)) or "",
            read_only=level == "read",
        )
        runtime.tools[name] = level
    return tools
