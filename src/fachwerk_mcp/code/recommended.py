# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The recommended policy: one data file (`data/recommended/policy.toml`) rendered into the configuration files of the tools.

The tools run with a configuration the server writes into its own cache folder (never into the project): `ruff --config`, `flake8 --config`, `pylint --rcfile`,
`bandit -c`, `mypy --config-file`, `black` with a config path. What a policy decides (rules, ignores, skip lists, severity, strictness) comes from the data file only; what a tool
cannot work without comes from the project (`Facts`): the Python version, the source folders, the names of the project's own packages, and for mypy the plugins, the search
path and the modules whose stubs are missing.

A file belongs to an *area* (`src` or `tests`, `area_of`); the data file says what the area `tests` is not held to. One set of files is rendered per area.
"""

from __future__ import annotations

import configparser
import contextlib
import fnmatch
import hashlib
import json
import re
import tempfile
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

POLICY_FILE = "data/recommended/policy.toml"
AREAS = ("src", "tests")
#: the keys of a project's mypy configuration a type check cannot do without
MYPY_CARRIED = (
    "mypy_path",
    "plugins",
    "namespace_packages",
    "explicit_package_bases",
    "python_version",
)
#: folders of a project that hold no package of its own
NOT_PACKAGES = frozenset(
    {
        "tests",
        "test",
        "docs",
        "doc",
        "tools",
        "scripts",
        "build",
        "dist",
        "examples",
        "node_modules",
    }
)
PYTHON_FLOOR = re.compile(r"(?:>=|~=|==)\s*(\d+\.\d+)")


def load_policy() -> dict[str, Any]:
    """Return the recommended policy (the parsed data file of the package)."""
    text = (
        resources.files("fachwerk_mcp.code")
        .joinpath(POLICY_FILE)
        .read_text(encoding="utf-8")
    )
    return tomllib.loads(text)


def policy_version() -> str:
    """Return the version number of the recommended policy (part of the key of cached baseline results)."""
    return str(load_policy().get("policy_version", 0))


def area_of(rel: str, policy: dict[str, Any] | None = None) -> str:
    """Return the area of a file: `tests` when a folder of its path or its name matches the area in the policy, else `src`."""
    spec = (policy or load_policy()).get("areas", {}).get("tests", {})
    path = Path(rel)
    if any(part in spec.get("folders", ()) for part in path.parts[:-1]):
        return "tests"
    if any(fnmatch.fnmatch(path.name, pattern) for pattern in spec.get("names", ())):
        return "tests"
    return "src"


@dataclass(frozen=True)
class Facts:
    """What the tools need from the project: Python version, source folders, own packages, and the type-check settings that cannot be left out."""

    python_version: str = ""
    source_roots: tuple[str, ...] = ()
    first_party: tuple[str, ...] = ()
    mypy: dict[str, Any] = field(default_factory=dict)
    mypy_ignore_missing: tuple[str, ...] = ()

    def digest(self) -> str:
        """Return a short hash of the facts (part of the folder name of the rendered files)."""
        return hashlib.sha256(
            json.dumps(
                [
                    self.python_version,
                    self.source_roots,
                    self.first_party,
                    self.mypy,
                    self.mypy_ignore_missing,
                ],
                sort_keys=True,
            ).encode(),
        ).hexdigest()[:10]


def _python_floor(pyproject: dict[str, Any]) -> str:
    """Return the lowest Python version the project supports (`3.11` for `>=3.11`), empty when it names none."""
    spec = (
        pyproject.get("project", {}).get("requires-python", "")
        if isinstance(pyproject.get("project"), dict)
        else ""
    )
    found = PYTHON_FLOOR.search(str(spec))
    return found.group(1) if found else ""


def _packages(folder: Path) -> list[str]:
    """Return the names of the packages that lie directly in a folder (a folder with `__init__.py`, or a plain module)."""
    names: list[str] = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return names
    for entry in entries:
        name = entry.name
        if (
            name.startswith((".", "_"))
            or name in NOT_PACKAGES
            or (not name.isidentifier() and not name.endswith(".py"))
        ):
            continue
        if entry.is_dir() and (entry / "__init__.py").is_file():
            names.append(name)
        elif entry.is_file() and name.endswith(".py"):
            names.append(name[:-3])
    return names


def _mypy_settings(
    root: Path, tool: dict[str, Any]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Return the settings of the project's mypy configuration that stay (`MYPY_CARRIED`) and the modules it lets be missing (`ignore_missing_imports` per module)."""
    table = tool.get("mypy")
    carried: dict[str, Any] = {}
    missing: list[str] = []
    if isinstance(table, dict) and table:
        carried = {key: table[key] for key in MYPY_CARRIED if key in table}
        for override in (
            table.get("overrides", [])
            if isinstance(table.get("overrides"), list)
            else []
        ):
            if (
                isinstance(override, dict)
                and override.get("ignore_missing_imports") is True
            ):
                modules = override.get("module", [])
                missing.extend(
                    [modules] if isinstance(modules, str) else [str(m) for m in modules]
                )
        return carried, tuple(sorted(set(missing)))
    for name in ("mypy.ini", ".mypy.ini"):
        parser = configparser.RawConfigParser(strict=False)
        with contextlib.suppress(OSError, configparser.Error):
            parser.read_string((root / name).read_text(encoding="utf-8"))
            if parser.has_section("mypy"):
                carried = {
                    key: parser.get("mypy", key)
                    for key in MYPY_CARRIED
                    if parser.has_option("mypy", key)
                }
            for section in parser.sections():
                if section.startswith("mypy-") and parser.getboolean(
                    section, "ignore_missing_imports", fallback=False
                ):
                    missing.extend(
                        m.strip() for m in section.removeprefix("mypy-").split(",")
                    )
            break
    return carried, tuple(sorted(set(missing)))


