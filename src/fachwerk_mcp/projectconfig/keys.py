# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The keys a proposal may name, what each may be set to, and the keys that only the user sets.

A proposal of the model can change a setting only when the server can act on it and check its value: the interpreter, the source folders, the test runner and the test
command, the folders and file patterns left out of the index, the file patterns kept from the model, the language server (on or off) and the mode of the write gate.

Two kinds of keys can never be proposed, not even for the user to confirm:

- keys that **widen** what the model may do: the access level, allowed roots, commands outside the sandbox, the switches of the sandbox (`protect_git`, shared places);
- keys that **weaken the checks**: the profile of the write gate and its per-tool switches (`code_gate.profile`, `code_gate.chain`, `code_gate.tools`, `code_gate.missing_tool`, ...).
  Their single list is `fachwerk_mcp.code.project_settings.USER_ONLY_GATE_KEYS`; this module adds `code_gate.tools` and `code_gate.steps`, which start commands or skip steps.

The user sets them on the command line (`fachwerk-mcp gate set ...`) or in the answer to the first-use question.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.code.project_settings import GATE_MODES, MAX_LIST, USER_ONLY_GATE_KEYS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

Value = str | bool | list[str]

TEST_RUNNERS: Final = ("pytest", "unittest", "django")
#: what a test command may contain: a program and plain options (no shell syntax, no quotes)
TEST_COMMAND: Final = re.compile(r"[\w][\w./:=,@+\- ]*")
MAX_TEST_COMMAND: Final = 200
MAX_PATTERN: Final = 200
MAX_SOURCE_ROOTS: Final = 20

#: keys that widen what the model may do, each with the way the user sets it
WIDENING: Final = {
    "level": "the access level is set with --level or in a token",
    "access_level": "the access level is set with --level or in a token",
    "roots": "the allowed project roots are set in the configuration file or with --root",
    "allowed_roots": "the allowed project roots are set in the configuration file or with --root",
    "read_only": "whether a project is read only is set in the user configuration",
    "exclude_tools": "the tools that are offered are set in the user configuration",
    "profile": "the tool profile is set in the user configuration or in the token",
    "sandbox": "the sandbox is set in the [sandbox] table of the configuration file",
    "protect_git": "the sandbox is set in the [sandbox] table of the configuration file",
    "paths_ro": "places shown to the sandbox are set in the [sandbox] table of the configuration file",
    "paths_rw": "places shown to the sandbox are set in the [sandbox] table of the configuration file",
    "programs": "programs shown to the sandbox are set in the [sandbox] table of the configuration file",
    "commands": "commands outside the sandbox are never possible; the user answers the question of the tool",
}
#: keys of `[code_gate]` that only the user sets (the keys of `USER_ONLY_GATE_KEYS` and two more that start commands or skip steps)
USER_ONLY_GATE: Final = frozenset({*USER_ONLY_GATE_KEYS, "tools", "steps"})
GATE_PREFIX: Final = "code_gate."


class InvalidValueError(ValueError):
    """A value of a proposal is not acceptable (the text says why)."""


def _text_of(value: object) -> str:
    """Return the value when it is a string, else fail."""
    if not isinstance(value, str):
        msg = "a string is expected"
        raise InvalidValueError(msg)
    return value


def _python(value: object, _root: Path) -> str:
    """Return the interpreter path: absolute, an existing executable file."""
    path = Path(_text_of(value).strip()).expanduser()
    if not path.is_absolute():
        msg = "an absolute path is expected"
        raise InvalidValueError(msg)
    if not path.is_file() or not os.access(path, os.X_OK):
        msg = f"{path} is not an executable file"
        raise InvalidValueError(msg)
    return str(path)


