# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The requirement of the server: ty, set up by the user in the project.

The server works for a project only when ty is set up there: the program is in the environment of the project interpreter (else on `PATH`), the project configures it
(`ty.toml` or `[tool.ty]` in `pyproject.toml`), ty finds the environment of the project and does not switch off the four rules the gate reports. The server ships
no ty and no default configuration: which version runs and how it is configured is the decision of the user.

`inspect_ty` looks at the files only (and asks the program for its version and its rule names, a few milliseconds); `blocker_message` is the text every tool answers with
while something is missing, `status_text` the report of `fachwerk` with the topic `status`, `SETUP_GUIDE` the instructions for the language model (manual topic `setup`).
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from fachwerk_mcp import procs
from fachwerk_mcp.code import ty_probe
from fachwerk_mcp.lsp.config import find_executable

if TYPE_CHECKING:
    from fachwerk_mcp.code.env import PythonEnv

SECONDS: Final = 5.0
PROJECT_ORIGIN: Final = "project interpreter"
PATH_ORIGIN: Final = "PATH"
BUNDLED_ORIGIN: Final = "installed with fachwerk-mcp"
#: the findings the gate passes on as advice: what kind of mistake -> the rule names of the ty versions that have it (a name the installed ty does not know is skipped)
RULE_CONCEPTS: Final[dict[str, tuple[str, ...]]] = {
    "attribute that does not exist": ("unresolved-attribute", "missing-attribute"),
    "attribute of an optional value": ("missing-union-attribute",),
    "name that is not in a module": ("missing-module-member",),
    "missing argument": ("missing-argument",),
    "too many arguments": ("too-many-positional-arguments",),
    "keyword argument that does not exist": ("unknown-argument",),
    "import that cannot be resolved": ("unresolved-import", "import-not-found"),
    "call of a value that is not callable": ("not-callable",),
}
#: the concepts that may be switched off (they are reported when on); the others must be on for the server to be usable
OPTIONAL_CONCEPTS: Final = frozenset(
    {
        "attribute of an optional value",
        "name that is not in a module",
        "keyword argument that does not exist",
        "call of a value that is not callable",
    }
)
IMPORT_RULES: Final = frozenset(RULE_CONCEPTS["import that cannot be resolved"])
BLOCKED: Final = "fachwerk-mcp is not usable: ty is not set up for this project."
#: the ty version this server was tested with (named in the instructions when the project has no ty yet)
TESTED_TY: Final = "1.1.0"


@dataclass(frozen=True)
class TySetup:
    """What the project has of the requirement."""

    root: Path
    #: the interpreter that was searched for the program (empty: none known)
    searched: str = ""
    #: the kind of environment the interpreter belongs to (`PythonEnv.kind`)
    python_kind: str = ""
    program: str = ""
    origin: str = ""
    version: str = ""
    config: str = ""
    environment: bool = False
    #: the rules of `RULE_CONCEPTS` that the configuration switches off (concept names)
    ignored: tuple[str, ...] = ()
    #: the concepts that an `[[overrides]]` entry switches off for files other than tests
    overridden: tuple[str, ...] = ()
    #: the concepts for which the installed ty knows no rule name (empty: all are known)
    unknown_concepts: tuple[str, ...] = ()
    #: the installed ty told its rule names (`ty explain rule`)
    names_known: bool = False
    #: ty does not accept the configuration: its message, verbatim
    config_error: str = ""
    #: the site-packages folders ty chose when started in the project as the language server is (without `--python`)
    uses: tuple[str, ...] = ()
    #: the rule names of the installed ty that the gate reports
    rules: tuple[str, ...] = ()
    #: the configuration the server gives ty when the project has none and the project needs one (empty: none); it lives in the state folder of the server
    defaults: str = ""
    notes: tuple[str, ...] = field(default=())

    def missing(self) -> list[str]:
        """Return what is missing, one sentence each (empty: ty is set up)."""
        out: list[str] = []
        if not self.program:
            where = (
                f"the environment of the interpreter {self.searched}"
                if self.searched
                else "the environment of the project (no interpreter known)"
            )
            out.append(f"the ty program was not found (searched: {where}, then PATH)")
        if not self.environment:
            out.append(
                "no environment (no project interpreter found, no `environment` in the ty configuration)"
            )
        if self.config_error:
            out.append(f"ty does not accept the configuration:\n{self.config_error}")
        out.extend(
            f"the rule for the {name} is switched off in the ty configuration"
            for name in self.ignored
        )
        out.extend(
            f"the rule for the {name} is switched off by an `[[overrides]]` entry that is not limited to test files"
            for name in self.overridden
        )
        return out

    @property
    def ready(self) -> bool:
        """Tell whether ty is set up for the project."""
        return not self.missing()

    @property
    def origin_text(self) -> str:
        """Return `ty 1.1.0, project` for the answers (`PATH` for a program found there, `bundled` for the one installed with the server)."""
        where = {PROJECT_ORIGIN: "project", BUNDLED_ORIGIN: "bundled"}.get(
            self.origin, "PATH"
        )
        return f"ty {self.version or '(version unknown)'}, {where}"


