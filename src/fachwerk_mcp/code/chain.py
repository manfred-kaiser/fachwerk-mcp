# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The checking chain a project names for itself: which tools, with which command lines, for which files.

The gate follows the tools the project itself names. They are found in files only (nothing of the project is run):

- the dependencies (`[project.dependencies]`, optional dependencies, dependency groups, hatch environments, poetry groups, `requirements*.txt`, `Pipfile`, `setup.cfg`),
- the check scripts (`[tool.hatch.envs.*.scripts]`, `tox.ini`, `noxfile.py`, `.pre-commit-config.yaml`, the targets `lint`, `check`, `qa`, `ci`, `style`, `format` of a `Makefile`),
- the tables and files of the tools (`[tool.bandit]`, `.flake8`, `.pylintrc`, `mypy.ini` ...).

A command line of a check script is parsed into a `ToolCommand`: the tool, the options that decide what it reports (`-c pyproject.toml`, `-s B101,B404`, `--disable=...`) and the paths
it is run on. `ChainProfile.command_for` picks, for a file, the command whose path contains it (the relaxed command of `tests` for a file under `tests/`, the strict one
for `src/`); a file that no command of the tool covers is not checked by that tool in the project's own chain either.
"""

from __future__ import annotations

import ast
import configparser
import contextlib
import fnmatch
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

#: the tools of the recommended chain, in the order the summary lists them
CHAIN_TOOLS = ("black", "isort", "ruff", "flake8", "pylint", "mypy", "bandit", "ty")
#: the tools the gate runs as programs in the interpreter of the project
PROGRAM_TOOLS = ("flake8", "pylint", "bandit")
#: names of packages (normalised) that name a tool of the chain
PACKAGE_TOOLS = {
    "black": "black",
    "isort": "isort",
    "ruff": "ruff",
    "flake8": "flake8",
    "flake8-pyproject": "flake8",
    "pylint": "pylint",
    "mypy": "mypy",
    "bandit": "bandit",
    "ty": "ty",
}
#: linters and checkers the gate does not run (named by the project, shown to the user as such)
UNSUPPORTED_TOOLS = (
    "autoflake",
    "autopep8",
    "basedpyright",
    "codespell",
    "darglint",
    "docformatter",
    "interrogate",
    "pip-audit",
    "pycln",
    "pycodestyle",
    "pydocstyle",
    "pyflakes",
    "pylama",
    "pyre-check",
    "pyright",
    "pytype",
    "pyupgrade",
    "radon",
    "refurb",
    "safety",
    "semgrep",
    "sqlfluff",
    "unimport",
    "vulture",
    "wemake-python-styleguide",
    "xenon",
    "yapf",
)
#: command words that start the tool in a command line, by tool (`ruff` needs the sub command `check`)
COMMAND_WORDS = {
    "black": "black",
    "isort": "isort",
    "ruff": "ruff",
    "flake8": "flake8",
    "pylint": "pylint",
    "mypy": "mypy",
    "bandit": "bandit",
    "ty": "ty",
    "pyright": "pyright",
    "pyflakes": "pyflakes",
    "pycodestyle": "pycodestyle",
    "pydocstyle": "pydocstyle",
    "vulture": "vulture",
    "sqlfluff": "sqlfluff",
    "pyupgrade": "pyupgrade",
    "autopep8": "autopep8",
    "yapf": "yapf",
}
#: runners that put another command behind them (`python -m pylint`, `uv run bandit`, `hatch run ...`)
WRAPPERS = ("uv", "poetry", "pipenv", "pdm", "rye", "pipx")
#: options that take their value as the next word, by tool (the value is no path)
VALUE_OPTIONS = {
    "bandit": {
        "-c",
        "--configfile",
        "-p",
        "--profile",
        "-t",
        "--tests",
        "-s",
        "--skip",
        "-f",
        "--format",
        "-o",
        "--output",
        "-b",
        "--baseline",
        "-x",
        "--exclude",
        "-n",
        "--number",
        "--ini",
        "--msg-template",
        "--severity-level",
        "--confidence-level",
    },
    "flake8": {
        "--select",
        "--ignore",
        "--extend-ignore",
        "--extend-select",
        "--max-line-length",
        "--max-complexity",
        "--max-doc-length",
        "--per-file-ignores",
        "--config",
        "--append-config",
        "--exclude",
        "--extend-exclude",
        "--filename",
        "--format",
        "--output-file",
        "-j",
        "--jobs",
        "--indent-size",
        "--builtins",
        "--doctests",
    },
    "pylint": {
        "--rcfile",
        "--disable",
        "-d",
        "--enable",
        "-e",
        "--load-plugins",
        "--ignore",
        "--ignore-patterns",
        "--ignore-paths",
        "--py-version",
        "-f",
        "--output-format",
        "-j",
        "--jobs",
        "--fail-under",
        "--fail-on",
        "--msg-template",
        "--init-hook",
        "--output",
        "--source-roots",
    },
    "ruff": {
        "--config",
        "--select",
        "--ignore",
        "--extend-select",
        "--extend-ignore",
        "--per-file-ignores",
        "--extend-per-file-ignores",
        "--target-version",
        "--line-length",
        "--output-format",
        "--exclude",
        "--extend-exclude",
        "--fixable",
        "--unfixable",
        "--cache-dir",
    },
    "mypy": {
        "--config-file",
        "--python-version",
        "--python-executable",
        "-p",
        "--package",
        "-m",
        "--module",
        "-c",
        "--command",
        "--exclude",
        "--cache-dir",
    },
    "black": {
        "-l",
        "--line-length",
        "-t",
        "--target-version",
        "--config",
        "--include",
        "--exclude",
        "--extend-exclude",
        "--force-exclude",
        "-W",
        "--workers",
        "--python-cell-magics",
        "-c",
        "--code",
    },
    "isort": {"--profile", "--settings-path", "--settings", "-l", "--line-length"},
}
#: the options of a command that are kept and handed to the tool when it checks a file (everything else decides how the tool reports or what it is run on)
#: the length of a short option (`-s`); a longer word that starts with one has its value attached (`-sB101`)
SHORT_OPTION = 2
#: the ini files that name tools
INI_FILES = (
    "setup.cfg",
    "tox.ini",
    ".flake8",
    ".pylintrc",
    "pylintrc",
    "mypy.ini",
    ".mypy.ini",
    ".isort.cfg",
)
RUFF_KEPT = "select|ignore|extend-select|extend-ignore|per-file-ignores|extend-per-file-ignores|target-version|line-length|preview|no-preview|config|isolated|exclude|extend-exclude|fixable|unfixable|extend-fixable|ignore-noqa|unsafe-fixes|no-unsafe-fixes"
KEPT_OPTIONS = {
    "ruff": re.compile(rf"^--({RUFF_KEPT})(=.*)?$"),
    "bandit": re.compile(
        r"^(-c|--configfile|-p|--profile|-t|--tests|-s|--skip|--ini|--severity-level|--confidence-level|--ignore-nosec|-[lLiI]+)(=.*)?$",
    ),
    "flake8": re.compile(
        r"^(--(?!format|output-file|jobs|count|statistics|benchmark|tee|show-source|color|bug-report|exit-zero|version|help|verbose|quiet)[\w-]+|-[\w]+)(=.*)?$",
    ),
    "pylint": re.compile(
        r"^(--(?!output-format|output|reports|score|jobs|fail-under|fail-on|msg-template|init-hook|persistent|clear-cache-post-run|exit-zero|from-stdin|verbose|version|help|recursive|generate-rcfile|generate-toml-config|list-msgs|help-msg|full-documentation)[\w-]+|-[de])(=.*)?$",
    ),
}
#: options of the kept ones that take the next word as their value (`-c pyproject.toml`), by tool
PAIR_OPTIONS = {
    "ruff": {f"--{name}" for name in RUFF_KEPT.split("|")} & VALUE_OPTIONS["ruff"],
    "bandit": {
        "-c",
        "--configfile",
        "-p",
        "--profile",
        "-t",
        "--tests",
        "-s",
        "--skip",
        "--ini",
        "--severity-level",
        "--confidence-level",
    },
    "flake8": VALUE_OPTIONS["flake8"] - {"--format", "--output-file", "-j", "--jobs"},
    "pylint": VALUE_OPTIONS["pylint"]
    - {
        "-f",
        "--output-format",
        "-j",
        "--jobs",
        "--fail-under",
        "--fail-on",
        "--msg-template",
        "--init-hook",
        "--output",
    },
}
#: the targets of a Makefile that run checks
MAKE_TARGETS = ("lint", "check", "qa", "ci", "style", "format", "checks", "test")
#: bandit `exclude_dirs`/`-x` are matched like bandit does: a glob of the path, or a part of it
PACKAGE_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
SEPARATORS = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")
ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PLACEHOLDER = re.compile(r"\{[^{}]*\}|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?")
REQUIREMENT_FILES = (
    "requirements*.txt",
    "requirements/*.txt",
    "requirements/*.in",
    "requirements*.in",
    "*-requirements.txt",
    "dev-requirements*.txt",
    "constraints*.txt",
)
SCRIPT_DEPTH = 4
TOOL_FILES = {
    ".flake8": "flake8",
    ".pylintrc": "pylint",
    "pylintrc": "pylint",
    ".bandit": "bandit",
    "bandit.yaml": "bandit",
    "bandit.yml": "bandit",
    "mypy.ini": "mypy",
    ".mypy.ini": "mypy",
    "ruff.toml": "ruff",
    ".ruff.toml": "ruff",
    ".isort.cfg": "isort",
    "ty.toml": "ty",
}
INI_SECTIONS = (
    (re.compile(r"^flake8"), "flake8"),
    (re.compile(r"^(pylint\b|master$|messages control$)"), "pylint"),
    (re.compile(r"^(tool:)?isort$"), "isort"),
    (re.compile(r"^mypy(-.*)?$"), "mypy"),
    (re.compile(r"^bandit$"), "bandit"),
    (re.compile(r"^(black|tool:black)$"), "black"),
)


def normalise_name(name: str) -> str:
    """Return a package name in its normalised form (lower case, `-` for `_` and `.`)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def tool_of_package(name: str) -> str:
    """Return the tool a package name stands for (`Flake8-pyproject` is flake8, `flake8-bugbear` too), or an empty string."""
    package = normalise_name(name)
    if package in PACKAGE_TOOLS:
        return PACKAGE_TOOLS[package]
    if package.startswith("flake8-"):
        return "flake8"
    if package.startswith("pylint-"):
        return "pylint"
    return ""