def _patterns(value: object, _root: Path) -> list[str]:
    """Return a list of relative paths or file name patterns (`dir/` for a folder)."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        msg = "a list of strings is expected"
        raise InvalidValueError(msg)
    if len(value) > MAX_LIST:
        msg = f"at most {MAX_LIST} entries"
        raise InvalidValueError(msg)
    for item in value:
        if (
            not item.strip()
            or len(item) > MAX_PATTERN
            or any(c in item for c in "\0\n\r")
        ):
            msg = f"{item[:40]!r} is not a usable pattern"
            raise InvalidValueError(msg)
        if item.startswith(("/", "~")) or ".." in PurePosixPath(item).parts:
            msg = f"{item!r}: patterns are relative to the project and never leave it"
            raise InvalidValueError(msg)
    return [item.strip() for item in value]


def _source_roots(value: object, root: Path) -> list[str]:
    """Return folders below the project that exist (relative, `/` as separator)."""
    folders = _patterns(value, root)
    if len(folders) > MAX_SOURCE_ROOTS:
        msg = f"at most {MAX_SOURCE_ROOTS} folders"
        raise InvalidValueError(msg)
    base = root.resolve()
    found = []
    for folder in folders:
        target = (base / folder).resolve()
        if not target.is_dir() or not target.is_relative_to(base):
            msg = f"{folder!r} is not a folder of the project"
            raise InvalidValueError(msg)
        found.append(target.relative_to(base).as_posix())
    return found


def _choice(allowed: tuple[str, ...]) -> Callable[[object, Path], str]:
    """Return the check of a value that must be one of `allowed`."""

    def verify(value: object, _root: Path) -> str:
        text = _text_of(value)
        if text not in allowed:
            msg = f"one of {', '.join(allowed)} is expected"
            raise InvalidValueError(msg)
        return text

    return verify


def _test_command(value: object, _root: Path) -> str:
    """Return the test command: a program and plain options, run in the sandbox with the targets appended."""
    text = " ".join(_text_of(value).split())
    if not text or len(text) > MAX_TEST_COMMAND or not TEST_COMMAND.fullmatch(text):
        msg = "a program and plain options are expected (letters, digits and . / : = , @ + - only; no shell syntax, no quotes)"
        raise InvalidValueError(msg)
    return text


def _flag(value: object, _root: Path) -> bool:
    """Return a boolean (`true` or `false`, not a text)."""
    if not isinstance(value, bool):
        msg = "true or false is expected"
        raise InvalidValueError(msg)
    return value


@dataclass(frozen=True)
class KeySpec:
    """One key a proposal may name."""

    name: str
    summary: str
    check: Callable[[object, Path], Value]
    #: where the key stands in the settings file (`("code_gate", "mode")` for `gate_mode`)
    stored: tuple[str, ...]
    #: the settings of the project in `[tool.fachwerk-mcp]` may set it (what cannot start a program or check less)
    from_pyproject: bool = False
    #: the server acts on the key today; otherwise it is only recorded
    used: bool = True

    @property
    def dotted(self) -> str:
        """The place in the file as a dotted name."""
        return ".".join(self.stored)


SPECS: Final = {
    spec.name: spec
    for spec in (
        KeySpec(
            "python",
            "interpreter of the project (checkers, language server, tests)",
            _python,
            ("python",),
        ),
        KeySpec(
            "source_roots",
            "folders below the project that hold its packages",
            _source_roots,
            ("source_roots",),
            from_pyproject=True,
            used=False,
        ),
        KeySpec(
            "test_runner",
            "pytest, unittest or django",
            _choice(TEST_RUNNERS),
            ("test_runner",),
        ),
        KeySpec(
            "test_command",
            "the command run_tests starts (targets are appended)",
            _test_command,
            ("test_command",),
        ),
        KeySpec(
            "ignore",
            "folders and patterns the index leaves out",
            _patterns,
            ("ignore",),
            from_pyproject=True,
        ),
        KeySpec(
            "protected",
            "file name patterns kept from the model (in addition to the secret names)",
            _patterns,
            ("protected",),
            from_pyproject=True,
        ),
        KeySpec(
            "language_server",
            "language server on or off",
            _flag,
            ("language_server",),
        ),
        KeySpec(
            "gate_mode",
            "mode of the write gate: strict, normal or off",
            _choice(GATE_MODES),
            ("code_gate", "mode"),
        ),
    )
}
NAMES: Final = tuple(SPECS)


@dataclass(frozen=True)
class Checked:
    """A proposal after the check: the values by key name (`None` clears the key) and what is wrong with it."""

    values: dict[str, Value | None]
    problems: tuple[str, ...]


def flatten(changes: Mapping[str, Any]) -> dict[str, Any]:
    """Return the proposal with one level of nesting resolved (`{"code_gate": {"mode": "strict"}}` becomes `code_gate.mode`)."""
    flat: dict[str, Any] = {}
    for key, value in changes.items():
        if key == "code_gate" and isinstance(value, dict):
            for inner, item in value.items():
                flat[f"{GATE_PREFIX}{inner}"] = item
        else:
            flat[str(key)] = value
    return flat


def _refusal(key: str) -> str:
    """Return why a key cannot be proposed."""
    if key.startswith(GATE_PREFIX):
        inner = key.removeprefix(GATE_PREFIX)
        if inner in USER_ONLY_GATE:
            return f"{key} can only be set by the user (command line `fachwerk-mcp gate set ...` or the first-use answer), never proposed"
        return f"{key} is not a setting; the gate mode is gate_mode"
    if key in WIDENING:
        return f"{key} widens what the model may do, so it is never proposed: {WIDENING[key]}"
    return (
        f"{key} is not a setting a proposal can change; known keys: {', '.join(NAMES)}"
    )


def check(changes: Mapping[str, Any], root: Path) -> Checked:
    """Check a proposal: only known keys, valid values. `gate_mode` and `code_gate.mode` are the same key; a value of `None` clears the key (the detected value applies again)."""
    values: dict[str, Value | None] = {}
    problems: list[str] = []
    if not changes:
        problems.append("the proposal changes nothing")
    for key, value in flatten(changes).items():
        name = "gate_mode" if key == f"{GATE_PREFIX}mode" else key
        spec = SPECS.get(name)
        if spec is None:
            problems.append(_refusal(key))
        elif name in values:
            problems.append(f"{name} is named twice")
        elif value is None:
            values[name] = None
        else:
            try:
                values[name] = spec.check(value, root)
            except InvalidValueError as error:
                problems.append(f"{name}: {error}")
    return Checked(values, tuple(problems))