def _run(command: list[str]) -> str:
    """Run a program of the project environment with a time limit and return its standard output (empty when it fails)."""
    return procs.stdout_or_empty(command, timeout=SECONDS)


@functools.lru_cache(maxsize=32)
def _version(program: tuple[str, float]) -> str:
    """Return the version of a ty program (`1.1.0`); the key is the program and the time of its file, so a new version is noticed."""
    words = _run([program[0], "--version"]).split()
    return words[-1] if words else ""


@functools.lru_cache(maxsize=32)
def _rule_names(program: tuple[str, float]) -> frozenset[str]:
    """Return the names of the rules the installed ty knows (the key as for `_version`)."""
    try:
        data = json.loads(
            _run([program[0], "explain", "rule", "--output-format", "json"])
        )
    except ValueError:
        return frozenset()
    return frozenset(
        str(item["name"]) for item in data if isinstance(item, dict) and "name" in item
    )


def _stamp(path: Path) -> float:
    """Return the modification time of a file (0 when it is gone)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _tables(root: Path) -> tuple[str, dict[str, Any]]:
    """Return where the ty configuration of the project is (`ty.toml`, `pyproject.toml [tool.ty]`, empty for none) and its table."""
    try:
        data = tomllib.loads((root / "ty.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if data is not None:
        return "ty.toml", data
    try:
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", {}
    table = project.get("tool", {}).get("ty")
    return ("pyproject.toml [tool.ty]", table) if isinstance(table, dict) else ("", {})


def _test_only(include: object) -> bool:
    """Tell whether an `[[overrides]]` entry is limited to test files: it has `include` patterns and every one names tests."""
    return (
        isinstance(include, list)
        and bool(include)
        and all(isinstance(item, str) and "test" in item.lower() for item in include)
    )


def _after_overrides(levels: dict[str, Any], overrides: object) -> dict[str, Any]:
    """Return the rule levels with the `[[overrides]]` entries applied that are not limited to test files (they hold for the code of the project)."""
    out = dict(levels)
    for entry in overrides if isinstance(overrides, list) else []:
        if not isinstance(entry, dict) or _test_only(entry.get("include")):
            continue
        rules = entry.get("rules")
        if not isinstance(rules, dict):
            continue
        if "all" in rules:
            for candidates in RULE_CONCEPTS.values():
                out.update(dict.fromkeys(candidates, rules["all"]))
            out["all"] = rules["all"]
        out.update(rules)
    return out


def _level(levels: dict[str, Any], name: str, others: tuple[str, ...]) -> object:
    """Return the level a configuration gives one rule: under its own name, else under another name of the same rule (ty still accepts the old name of a renamed rule, `unresolved-import` for `import-not-found`), else the level of `all`."""
    for each in (name, *others):
        if each in levels:
            return levels[each]
    return levels.get("all")


def _ignored(
    table: dict[str, Any], names: frozenset[str]
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return the concepts whose every known rule is switched off, the rule names that are on, and the concepts that only an override for non-test files switches off."""
    rules = table.get("rules")
    levels = rules if isinstance(rules, dict) else {}
    final = _after_overrides(levels, table.get("overrides"))
    off: list[str] = []
    overridden: list[str] = []
    active: list[str] = []
    for concept, candidates in RULE_CONCEPTS.items():
        known = [name for name in candidates if not names or name in names]
        on = [name for name in known if _level(levels, name, candidates) != "ignore"]
        still = [name for name in known if _level(final, name, candidates) != "ignore"]
        active.extend(on)
        if known and concept not in OPTIONAL_CONCEPTS:
            if not on:
                off.append(concept)
            elif not still:
                overridden.append(concept)
    return tuple(off), tuple(dict.fromkeys(active)), tuple(overridden)


def server_python() -> str:
    """Return the interpreter that runs the server; the ty installed with the server stands next to it."""
    return sys.executable


def find_program(python: str) -> str:
    """Return the ty program for a project: the one in the environment of the project interpreter, else the one installed with the server, else the one on `PATH` (empty: none).

    The program of the project comes first so that the version the project pins is the one that runs; the one of the server comes before `PATH` so that a ty the user
    happens to have elsewhere does not change what the server was tested with. Whichever program it is, it is started with the virtual environment of the project
    interpreter (`ty_probe.project_environ`, and the language server does the same), so it sees the packages of the project.
    """
    return (
        find_executable("ty", python=python, path="")
        or find_executable("ty", python=server_python(), path="")
        or find_executable("ty", python="")
        or ""
    )


