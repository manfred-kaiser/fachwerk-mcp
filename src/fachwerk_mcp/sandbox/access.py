# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Which paths of a command lie outside the sandbox: the program (`argv[0]`) and every argument that is an absolute or a `~/` path.

The sandbox shows the project folder, the system folders (read only, as the standard binding has them), and what `[sandbox]` adds (`config.py`).
The home folder, `/tmp` and `/run` are empty. Before a command runs, `inspect` looks at what it names; something outside is asked about
(`OutsideGate`), never shown silently:

- "no": the command does not run.
- "once": the path is shown read only for this command.
- "session": read only for every later command of this session.
- "always": the caller writes it to `[sandbox]` (`paths_ro`, or `programs` for a program) after the confirmation of the user.

A secret place, the home folder itself and `/` are refused without a question. Write access is never given by the question (`paths_rw` stands in the
configuration only). What cannot be seen in advance (a script that opens another path itself) fails inside the sandbox; `outside_hint` then names
the path in the error text. Standard library only.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.sandbox import config, interpreter

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from fachwerk_mcp.sandbox.bwrap import SandboxSpec

MAX_CANDIDATES = 40
MAX_HINTS = 3
PATH_IN_TEXT = re.compile(r"(?:~|/)[\w@%+=:,.~/-]{2,300}")
#: the answers of a question: (code, label, kind of the answer for a client)
OPTIONS = (
    ("no", "No", "reject_once"),
    ("once", "Allow once (this command only)", "allow_once"),
    ("session", "Allow for this session", "allow_always"),
    ("always", "Always allow (store in the configuration)", "allow_setting"),
)


@dataclass(frozen=True)
class Outside:
    """One path of a command that the sandbox does not show."""

    path: Path
    role: str  # "program" or "path"
    shown: str  # the path as written by the model
    refused: str = (
        ""  # why it can never be shown (a secret place, the home folder); then there is no question
    )
    folders: tuple[
        Path,
        ...,
    ] = ()  # what to mount read only so that the path is visible (the environment of a program)


@dataclass
class Grants:
    """What the user allowed for this session (`session`) and for the running command (`once`): folders and files shown read only."""

    session: list[Path] = field(default_factory=list)
    once: list[Path] = field(default_factory=list)

    def paths(self) -> list[Path]:
        """Return everything granted now."""
        return list(dict.fromkeys([*self.session, *self.once]))


def expand_tilde(argv: Sequence[str], home: Path | None = None) -> list[str]:
    """Return `argv` with a whole arg `~/x` (or `--opt=~/x`) replaced by the home path.

    No shell stands between the model and the program, so `~` would stay a letter.
    """
    base = str(config.home_folder(home))
    out: list[str] = []
    for arg in argv:
        if arg == "~":
            out.append(base)
        elif arg.startswith("~/"):
            out.append(base + arg[1:])
        elif arg.startswith("-") and "=~/" in arg:
            head, _, tail = arg.partition("=")
            out.append(f"{head}={base}{tail[1:]}")
        else:
            out.append(arg)
    return out


def _candidates(argv: Sequence[str]) -> list[str]:
    """Return the tokens of the arguments that look like a path."""
    found: list[str] = []
    for token in argv[1:]:
        for text in (token, token.partition("=")[2] if "=" in token else ""):
            if text == "~" or text.startswith(("/", "~/")):
                found.append(text)
                break
    return found[:MAX_CANDIDATES]


def visible_folders(
    workdir: Path,
    resolved: config.Resolved,
    grants: Sequence[Path] = (),
) -> list[Path]:
    """Return the folders and files the sandbox shows in the hidden places: the project folder, the extras of `[sandbox]`, the grants."""
    return [
        workdir.resolve(),
        *resolved.ro,
        *resolved.rw,
        *resolved.program_folders,
        *resolved.programs,
        *grants,
    ]