def requirement_name(requirement: str) -> str:
    """Return the package name of a requirement line (`bandit[toml]==1.9.4 ; python_version > "3"` gives `bandit`), or an empty string."""
    match = PACKAGE_NAME.match(requirement.split("#", 1)[0])
    return match.group(1) if match and not requirement.lstrip().startswith("-") else ""


@dataclass(frozen=True)
class ToolCommand:
    """One command line of a check script that runs a tool: the options that decide what it reports, the paths it runs on, and where the line was found."""

    tool: str
    options: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    source: str = ""

    def covers(self, rel: str, root: Path | None = None) -> bool:
        """Tell whether the command checks this file: it names no path, or one path contains the file (`.`, a folder, a file, a package folder, a glob)."""
        if not self.paths:
            return True
        return any(_path_covers(path, rel, root) for path in self.paths)

    def specificity(self, rel: str, root: Path | None = None) -> int:
        """Return how closely the command's paths fit the file: the length of the longest path that contains it (the stricter `src` command and the relaxed `tests` one do not compete)."""
        best = 0
        for path in self.paths or ("",):
            if not self.paths or _path_covers(path, rel, root):
                best = max(best, len(_clean_path(path)))
        return best


def _clean_path(path: str) -> str:
    """Return a path argument without `./` in front and without a trailing `/`."""
    cleaned = path
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return "" if cleaned == "." else cleaned.rstrip("/")