def detect_facts(root: Path, tool: dict[str, Any] | None = None) -> Facts:
    """Return what the tools need from the project, read from its files (no command of the project is run)."""
    try:
        pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pyproject = {}
    roots: list[str] = []
    packages = _packages(root)
    if (root / "src").is_dir():
        source = _packages(root / "src")
        if source:
            roots.append("src")
            packages = [*source, *(p for p in packages if p not in source)]
    carried, missing = _mypy_settings(
        root, tool if tool is not None else pyproject.get("tool", {})
    )
    version = _python_floor(pyproject)
    return Facts(version, tuple(roots), tuple(packages[:40]), carried, missing)


# --------------------------------------------------------------------------------------------------------------------------- writing the files
def toml_value(value: object) -> str:
    """Return a value in TOML syntax (string, number, boolean, list of those)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    return json.dumps(str(value))


def toml_dumps(table: dict[str, Any], prefix: str = "") -> str:
    """Return a table as TOML text: the plain values first, then the sub tables."""
    lines = [
        f"{key} = {toml_value(value)}"
        for key, value in table.items()
        if not isinstance(value, dict)
    ]
    out = "\n".join(lines) + ("\n" if lines else "")
    for key, value in table.items():
        if isinstance(value, dict):
            name = f"{prefix}.{key}" if prefix else key
            out += f"\n[{name}]\n" + toml_dumps(value, name)
    return out


def _ruff(policy: dict[str, Any], facts: Facts, area: str, root: Path) -> str:
    """Return `ruff.toml` for an area."""
    section = json.loads(json.dumps(policy["ruff"]))  # a copy
    lint = section.setdefault("lint", {})
    if area != "src":
        lint["ignore"] = [
            *lint.get("ignore", []),
            *section.get("areas", {}).get(area, {}).get("ignore", []),
        ]
    section.pop("areas", None)
    if facts.python_version:
        section["target-version"] = "py" + facts.python_version.replace(".", "")
    section["src"] = [str(root / r) for r in facts.source_roots] or [str(root)]
    if facts.first_party:
        lint.setdefault("isort", {})["known-first-party"] = list(facts.first_party)
    return toml_dumps(section)


def _flake8(policy: dict[str, Any]) -> str:
    """Return the flake8 configuration."""
    lines = ["[flake8]"]
    for key, value in policy["flake8"].items():
        lines.append(f"{key} = {','.join(value) if isinstance(value, list) else value}")
    return "\n".join(lines) + "\n"


def _pylint(policy: dict[str, Any], facts: Facts, area: str) -> str:
    """Return the pylint rcfile for an area."""
    sections = json.loads(json.dumps(policy["pylint"]))
    areas = sections.pop("areas", {})
    sections["messages control"]["disable"] = [
        *sections["messages control"].get("disable", []),
        *(areas.get(area, {}).get("disable", []) if area != "src" else []),
    ]
    main = sections.setdefault("main", {})
    if facts.python_version:
        main["py-version"] = facts.python_version
    if facts.source_roots:
        main["source-roots"] = list(facts.source_roots)
    lines: list[str] = []
    for name, options in sections.items():
        lines.append(f"[{name.upper()}]")
        lines.extend(
            f"{key} = {','.join(map(str, value)) if isinstance(value, list) else value}"
            for key, value in options.items()
        )
        lines.append("")
    return "\n".join(lines)


def _bandit(policy: dict[str, Any], area: str) -> str:
    """Return the bandit configuration (a `pyproject.toml` style file) for an area."""
    skips = (
        policy["bandit"]
        .get("areas", {})
        .get(area, {})
        .get("skips", policy["bandit"]["skips"])
        if area != "src"
        else policy["bandit"]["skips"]
    )
    return toml_dumps({"tool": {"bandit": {"skips": skips}}})


def _mypy(policy: dict[str, Any], facts: Facts) -> str:
    """Return the mypy configuration: the strict policy and what the project's own type check cannot do without."""
    section = dict(policy["mypy"])
    section.update(facts.mypy)
    if "python_version" not in section and facts.python_version:
        section["python_version"] = facts.python_version
    lines = ["[mypy]"]
    for key, value in section.items():
        shown = ", ".join(map(str, value)) if isinstance(value, list) else value
        lines.append(f"{key} = {shown}")
    for module in facts.mypy_ignore_missing:
        lines.extend(["", f"[mypy-{module}]", "ignore_missing_imports = True"])
    return "\n".join(lines) + "\n"


