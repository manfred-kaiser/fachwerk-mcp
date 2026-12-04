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
      exclude_tools = ["run_tests", "delete_file"]     # tools that are not offered at all
      [projects."/home/me/work/app".code_gate]           # replaces the same keys of `[code_gate]` (see `GateSettings`)
      missing_tool = "warn"

- the *project* file (kept by the server next to its state, one file per project folder) holds the same keys at the top level, without the `projects`
  table. A key that is set there replaces the key of the global file as a whole.

A damaged entry never stops the server: the wrong key is left out and named in `problems`.

The table `code_gate` (`GateSettings`) holds how the write gate checks:

    profile = "light"          # the only profile; the former recommended, project and custom do not exist any more
    missing_tool = "block"     # block | warn: what a ruff that cannot run does to a write

`profile` and `missing_tool` are **user-only** (`USER_ONLY_GATE_KEYS`): `missing_tool` can make the gate check less, so only the user sets it (the command line), never a proposal
of the model (`proposal_problems` refuses them). The project's own files never set them.
"""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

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
GATE_PROFILE = "light"
MISSING_TOOL_CHOICES = ("block", "warn")
GATE_KEYS = frozenset({"profile", "missing_tool"})
#: keys of `[code_gate]` that existed before the gate had the single profile `light`: named in the message, never silently ignored
REMOVED_GATE_KEYS = frozenset({"mode", "steps", "tools", "chosen", "chain", "pylint"})
#: keys of `[code_gate]` only the user sets: each can make the gate check less (see the module text)
USER_ONLY_GATE_KEYS = frozenset({"profile", "missing_tool"})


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
    """How the write gate checks one project (the table `code_gate`): what a ruff that cannot run does to a write. The only profile is `light`."""

    #: `block`: a ruff that cannot run stops the write; `warn`: the report says so and the write goes on
    missing_tool: str = "block"
    problems: tuple[str, ...] = ()

    @classmethod
    def from_table(cls, table: Mapping[str, Any]) -> GateSettings:
        """Build the settings from a `code_gate` table (a wrong value is left out and named in `problems`)."""
        problems: list[str] = []
        for key in table:
            if key in REMOVED_GATE_KEYS:
                problems.append(
                    f"code_gate.{key}: this setting does not exist any more (the write gate has the single profile {GATE_PROFILE}); it is ignored"
                )
            elif key not in GATE_KEYS:
                problems.append(f"code_gate.{key}: unknown setting")
        profile = table.get("profile", GATE_PROFILE)
        if profile != GATE_PROFILE:
            problems.append(
                f"code_gate.profile = {profile!r}: not available; the only profile is {GATE_PROFILE!r} (the former recommended, project and custom were removed), so {GATE_PROFILE} applies"
            )
        missing = table.get("missing_tool", "block")
        if missing not in MISSING_TOOL_CHOICES:
            problems.append(
                f"code_gate.missing_tool: one of {', '.join(MISSING_TOOL_CHOICES)} is expected"
            )
            missing = "block"
        return cls(missing_tool=str(missing), problems=tuple(problems))


def read_gate_config(path: Path | None) -> dict[str, Any]:
    """Return the table `[code_gate]` of a configuration file (empty when there is none or it cannot be read)."""
    table = _read_toml(path).get("code_gate")
    return table if isinstance(table, dict) else {}


def proposal_problems(changes: Mapping[str, Any]) -> list[str]:
    """Return why a proposal of the model may not change these settings (empty: nothing in it is user-only).

    `changes` is the proposal as a nested table (`{"code_gate": {"profile": "custom"}}`). The keys in `USER_ONLY_GATE_KEYS` can make the gate check less, so the model can
    never propose them, not even for the user to confirm: they are set from the command line.
    """
    gate = changes.get("code_gate")
    if not isinstance(gate, dict):
        return []
    return [
        f"code_gate.{key} can only be set by the user (command line), never proposed"
        for key in sorted(gate)
        if key in USER_ONLY_GATE_KEYS
    ]