def _path_covers(path: str, rel: str, root: Path | None) -> bool:
    """Tell whether a path argument of a command contains the file `rel` (relative to the project, with `/`)."""
    cleaned = _clean_path(path)
    if not cleaned:
        return True
    if any(c in cleaned for c in "*?["):
        return fnmatch.fnmatch(rel, cleaned) or fnmatch.fnmatch(rel, cleaned + "/*")
    if rel == cleaned or rel.startswith(cleaned + "/"):
        return True
    if root is not None and "/" not in cleaned and not cleaned.endswith(".py"):
        # a package name (`pylint mypackage`): the folder may stand in `src/`
        for base in ("src", "lib"):
            folder = f"{base}/{cleaned}"
            if (root / folder).is_dir() and (
                rel == folder or rel.startswith(folder + "/")
            ):
                return True
    return False


@dataclass
class ChainProfile:
    """What the project names: the tools (and where), the commands of its check scripts, the linters the gate does not run."""

    named: dict[str, list[str]] = field(default_factory=dict)
    commands: dict[str, list[ToolCommand]] = field(default_factory=dict)
    unsupported: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def names(self, tool: str) -> bool:
        """Tell whether the project names the tool (a dependency, a command, a table or a file of the tool)."""
        return tool in self.named

    def add_name(self, tool: str, where: str) -> None:
        """Record that the project names the tool at `where`."""
        places = self.named.setdefault(tool, [])
        if where not in places:
            places.append(where)

    def add_unsupported(self, tool: str, where: str) -> None:
        """Record a linter the gate does not run."""
        places = self.unsupported.setdefault(tool, [])
        if where not in places:
            places.append(where)

    def add_command(self, command: ToolCommand) -> None:
        """Record a command of a check script (the tool counts as named)."""
        if command.tool in UNSUPPORTED_TOOLS:
            self.add_unsupported(command.tool, command.source)
            return
        known = self.commands.setdefault(command.tool, [])
        if command not in known:
            known.append(command)
        self.add_name(command.tool, command.source)

    def command_for(
        self, tool: str, rel: str, root: Path | None = None
    ) -> ToolCommand | None:
        """Return the command of the tool that checks the file (the one with the closest path); None when the tool has commands but none covers the file."""
        found = [c for c in self.commands.get(tool, []) if c.covers(rel, root)]
        if not found:
            return None
        return max(found, key=lambda c: c.specificity(rel, root))

    def in_scope(self, tool: str, rel: str, root: Path | None = None) -> bool:
        """Tell whether the project's own chain checks this file with the tool: always when the tool has no command with paths (it is configured, not scripted)."""
        commands = self.commands.get(tool, [])
        if not commands or not any(c.paths for c in commands):
            return True
        return self.command_for(tool, rel, root) is not None

    def runs_ruff_check(self) -> bool:
        """Tell whether a check script runs `ruff check` (the project's chain then fails on every ruff finding)."""
        return bool(self.commands.get("ruff"))