def _isort(policy: dict[str, Any], facts: Facts, root: Path) -> str:
    """Return the isort configuration (a `.isort.cfg` style file)."""
    lines = [
        "[settings]",
        *(f"{key} = {value}" for key, value in policy["isort"].items()),
    ]
    if facts.first_party:
        lines.append(f"known_first_party = {','.join(facts.first_party)}")
    lines.append(
        "src_paths = " + ",".join(str(root / r) for r in (*facts.source_roots, ""))
    )
    return "\n".join(lines) + "\n"


def _black(policy: dict[str, Any]) -> str:
    """Return the black configuration."""
    return toml_dumps({"tool": {"black": dict(policy["black"])}})


def render(
    root: Path, facts: Facts, area: str, base: Path | None = None
) -> dict[str, Path]:
    """Write the configuration files of the recommended policy for an area (once; the folder name holds the hash of what is in them) and return the file of each tool.

    `base` is the cache folder of the server (the files lie below it, never in the project); without it the temporary folder is used.
    """
    policy = load_policy()
    area = area if area in AREAS else "src"
    folder = (
        base or Path(tempfile.gettempdir()) / "fachwerk-mcp-recommended"
    ) / "recommended"
    texts = {
        "ruff": ("ruff.toml", _ruff(policy, facts, area, root)),
        "flake8": ("flake8.ini", _flake8(policy)),
        "pylint": ("pylintrc", _pylint(policy, facts, area)),
        "bandit": ("bandit.toml", _bandit(policy, area)),
        "mypy": ("mypy.ini", _mypy(policy, facts)),
        "black": ("black.toml", _black(policy)),
        "isort": ("isort.cfg", _isort(policy, facts, root)),
    }
    digest = hashlib.sha256(json.dumps(texts, sort_keys=True).encode()).hexdigest()[:12]
    target = folder / digest / area
    found: dict[str, Path] = {}
    with contextlib.suppress(OSError):
        target.mkdir(parents=True, exist_ok=True)
    for tool, (name, text) in texts.items():
        path = target / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)
        found[tool] = path
    return found
