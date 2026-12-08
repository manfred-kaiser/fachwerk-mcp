# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The settings file of one project and the layers a setting can come from.

The file is `Dirs.project_config(root)` (`$XDG_CONFIG_HOME/fachwerk-mcp/projects/<hash of the root>.toml`), never inside the project. It holds the keys of
`fachwerk_mcp.code.project_settings` at the top level. This module writes it (a proposal the user confirmed, the first-use answer, `fachwerk-mcp gate set`) and reads the keys
of the proposals (`projectconfig.keys`) with their layers:

1. `user`: the settings file of the project, then the table of the project in the global configuration file;
2. `pyproject`: the table `[tool.fachwerk-mcp]` of the project, only read. It can set what cannot start a program or make the checks weaker (`KeySpec.from_pyproject`); for
   every other key it is a *request*, shown by `fachwerk` with the topic `settings` and never applied;
3. `detected` and `default`: the server's own findings and values.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.code import project_settings
from fachwerk_mcp.code.toolbox import helpers
from fachwerk_mcp.projectconfig import keys
from fachwerk_mcp.storage import toml_writer

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fachwerk_mcp.storage.dirs import Dirs

PYPROJECT_TABLE: Final = "fachwerk-mcp"
USER: Final = "user"
PYPROJECT: Final = "pyproject"
DETECTED: Final = "detected"
DEFAULT: Final = "default"
HEADER: Final = (
    "# Settings of one project, kept by fachwerk-mcp (outside the project).\n"
    "# Change them with `fachwerk-mcp config` and `fachwerk-mcp gate`, or by hand; the file is read again on every call. Comments are lost when fachwerk-mcp writes the file again.\n\n"
)


class StoreError(OSError):
    """The settings file cannot be read or written (a damaged file is never overwritten)."""


stamp = helpers.file_signature


def _read(path: Path) -> dict[str, Any]:
    """Return the content of a TOML file; empty when it is missing, `StoreError` when it is damaged."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        msg = f"cannot read {path}: {error}"
        raise StoreError(msg) from error


def _walk(table: object, stored: tuple[str, ...]) -> object:
    """Return the value at a place of a table (`("code_gate", "mode")`), or `None` when it is not there."""
    node = table
    for part in stored:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


class SettingsFile:
    """The settings file of one project."""

    def __init__(self, path: Path) -> None:
        """Use `path` (it is created with the first setting)."""
        self.path = path

    def read(self) -> dict[str, Any]:
        """Return the content (`StoreError` when the file is damaged)."""
        return _read(self.path)

    def get(self, stored: tuple[str, ...]) -> object:
        """Return the value at a place of the file, or `None`."""
        return _walk(self.read(), stored)

    def apply(self, values: Mapping[tuple[str, ...], object]) -> None:
        """Set the values at their places (`None` removes a key; a table that becomes empty is removed) and write the file at once, mode 0600."""
        table = self.read()
        for stored, value in values.items():
            *parents, last = stored
            node = table
            owners = []
            for part in parents:
                child = node.get(part)
                if not isinstance(child, dict):
                    child = {}
                    if value is not None:
                        node[part] = child
                owners.append((node, part))
                node = child
            if value is None:
                node.pop(last, None)
                for owner, part in reversed(owners):
                    if owner.get(part) == {}:
                        del owner[part]
            else:
                node[last] = value
        self._write(table)

    def _write(self, table: dict[str, Any]) -> None:
        """Write the table through a temporary file in the same folder (atomic) with the mode 0600."""
        text = HEADER + toml_writer.dumps(table)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
            Path(temporary).chmod(0o600)
            Path(temporary).replace(self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(temporary).unlink()
            raise


def _user_table(dirs: Dirs, root: Path) -> dict[str, Any]:
    """Return what the user configured for the project: the table in the global file, replaced key by key by the project's own settings file."""
    table: dict[str, Any] = {}
    with contextlib.suppress(StoreError):
        projects = _read(dirs.config_file).get(project_settings.TABLE)
        target = root.resolve()
        for name, found in (projects if isinstance(projects, dict) else {}).items():
            if isinstance(found, dict) and Path(name).expanduser().resolve() == target:
                table.update(found)
    with contextlib.suppress(StoreError):
        table.update(SettingsFile(dirs.project_config(root)).read())
    return table


