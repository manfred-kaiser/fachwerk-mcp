# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The Python an editor has selected for a folder, read where the editor keeps it.

The Claude Code extension (setting `claudeCode.usePythonEnvironment`, on by default) asks the Python extension for the environment of the first workspace folder, and when it is a
virtual or conda environment it starts `claude` (and with it the MCP servers) with `VIRTUAL_ENV` and `PATH` set to it. So the server follows the editor and not the project. The Python
extension answers with the environment the user selected for the folder, or the one VS Code was started from (`code .` in a terminal with an environment activated: it is selected and
stored for the workspace), or the one of the environments extension when `python.useEnvironmentsExtension` is on. The server cannot see this from a terminal, so `init` and `doctor` read
the choice the editor stored for the folder, to say which environment the server will use there. A session that is running keeps its environment until a new one starts.

This is the private storage of the editor (`state.vscdb` in the folder of the workspace), and its format is not a promise of the editor: everything here only informs. A file that is
missing, locked or in another format gives no selection and no error. Nothing is written beside the editor's files: a database is read from a temporary copy.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import unquote, urlparse

from fachwerk_mcp.clients.install import without_comments
from fachwerk_mcp.code.env import named_interpreter

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fachwerk_mcp.code.env import PythonEnv

#: the folders of the user data of the editors, with the name shown to the user
EDITORS: Final = {
    "Code": "VS Code",
    "Code - Insiders": "VS Code Insiders",
    "VSCodium": "VSCodium",
    "Cursor": "Cursor",
}
#: the largest state database that is read (they hold a few kilobytes; anything far bigger is not one)
MOST_BYTES: Final = 64 * 1024 * 1024
#: the entry of the Python extension that holds the environment last selected for each folder
PYTHON_KEY: Final = "ms-python.python"
#: the entry of the environments extension that holds what was selected for the workspace
ENVS_KEY: Final = "ms-python.vscode-python-envs"
#: the setting that makes the Python extension take the environments extension's choice
USE_ENVS: Final = "python.useEnvironmentsExtension"
#: the setting of the Claude Code extension that makes it start `claude` in the selected environment
USE_PYTHON: Final = "claudeCode.usePythonEnvironment"
#: the kinds of environment the Python extension stores for those it activates (virtual and conda ones, not a system or global Python)
ACTIVATED_KINDS: Final = ("Virtual", "Conda")
#: a comma before a closing bracket, which the settings files of the editor allow
TRAILING_COMMA: Final = re.compile(r",(\s*[}\]])")
#: the folders in the home folder where the editors keep their extensions, and the name of the folder of the Claude Code extension
EXTENSION_HOMES: Final = (
    ".vscode",
    ".vscode-oss",
    ".vscode-insiders",
    ".vscode-server",
    ".cursor",
)
EXTENSION_PATTERN: Final = "anthropic.claude-code-*"
LAST_ACTIVE: Final = "lastKnownActiveInterpreter:"
WORKSPACE_SELECTED: Final = ":WORKSPACE_SELECTED"


@dataclass(frozen=True)
class Selection:
    """The environment an editor has selected for a folder."""

    editor: str
    python: str
    source: str


def _user_folders(home: Path, environ: Mapping[str, str]) -> list[tuple[str, Path]]:
    """Return the `User` folders of the editors that exist on this machine, as (name shown, folder)."""
    bases = [
        Path(environ.get("XDG_CONFIG_HOME") or home / ".config"),
        home / "Library" / "Application Support",
    ]
    if environ.get("APPDATA"):
        bases.append(Path(environ["APPDATA"]))
    return [
        (shown, base / folder / "User")
        for base in bases
        for folder, shown in EDITORS.items()
        if (base / folder / "User" / "workspaceStorage").is_dir()
    ]


def _folder_of(workspace_json: Path) -> Path | None:
    """Return the local folder a workspace entry of the editor belongs to (`None` for another kind of workspace or a damaged file)."""
    try:
        uri = json.loads(workspace_json.read_text(encoding="utf-8")).get("folder", "")
    except (OSError, ValueError, AttributeError):
        return None
    parsed = urlparse(uri) if isinstance(uri, str) else None
    if parsed is None or parsed.scheme != "file":
        return None
    return Path(unquote(parsed.path))


def _entry(database: Path, key: str) -> dict[str, Any]:
    """Return the JSON value stored under `key` in the state database of a workspace (empty when there is none or it cannot be read)."""
    try:
        with contextlib.closing(
            sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=1)
        ) as link:
            row = link.execute(
                "SELECT value FROM ItemTable WHERE key = ?", (key,)
            ).fetchone()
    except sqlite3.Error:
        return {}
    try:
        value = json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _python_of(value: object) -> str:
    """Return the interpreter in a stored choice (a text, or a table with `path`) when it can be run, else an empty string; a table that names the kind of environment counts only for a virtual or conda one, because the Claude Code extension activates no other."""
    if isinstance(value, dict):
        kind = value.get("type")
        if isinstance(kind, str) and kind not in ACTIVATED_KINDS:
            return ""
        path = value.get("path", "")
    else:
        path = value
    return named_interpreter(path) if isinstance(path, str) and path else ""


