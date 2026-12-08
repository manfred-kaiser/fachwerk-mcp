# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The Python environment of a project: the interpreter that the language server uses to find the packages of the project.

The environment is found by files and folders only. No command of the project is run (not `poetry`, not `pipenv`, not `conda`): a project must not be able to start
a program just by being opened. The order is: the setting of the project, `FACHWERK_MCP_PYTHON`, the activated virtual environment (`VIRTUAL_ENV`, unless it is the one of the server itself), a virtual environment in the project (`.venv`, `venv`, `env`,
`.conda`, also in the two folders above), then the places where poetry, pipenv, conda and pyenv keep their environments for the project, last the `python3` of
the search path.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fachwerk_mcp.code import project_settings

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

IN_PROJECT_NAMES = (".venv", "venv", "env", ".conda")
PYTHON_PATHS = ("bin/python", "bin/python3", "Scripts/python.exe")
#: what the unresolved import messages of basedpyright and mypy look like
UNRESOLVED = re.compile(
    r"could not be resolved|Cannot find implementation or library stub|module is installed, but missing library stubs|No module named",
    re.IGNORECASE,
)
NAME_QUOTE = re.compile(r"[ $`!*@\"\\\r\n\t]")
KIND_NAMES = {
    "setting": "setting of the project",
    "forced": "FACHWERK_MCP_PYTHON",
    "activated": "activated virtual environment (VIRTUAL_ENV)",
    "given": "given when the server started",
    "venv": "virtual environment in the project",
    "uv": "uv (environment in the project)",
    "poetry": "poetry",
    "pipenv": "pipenv",
    "conda": "conda",
    "pyenv": "pyenv",
    "path": "no project interpreter found, python3 from the search path",
}


@dataclass(frozen=True)
class PythonEnv:
    """The interpreter chosen for a project, the kind of environment it belongs to and what was noticed on the way."""

    python: str
    kind: str
    notes: tuple[str, ...] = ()

    @property
    def found(self) -> bool:
        """Tell whether an environment of the project was found (not just the `python3` of the search path)."""
        return self.kind != "path"

    def inside(self, root: Path) -> bool:
        """Tell whether the interpreter comes with the project (in its folder, or in an environment folder of the two folders above it): a project can bring a program that is then started."""
        try:
            path = Path(self.python).absolute()
        except (OSError, ValueError):
            return False
        return path.is_relative_to(root) or any(
            path.is_relative_to(folder / name)
            for folder in root.parents[:2]
            for name in IN_PROJECT_NAMES
        )

    def describe(self, root: Path | None = None) -> str:
        """Return one sentence for the reports: the interpreter, the kind of environment, the notes."""
        text = f"Interpreter: {self.python} ({KIND_NAMES.get(self.kind, self.kind)})"
        if root is not None and self.found and self.inside(root):
            text += "; it lies in the project folder and is started for the checks, which is only fine for a project you trust"
        if self.notes:
            text += ". " + " ".join(self.notes)
        return text

    def trust_notice(self, root: Path) -> str:
        """Return the warning for a project whose interpreter comes with the project and was not chosen by the user (empty when there is nothing to warn about).

        The interpreter is started for the checks and the language server, so a project can bring a program that then runs. An interpreter the user named
        in the settings or in `FACHWERK_MCP_PYTHON` is the user's own decision and needs no warning.
        """
        if self.kind in ("setting", "forced", "given", "path") or not self.inside(root):
            return ""
        return (
            "The Python interpreter of this project lies in the project folder and is started for the checks (types, language server). "
            "That is only fine for a project you trust; otherwise set an interpreter outside the project in the user configuration "
            '([projects."<folder>"] python).'
        )


def interpreter_in(folder: Path) -> str:
    """Return the interpreter inside an environment folder, or an empty string (a link into nowhere or a file that cannot be run is no interpreter)."""
    for rel in PYTHON_PATHS:
        candidate = folder / rel
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def named_interpreter(value: str) -> str:
    """Return the interpreter a user named: the path of the program itself, or of an environment folder that holds it (`hatch env find` prints the folder); empty when it names none."""
    path = Path(value).expanduser()
    if path.is_dir():
        return interpreter_in(path)
    return str(path) if path.is_file() and os.access(path, os.X_OK) else ""