def _origin(program: str, python: str) -> str:
    """Return where a ty program comes from (`PROJECT_ORIGIN`, `BUNDLED_ORIGIN` or `PATH_ORIGIN`; empty without a program)."""
    if not program:
        return ""
    folder = Path(program).parent
    if python and folder == Path(python).parent:
        return PROJECT_ORIGIN
    if server_python() and folder == Path(server_python()).parent:
        return BUNDLED_ORIGIN
    return PATH_ORIGIN


#: what ty is told for Django without django-stubs: ty cannot see models, managers or fields without them and would report them as missing attributes
DJANGO_DEFAULTS: Final = (
    "# written by fachwerk-mcp: Django without django-stubs is read as Any, so that\n"
    "# models, managers and fields raise no findings that are none\n"
    "[analysis]\n"
    'replace-imports-with-any = ["django", "django.**"]\n'
)


def default_config(python: str, config: str, folder: Path | None) -> str:
    """Return the configuration file the server gives ty (empty: none): only when the project has no ty configuration, Django is installed in its environment and django-stubs is not.

    The file is written into `folder` (the state folder of the server, never the project) and named by its content.
    """
    if config or folder is None or not python:
        return ""
    if not ty_probe.installed_version(python, "django") or ty_probe.installed_version(
        python, "django-stubs"
    ):
        return ""
    digest = hashlib.sha256(DJANGO_DEFAULTS.encode()).hexdigest()[:10]
    path = folder / f"ty-django-{digest}.toml"
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(DJANGO_DEFAULTS, encoding="utf-8")
    return str(path)


def inspect_ty(root: Path, env: PythonEnv, folder: Path | None = None) -> TySetup:
    """Return what the project has of the requirement (nothing is run but `ty --version`, `ty explain rule` and one `ty check` of an empty file); `folder` is where the server may keep a configuration for ty."""
    python = env.python if Path(env.python).is_absolute() else ""
    program = find_program(python)
    origin = _origin(program, python)
    config, table = _tables(root)
    defaults = default_config(python, config, folder)
    stamp = _stamp(Path(program)) if program else 0.0
    names = _rule_names((program, stamp)) if program else frozenset()
    ignored, active, overridden = _ignored(table, names)
    check = (
        ty_probe.check_environment(program, root, active=python, config_file=defaults)
        if program
        else ty_probe.EnvCheck()
    )
    configured_env = isinstance(table.get("environment"), dict) and bool(
        {"python", "root"} & set(table["environment"])
    )
    return TySetup(
        root=root,
        searched=python,
        python_kind=env.kind,
        program=program,
        origin=origin,
        version=_version((program, stamp)) if program else "",
        config=config,
        environment=env.found or configured_env,
        ignored=ignored,
        overridden=overridden,
        unknown_concepts=tuple(
            concept
            for concept, candidates in RULE_CONCEPTS.items()
            if names and not names.intersection(candidates)
        ),
        names_known=bool(names),
        config_error=check.error,
        uses=check.site_packages,
        rules=(
            tuple(name for name in active if not names or name in names)
            if program
            else ()
        ),
        defaults=defaults,
    )


@dataclass
class TyCache:
    """The setup of each project, kept while nothing it was made from changed (`pyproject.toml`, `ty.toml`, the interpreter, the program)."""

    found: dict[Path, tuple[tuple[object, ...], TySetup]] = field(default_factory=dict)

    def get(self, root: Path, env: PythonEnv, folder: Path | None = None) -> TySetup:
        """Return the setup of a project (looked at again after a change of one of the files); `folder` is where the server may keep a configuration for ty."""
        python = env.python if Path(env.python).is_absolute() else ""
        program = find_program(python)
        key = (
            env.python,
            env.found,
            program,
            _stamp(Path(program)) if program else 0.0,
            _stamp(root / "pyproject.toml"),
            _stamp(root / "ty.toml"),
            _stamp(Path(env.python).parent.parent / "pyvenv.cfg"),
            bool(python and ty_probe.installed_version(python, "django")),
            bool(python and ty_probe.installed_version(python, "django-stubs")),
        )
        held = self.found.get(root)
        if held is not None and held[0] == key:
            return held[1]
        setup = inspect_ty(root, env, folder)
        self.found[root] = (key, setup)
        return setup


DJANGO_DEPENDENCY: Final = re.compile(
    r"(?im)^[^#\n]*[\"' ]django(?![\w-])\s*([=<>~!\[\"',]|$)"
)
DJANGO_FILES: Final = ("pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini")


def is_django(root: Path) -> bool:
    """Tell whether the project looks like a Django project: `manage.py`, django in a dependency file, or `DJANGO_SETTINGS_MODULE` (environment or configuration)."""
    if (root / "manage.py").is_file() or os.environ.get("DJANGO_SETTINGS_MODULE"):
        return True
    names = [*DJANGO_FILES, *(p.name for p in root.glob("requirements*.txt"))]
    for name in names:
        try:
            text = (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "DJANGO_SETTINGS_MODULE" in text:
            return True
        if name != "tox.ini" and DJANGO_DEPENDENCY.search(text):
            return True
    return False
