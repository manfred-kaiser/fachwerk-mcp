# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""What the server can find out about a project before ty is set up, and what ty itself says about the project.

Two kinds of facts. `probe_project` reads files only (nothing of the project is started): the project interpreter and its Python version, the target version, the layout
(`pyproject.toml`, `setup.py` or `setup.cfg`, flat), the tools that manage the dependencies, Django and its installed version. `check_environment` and `sweep` start the
ty program of the project (a single empty file, or the whole project under a time limit) and report the configuration errors, the environment ty chose and the findings.
"""

from __future__ import annotations

import os
import re
import subprocess  # nosec B404
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp.lsp.freshness import venv_of

if TYPE_CHECKING:
    from collections.abc import Iterable

#: seconds that the check of the configuration and the environment may take (an empty file: a few milliseconds)
CHECK_SECONDS: Final = 5.0
#: seconds that the sweep over the project may take
SWEEP_SECONDS: Final = 10.0
#: the most characters of the output of ty that are looked at (the rest is dropped)
OUTPUT_LIMIT: Final = 2_000_000
#: the most characters of a message of ty that are passed on
MESSAGE_LIMIT: Final = 900
#: the most package names that a report names
NAMES_LIMIT: Final = 10
TY_FAILED: Final = "ty failed"
SITE_PACKAGES: Final = re.compile(
    r"Resolved site-packages directories for this (?:virtual )?environment are: \[(?P<dirs>[^\]]*)\]"
)
FINDING: Final = re.compile(
    r"^(?P<path>.+?):\d+:\d+: (?P<level>\w+)\[(?P<rule>[\w-]+)\] (?P<message>.*)$"
)
MODULE: Final = re.compile(r"imported module `(?P<name>[^`]+)`")
VERSION_KEYS: Final = ("version", "version_info")
PYTHON_REQUIRES: Final = re.compile(
    r"python_requires\s*=\s*[\"'](?P<spec>[^\"']+)[\"']"
)
REQUIREMENT_LINE: Final = re.compile(r"^\s*[A-Za-z0-9][A-Za-z0-9._-]*")
DEV_WORDS: Final = ("dev", "test", "doc", "lint", "check", "ci")
#: folders that hold no code of the project (environments, caches, builds, vendored packages)
SKIP_FOLDERS: Final = frozenset(
    {
        "venv",
        "env",
        "node_modules",
        "site-packages",
        "build",
        "dist",
        "__pycache__",
    }
)
#: the most folders that `find_modules` looks at
FIND_LIMIT: Final = 5000


@dataclass(frozen=True)
class Manager:
    """A tool that manages the dependencies of the project, and how it was recognised."""

    name: str
    evidence: str


@dataclass(frozen=True)
class ProjectFacts:
    """What the files of a project say (nothing of it was started)."""

    root: Path
    python: str = ""
    python_kind: str = ""
    python_version: str = ""
    requires_python: str = ""
    requires_source: str = ""
    layout: str = "flat"
    managers: tuple[Manager, ...] = ()
    #: `requirements*.txt` files of the project root
    requirement_files: tuple[str, ...] = ()
    #: names of dependency groups and extras that look like development, test or documentation packages
    dev_groups: tuple[str, ...] = ()
    #: the extras (`[project.optional-dependencies]`) among them
    dev_extras: tuple[str, ...] = ()
    #: the dependency groups (`[dependency-groups]`, PEP 735) among them
    dev_dependency_groups: tuple[str, ...] = ()
    hatch_envs: tuple[str, ...] = ()
    #: whether the files of the project name any dependency (`pip install -e .` installs something only then)
    lists_dependencies: bool = True
    django: bool = False
    django_version: str = ""
    stubs_version: str = ""

    @property
    def has_pyproject(self) -> bool:
        """Tell whether the project root has a `pyproject.toml`."""
        return self.layout == "pyproject"


@dataclass(frozen=True)
class EnvCheck:
    """What ty said when it was started on an empty file: an error about the configuration, and the environment it chose."""

    error: str = ""
    site_packages: tuple[str, ...] = ()


@dataclass(frozen=True)
class Sweep:
    """The result of `ty check` over the project (with its configuration)."""

    ran: bool = False
    #: why the sweep did not run or did not finish (empty when it ran)
    reason: str = ""
    #: ty did not accept its configuration: the message of ty, verbatim
    error: str = ""
    total: int = 0
    unresolved: int = 0
    #: the top-level modules that cannot be resolved, most frequent first
    modules: tuple[tuple[str, int], ...] = ()
    #: for each of these modules the files that import it (absolute paths, in the order of ty)
    importers: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: warnings of ty about the configuration itself (an unknown rule name)
    warnings: tuple[str, ...] = field(default=())


def _read_toml(path: Path) -> dict[str, Any]:
    """Return a TOML file as a table (empty for a missing or a damaged file)."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _read_text(path: Path) -> str:
    """Return a text file (empty for a missing one)."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def interpreter_version(python: str) -> str:
    """Return the Python version of a virtual environment, read from its `pyvenv.cfg` (empty when there is none); the interpreter is not started."""
    config = Path(python).parent.parent / "pyvenv.cfg"
    for line in _read_text(config).splitlines():
        key, _, value = line.partition("=")
        if key.strip() in VERSION_KEYS:
            parts = re.findall(r"\d+", value)[:3]
            if len(parts) >= 2:  # noqa: PLR2004 - major and minor at least
                return ".".join(parts)
    return ""


def installed_version(python: str, distribution: str) -> str:
    """Return the version of a package installed in the environment of the interpreter (found in its `*.dist-info` folders), empty when it is not there."""
    base = Path(python).parent.parent
    wanted = distribution.lower().replace("-", "_") + "-"
    for site in [
        *base.glob("lib/python*/site-packages"),
        base / "Lib" / "site-packages",
    ]:
        try:
            names = [entry.name for entry in site.iterdir()]
        except OSError:
            continue
        for name in sorted(names):
            if name.lower().startswith(wanted) and name.endswith(".dist-info"):
                return name[len(wanted) : -len(".dist-info")]
    return ""


def _target_version(root: Path, pyproject: dict[str, Any]) -> tuple[str, str]:
    """Return the Python range the project declares and where it stands (both empty when it declares none)."""
    spec = pyproject.get("project", {}).get("requires-python")
    if isinstance(spec, str) and spec:
        return spec, "`requires-python` in `pyproject.toml`"
    cfg = _read_text(root / "setup.cfg")
    found = re.search(r"(?m)^python_requires\s*=\s*(?P<spec>\S.*)$", cfg)
    if found:
        return found["spec"].strip(), "`python_requires` in `setup.cfg`"
    found = PYTHON_REQUIRES.search(_read_text(root / "setup.py"))
    if found:
        return found["spec"], "`python_requires` in `setup.py`"
    return "", ""


def _dev_names(table: object) -> tuple[str, ...]:
    """Return the names in a table of dependency groups or extras that are for development, tests or documentation."""
    if not isinstance(table, dict):
        return ()
    return tuple(
        dict.fromkeys(n for n in table if any(word in n.lower() for word in DEV_WORDS))
    )


def _dev_extras(pyproject: dict[str, Any]) -> tuple[str, ...]:
    """Return the extras (`[project.optional-dependencies]`) that are for development, tests or documentation."""
    return _dev_names(pyproject.get("project", {}).get("optional-dependencies"))


def _dev_dependency_groups(pyproject: dict[str, Any]) -> tuple[str, ...]:
    """Return the dependency groups (`[dependency-groups]`) that are for development, tests or documentation."""
    return _dev_names(pyproject.get("dependency-groups"))


def _groups(pyproject: dict[str, Any]) -> tuple[str, ...]:
    """Return the names of the dependency groups and extras that are for development, tests or documentation."""
    return tuple(
        dict.fromkeys((*_dev_dependency_groups(pyproject), *_dev_extras(pyproject)))
    )


def _managers(root: Path, pyproject: dict[str, Any]) -> tuple[Manager, ...]:
    """Recognise the tools that manage the dependencies by their files."""
    tool = pyproject.get("tool", {})
    found: list[Manager] = []
    if (root / "uv.lock").is_file():
        found.append(Manager("uv", "`uv.lock`"))
    elif "uv" in tool:
        found.append(Manager("uv", "`[tool.uv]`"))
    if (root / "poetry.lock").is_file():
        found.append(Manager("poetry", "`poetry.lock`"))
    elif "poetry" in tool:
        found.append(Manager("poetry", "`[tool.poetry]`"))
    if (root / "pdm.lock").is_file():
        found.append(Manager("pdm", "`pdm.lock`"))
    elif "pdm" in tool:
        found.append(Manager("pdm", "`[tool.pdm]`"))
    if isinstance(tool.get("hatch", {}).get("envs"), dict):
        found.append(Manager("hatch", "`[tool.hatch.envs]`"))
    if "extras_require" in _read_text(
        root / "setup.py"
    ) or "[options.extras_require]" in _read_text(root / "setup.cfg"):
        found.append(Manager("setup.py extras", "`extras_require`"))
    if "dependency-groups" in pyproject:
        found.append(Manager("dependency groups", "`[dependency-groups]` (PEP 735)"))
    return tuple(found)


def _lists_dependencies(pyproject: dict[str, Any], layout: str) -> bool:
    """Tell whether the packaging files name any dependency (a `pyproject.toml` with none installs nothing for `pip install -e .`)."""
    if layout != "pyproject":
        return layout == "setup"
    project = pyproject.get("project", {})
    tool = pyproject.get("tool", {})
    return bool(
        project.get("dependencies")
        or project.get("optional-dependencies")
        or pyproject.get("dependency-groups")
        or tool.get("poetry", {}).get("dependencies")
        or tool.get("pdm")
        or tool.get("uv")
    )


def probe_project(
    root: Path, python: str, python_kind: str, *, django: bool
) -> ProjectFacts:
    """Return the facts of a project from its files; `python` is the project interpreter (empty: none), `django` the verdict of the Django detection."""
    pyproject = _read_toml(root / "pyproject.toml")
    if (root / "pyproject.toml").is_file():
        layout = "pyproject"
    elif (root / "setup.py").is_file() or (root / "setup.cfg").is_file():
        layout = "setup"
    else:
        layout = "flat"
    spec, source = _target_version(root, pyproject)
    absolute = bool(python) and Path(python).is_absolute()
    envs = pyproject.get("tool", {}).get("hatch", {}).get("envs", {})
    return ProjectFacts(
        root=root,
        python=python if absolute else "",
        python_kind=python_kind,
        python_version=interpreter_version(python) if absolute else "",
        requires_python=spec,
        requires_source=source,
        layout=layout,
        managers=_managers(root, pyproject),
        requirement_files=tuple(p.name for p in sorted(root.glob("requirements*.txt"))),
        dev_groups=_groups(pyproject),
        dev_extras=_dev_extras(pyproject),
        dev_dependency_groups=_dev_dependency_groups(pyproject),
        hatch_envs=tuple(envs) if isinstance(envs, dict) else (),
        lists_dependencies=_lists_dependencies(pyproject, layout),
        django=django,
        django_version=(
            installed_version(python, "django") if absolute and django else ""
        ),
        stubs_version=(
            installed_version(python, "django-stubs") if absolute and django else ""
        ),
    )


def project_environ(python: str) -> dict[str, str] | None:
    """Return the process environment for ty with `VIRTUAL_ENV` set to the virtual environment of the project interpreter, as for the language server, so ty sees the packages of the project wherever the ty program itself lives (None: nothing to add)."""
    venv = venv_of(python)
    if venv is None:
        return None
    return {**os.environ, "VIRTUAL_ENV": str(venv)}


def _run(
    command: list[str], seconds: float, environ: dict[str, str] | None = None
) -> tuple[int, str]:
    """Run ty with a time limit; return the exit code and standard output and error together (`-1` and the reason when it did not finish)."""
    try:
        done = subprocess.run(  # noqa: S603  # nosec B603 - the program was found in the environment of the project, arguments fixed
            command,
            timeout=seconds,
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env=environ,
        )
    except subprocess.TimeoutExpired:
        return -1, f"timeout after {seconds:g} s"
    except (OSError, subprocess.SubprocessError) as error:
        return -1, f"ty could not be started ({type(error).__name__})"
    return done.returncode, (done.stdout + done.stderr)[:OUTPUT_LIMIT]


def _config_error(output: str) -> str:
    """Return the message of ty about a configuration it does not accept (empty when it accepted it), as ty wrote it."""
    start = output.find(TY_FAILED)
    if start < 0:
        return ""
    return output[start:].strip()[:MESSAGE_LIMIT]


def check_environment(
    program: str,
    root: Path,
    python: str = "",
    *,
    active: str = "",
    config_file: str = "",
) -> EnvCheck:
    """Start ty on one empty file in the project and return its complaint about the configuration and the site-packages it chose.

    With `python` the environment is given on the command line, without it ty decides as the language server does (the configuration, the activated environment, a `.venv`
    in the project, `python3` of the search path); `active` is the project interpreter whose virtual environment is activated for ty, as the language server does.
    """
    with tempfile.TemporaryDirectory() as folder:
        empty = Path(folder) / "empty.py"
        empty.write_text("", encoding="utf-8")
        command = [program, "check", "--project", str(root), "-vv", "--no-progress"]
        if python:
            command += ["--python", python]
        if config_file:
            command += ["--config-file", config_file]
        _, output = _run([*command, str(empty)], CHECK_SECONDS, project_environ(active))
    error = _config_error(output)
    found = SITE_PACKAGES.search(output)
    dirs = (
        tuple(
            item.strip().strip('"') for item in found["dirs"].split(",") if item.strip()
        )
        if found
        else ()
    )
    return EnvCheck(error, dirs)


def sweep(program: str, root: Path, python: str = "", config_file: str = "") -> Sweep:
    """Run `ty check` over the project (its configuration, `python` as environment when given) under a time limit and summarise the findings."""
    command = [
        program,
        "check",
        "--project",
        str(root),
        "--output-format",
        "concise",
        "--no-progress",
    ]
    if python:
        command += ["--python", python]
    if config_file:
        command += ["--config-file", config_file]
    code, output = _run([*command, str(root)], SWEEP_SECONDS, project_environ(python))
    if code == -1:
        return Sweep(reason=output)
    error = _config_error(output)
    if error:
        return Sweep(ran=True, error=error)
    total = 0
    modules: dict[str, int] = {}
    importers: dict[str, dict[str, None]] = {}
    unresolved = 0
    warnings: list[str] = []
    for line in output.splitlines():
        found = FINDING.match(line)
        if not found:
            continue
        total += 1
        rule = found["rule"]
        if rule in {"unresolved-import", "import-not-found"}:
            unresolved += 1
            name = MODULE.search(found["message"])
            top = name["name"].split(".")[0] if name else found["message"][:40]
            modules[top] = modules.get(top, 0) + 1
            importers.setdefault(top, {})[found["path"]] = None
        elif rule == "unknown-rule" and len(warnings) < NAMES_LIMIT:
            warnings.append(line[:200])
    ranked = sorted(modules.items(), key=lambda item: (-item[1], item[0]))
    return Sweep(
        ran=True,
        total=total,
        unresolved=unresolved,
        modules=tuple(ranked),
        importers=tuple((name, tuple(importers[name])) for name, _ in ranked),
        warnings=tuple(warnings),
    )


def find_modules(root: Path, names: Iterable[str]) -> dict[str, str]:
    """Return for each name that is a module of the project (`<name>.py`, `<name>.pyi` or a package with `__init__.py`) the folder it lies in, relative to the project root (`.` for the root itself).

    The environment, hidden and build folders are not searched; at most `FIND_LIMIT` folders are looked at. The first folder in the order of the walk wins.
    """
    wanted = set(names)
    found: dict[str, str] = {}
    for visited, (folder, dirs, files) in enumerate(os.walk(root)):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP_FOLDERS
            and not d.startswith(".")
            and not d.endswith(".egg-info")
        )
        if visited >= FIND_LIMIT:
            break
        here = Path(folder)
        for name in sorted(wanted - found.keys()):
            if (
                f"{name}.py" in files
                or f"{name}.pyi" in files
                or (name in dirs and (here / name / "__init__.py").is_file())
            ):
                found[name] = here.relative_to(root).as_posix()
    return found
