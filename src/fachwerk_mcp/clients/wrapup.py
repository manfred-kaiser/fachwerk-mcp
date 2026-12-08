# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The two parts of `fachwerk-mcp init` that are not about a client: naming the Python of the project, and the closing lines that say what is ready and what is still to do.

`init` connects clients (`fachwerk_mcp.clients.install`); this module adds what the user needs to see afterwards: the checks of `doctor` that fail, as a short list with their commands, and the one step that
nothing but the client can do (a restart).
"""

from __future__ import annotations

import os
import subprocess  # nosec B404
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp import doctor
from fachwerk_mcp.clients import editor_python, install
from fachwerk_mcp.code import hatch_envs, ty_guide, ty_setup
from fachwerk_mcp.code.env import (
    named_interpreter,
    project_environment,
    skipped_project_environment,
)
from fachwerk_mcp.projectconfig import store

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from fachwerk_mcp.code.env import PythonEnv
    from fachwerk_mcp.storage.dirs import Dirs

#: the kinds of environment that were named, given or activated, not found by looking in the project
NOT_FOUND_BY_SEARCH: Final = ("setting", "forced", "given", "path", "activated")
#: seconds a program gets to start as a Python
PROBE_SECONDS: Final = 20
#: what to do at a client for it to load the server, per client
RELOAD: Final = {
    "cursor": "Cursor: run `Developer: Reload Window`",
    "vscode": "VS Code: run `Developer: Reload Window`",
    "claude-code": "Claude Code: start it again (in VS Code: reload the window)",
    "codex": "Codex: start it again",
    "opencode": "OpenCode: start it again",
    "zed": "Zed: reload it",
}
#: a hint behind the entry of VS Code: it is not the one of the Claude Code extension
VSCODE_NOTE: Final = (
    "vscode: this entry is for the MCP support of VS Code itself (such as Copilot chat); the Claude Code extension is connected with `fachwerk-mcp init claude-code`."
)


def _why_not_python(given: Path) -> str:
    """Return why a path is no Python environment: it does not exist, it is a folder without a program, or a file that cannot be run."""
    path = given.expanduser().absolute()
    if not path.exists():
        return f"{given} does not exist"
    if path.is_dir():
        return f"{given} is a folder without a Python program in it (looked for bin/python, bin/python3 and Scripts/python.exe)"
    return f"{given} is a file that cannot be run"


def _is_python(interpreter: str) -> bool:
    """Tell whether a program starts as a Python 3 (a file that merely has the right name, a program that ignores its arguments, or one that is broken, is not)."""
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603
            [interpreter, "-c", "import sys; print(sys.version_info[0])"],
            check=False,
            capture_output=True,
            timeout=PROBE_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == b"3"


def remember_python(
    dirs: Dirs, project: Path, given: Path, *, dry_run: bool
) -> tuple[bool, str]:
    """Remember the Python of a project (the program, or the folder of an environment that holds it) in the settings of the user, never in the project; return whether that worked and the line to print."""
    interpreter = named_interpreter(
        os.path.normpath(
            given.expanduser().absolute()
        )  # keeps `..` out, and does not follow the link of a virtual environment's python
    )
    if not interpreter:
        return False, f"error: {_why_not_python(given)}"
    if not _is_python(interpreter):
        return False, f"error: {interpreter} does not start as a Python"
    if dry_run:
        return True, f"would remember {interpreter} as the Python of this project"
    where = dirs.project_config(project)
    try:
        store.SettingsFile(where).apply({("python",): interpreter})
    except store.StoreError as error:
        return False, f"error: {error}"
    return True, f"Python of this project: {interpreter} (remembered in {where})"


def environment_of(dirs: Dirs, project: Path) -> PythonEnv:
    """Return the Python environment the server uses for the project, and how it was found."""
    return project_environment(
        project,
        global_file=dirs.config_file,
        project_file=dirs.project_config(project),
    )


def environment_found(dirs: Dirs, project: Path) -> bool:
    """Tell whether the server finds a Python environment for the project by itself (or by what the user set before)."""
    return environment_of(dirs, project).found


def uses_hatch(dirs: Dirs, project: Path) -> bool:
    """Tell whether the project is managed with hatch (read from its files; hatch is not run)."""
    env = environment_of(dirs, project)
    setup = ty_setup.inspect_ty(project, env, dirs.state / "ty")
    return any(manager.name == "hatch" for manager in ty_guide.facts_of(setup).managers)


def environment_options(
    dirs: Dirs, project: Path, *, allowed: bool = False
) -> list[tuple[str, str]]:
    """Return the environments to choose from, as (interpreter, what it is): the ones hatch has for a hatch project, when `allowed` (hatch is run only with the consent of the user); empty for any other project."""
    if not allowed or not uses_hatch(dirs, project):
        return []
    return [
        (each.python, f"hatch environment {each.name}: {each.summary}")
        for each in hatch_envs.environments(project, allowed=True)
    ]


def _may_run_hatch(
    dirs: Dirs,
    project: Path,
    question: Callable[[str], str],
    show: Callable[[str], None],
    *,
    asked: bool,
) -> bool:
    """Tell whether hatch may be run to list its environments: only for a hatch project where hatch is installed, and only when the user said so (`asked`: with `--hatch`) or agrees to the question; the question says when the configuration of the project makes hatch run code of the project."""
    if not uses_hatch(dirs, project) or not hatch_envs.hatch_program():
        return False
    if asked:
        return True
    reason = hatch_envs.runs_project_code(project)
    show(
        "This is a hatch project. To list its environments, hatch reads the configuration of the project and can run the code of its plugins"
        + (f" ({reason})" if reason else "")
        + "."
    )
    try:
        answer = question("Let hatch list its environments? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _ask_path(ask: Callable[[str], str], say: Callable[[str], None]) -> Path | None:
    """Ask for a path until it names a Python program or an environment folder, or the answer is empty."""
    while True:
        try:
            text = ask("Path (empty: none): ").strip().strip("\"'")
        except EOFError:
            return None
        if not text:
            return None
        path = Path(text)
        if named_interpreter(str(path.expanduser().absolute())):
            return path
        say(_why_not_python(path))


def choose_python(
    dirs: Dirs,
    project: Path,
    ask: Callable[[str], str] | None = None,
    say: Callable[[str], None] | None = None,
    *,
    hatch: bool = False,
) -> Path | None:
    """Let the user choose the Python environment of the project: one of the environments hatch has (for a hatch project, after the user agreed to run hatch, or with `hatch`), a path typed in, or none (then the commands that create one are shown). Return the chosen path, or `None`; `ask` and `say` default to `input` and `print`."""
    question = input if ask is None else ask
    show = print if say is None else say
    options = environment_options(
        dirs,
        project,
        allowed=_may_run_hatch(dirs, project, question, show, asked=hatch),
    )
    show(
        "No Python environment was found for this project. Which one holds the packages your code and tests import?"
    )
    show("(an environment for linters or documentation only is not the one)")
    for number, (python, what) in enumerate(options, 1):
        show(f"  {number}) {python}   # {what}")
    typed = len(options) + 1
    skip = len(options) + 2
    show(f"  {typed}) type the path of a Python program or of an environment folder")
    show(f"  {skip}) none yet: show how to create one")
    while True:
        try:
            answer = question(f"Choose 1-{skip} (empty: {skip}): ").strip()
        except EOFError:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return Path(options[int(answer) - 1][0])
        if answer == str(typed):
            return _ask_path(question, show)
        if answer in (str(skip), ""):
            return None
        show(f"Please answer with a number from 1 to {skip}.")


def _choose_followed(
    followed: str,
    why: str,
    own: str,
    ask: Callable[[str], str] | None,
    say: Callable[[str], None] | None,
) -> Path | None:
    """Say which environment the server follows and why (`followed`, `why`), and let the user fix an environment for the project: the followed one, `own` (the one found in the project, when there is one), a path typed in, or none (keep following). Return the chosen path, or `None` for no change."""
    question = input if ask is None else ask
    show = print if say is None else say
    show(f"The server would use {followed}: {why}.")
    show("That is not decided by the project; it changes with the editor or terminal.")
    options = [(f"remember {followed} for this project", Path(followed))]
    if own and own != followed:
        options.append((f"use the environment of the project: {own}", Path(own)))
    for number, (label, _) in enumerate(options, 1):
        show(f"  {number}) {label}")
    typed = len(options) + 1
    keep = len(options) + 2
    show(f"  {typed}) type the path of another Python program or environment folder")
    show(f"  {keep}) keep following it")
    while True:
        try:
            answer = question(f"Choose 1-{keep} (empty: {keep}): ").strip()
        except EOFError:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return options[int(answer) - 1][1]
        if answer == str(typed):
            return _ask_path(question, show)
        if answer in (str(keep), ""):
            return None
        show(f"Please answer with a number from 1 to {keep}.")


def editor_selection(dirs: Dirs, project: Path) -> editor_python.Selection | None:
    """Return the environment an editor has selected for the project when it is not the one the server finds by itself (see `editor_python.differing`)."""
    return editor_python.differing(project, environment_of(dirs, project))


def editor_note(dirs: Dirs, project: Path) -> tuple[str, tuple[str, ...]]:
    """Return what to tell the user when an editor has selected another environment than the server finds (the text, and the commands that fix one); empty text when there is nothing to tell."""
    chosen = editor_selection(dirs, project)
    if chosen is None:
        return "", ()
    return editor_python.note(chosen, environment_of(dirs, project).python)


def choose_editor(
    dirs: Dirs,
    project: Path,
    ask: Callable[[str], str] | None = None,
    say: Callable[[str], None] | None = None,
) -> Path | None:
    """When an editor has selected another environment than the server finds, say that a client started from the editor will use it, and let the user fix an environment for the project. Return the chosen path, or `None` for no change."""
    chosen = editor_selection(dirs, project)
    if chosen is None:
        return None
    return _choose_followed(
        chosen.python,
        f"{chosen.editor} has selected it for this folder, and Claude Code started from {chosen.editor} passes it on",
        environment_of(dirs, project).python,
        ask,
        say,
    )


def choose_activated(
    dirs: Dirs,
    project: Path,
    ask: Callable[[str], str] | None = None,
    say: Callable[[str], None] | None = None,
) -> Path | None:
    """When the server would follow an activated environment (`VIRTUAL_ENV`, often set by an editor or a terminal without the user thinking of the server), say so and let the user fix an environment for the project. Return the chosen path, or `None` for no change; nothing is asked when a setting exists or the environment is not an activated one."""
    env = environment_of(dirs, project)
    if env.kind != "activated" or env.inside(project):
        return None
    return _choose_followed(
        env.python,
        "the environment activated where it starts (VIRTUAL_ENV)",
        skipped_project_environment(project, env),
        ask,
        say,
    )


def todo_and_notes(
    dirs: Dirs,
    project: Path,
    *,
    check: bool = True,
    started: Sequence[str] = (),
    hatch: bool = False,
) -> tuple[list[doctor.Check], list[doctor.Check]]:
    """Return the checks of `doctor` that still fail or warn, and its notes (what does not stop the server but the user should know: an environment an editor activates instead of this one, packages that only tests need), from one run of the checks; for the clients in `started` the server is also started the way their entry says, and only a failure of that is returned."""
    if not check:
        return [], []
    checks = doctor.project_checks(
        project, dirs, start=False, clients=False, hatch=hatch
    )
    todo = [entry for entry in checks if entry.status in (doctor.FAIL, doctor.WARN)]
    if started:
        explained = any(entry.status == doctor.FAIL for entry in todo)
        todo.extend(
            entry
            for entry in doctor.entry_start_checks(
                project, started, explained=explained
            )
            if entry.status in (doctor.FAIL, doctor.WARN)
        )
    return todo, [
        entry
        for entry in checks
        if entry.status == doctor.NOTE and entry.text != doctor.START_SKIPPED
    ]


def todo_entries(
    dirs: Dirs, project: Path, *, check: bool = True
) -> list[doctor.Check]:
    """Return the checks of `doctor` that still fail or warn for the project (without the clients and without starting the server)."""
    return todo_and_notes(dirs, project, check=check)[0]


def all_connected(outcomes: list[install.Outcome]) -> bool:
    """Tell whether at least one client was given and every one of them is connected (written now, or there before)."""
    return bool(outcomes) and all(
        item.status in (install.STATUS_DONE, install.STATUS_PRESENT)
        for item in outcomes
    )


def reload_steps(outcomes: list[install.Outcome]) -> list[str]:
    """Return what the user does at each connected client so that it loads the server."""
    return [
        RELOAD[item.client]
        for item in outcomes
        if item.status in (install.STATUS_DONE, install.STATUS_PRESENT)
    ]


def closing_lines(
    dirs: Dirs,
    project: Path,
    outcomes: list[install.Outcome],
    *,
    check: bool = True,
    hatch: bool = False,
) -> list[str]:
    """Return the last lines of `init`: the checks of `doctor` that still fail or warn with their steps, the notes that do not stop the server, what the user does for a client that needs a step of their own, and how each client loads the server (`hatch`: the user let hatch run, so the checks may run it too)."""
    connected = [
        item.client
        for item in outcomes
        if item.status in (install.STATUS_DONE, install.STATUS_PRESENT)
    ]
    entries, notes = todo_and_notes(
        dirs, project, check=check, started=connected, hatch=hatch
    )
    lines = [""]
    if entries:
        lines.append("Still to do:")
        for number, entry in enumerate(entries, 1):
            head, *detail = entry.text.splitlines() or [""]
            lines.append(f"  {number}. {head}")
            lines.extend(f"       {line}" for line in detail)
            lines.extend(f"       {step}" for step in entry.fix)
        lines.append(doctor.runnable("Then run `fachwerk-mcp doctor` to check again."))
    if notes:
        lines.append("Good to know:")
        for entry in notes:
            head, *detail = entry.text.splitlines() or [""]
            lines.append(f"  - {head}")
            lines.extend(f"      {line}" for line in detail)
            lines.extend(f"      {step}" for step in entry.fix)
    manual = [
        item.client
        for item in outcomes
        if item.status in (install.STATUS_MANUAL, install.STATUS_FAILED)
    ]
    differs = [
        item.client for item in outcomes if item.status == install.STATUS_DIFFERS
    ]
    if manual:
        lines.append(
            f"Do the step named above for {', '.join(manual)}: it is not connected yet."
        )
    lines.extend(
        doctor.runnable(
            f"{client}: a table exists that differs from the one init writes; edit it by hand (`fachwerk-mcp print-config {client}` prints it)."
            if client == "codex"
            else f"{client}: an entry exists that differs from the one init writes; replace it with `fachwerk-mcp init {client} --force`."
        )
        for client in differs
    )
    if "vscode" in connected:
        lines.append(VSCODE_NOTE)
    if connected:
        ready = "Ready. " if check and not (entries or manual or differs) else ""
        how = "; ".join(reload_steps(outcomes))
        lines.append(f"{ready}So that the client loads the server: {how}.")
    if not check:
        lines.append(
            doctor.runnable(
                "The project was not checked (--no-check): run `fachwerk-mcp doctor`."
            )
        )
    return lines