def covered(real: Path, visible: Sequence[Path], home: Path | None = None) -> bool:
    """Tell whether the sandbox shows this real path (not in a hidden place, or inside something shown)."""
    if not config.masked(real, home):
        return True
    return any(real == item or item in real.parents for item in visible)


def _program_path(name: str, search: str | None) -> Path | None:
    if not name:
        return None
    if "/" in name or name == "~" or name.startswith("~"):
        return Path(name) if name.startswith("/") else None
    found = shutil.which(name, path=search)
    return Path(found) if found else None


def inspect(
    command: str,
    workdir: Path,
    paths: config.SandboxPaths,
    grants: Sequence[Path] = (),
    *,
    home: Path | None = None,
    search_path: str | None = None,
    protected: Sequence[Path] = (),
) -> list[Outside]:
    """Return what a command names outside the sandbox (program first), without duplicates; an unreadable command line names nothing."""
    try:
        argv = shlex.split(command.strip())
    except ValueError:
        return []
    if not argv:
        return []
    argv = expand_tilde(argv, home)
    resolved = config.resolve(paths, home, protected)
    visible = visible_folders(workdir, resolved, grants)
    base = config.home_folder(home)
    result: list[Outside] = []
    seen: set[Path] = set()

    program = _program_path(argv[0], search_path)
    if program is not None and os.path.lexists(program):
        real = Path(os.path.realpath(program))
        if not covered(program, visible, home) or not covered(real, visible, home):
            refused = config.forbidden_reason(
                real,
                home,
                protected,
            ) or config.forbidden_reason(program, home, protected)
            folders: list[Path] = []
            if not refused:
                _, folders, refused = config.program_folders(
                    str(program),
                    home,
                    protected,
                )
            result.append(Outside(program, "program", argv[0], refused, tuple(folders)))
            seen.add(program)
    for token in _candidates(argv):
        lexical = Path(token)
        if lexical in seen or not os.path.lexists(lexical):
            continue
        real = Path(os.path.realpath(lexical))
        if covered(lexical, visible, home) and covered(real, visible, home):
            continue
        seen.add(lexical)
        refused = config.forbidden_reason(
            real,
            home,
            protected,
        ) or config.forbidden_reason(Path(os.path.normpath(lexical)), home, protected)
        if not refused and real == base:
            refused = config.forbidden_reason(real, home, protected)
        result.append(
            Outside(
                Path(os.path.normpath(lexical)),
                "path",
                token,
                refused,
                (real,) if not refused else (),
            ),
        )
    return result


def shown_path(path: Path, home: Path | None = None) -> str:
    """Return the path for the question and the configuration: `~/...` below the home folder."""
    base = config.home_folder(home)
    try:
        return "~/" + path.relative_to(base).as_posix()
    except ValueError:
        return str(path)


def refusal_text(outside: Outside, home: Path | None = None) -> str:
    """Return the text for the model when something can never be shown."""
    return f"Access to {shown_path(outside.path, home)} is not possible: {outside.refused} The command was not run."


def question_text(
    outside: Outside,
    command: str,
    home: Path | None = None,
) -> tuple[str, str]:
    """Return the title and the effect text of the question about an access outside the sandbox."""
    place = shown_path(outside.path, home)
    if outside.role == "program":
        folders = ", ".join(shown_path(f, home) for f in outside.folders) or place
        what = f"The program {place} lies outside the sandbox. If allowed, it is shown read only together with its environment (folder {folders}) and can then run."
    else:
        what = f"The path {place} lies outside the sandbox. If allowed, it is shown read only; nothing is ever written there."
    return (
        f"Access outside the sandbox: {place}",
        f"{what} Command: {command}"[:300],
    )


