# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Where a project configures its checking tools: the `[tool]` tables the gate looks at, found in more places than the `pyproject.toml` of the folder.

- the `pyproject.toml` of the folder, then those of sub folders (a monorepo: the root has none, the parts have one each) and those of the folders above up to the
  repository root (a shared `ruff.toml` or `pyproject.toml` that the part extends);
- `setup.cfg`, `tox.ini`, `.flake8`, `.pylintrc`, `.isort.cfg`, `mypy.ini`: a section of a tool is enough (`[isort]`, `[tool:isort]`, `[mypy]`, `[flake8]`, …);
- `black` without a `[tool.black]` table: a project that names black as a dependency, in a pre-commit hook or in `tox.ini` gets black with its defaults.

Only files are read. No command of the project is run.
"""

from __future__ import annotations

import configparser
import contextlib
import re
import tomllib
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.index import SKIPPED_DIRS

if TYPE_CHECKING:
    from pathlib import Path

#: depth below the project folder and number of nested `pyproject.toml` files that are read
NESTED_DEPTH = 3
NESTED_MAX = 30
#: folders above the project that are looked at, at most (the repository root ends the search earlier)
PARENTS_MAX = 3
#: files with sections in the INI style and the tools whose sections they may hold
INI_FILES = (
    "setup.cfg",
    "tox.ini",
    ".flake8",
    ".pylintrc",
    "pylintrc",
    ".isort.cfg",
    "mypy.ini",
    ".mypy.ini",
    "pytest.ini",
)
#: a section name (lower case) to the tool it configures
SECTION_TOOLS = (
    (re.compile(r"^(tool:)?isort$"), "isort"),
    (re.compile(r"^mypy(-.*)?$"), "mypy"),
    (re.compile(r"^flake8"), "flake8"),
    (re.compile(r"^(pylint|master$|messages control$)"), "pylint"),
    (re.compile(r"^(tool:)?pytest$"), "pytest"),
    (re.compile(r"^(black|tool:black)$"), "black"),
)
#: files in which the name of black as a dependency or hook counts
BLACK_FILES = (
    "pyproject.toml",
    "tox.ini",
    "setup.cfg",
    ".pre-commit-config.yaml",
    ".pre-commit-config.yml",
    "requirements.txt",
    "requirements-dev.txt",
    "requirements_dev.txt",
    "dev-requirements.txt",
    "requirements.in",
    "requirements/dev.txt",
    "requirements/dev.in",
    "Pipfile",
)
BLACK_NAME = re.compile(r"""(?im)(?:^|["'\s/-])black(?:["'\s\[=<>~!;,#]|$)""")


def _toml(path: Path) -> dict[str, Any]:
    """Return the content of a TOML file (empty when it is missing or damaged)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data


def _tool_table(path: Path) -> dict[str, Any]:
    """Return the `[tool]` table of a `pyproject.toml`; a `ruff.toml` counts as `{"ruff": <file>}`."""
    if path.name in {"ruff.toml", ".ruff.toml"}:
        return {"ruff": _toml(path)}
    table = _toml(path).get("tool", {})
    return table if isinstance(table, dict) else {}


def _nested_projects(root: Path) -> list[Path]:
    """Return the `pyproject.toml` files below the folder (a few levels, no virtual environments)."""
    found: list[Path] = []
    stack = [(root, 0)]
    while stack and len(found) < NESTED_MAX:
        folder, depth = stack.pop()
        if depth >= NESTED_DEPTH:
            continue
        try:
            children = sorted(p for p in folder.iterdir() if p.is_dir())
        except OSError:
            continue
        for child in children:
            if (
                child.name in SKIPPED_DIRS
                or child.name.startswith(".")
                or child.is_symlink()
            ):
                continue
            candidate = child / "pyproject.toml"
            if candidate.is_file():
                found.append(candidate)
            stack.append((child, depth + 1))
    return found


def _parent_folders(root: Path) -> list[Path]:
    """Return the folders above the project up to the repository root (the one with `.git`), at most `PARENTS_MAX`; none when there is no repository root."""
    folders: list[Path] = []
    for folder in root.parents[:PARENTS_MAX]:
        folders.append(folder)
        if (folder / ".git").exists():
            return folders
    return []


def _ini_tools(path: Path) -> set[str]:
    """Return the tools that have a section in an INI style file."""
    parser = configparser.RawConfigParser(strict=False)
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except (OSError, configparser.Error):
        return set()
    found: set[str] = set()
    for section in parser.sections():
        name = section.lower()
        found.update(tool for pattern, tool in SECTION_TOOLS if pattern.search(name))
    if path.name == ".flake8":
        found.add("flake8")
    if path.name in {".pylintrc", "pylintrc"}:
        found.add("pylint")
    return found


def _names_black(root: Path) -> bool:
    """Tell whether the project names black as a dependency, a hook or a tox tool (it then uses black with the defaults)."""
    for rel in BLACK_FILES:
        with contextlib.suppress(OSError):
            if BLACK_NAME.search((root / rel).read_text(encoding="utf-8")):
                return True
    return False


def _ini_markers(root: Path) -> set[str]:
    """Return the tools that have a section in one of the INI style files of the folder."""
    found: set[str] = set()
    for rel in INI_FILES:
        if (root / rel).is_file():
            found |= _ini_tools(root / rel)
    return found


def _fallback_tables(root: Path) -> list[dict[str, Any]]:
    """Return the `[tool]` tables of the sub projects and of the folders above, in the order in which they are used when the folder has none."""
    tables = [_tool_table(nested) for nested in _nested_projects(root)]
    for folder in _parent_folders(root):
        tables.extend(
            _tool_table(folder / name)
            for name in ("pyproject.toml", "ruff.toml", ".ruff.toml")
            if (folder / name).is_file()
        )
    return tables


def read_tool_tables(root: Path) -> dict[str, Any]:
    """Return the `[tool]` tables of the project and a marker (an empty table) for every tool that is configured elsewhere; the folder itself wins over its sub folders and those over the folders above."""
    tool: dict[str, Any] = _tool_table(root / "pyproject.toml")
    for name in ("ruff.toml", ".ruff.toml"):
        if (root / name).is_file():
            tool.setdefault("ruff", _toml(root / name))
    for found in _ini_markers(root):
        tool.setdefault(found, {})
    for table in _fallback_tables(root):
        for key, value in table.items():
            tool.setdefault(key, value)
    if "black" not in tool and _names_black(root):
        tool["black"] = {}
    return tool