# --------------------------------------------------------------------------------------------------------------------------- command lines
def _split_commands(line: str) -> list[str]:
    """Return the commands of a shell line (`a && b; c | d` gives a, b, c and d)."""
    return [part for part in SEPARATORS.split(line.strip().lstrip("-@ ")) if part]


def _unwrap(words: list[str]) -> list[str]:
    """Return the command words without environment assignments and runners (`FOO=1 uv run python -m pylint x` gives `pylint x`)."""
    words = list(words)
    while words:
        head = PurePosixPath(words[0]).name
        if ENV_ASSIGNMENT.match(words[0]):
            words = words[1:]
        elif head.startswith("python") and words[1:2] == ["-m"]:
            words = words[2:]
        elif (head in WRAPPERS and words[1:2] in (["run"], ["--"])) or (
            head == "uv" and words[1:3] == ["tool", "run"]
        ):
            words = words[2:] if words[1] != "tool" else words[3:]
        elif head in {"uvx", "pipx", "poetry", "hatch"} and len(words) > 1:
            words = (
                words[1:]
                if head == "uvx"
                else words[2:] if head == "pipx" and words[1] == "run" else words[1:]
            )
            if head in {"poetry", "hatch"} and words[:1] == ["run"]:
                words = words[1:]
            elif head in {"poetry", "hatch"}:
                return []
        elif head == "coverage" and words[1:2] == ["run"]:
            words = words[2:]
            if words[:1] == ["-m"]:
                words = words[1:]
        else:
            break
    return words


def parse_command(line: str, source: str) -> list[ToolCommand]:
    """Return the commands of a tool in a shell line (empty when it runs none of the tools the gate knows)."""
    found: list[ToolCommand] = []
    cleaned = PLACEHOLDER.sub("", line)
    for part in _split_commands(cleaned):
        try:
            words = shlex.split(part)
        except ValueError:
            continue
        words = _unwrap(words)
        if not words:
            continue
        tool = COMMAND_WORDS.get(PurePosixPath(words[0]).name, "")
        rest = words[1:]
        if tool == "ruff":
            if rest[:1] != ["check"]:
                continue
            rest = rest[1:]
        if tool == "ty":
            if rest[:1] != ["check"]:
                continue
            rest = rest[1:]
        if tool:
            options, paths = split_arguments(tool, rest)
            found.append(ToolCommand(tool, tuple(options), tuple(paths), source))
    return found


