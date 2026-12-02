# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The question about a path outside the sandbox, asked through the client before `run_command` runs.

A command may name a program or a file that lies outside the project folder. The sandbox does not show such a place unless the user allows it, so the user is
asked once per command (no, once, for this conversation). The question is a **resolver** of the tool (`Resolve`): the SDK asks it with the means of the negotiated
protocol (one round trip of its own with the 2026 protocol, a request in the middle of the call before), the tool body only receives the answer. A client that
cannot answer a form gets no question: the command is then refused with the usual text. A place that can never be shown (secrets, the home folder) is refused
without a question. `run_tests` runs the test command of the project and never asks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Literal

import anyio.to_thread
from mcp.server.elicitation import AcceptedElicitation

# needed at run time: the SDK reads the annotation of the resolver
from mcp.server.mcpserver import Context  # noqa: TC002
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit
from pydantic import BaseModel, Field

from fachwerk_mcp.code.toolbox.constants import WRITE_BY_SCRIPT
from fachwerk_mcp.sandbox import access as sandbox_access
from fachwerk_mcp.sandbox import bwrap
from fachwerk_mcp.toolsets.code.runtime import CallFailedError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime

NO: Final = "no"


class Answer(BaseModel):
    """The form shown to the user."""

    choice: Literal["no", "once", "session"] = Field(
        description="no: do not run it; once: show the place read only for this command; session: show it read only until the server stops",
    )


def _items(
    runtime: CodeRuntime, caller: Caller, command: str
) -> tuple[list[sandbox_access.Outside], Path | None]:
    """Return the places the command names outside the sandbox that the user could allow, and the home folder to hide (blocking; no places when the command is refused anyway)."""
    box = runtime.box(caller)
    setup = box.sandbox
    if setup is None or WRITE_BY_SCRIPT.search(command):
        return [], None
    paths = setup.paths()
    if not setup.state(paths).available:
        return [], None
    spec = bwrap.SandboxSpec(
        work_dir=box.root,
        paths=paths,
        home=setup.home,
        protected=setup.protected,
        protect_git=paths.protect_git,
    )
    found: list[sandbox_access.Outside] = []

    def collect(item: sandbox_access.Outside, _command: str) -> str:
        found.append(item)
        return "once"

    gate = sandbox_access.OutsideGate(
        spec,
        collect,
        setup.paths,
        setup.grants,
        python=box.python,
        environ=setup.environ,
    )
    refusal, _granted = gate.check(command)
    return ([] if refusal else found), setup.home


def question(
    items: list[sandbox_access.Outside], command: str, home: Path | None
) -> str:
    """Return the text of the question: what the command names and what the answer means."""
    effects = [sandbox_access.question_text(item, command, home)[1] for item in items]
    return f"The command `{command}` names places outside the sandbox.\n" + "\n".join(
        effects
    )


def make_resolver(
    runtime: CodeRuntime,
) -> Callable[..., Awaitable[Elicit[Answer] | Answer]]:
    """Return the resolver that asks the user about the places a `run_command` names outside the sandbox (when there are any and the client can answer)."""

    async def resolve_outside(
        command: str, project: str, ctx: Context
    ) -> Elicit[Answer] | Answer:
        capabilities = ctx.client_capabilities
        elicitation = capabilities.elicitation if capabilities is not None else None
        if elicitation is None or (
            elicitation.form is None and elicitation.url is not None
        ):
            return Answer(choice=NO)
        try:
            caller = runtime.caller(project)
            caller.permit("run_command", "run")
        except (
            ToolError,
            CallFailedError,
        ):  # the call itself reports why it is refused
            return Answer(choice=NO)
        async with caller.project.lock:
            items, home = await anyio.to_thread.run_sync(
                _items, runtime, caller, command
            )
        if not items:
            return Answer(choice=NO)
        return Elicit(question(items, command, home), Answer)

    return resolve_outside


def answer_of(outcome: object) -> str:
    """Return what the user answered: no, once or session (anything but an accepted form is no)."""
    if isinstance(outcome, AcceptedElicitation):
        return str(outcome.data.choice)
    return NO


def asker(choice: str) -> Callable[[sandbox_access.Outside, str], str | None]:
    """Return the function the sandbox calls for each place outside: it hands back the answer the user gave."""

    def ask(_item: sandbox_access.Outside, _command: str) -> str | None:
        return choice

    return ask
