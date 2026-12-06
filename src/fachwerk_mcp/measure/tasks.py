# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The tasks file of `fachwerk-mcp measure`: what the agent is asked, and how the result is checked."""

from __future__ import annotations

import re
import shlex
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path

NAME: Final = re.compile(r"[a-z0-9][a-z0-9_-]*")
#: the tools of the client the agent always has; the tasks file may add more (`allow`), for example the command that runs the tests
OWN_TOOLS: Final = ("Read", "Grep", "Glob", "Edit", "Write")


class MeasureError(Exception):
    """A problem the user can fix: the tasks file, the project, the arguments."""


@dataclass(frozen=True)
class Task:
    """One task: the prompt, an optional command that prepares the project, and the command that decides whether the result is right."""

    name: str
    prompt: str
    setup: tuple[str, ...] = ()
    check: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskFile:
    """The content of a tasks file."""

    tasks: tuple[Task, ...]
    allow: tuple[str, ...] = ()


def _command(value: object, where: str) -> tuple[str, ...]:
    """Return a command from its text (split like a shell does, without running a shell) or its list of words; empty for none."""
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        try:
            words = shlex.split(value)
        except ValueError as error:
            msg = f"{where}: the command cannot be read ({error})."
            raise MeasureError(msg) from None
        return tuple(words)
    if isinstance(value, list) and all(isinstance(word, str) for word in value):
        return tuple(value)
    msg = f"{where}: a command is a text or a list of words."
    raise MeasureError(msg)


def _text(entry: dict[str, object], key: str, where: str) -> str:
    """Return a required text of a table."""
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        msg = f"{where}: `{key}` is missing or empty."
        raise MeasureError(msg)
    return value


def _task(entry: object, number: int) -> Task:
    """Return the task of one `[[task]]` table."""
    where = f"task {number}"
    if not isinstance(entry, dict):
        msg = f"{where}: a task is a table."
        raise MeasureError(msg)
    name = _text(entry, "name", where)
    if not NAME.fullmatch(name):
        msg = f"{where}: the name `{name}` may have lower-case letters, digits, `-` and `_`, and starts with a letter or digit (it is part of a file name)."
        raise MeasureError(msg)
    where = f"task `{name}`"
    return Task(
        name=name,
        prompt=_text(entry, "prompt", where),
        setup=_command(entry.get("setup"), f"{where}, setup"),
        check=_command(entry.get("check"), f"{where}, check"),
    )


def load(path: Path) -> TaskFile:
    """Read a tasks file; `MeasureError` says what is wrong with it."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        msg = f"cannot read {path}: {error.strerror or error}"
        raise MeasureError(msg) from None
    except tomllib.TOMLDecodeError as error:
        msg = f"{path} is not valid TOML: {error}"
        raise MeasureError(msg) from None
    entries = data.get("task")
    if not isinstance(entries, list) or not entries:
        msg = f"{path} has no `[[task]]` table."
        raise MeasureError(msg)
    tasks = tuple(_task(entry, number) for number, entry in enumerate(entries, 1))
    names = [task.name for task in tasks]
    for name in names:
        if names.count(name) > 1:
            msg = f"{path}: the task name `{name}` is used twice."
            raise MeasureError(msg)
    allow = data.get("allow", [])
    if not isinstance(allow, list) or not all(isinstance(item, str) for item in allow):
        msg = f"{path}: `allow` is a list of texts (tools the agent may use, for example `Bash(pytest:*)`)."
        raise MeasureError(msg)
    return TaskFile(tasks, tuple(allow))