def _setting(path: Path, name: str) -> object:
    """Return the value a settings file of the editor (JSON with comments) gives `name`; `None` for a missing or damaged file or a setting that is not in it."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        try:
            data = json.loads(TRAILING_COMMA.sub(r"\1", without_comments(text)))
        except ValueError:
            return None
    return data.get(name) if isinstance(data, dict) else None


def _setting_true(path: Path, name: str) -> bool:
    """Tell whether a settings file of the editor sets `name` to true."""
    return _setting(path, name) is True


def _selections_in(
    database: Path, editor: str, folder: Path, *, envs_first: bool
) -> list[Selection]:
    """Return what the two Python extensions stored for a folder in one workspace database (read from a copy, so that the editor's files are not touched and a lock does not matter). Claude Code asks the Python extension, which answers with its own choice (the one the user selected, or the environment VS Code was started from), or with that of the environments extension when `python.useEnvironmentsExtension` is on (`envs_first`): the one that answers comes first."""
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "state.vscdb"
        try:
            if database.stat().st_size > MOST_BYTES:
                return []
            for suffix in ("", "-wal"):
                source = database.with_name(database.name + suffix)
                if source.is_file():
                    shutil.copyfile(source, copy.with_name(copy.name + suffix))
        except OSError:
            return []
        own: list[Selection] = []
        python = _python_of(_entry(copy, PYTHON_KEY).get(f"{LAST_ACTIVE}{folder}"))
        if python:
            own.append(
                Selection(
                    editor, python, "the Python extension, last active interpreter"
                )
            )
        envs: list[Selection] = []
        for key, chosen in _entry(copy, ENVS_KEY).items():
            if (
                key.endswith(WORKSPACE_SELECTED)
                and ":system:" not in key
                and isinstance(chosen, dict)
            ):
                python = _python_of(chosen.get(str(folder)))
                if python:
                    envs.append(
                        Selection(
                            editor,
                            python,
                            "the environments extension, selected for it",
                        )
                    )
    return [*envs, *own] if envs_first else [*own, *envs]


def selections(
    project: Path,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> list[Selection]:
    """Return the environments the editors on this machine have selected for the project folder: those of the most recently used workspace first (an editor keeps several workspaces for one folder), within one the most reliable first; empty when none."""
    root = project.resolve()
    found: list[tuple[float, list[Selection]]] = []
    for editor, user in _user_folders(
        home or Path.home(), os.environ if environ is None else environ
    ):
        try:
            entries = sorted((user / "workspaceStorage").iterdir())
        except OSError:
            continue
        for entry in entries:
            folder = _folder_of(entry / "workspace.json")
            database = entry / "state.vscdb"
            if folder is None or folder.resolve() != root or not database.is_file():
                continue
            workspace = folder / ".vscode" / "settings.json"
            use = _setting(workspace, USE_PYTHON)
            if use is None:
                use = _setting(user / "settings.json", USE_PYTHON)
            if use is False:
                continue
            envs_first = _setting_true(
                user / "settings.json", USE_ENVS
            ) or _setting_true(workspace, USE_ENVS)
            chosen = _selections_in(database, editor, folder, envs_first=envs_first)
            if chosen:
                found.append((database.stat().st_mtime, chosen))
    found.sort(key=lambda item: -item[0])
    return [item for _, chosen in found for item in chosen]


def note(chosen: Selection, own: str) -> tuple[str, tuple[str, ...]]:
    """Return what to tell the user about a selection that differs from the environment `own` the server finds (the text), and the ways to fix one environment for the project."""
    text = (
        f"{chosen.editor} has selected {chosen.python} for this folder ({chosen.source}). "
        f"A Claude Code session started from its extension (setting claudeCode.usePythonEnvironment, on by default) is activated in that environment, and the server runs in it; "
        f"started elsewhere (a terminal) the server uses {own}"
    )
    return text, (
        f'fachwerk-mcp init --python "{chosen.python}"   # always use the environment of {chosen.editor}',
        f'fachwerk-mcp init --python "{own}"   # always use this one',
        f"or select the environment you want in {chosen.editor} (Python: Select Interpreter), then start a new Claude Code session",
    )


def claude_extension_installed(home: Path | None = None) -> bool:
    """Tell whether an editor on this machine has the Claude Code extension (a user who only runs `claude` in a terminal has no use for what the editor selected)."""
    base = home or Path.home()
    return any(
        next((base / folder / "extensions").glob(EXTENSION_PATTERN), None) is not None
        for folder in EXTENSION_HOMES
    )


def _same_environment(first: str, second: str) -> bool:
    """Tell whether two interpreters belong to the same environment: the same folder (reached over a link, too) and the same place in it (`bin/python` and `bin/python3` are one environment). The program itself is not resolved: every environment made from one Python links to it."""
    one, two = Path(first), Path(second)
    return (
        one.parent.parent.resolve() == two.parent.parent.resolve()
        and one.parent.name == two.parent.name
    )


def differing(project: Path, env: PythonEnv) -> Selection | None:
    """Return the environment an editor has selected for the project when it is not the one the server finds by itself, so that a client started from the editor will use another one; `None` when no editor with the Claude Code extension chose one, it is the same environment, or a setting, `FACHWERK_MCP_PYTHON` or a given interpreter already decides."""
    if env.kind in ("setting", "forced", "given") or not claude_extension_installed():
        return None
    chosen = selections(project)
    if not chosen or _same_environment(chosen[0].python, env.python):
        return None
    return chosen[0]