def skipped_project_environment(root: Path, env: PythonEnv) -> str:
    """Return the interpreter of the environment in the project that is passed over because another one is activated (`VIRTUAL_ENV`); empty when none is."""
    if env.kind != "activated":
        return ""
    found, _ = _in_project(root)
    return found if found and found != env.python else ""


def broken_environments(root: Path) -> list[Path]:
    """Return the environment folders in the project (`.venv`, `venv`, `env`, `.conda`) that exist but hold no interpreter that can be run; only a folder that is shown to be an environment by `pyvenv.cfg` or `conda-meta` counts, because a folder named `env` may hold anything else (a `bin` of scripts, say)."""
    return [
        root / name
        for name in IN_PROJECT_NAMES
        if (root / name).is_dir()
        and not interpreter_in(root / name)
        and any(
            (root / name / marker).exists() for marker in ("pyvenv.cfg", "conda-meta")
        )
    ]


def marker_kind(folder: Path) -> str:
    """Name the tool that manages the environment in a folder by its lock files (`venv` without one)."""
    if (folder / "uv.lock").is_file():
        return "uv"
    if (folder / "poetry.lock").is_file():
        return "poetry"
    if (folder / "Pipfile").is_file():
        return "pipenv"
    return "venv"


def _in_project(root: Path) -> tuple[str, str]:
    """Return (interpreter, kind) of a virtual environment in the project or in the two folders above it; empty when there is none."""
    for folder in (root, *root.parents[:2]):
        for name in IN_PROJECT_NAMES:
            found = interpreter_in(folder / name)
            if found:
                return found, marker_kind(folder)
        pointer = folder / ".venv"  # pipenv: a file that names the environment
        if pointer.is_file():
            with contextlib.suppress(OSError, ValueError):
                found = interpreter_in(
                    Path(pointer.read_text(encoding="utf-8").strip()),
                )
                if found:
                    return found, "pipenv"
    return "", ""


def _newest(folder: Path, prefix: str) -> Path | None:
    """Return the newest sub folder whose name starts with `prefix`."""
    try:
        names = [p for p in folder.iterdir() if p.name.startswith(prefix)]
    except OSError:
        return None
    names.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return names[0] if names else None


def _poetry_name(root: Path) -> str:
    """Return the project name of poetry (`[tool.poetry] name`, else the folder name), lower case."""
    name = root.name
    with contextlib.suppress(OSError, ValueError):
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        given = data.get("tool", {}).get("poetry", {}).get("name") or data.get(
            "project",
            {},
        ).get("name")
        if isinstance(given, str) and given:
            name = given
    return name.lower()


def _poetry(root: Path, environ: Mapping[str, str], home: Path) -> str:
    """Return the interpreter of the poetry environment of the project (poetry names it `<name>-<hash of the path>-py<version>`)."""
    cache = environ.get("POETRY_CACHE_DIR") or str(
        Path(environ.get("XDG_CACHE_HOME") or home / ".cache") / "pypoetry",
    )
    base = Path(environ.get("POETRY_VIRTUALENVS_PATH") or Path(cache) / "virtualenvs")
    digest = hashlib.sha256(
        os.path.normcase(str(root.resolve())).encode(),
    ).digest()
    short = base64.urlsafe_b64encode(digest).decode()[:8]
    found = _newest(base, f"{NAME_QUOTE.sub('_', _poetry_name(root))[:42]}-{short}-py")
    return interpreter_in(found) if found else ""


def _pipenv(root: Path, environ: Mapping[str, str], home: Path) -> str:
    """Return the interpreter of the pipenv environment of the project (`<folder name>-<hash of the path>`)."""
    base = Path(environ.get("WORKON_HOME") or home / ".local" / "share" / "virtualenvs")
    digest = hashlib.sha256(str(root).encode()).digest()[:6]
    short = base64.urlsafe_b64encode(digest).decode()
    found = base / f"{NAME_QUOTE.sub('_', root.name)[:42]}-{short}"
    return interpreter_in(found)