def split_arguments(tool: str, words: list[str]) -> tuple[list[str], list[str]]:
    """Split the arguments of a tool into the options that are kept and the paths (everything else about the options is dropped)."""
    values = VALUE_OPTIONS.get(tool, set())
    pairs = PAIR_OPTIONS.get(tool, set())
    keep = KEPT_OPTIONS.get(tool)
    options: list[str] = []
    paths: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        index += 1
        if word == "--":
            paths.extend(w for w in words[index:] if w)
            break
        if not word.startswith("-") or word == "-":
            paths.append(word)
            continue
        name = word.split("=", 1)[0]
        attached_short = (
            len(word) > SHORT_OPTION
            and not word.startswith("--")
            and word[:2] in values
        )  # `-sB101`
        takes_value = name in values and "=" not in word and not attached_short
        value = ""
        if takes_value and index < len(words):
            value = words[index]
            index += 1
        if (keep is not None and keep.match(word)) or (name in pairs and keep is None):
            options.append(word)
            if value:
                options.append(value)
    return options, paths


# --------------------------------------------------------------------------------------------------------------------------- reading the files
def _read(path: Path) -> str:
    """Return the text of a file (empty when it is missing or unreadable)."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _toml(path: Path) -> dict[str, Any]:
    """Return a TOML file as a dictionary (empty when it is missing or damaged)."""
    try:
        return tomllib.loads(_read(path))
    except ValueError:
        return {}


def _as_list(value: object) -> list[Any]:
    """Return a value as a list (a missing value as an empty one)."""
    return value if isinstance(value, list) else []


def _note_requirement(profile: ChainProfile, requirement: str, where: str) -> None:
    """Record the tool a requirement line names (or the linter that is not supported)."""
    name = requirement_name(requirement)
    if not name:
        return
    tool = tool_of_package(name)
    if tool:
        profile.add_name(tool, where)
    elif normalise_name(name) in UNSUPPORTED_TOOLS:
        profile.add_unsupported(normalise_name(name), where)


def _note_requirements(profile: ChainProfile, items: object, where: str) -> None:
    """Record the tools named in a list of requirements (strings; a group include of a dependency group is skipped)."""
    for item in _as_list(items):
        if isinstance(item, str):
            _note_requirement(profile, item, where)


def _pyproject_dependencies(profile: ChainProfile, data: dict[str, Any]) -> None:
    """Record the tools named as dependencies in a `pyproject.toml`."""
    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    _note_requirements(
        profile, project.get("dependencies"), "pyproject.toml [project.dependencies]"
    )
    optional = project.get("optional-dependencies", {})
    for group, items in (optional.items() if isinstance(optional, dict) else []):
        _note_requirements(
            profile, items, f"pyproject.toml [project.optional-dependencies.{group}]"
        )
    groups = data.get("dependency-groups", {})
    for group, items in (groups.items() if isinstance(groups, dict) else []):
        _note_requirements(
            profile, items, f"pyproject.toml [dependency-groups.{group}]"
        )
    tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    _tool_dependencies(profile, tool)


def _tool_dependencies(profile: ChainProfile, tool: dict[str, Any]) -> None:
    """Record the tools named as dependencies in the `[tool.*]` tables of a `pyproject.toml` (hatch environments, poetry, uv, pdm) and the tables of the tools themselves."""
    envs = (
        tool.get("hatch", {}).get("envs", {})
        if isinstance(tool.get("hatch"), dict)
        else {}
    )
    for env, config in (envs.items() if isinstance(envs, dict) else []):
        if isinstance(config, dict):
            for key in ("dependencies", "extra-dependencies"):
                _note_requirements(
                    profile, config.get(key), f"pyproject.toml [tool.hatch.envs.{env}]"
                )
    poetry = tool.get("poetry", {}) if isinstance(tool.get("poetry"), dict) else {}
    tables = [poetry.get("dependencies"), poetry.get("dev-dependencies")]
    tables += [
        g.get("dependencies")
        for g in poetry.get("group", {}).values()
        if isinstance(g, dict)
    ]
    for table in tables:
        for name in table if isinstance(table, dict) else ():
            _note_requirement(profile, str(name), "pyproject.toml [tool.poetry]")
    for manager in ("uv", "pdm"):
        section = tool.get(manager, {}) if isinstance(tool.get(manager), dict) else {}
        _note_requirements(
            profile, section.get("dev-dependencies"), f"pyproject.toml [tool.{manager}]"
        )
    for name in tool:
        if name in CHAIN_TOOLS:
            profile.add_name(name, f"pyproject.toml [tool.{name}]")


def _hatch_commands(profile: ChainProfile, data: dict[str, Any]) -> None:
    """Record the commands of the hatch scripts (`[tool.hatch.envs.*.scripts]`); a script that names another script of its environment is expanded."""
    tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    envs = (
        tool.get("hatch", {}).get("envs", {})
        if isinstance(tool.get("hatch"), dict)
        else {}
    )
    for env, config in (envs.items() if isinstance(envs, dict) else []):
        scripts = config.get("scripts", {}) if isinstance(config, dict) else {}
        if not isinstance(scripts, dict):
            continue
        for name in scripts:
            for line in _expand_script(scripts, name, SCRIPT_DEPTH):
                for command in parse_command(
                    line, f"pyproject.toml [tool.hatch.envs.{env}.scripts] {name}"
                ):
                    profile.add_command(command)


def _expand_script(scripts: dict[str, Any], name: str, depth: int) -> list[str]:
    """Return the command lines of a hatch script, with the scripts it names replaced by their lines."""
    entry = scripts.get(name)
    lines = (
        [entry]
        if isinstance(entry, str)
        else [line for line in _as_list(entry) if isinstance(line, str)]
    )
    out: list[str] = []
    for line in lines:
        key = line.strip().lstrip("-").strip()
        if key in scripts and key != name and depth > 0:
            out.extend(_expand_script(scripts, key, depth - 1))
        else:
            out.append(line)
    return out


def _requirement_files(profile: ChainProfile, root: Path) -> None:
    """Record the tools named in the requirements files and the `Pipfile` of the folder."""
    seen: set[Path] = set()
    for pattern in REQUIREMENT_FILES:
        for path in sorted(root.glob(pattern))[:30]:
            if path.is_file() and path not in seen:
                seen.add(path)
                for line in _read(path).splitlines():
                    _note_requirement(profile, line, path.relative_to(root).as_posix())
    pipfile = root / "Pipfile"
    if pipfile.is_file():
        data = _toml(pipfile)
        for table in ("packages", "dev-packages"):
            for name in (
                data.get(table, {}) if isinstance(data.get(table), dict) else ()
            ):
                _note_requirement(profile, str(name), "Pipfile")


def _ini_files(profile: ChainProfile, root: Path) -> None:
    """Record the tools with a section in `setup.cfg` or `tox.ini`, the requirements of their extras and the commands of tox."""
    for rel in INI_FILES:
        path = root / rel
        if not path.is_file():
            continue
        parser = configparser.RawConfigParser(strict=False, interpolation=None)
        try:
            parser.read_string(_read(path))
        except configparser.Error:
            continue
        for section in parser.sections():
            _ini_section(profile, parser, section, f"{rel} [{section}]")


def _ini_section(
    profile: ChainProfile,
    parser: configparser.RawConfigParser,
    section: str,
    where: str,
) -> None:
    """Record what one section of an ini file names: a tool by the section's name, requirements, tox commands."""
    for pattern, tool in INI_SECTIONS:
        if pattern.search(section.lower()):
            profile.add_name(tool, where)
    for key in ("deps", "extras_require", "dev"):
        if parser.has_option(section, key):
            for line in parser.get(section, key).splitlines():
                _note_requirement(profile, line.strip(), where)
    if parser.has_option(section, "commands"):
        for line in parser.get(section, "commands").splitlines():
            for command in parse_command(line, where):
                profile.add_command(command)


