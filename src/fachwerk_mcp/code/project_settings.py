# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Settings per project: how the checks run, which tools are offered, what the index leaves out.

They never live in the project folder. A project that is opened must not be able to change how its own checks run or which programs start (a `pyproject.toml`
can ask for a lot), so the settings come from two files the user controls and the caller passes in:

- the *global* file (the user's configuration file) holds one table per project folder:

      [projects."/home/me/work/app"]
      python = "/home/me/.cache/venvs/app/bin/python"   # interpreter of the project (checkers and language server)
      ignore = ["build/", "*.generated.py"]              # paths the index leaves out
      read_only = true                                   # no tool that changes or runs anything
      profile = "plan"                                   # named tool profile (`profiles.py`)
      exclude_tools = ["run_command", "delete_file"]     # tools that are not offered at all
      [projects."/home/me/work/app".code_gate]           # replaces the same keys of `[code_gate]` (see `GateSettings`)
      mode = "strict"

- the *project* file (kept by the server next to its state, one file per project folder) holds the same keys at the top level, without the `projects`
  table. A key that is set there replaces the key of the global file as a whole.

A damaged entry never stops the server: the wrong key is left out and named in `problems`.

The table `code_gate` (`GateSettings`) holds how the write gate checks:

    mode = "normal"            # strict | normal | off
    profile = "recommended"    # recommended (default) | project | custom
    chosen = true              # the user answered the first-use question (the profile is not just the default)
    missing_tool = "block"     # block | warn: what a tool that cannot run does to a write
    pylint = "write"           # write | check: pylint on every write, or only in `check` / `check_changed`
    [code_gate.chain]          # per tool for `custom`: recommended | project | off (`true` and `false` mean recommended and off)
    bandit = "recommended"
    pylint = "project"
    [code_gate.tools.<extension>]   # a command for a file type without a Python interface (`format`, `lint`)

`profile`, `chosen`, `chain`, `missing_tool` and `pylint` are **user-only** (`USER_ONLY_GATE_KEYS`): each of them can make the gate check less, so only the user sets them (the
command line, the answer to the first-use question), never a proposal of the model (`proposal_problems` refuses them). The project's own files never set them.
"""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.chain import CHAIN_TOOLS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

TABLE = "projects"
KEYS = {
    "python",
    "ignore",
    "read_only",
    "profile",
    "exclude_tools",
    "code_gate",
    "roots",
    # read by the layer of confirmed settings (`fachwerk_mcp.projectconfig`), listed here so that the file is not reported as unknown
    "source_roots",
    "test_runner",
    "test_command",
    "protected",
    "language_server",
}
MAX_LIST = 200
GATE_MODES = ("strict", "normal", "off")
GATE_PROFILES = ("recommended", "project", "custom")
#: what a tool of the chain can be set to in the profile `custom`
CHAIN_CHOICES = ("recommended", "project", "off")
MISSING_TOOL_CHOICES = ("block", "warn")
PYLINT_CHOICES = ("write", "check")
GATE_KEYS = frozenset(
    {"mode", "steps", "tools", "profile", "chosen", "chain", "missing_tool", "pylint"},
)
#: keys of `[code_gate]` only the user sets: each can make the gate check less (see the module text)
USER_ONLY_GATE_KEYS = frozenset(
    {"profile", "chosen", "chain", "missing_tool", "pylint"}
)


@dataclass(frozen=True)
class ProjectSettings:
    """What the user configured for one project folder (all fields have a neutral default)."""

    python: str = ""
    ignore: tuple[str, ...] = ()
    read_only: bool = False
    profile: str = ""
    exclude_tools: frozenset[str] = frozenset()
    code_gate: dict[str, Any] = field(default_factory=dict)
    #: further project folders this one may query (read only), absolute paths
    roots: tuple[str, ...] = ()
    #: what is wrong in the entry (wrong type, unknown key); shown by the server info
    problems: tuple[str, ...] = ()

    def ignored(self, rel: str) -> bool:
        """Tell whether the index leaves a path out (`rel` relative to the project, with `/`)."""
        return matcher(self.ignore)(rel)


def matcher(patterns: tuple[str, ...]) -> Callable[[str], bool]:
    """Return the function that tells whether a relative path matches one of the patterns (`dir/` for a folder, otherwise `fnmatch` on the path and on the name)."""

    def match(rel: str) -> bool:
        parts = rel.split("/")
        for pattern in patterns:
            if pattern.endswith("/"):
                folder = pattern.rstrip("/")
                if folder in parts[:-1] or rel.startswith(folder + "/"):
                    return True
            elif fnmatch.fnmatchcase(rel, pattern) or fnmatch.fnmatchcase(
                parts[-1],
                pattern,
            ):
                return True
        return False

    return match


def _strings(value: object, key: str, problems: list[str]) -> tuple[str, ...]:
    """Return a list of strings from a value (a wrong type is a problem and gives an empty list)."""
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value[:MAX_LIST])
    problems.append(f"{key}: a list of strings is expected")
    return ()


def parse(table: Mapping[str, Any]) -> ProjectSettings:
    """Build the settings from the table of one project (wrong entries are left out and named in `problems`)."""
    problems: list[str] = []
    problems.extend(f"{key}: unknown setting" for key in table if key not in KEYS)
    python = table.get("python", "")
    if not isinstance(python, str):
        problems.append("python: a string is expected")
        python = ""
    profile = table.get("profile", "")
    if not isinstance(profile, str):
        problems.append("profile: a string is expected")
        profile = ""
    read_only = table.get("read_only", False)
    if not isinstance(read_only, bool):
        problems.append("read_only: true or false is expected")
        read_only = False
    gate = table.get("code_gate", {})
    if not isinstance(gate, dict):
        problems.append("code_gate: a table is expected")
        gate = {}
    else:
        problems.extend(GateSettings.from_table(gate).problems)
    return ProjectSettings(
        python=str(Path(python).expanduser()) if python else "",
        ignore=(
            _strings(table["ignore"], "ignore", problems) if "ignore" in table else ()
        ),
        read_only=read_only,
        profile=profile,
        exclude_tools=frozenset(
            (
                _strings(table["exclude_tools"], "exclude_tools", problems)
                if "exclude_tools" in table
                else ()
            ),
        ),
        code_gate=dict(gate),
        roots=tuple(
            str(Path(p).expanduser())
            for p in (
                _strings(table["roots"], "roots", problems) if "roots" in table else ()
            )
        ),
        problems=tuple(problems),
    )


def _read_toml(path: Path | None) -> dict[str, Any]:
    """Return the content of a TOML file (empty when it is not given, missing, unreadable or damaged)."""
    if path is None:
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _global_table(path: Path | None, root: Path) -> dict[str, Any]:
    """Return the table of a project folder in the global file (empty when there is none)."""
    projects = _read_toml(path).get(TABLE)
    if not isinstance(projects, dict):
        return {}
    try:
        target = root.resolve()
    except OSError:
        return {}
    for key, table in projects.items():
        if not isinstance(table, dict):
            continue
        try:
            same = Path(key).expanduser().resolve() == target
        except (OSError, RuntimeError):
            same = False
        if same:
            return table
    return {}


def load(
    root: Path,
    global_file: Path | None = None,
    project_file: Path | None = None,
) -> ProjectSettings:
    """Return the settings of a project folder.

    `global_file` is the user's configuration file (the table `[projects."<folder>"]` is used), `project_file` the settings file of this one project
    (the keys at the top level). A key of the project file replaces the same key of the global file. Without a file, an entry or a readable file the
    defaults apply.
    """
    table = _global_table(global_file, root)
    table.update(_read_toml(project_file))
    return parse(table) if table else ProjectSettings()


def index_skip(
    root: Path,
    base: Callable[[str], bool],
    global_file: Path | None = None,
    project_file: Path | None = None,
) -> Callable[[str], bool]:
    """Return the function that tells the index to leave a file out: what `base` leaves out (secret names) and the `ignore` patterns of the project."""
    patterns = load(root, global_file, project_file).ignore
    if not patterns:
        return base
    ignored = matcher(patterns)
    return lambda rel: base(rel) or ignored(rel)


# --------------------------------------------------------------------------------------------------------------------------- the write gate
@dataclass(frozen=True)
class GateSettings:
    """How the write gate checks one project (the table `code_gate`): the mode, the profile of the chain, what a missing tool does, and when pylint runs."""

    mode: str = "normal"
    #: `recommended` (our chain with our settings, the default), `project` (the tools the project names, with its settings) or `custom` (per tool, see `chain`)
    profile: str = "recommended"
    #: the user answered the first-use question; False only means the profile is still the default (the first-use question asks)
    chosen: bool = False
    #: per tool for the profile `custom`: `recommended`, `project` or `off`; a tool that is not named follows the profile `project`
    chain: dict[str, str] = field(default_factory=dict)
    #: `block`: a tool that cannot run stops the write; `warn`: the report says so and the write goes on
    missing_tool: str = "block"
    #: `write`: pylint runs on every write; `check`: only in `check` and `check_changed`
    pylint: str = "write"
    steps: tuple[str, ...] | None = None
    problems: tuple[str, ...] = ()

    @classmethod
    def from_table(cls, table: Mapping[str, Any]) -> GateSettings:
        """Build the settings from a `code_gate` table (a wrong value is left out and named in `problems`)."""
        problems: list[str] = [
            f"code_gate.{key}: unknown setting" for key in table if key not in GATE_KEYS
        ]

        def choice(key: str, allowed: tuple[str, ...], default: str) -> str:
            value = table.get(key, default)
            if value in allowed:
                return str(value)
            problems.append(f"code_gate.{key}: one of {', '.join(allowed)} is expected")
            return default

        chosen = table.get("chosen", False)
        if not isinstance(chosen, bool):
            problems.append("code_gate.chosen: true or false is expected")
            chosen = False
        steps = table.get("steps")
        return cls(
            mode=choice("mode", GATE_MODES, "normal"),
            profile=choice("profile", GATE_PROFILES, "recommended"),
            chosen=chosen,
            chain=_chain_choices(table.get("chain", {}), problems),
            missing_tool=choice("missing_tool", MISSING_TOOL_CHOICES, "block"),
            pylint=choice("pylint", PYLINT_CHOICES, "write"),
            steps=(
                tuple(s for s in steps if isinstance(s, str))
                if isinstance(steps, list)
                else None
            ),
            problems=tuple(problems),
        )


def _chain_choices(value: object, problems: list[str]) -> dict[str, str]:
    """Return the per tool choices of `code_gate.chain` (`true` means recommended, `false` off); a wrong entry is a problem."""
    if not isinstance(value, dict):
        if value:
            problems.append("code_gate.chain: a table of tool names is expected")
        return {}
    chosen: dict[str, str] = {}
    for tool, setting in value.items():
        answer = (
            {True: "recommended", False: "off"}.get(setting, setting)
            if isinstance(setting, bool)
            else setting
        )
        if tool not in CHAIN_TOOLS:
            problems.append(f"code_gate.chain.{tool}: unknown tool")
        elif answer not in CHAIN_CHOICES:
            problems.append(
                f"code_gate.chain.{tool}: one of {', '.join(CHAIN_CHOICES)} is expected"
            )
        else:
            chosen[str(tool)] = str(answer)
    return chosen


def proposal_problems(changes: Mapping[str, Any]) -> list[str]:
    """Return why a proposal of the model may not change these settings (empty: nothing in it is user-only).

    `changes` is the proposal as a nested table (`{"code_gate": {"profile": "custom"}}`). The keys in `USER_ONLY_GATE_KEYS` can make the gate check less, so the model can
    never propose them, not even for the user to confirm: they are set from the command line and by the answer to the first-use question.
    """
    gate = changes.get("code_gate")
    if not isinstance(gate, dict):
        return []
    return [
        f"code_gate.{key} can only be set by the user (command line or first-use answer), never proposed"
        for key in sorted(gate)
        if key in USER_ONLY_GATE_KEYS
    ]