class OutsideGate:  # pylint: disable=too-few-public-methods
    """The check before a command: what lies outside, the question to the user and the answer.

    `ask(outside, command)` returns `no`, `once`, `session` or `always` (or None: nobody to ask, which is `no`). The gate keeps the grants
    of the session (`grants`) and hands the answer "always" to `remember` (which stores it and returns a problem text or an empty string).
    `paths` returns the stored `[sandbox]` lists at each call, so a change of the configuration is seen at once.

    `python` is the interpreter of the project: programs are looked up on the `PATH` of the command (`interpreter.command_environment`, the folder
    of its virtual environment first), not on the `PATH` of the server, and what the sandbox shows for the interpreter
    (`interpreter.interpreter_grants`) is not asked about.
    """

    def __init__(
        self,
        spec: SandboxSpec,
        ask: Callable[[Outside, str], str | None] | None,
        paths: Callable[[], config.SandboxPaths] = config.SandboxPaths,
        grants: Grants | None = None,
        *,
        python: str = "",
        environ: Mapping[str, str] | None = None,
        remember: Callable[[Outside], str] | None = None,
    ) -> None:
        """Take the sandbox (its project folder, home and protected places), the question (None: nothing outside is ever shown), the source of the lists, the grants, the interpreter of the project with the environment of the server (its `PATH` is where programs are looked up), and the writer of "always"."""
        self.workdir = spec.work_dir
        self.home = spec.home
        self.protected = spec.protected
        self.ask = ask
        self.paths = paths
        self.grants = grants if grants is not None else Grants()
        self.remember = remember
        self.interpreter = interpreter.interpreter_grants(
            python,
            spec.home,
            spec.protected,
        )
        self.search_path = interpreter.command_environment(python, environ).get("PATH")

    def check(self, command: str) -> tuple[str, list[Path]]:
        """Return `("", paths_for_this_command)` when the command may run, or `(text_for_the_model, [])` when not. Asks once per path outside."""
        outside = inspect(
            command,
            self.workdir,
            self.paths(),
            [*self.grants.paths(), *self.interpreter.folders],
            home=self.home,
            search_path=self.search_path,
            protected=self.protected,
        )
        once: list[Path] = []
        for item in outside:
            if item.refused:
                return refusal_text(item, self.home), []
            answer = self.ask(item, command) if self.ask else None
            if answer not in ("once", "session", "always"):
                where = shown_path(item.path, self.home)
                return (
                    f"The user did not allow access to {where} outside the sandbox. The command was not run; the user can share the path in the configuration.",
                    [],
                )
            folders = list(item.folders)
            if answer == "session":
                self.grants.session.extend(folders)
            else:
                once.extend(
                    folders,
                )  # "always" also holds for this command: the setting is stored, a toolset that is running was built before
            if answer == "always" and self.remember is not None:
                problem = self.remember(item)
                if problem:
                    return (
                        f"The entry in the configuration is not possible: {problem} The command was not run.",
                        [],
                    )
        return "", list(dict.fromkeys([*self.grants.session, *once]))


def outside_hint(
    output: str,
    workdir: Path,
    paths: config.SandboxPaths,
    grants: Sequence[Path] = (),
    home: Path | None = None,
    protected: Sequence[Path] = (),
) -> str:
    """Return a note for the model when the output of a failed command names a path that exists outside the sandbox, else an empty string.

    That is a script that opened the path itself.
    """
    resolved = config.resolve(paths, home, protected)
    visible = visible_folders(workdir, resolved, grants)
    names: list[str] = []
    for match in PATH_IN_TEXT.finditer(output[:20000]):
        text = match.group(0).rstrip(".,:;)'\"")
        lexical = config.expand(text, home)
        if not lexical.is_absolute() or not os.path.lexists(lexical):
            continue
        real = Path(os.path.realpath(lexical))
        if covered(lexical, visible, home) and covered(real, visible, home):
            continue
        shown = shown_path(lexical, home)
        if config.forbidden_reason(real, home, protected) or shown in names:
            continue
        names.append(shown)
        if len(names) >= MAX_HINTS:
            break
    if not names:
        return ""
    return (
        "Note: "
        + ", ".join(names)
        + " lies outside the sandbox and is not visible to the command. "
        "The user can share the path in the configuration; do not look for other ways around it."
    )