def _tool_files(profile: ChainProfile, root: Path) -> None:
    """Record the tools that have a configuration file of their own in the folder."""
    for name, tool in TOOL_FILES.items():
        if (root / name).is_file():
            profile.add_name(tool, name)


def _noxfile(profile: ChainProfile, root: Path) -> None:
    """Record the commands and installs of a `noxfile.py` (`session.run("bandit", ...)`, `session.install("pylint")`)."""
    path = root / "noxfile.py"
    if not path.is_file():
        return
    try:
        tree = ast.parse(_read(path))
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        words = [
            a.value
            for a in node.args
            if isinstance(a, ast.Constant) and isinstance(a.value, str)
        ]
        if node.func.attr in {"run", "run_always", "run_install"} and words:
            for command in parse_command(
                " ".join(shlex.quote(w) for w in words), "noxfile.py"
            ):
                profile.add_command(command)
        elif node.func.attr == "install":
            for word in words:
                _note_requirement(profile, word, "noxfile.py")


def _makefile(profile: ChainProfile, root: Path) -> None:
    """Record the commands of the recipes of the targets named in `MAKE_TARGETS` in a `Makefile` (a `$(MAKE) other` line is followed once)."""
    text = _read(root / "Makefile")
    if not text:
        return
    recipes: dict[str, list[str]] = {}
    current = ""
    for line in text.splitlines():
        head = re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", line)
        if head and not line.startswith("\t"):
            current = head.group(1)
            recipes.setdefault(current, [])
        elif line.startswith("\t") and current:
            recipes[current].append(line.strip())
    for target in MAKE_TARGETS:
        for line in recipes.get(target, []):
            again = re.match(r"^[@-]*\$\(MAKE\)\s+(\S+)", line)
            lines = recipes.get(again.group(1), []) if again else [line]
            for one in lines:
                for command in parse_command(one, f"Makefile {target}"):
                    profile.add_command(command)