def _conda(root: Path, environ: Mapping[str, str], home: Path) -> str:
    """Return the interpreter of the conda environment named in `environment.yml` (looked up in the usual places for environments)."""
    name = ""
    for file in ("environment.yml", "environment.yaml"):
        with contextlib.suppress(OSError):
            match = re.search(
                r"^name:\s*([\w.-]+)\s*$",
                (root / file).read_text(encoding="utf-8"),
                re.MULTILINE,
            )
            if match:
                name = match.group(1)
                break
    if not name:
        return ""
    bases = [Path(p) for p in environ.get("CONDA_ENVS_PATH", "").split(os.pathsep) if p]
    bases.extend(
        Path(environ[var]) / "envs"
        for var in ("MAMBA_ROOT_PREFIX", "CONDA_ROOT")
        if environ.get(var)
    )
    bases += [
        home / folder / "envs"
        for folder in (
            "miniconda3",
            "anaconda3",
            "miniforge3",
            "mambaforge",
            "micromamba",
            ".conda",
        )
    ]
    for base in bases:
        found = interpreter_in(base / name)
        if found:
            return found
    return ""


def _pyenv(root: Path, environ: Mapping[str, str], home: Path) -> str:
    """Return the interpreter of the version named in `.python-version` (a pyenv version or environment)."""
    try:
        wanted = (
            (root / ".python-version").read_text(encoding="utf-8").split()[0].strip()
        )
    except (OSError, IndexError):
        return ""
    versions = Path(environ.get("PYENV_ROOT") or home / ".pyenv") / "versions"
    found = interpreter_in(versions / wanted)
    if found:
        return found
    newest = _newest(versions, wanted)
    return interpreter_in(newest) if newest else ""


def _activated(environ: Mapping[str, str], notes: list[str]) -> str:
    """Return the interpreter of the activated virtual environment (`VIRTUAL_ENV`), or an empty string.

    The environment of the server itself does not count: a server started from its own virtual environment says nothing about the project.
    """
    value = environ.get("VIRTUAL_ENV", "")
    if not value:
        return ""
    try:
        folder = Path(value).resolve()
        own = folder == Path(sys.prefix).resolve()
    except (OSError, RuntimeError, ValueError):
        own = False
        folder = Path(value)
    if own:
        return ""
    found = interpreter_in(Path(value))
    if not found:
        notes.append(
            f"VIRTUAL_ENV names no environment with an interpreter ({value}), ignored."
        )
    return found


def find_environment(
    root: Path,
    *,
    setting: str = "",
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> PythonEnv:
    """Return the Python environment of a project (`setting` is the `python` of the project settings)."""
    env = os.environ if environ is None else environ
    where = home or Path.home()
    notes: list[str] = []
    for kind, value in (
        ("setting", setting),
        ("forced", env.get("FACHWERK_MCP_PYTHON", "")),
    ):
        chosen = named_interpreter(value) if value else ""
        if chosen:
            return PythonEnv(chosen, kind)
        if value:
            notes.append(
                f"{KIND_NAMES[kind]} names no interpreter that can be run ({value}), ignored: name the program or the environment folder that holds it."
            )
    found = _activated(env, notes)
    if found:
        return PythonEnv(found, "activated", tuple(notes))
    found, kind = _in_project(root)
    if found:
        return PythonEnv(found, kind, tuple(notes))
    for name, look in (
        ("poetry", _poetry),
        ("pipenv", _pipenv),
        ("conda", _conda),
        ("pyenv", _pyenv),
    ):
        try:
            found = look(root, env, where)
        except OSError:
            found = ""
        if found:
            return PythonEnv(found, name, tuple(notes))
    return PythonEnv(shutil.which("python3") or "python3", "path", tuple(notes))


def unresolved_imports(messages: Iterable[str]) -> list[str]:
    """Return the messages of a checker that say an import could not be resolved."""
    return [m for m in messages if UNRESOLVED.search(m)]


def import_notice(messages: Iterable[str], env: PythonEnv, root: Path) -> str:
    """Return the notice for unresolved imports: the interpreter the checkers used and how to change it (empty when all imports resolve)."""
    bad = unresolved_imports(messages)
    if not bad:
        return ""
    return (
        f"{len(bad)} import(s) cannot be resolved. {env.describe(root)}. "
        "If that is not the environment of the project: set "
        f'`[projects."{root}"]` `python = "<path>"` in the user configuration (or FACHWERK_MCP_PYTHON).'
    )


def project_environment(
    root: Path,
    environ: Mapping[str, str] | None = None,
    *,
    global_file: Path | None = None,
    project_file: Path | None = None,
) -> PythonEnv:
    """Return the Python environment of a project folder: its setting (the global and the project settings file, see `project_settings.load`) first, then the files of the project."""
    return find_environment(
        root,
        setting=project_settings.load(root, global_file, project_file).python,
        environ=environ,
    )
