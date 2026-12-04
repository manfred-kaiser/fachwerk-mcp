# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Run one command of the model in the project folder, in the sandbox, and describe how it ended.

There is no path that runs a command without the sandbox: `run_project_command` raises `SandboxUnavailableError` (with the reason) when the
sandbox is not available. The command is split like a shell would (no shell runs), the environment is clean, the virtual environment of the
project interpreter comes first on `PATH`.

The interpreter of the project is made visible here, for every caller (`interpreter.interpreter_grants`: what lies below the hidden home folder
is shown read only). A command whose program cannot be shown in the sandbox is not run, so it can never silently meet another program of the same
name (the `python` of the host instead of the one of the project). When a command fails and the project interpreter cannot be shown, or a git
command fails on the read-only `.git` folder, the answer says so.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.sandbox import access, bwrap, interpreter

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from fachwerk_mcp.sandbox.bwrap import RunLimits, SandboxSpec, SandboxState

COMMAND_SECONDS = 120.0
MAX_COMMAND_OUTPUT = 6000
FAILED_HINT = (
    " The command failed: read the end of the output (error message, summary)."
)
#: the folder `.git` as a whole name in a text (not `.gitignore`, not `x.git`)
GIT_FOLDER_IN_TEXT = re.compile(r"(?<![\w.-])\.git(?![\w.-])")
GIT_READ_ONLY_HINT = (
    "Note: if the error is about writing in the .git folder: it is read only inside the sandbox, so a command cannot plant hooks or change the git "
    "configuration (the git of the user would run them later). Git commands that read (status, log, diff, show) work; one that writes (add, commit, "
    "checkout, config) has to be run by the user. The user can lift this with protect_git = false in the [sandbox] table of the configuration."
)


class CommandError(ValueError):
    """The command cannot be run as given (unreadable, empty, the sandbox cannot be started); the text goes to the model."""


def _split(command: str) -> list[str]:
    text = command.strip()
    try:
        argv = shlex.split(text)
    except ValueError:
        msg = "The command line cannot be read (check the quotation marks)."
        raise CommandError(msg) from None
    if not argv or "\0" in text or "\n" in text:
        msg = "The command is missing or contains invalid characters."
        raise CommandError(msg)
    return argv


def describe(result: bwrap.RunResult, timeout: float) -> str:
    """Return the first line of the answer for a result: how the command ended."""
    if result.cancelled:
        return "Cancelled."
    if result.timed_out:
        return f"Aborted after {timeout:g} s (time limit)."
    if result.output_cap_hit:
        return "Aborted: the command wrote far too much output."
    return f"Finished with code {result.exit_code}."


def _refuse_unseen_program(
    argv: list[str],
    command: str,
    spec: SandboxSpec,
    shown: interpreter.InterpreterAccess,
    path: str | None,
) -> None:
    """Raise `CommandError` when the program of the command is not visible in the sandbox (the command is not run).

    Inside the sandbox a program that cannot be seen is skipped in the search of `PATH`, and the next program of the same name runs instead:
    the `python` of the host for the `python` of the project. That is never done silently. `path` is the `PATH` of the command.
    """
    if shown.problem and interpreter.is_python_name(argv[0]):
        reason = (
            f"{interpreter.not_shown_text(shown.python, shown.problem)} "
            f"The command was not run: {argv[0]} would silently be another Python of the system."
        )
        raise CommandError(reason)
    for item in access.inspect(
        command,
        spec.work_dir,
        spec.paths,
        spec.grants,
        home=spec.home,
        search_path=path,
        protected=spec.protected,
    ):
        if item.role != "program":
            continue
        why = item.refused or "it lies outside the sandbox and was not allowed."
        if shown.python and item.path.parent == Path(shown.python).parent:
            what = interpreter.not_shown_text(shown.python, shown.problem or why)
        else:
            what = f"The program {access.shown_path(item.path, spec.home)} is not visible in the sandbox: {why}"
        msg = f"{what} The command was not run, so that no other program of the same name runs instead."
        raise CommandError(msg)


def _failure_notes(
    result: bwrap.RunResult,
    spec: SandboxSpec,
    shown: interpreter.InterpreterAccess,
) -> str:
    """Return the sentences that follow a failed command: what it asked for outside the sandbox, the interpreter, the read-only `.git` folder."""
    notes = [FAILED_HINT.strip()]
    where = access.outside_hint(
        result.output,
        spec.work_dir,
        spec.paths,
        spec.grants,
        spec.home,
        spec.protected,
    )
    if where:
        notes.append(where)
    if shown.problem:
        notes.append(f"Note: {interpreter.not_shown_text(shown.python, shown.problem)}")
    # the text of the system error depends on the language of the user, so the notice is tied to the name `.git` in the output
    if bwrap.git_folder(spec) is not None and GIT_FOLDER_IN_TEXT.search(result.output):
        notes.append(GIT_READ_ONLY_HINT)
    return " " + " ".join(notes)


def run_project_command(
    state: SandboxState,
    spec: SandboxSpec,
    python: str,
    command: str,
    limits: RunLimits | None = None,
    environ: Mapping[str, str] | None = None,
    pythonpath: Sequence[Path] = (),
) -> str:
    """Run one command without a shell in the project folder (`spec.work_dir`) in the sandbox; return how it ended and its output.

    `CommandError` for a bad command, a program that cannot be started or one the sandbox cannot show, `SandboxUnavailableError` when there is
    no sandbox (the command is not run). `spec.grants` are folders and files the user allowed for this command or session (shown read only, see
    `access.py`); what the interpreter `python` of the project needs is added here (`interpreter.interpreter_grants`).
    `pythonpath` are folders of the project that come first on the import path, before an installed copy of the same package.
    """
    argv = _split(command)
    bwrap.build_command(state, spec, [])  # refuses early, before anything is prepared
    chosen = (
        limits
        if limits is not None
        else bwrap.RunLimits(
            timeout=COMMAND_SECONDS,
            max_output=MAX_COMMAND_OUTPUT,
        )
    )
    shown = interpreter.interpreter_grants(python, spec.home, spec.protected)
    full = with_grants(spec, list(shown.folders))
    environment = interpreter.command_environment(python, environ)
    if pythonpath:
        environment["PYTHONPATH"] = os.pathsep.join(str(item) for item in pythonpath)
    _refuse_unseen_program(argv, command, full, shown, environment.get("PATH"))
    argv = access.expand_tilde(argv, spec.home)
    try:
        result = bwrap.run_sandboxed(state, full, argv, chosen, environment)
    except OSError as exc:
        msg = f"The command cannot be started: {exc.strerror or type(exc).__name__}."
        raise CommandError(msg) from None
    note = describe(result, chosen.timeout)
    hint = _failure_notes(result, full, shown) if result.exit_code else ""
    return f"{note}{hint}\n{result.output}"


def with_grants(spec: SandboxSpec, grants: list[Path]) -> SandboxSpec:
    """Return `spec` with the grants of the question added (for one command)."""
    return replace(spec, grants=tuple(dict.fromkeys([*spec.grants, *grants])))