def _pre_commit_hook(profile: ChainProfile, hook: str, args: list[str]) -> None:
    """Record one hook of the pre-commit configuration when it runs a tool of the chain (or one the gate does not run)."""
    tool = {"ruff-check": "ruff"}.get(hook, hook)
    if tool in CHAIN_TOOLS and tool != "ruff-format":
        profile.add_name(tool, ".pre-commit-config.yaml")
        options, _paths = split_arguments(tool, args)
        profile.add_command(
            ToolCommand(tool, tuple(options), (), ".pre-commit-config.yaml")
        )
    elif normalise_name(hook) in UNSUPPORTED_TOOLS:
        profile.add_unsupported(normalise_name(hook), ".pre-commit-config.yaml")


def _hook_arguments(
    line: str, args: list[str], *, collecting: bool, in_hook: bool
) -> tuple[list[str], bool]:
    """Read one line of a hook's `args`: the arguments so far and whether the following lines are still list items."""
    inline = re.match(r"^args:\s*\[(.*)\]\s*$", line)
    if inline and in_hook:
        return [
            a.strip().strip("'\"") for a in inline.group(1).split(",") if a.strip()
        ], collecting
    if re.match(r"^args:\s*$", line):
        return args, True
    if collecting and line.startswith("- "):
        return [*args, line[2:].strip().strip("'\"")], True
    if collecting and line and not line.startswith("#"):
        return args, False
    return args, collecting


def _pre_commit(profile: ChainProfile, root: Path) -> None:
    """Record the hooks of `.pre-commit-config.yaml` that run a tool of the chain (a simple reading of the lines: no YAML library)."""
    hook = ""
    args: list[str] = []
    collecting = False
    for raw in _read(root / ".pre-commit-config.yaml").splitlines():
        line = raw.strip()
        found = re.match(r"^-?\s*id:\s*([\w.-]+)", line)
        if found:
            if hook:
                _pre_commit_hook(profile, hook, args)
            hook, args, collecting = found.group(1), [], False
            continue
        args, collecting = _hook_arguments(
            line, args, collecting=collecting, in_hook=bool(hook)
        )
    if hook:
        _pre_commit_hook(profile, hook, args)


def detect(root: Path) -> ChainProfile:
    """Return what the project names: tools, commands of its check scripts, linters the gate does not run. Only files are read."""
    profile = ChainProfile()
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = _toml(pyproject)
        _pyproject_dependencies(profile, data)
        _hatch_commands(profile, data)
    _requirement_files(profile, root)
    _ini_files(profile, root)
    _tool_files(profile, root)
    _noxfile(profile, root)
    _makefile(profile, root)
    with contextlib.suppress(OSError):
        _pre_commit(profile, root)
    return profile