def gate_table(dirs: Dirs, overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Return the `code_gate` table in force: the global `[code_gate]` of the user, with the keys of the project's own table on top (the way the write gate reads it)."""
    try:
        found = _read(dirs.config_file).get("code_gate")
    except StoreError:
        found = None
    return {**(found if isinstance(found, dict) else {}), **overrides}


def _pyproject_table(root: Path) -> dict[str, Any]:
    """Return `[tool.fachwerk-mcp]` of the project (empty when there is none or the file is not readable)."""
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    found = data.get("tool", {}).get(PYPROJECT_TABLE, {})
    return found if isinstance(found, dict) else {}


@dataclass(frozen=True)
class Layers:
    """The values of the keys of the proposals by name, in the layers the user and the project give them (a wrong value is left out and named in `problems`)."""

    user: dict[str, keys.Value] = field(default_factory=dict)
    #: from `[tool.fachwerk-mcp]`, only the keys that may be set there; applied below the user's values
    pyproject: dict[str, keys.Value] = field(default_factory=dict)
    #: from `[tool.fachwerk-mcp]`, keys that may not be set there: requests to the user, never applied
    requests: dict[str, keys.Value] = field(default_factory=dict)
    problems: tuple[str, ...] = ()


def _collect(
    raw: object,
    spec: keys.KeySpec,
    root: Path,
    into: dict[str, keys.Value],
    problems: list[str],
) -> None:
    """Take a raw value of a key, checked, into `into`; a wrong one is named in `problems` (a missing one is nothing)."""
    if raw is None:
        return
    try:
        into[spec.name] = spec.check(raw, root)
    except keys.InvalidValueError as error:
        problems.append(f"{spec.name}: {error}")


def layers(root: Path, dirs: Dirs) -> Layers:
    """Read the layers of the keys of the proposals for a project."""
    user_table = _user_table(dirs, root)
    project_table = _pyproject_table(root)
    user: dict[str, keys.Value] = {}
    applied: dict[str, keys.Value] = {}
    requests: dict[str, keys.Value] = {}
    problems: list[str] = []
    for spec in keys.SPECS.values():
        _collect(_walk(user_table, spec.stored), spec, root, user, problems)
        # the table of the project names every key flat (`gate_mode`), the file of the user by its place (`code_gate.mode`)
        target = applied if spec.from_pyproject else requests
        _collect(project_table.get(spec.name), spec, root, target, problems)
    return Layers(user, applied, requests, tuple(problems))


def _table_of(parent: object, name: str) -> dict[str, Any]:
    """Return the sub table of a table (empty when it is not a table)."""
    found = parent.get(name) if isinstance(parent, dict) else None
    return found if isinstance(found, dict) else {}


def gate_sources(dirs: Dirs, root: Path) -> dict[str, str]:
    """Return where each key of the `code_gate` table in force is set: the settings file of the project, or the user's configuration file (the table of the project or the global one). A key that is not here is not set (the default applies)."""
    sources: dict[str, str] = {}
    with contextlib.suppress(StoreError):
        config = _read(dirs.config_file)
        sources.update(
            dict.fromkeys(_table_of(config, "code_gate"), "configuration file"),
        )
        for name, table in _table_of(config, project_settings.TABLE).items():
            if Path(name).expanduser().resolve() == root.resolve():
                gate = _table_of(table, "code_gate")
                sources.update(dict.fromkeys(gate, "configuration file"))
    with contextlib.suppress(StoreError):
        own = _table_of(SettingsFile(dirs.project_config(root)).read(), "code_gate")
        sources.update(dict.fromkeys(own, "settings file of the project"))
    return sources


def project_gate_overrides(dirs: Dirs, root: Path) -> dict[str, Any]:
    """Return the keys of the project's own `code_gate` table (in the user's configuration file or the settings file of the project), the ones that replace the global table."""
    return _table_of(_user_table(dirs, root), "code_gate")
