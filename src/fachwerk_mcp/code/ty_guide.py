# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The texts about the requirement ty: the report of `fachwerk` with the topic `status`, the answer of a refused tool and the instructions for the language model (manual topic `setup`).

One source: `instructions` builds the instructions from what the server found in the project (`ty_probe.ProjectFacts`); the first refused call of a session answers with
them, `fachwerk` with the topic `setup` returns the same text, and without a project (`GENERIC_GUIDE`) they hold the general part only.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fachwerk_mcp.code import ty_probe
from fachwerk_mcp.code.env import KIND_NAMES
from fachwerk_mcp.code.ty_setup import BLOCKED, RULE_CONCEPTS, TESTED_TY, is_django

if TYPE_CHECKING:
    from fachwerk_mcp.code.ty_setup import TySetup

PYPROJECT_EXAMPLE: Final = """[tool.ty.rules]
# a configuration that proved itself: everything off, the rules the gate passes on as advice on
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
unknown-argument = "error"
not-callable = "error"
# no `environment` needed when the project has a `.venv` (ty finds it); the Python version comes from `requires-python`
"""
TY_TOML_EXAMPLE: Final = """[rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
unknown-argument = "error"
not-callable = "error"

[environment]
python = ".venv"             # only when ty does not find the environment itself
"""

REQUIREMENTS: Final = (
    "Requirements (the server brings its own ty and needs no ty configuration; what is listed here is what can still be missing):\n"
    "One project root is one project with one interpreter. Repositories with several independent packages (monorepos) are not supported. "
    "`requires-python` (or `python_requires`) is read from the project root.\n"
    "1. A ty program: the one in the environment of the project interpreter (its scripts folder) comes first, so a version the project pins is the one that runs; "
    "else the ty installed with the server, else the one on PATH. Whichever it is, the server starts it with the environment of the project interpreter, so ty knows the packages of the project.\n"
    "2. A ty configuration is optional: with none, ty runs with its defaults, which report everything the server uses. A configuration of the project (`ty.toml`, or `[tool.ty]` in `pyproject.toml`) is respected.\n"
    "3. ty finds the environment of the project: the project interpreter is found (`fachwerk` with the topic `info` names it), or `environment.python` is set in the ty configuration; "
    "ty needs the environment with the dependencies of the project in their pinned versions; never write `src.root` in a configuration (ty stops with `unknown field root`).\n"
    "4. The rules for a missing attribute, a missing argument, too many arguments and an import that cannot be resolved are not set to `ignore` "
    "(rule names of the installed version: `ty explain rule`; for example `missing-attribute` or `unresolved-attribute`, `missing-argument`, `too-many-positional-arguments`, "
    "`import-not-found` or `unresolved-import`). The rules for the attribute of an optional value (`missing-union-attribute`), a name that is not in a module (`missing-module-member`), "
    "a keyword argument that does not exist (`unknown-argument`) and a call of a value that is not callable (`not-callable`) are reported when they are on and may be off. "
    'A configuration with `all = "ignore"` and exactly these rules set to `error` is enough. '
    "An `[[overrides]]` entry may switch rules off for test files (every `include` pattern names tests); for other files it counts like a switch-off in `[rules]`.\n"
    "5. The target Python version is the one of the project interpreter. With a `pyproject.toml`, ty reads `requires-python` from it when the configuration sets none (set `requires-python` if it is missing). "
    "Without one, set `python-version` in the ty configuration (see the section on a project without `pyproject.toml`)."
)
PROCEDURE: Final = (
    "What the language model does (with the user):\n"
    "1. Check the facts above against the project. Is the interpreter the right one? With a wrong interpreter ty reports hundreds of findings instead of none. "
    "The server looks for the interpreter in the project folder (`.venv`, `venv`, `env`, `.conda`) and in the usual places of the environment tools. "
    'A venv elsewhere is not found by itself: propose it with `config` (`changes`: `{"python": "<absolute path of the interpreter>"}`, with a `reason`). '
    "The user decides: the proposal waits until they confirm it (a question of the client, or `fachwerk-mcp config approve <id>` on the command line). "
    "Choosing the interpreter is the decision of the user, not of the language model.\n"
    "2. Put the decisions above to the user, one concrete question each with the proposed answer. Install and write only after the answers. Nothing system wide, never `pip install -e`.\n"
    "3. Only when the project wants to pin ty: install it in the chosen environment with the command that fits the tool of the project. In any case make sure all development, test and documentation dependencies are installed in the project environment: "
    "when packages are missing, ty reports many `import-not-found`. A fresh venv often has no setuptools or pip: then `setup.py` is reported with `import-not-found` for `setuptools`. "
    "That is a gap of the environment, not of the project; install setuptools there. The version named above is the one this server was tested with; `pip index versions ty` lists newer ones. "
    "Do not use a newer version without telling the user.\n"
    "4. Write a ty configuration only when there is a reason (a required rule that is switched off, `extra-paths`, Django). Tell the user that existing `# type: ignore[code]` comments with a mypy code are not "
    "honoured by ty (only a bare `# type: ignore` is), so ty can report things on code that did not change; the gate reports only findings a change brought new.\n"
    "5. Call `fachwerk` with the topic `status`. It lists what is still missing and, once ty is set up, runs `ty check` over the project: unresolved imports show an incomplete environment, and it sorts them: modules of the project itself (the folder for `extra-paths`) and packages that are not installed (install them, or ask the user whether the rule is switched off for the files that import them). "
    "Do not run `ty check` by hand to find out: ty takes the environment from `VIRTUAL_ENV` when it is set, so a shell with another environment gives other findings. If you must, pass the project interpreter: `ty check --python <interpreter>`. "
    "The server works as soon as it reports everything as present, without a restart: `fachwerk` with the topics `info`, `status`, `setup`, `settings` and `proposals` and the tool `config` work; the other tools refuse until then.\n"
    "A change of `pyproject.toml`, `ty.toml`, `ruff.toml` or of the virtual environment restarts ty by itself (0.1 to 0.15 s); only a ty that hangs needs `fachwerk` with the topic `servers` and `restart`."
)

DEPENDENCY_GROUPS_EXAMPLE: Final = """[dependency-groups]
dev = ["ty==<version>"]
"""
SETUP_PY_EXAMPLE: Final = """from setuptools import setup

setup(
    extras_require={"dev": ["ty==<version>"]},
)
"""
DEV_DEPENDENCY: Final = (
    "ty as a development dependency (replace `<version>`; the user chooses the place):\n"
    "- uv: `uv add --dev ty==<version>`\n"
    "- poetry: `poetry add --group dev ty==<version>`\n"
    "- pip in the project venv: `<env>/bin/python -m pip install ty==<version>`\n"
    "- `requirements-dev.txt` (or the file the tests are installed from): the line `ty==<version>`\n"
    "- `pyproject.toml` with dependency groups (PEP 735):\n"
    f"{DEPENDENCY_GROUPS_EXAMPLE}"
    "- `setup.py` with extras, then install `.[dev]` into the environment:\n"
    f"{SETUP_PY_EXAMPLE}"
    "- hatch: `ty==<version>` in the `dependencies` list of the hatch environment the project interpreter belongs to (`[tool.hatch.envs.<name>]`; `hatch env find` prints its folder).\n"
)
NO_PYPROJECT_EXAMPLE: Final = """[rules]
all = "ignore"
missing-attribute = "error"
missing-union-attribute = "error"
missing-module-member = "error"
missing-argument = "error"
too-many-positional-arguments = "error"
import-not-found = "error"
unknown-argument = "error"
not-callable = "error"

[environment]
python-version = "3.12"      # the Python version of the project interpreter
"""
EXTRA_PATHS_EXAMPLE: Final = """[environment]
extra-paths = ["lib"]        # folders with package sources outside src, relative to the project root
"""
EXTRA_PATHS: Final = (
    "Package sources outside `src` (a folder that is not on the import path of ty): list it in `[environment] extra-paths` of the ty configuration "
    "(`[tool.ty.environment]` in `pyproject.toml`), else its imports are reported as `import-not-found`:\n"
    f"{EXTRA_PATHS_EXAMPLE}"
)
NO_PYPROJECT: Final = (
    "Project without pyproject.toml (a flat script project, only `setup.py` or `setup.cfg`):\n"
    "Put the ty configuration in `ty.toml` in the project root, not in `[tool.ty]`. "
    "Set the target version to the Python version of the project interpreter (`python --version`); `python_requires` of `setup.py` or `setup.cfg` is the range the project allows, "
    "the interpreter version must lie in it. `requires-python` exists only in a `pyproject.toml`, do not add one just for ty.\n"
)


DJANGO_PYPROJECT_EXAMPLE: Final = """[tool.ty.rules]
missing-union-attribute = "ignore"

[[tool.ty.overrides]]
include = ["**/tests/**", "**/test_*.py", "**/tests.py", "**/testing/**", "**/conftest.py"]
[tool.ty.overrides.rules]
missing-attribute = "ignore"
missing-argument = "ignore"
too-many-positional-arguments = "ignore"
unknown-argument = "ignore"
"""
DJANGO_TY_TOML_EXAMPLE: Final = """[rules]
missing-union-attribute = "ignore"

[[overrides]]
include = ["**/tests/**", "**/test_*.py", "**/tests.py", "**/testing/**", "**/conftest.py"]
[overrides.rules]
missing-attribute = "ignore"
missing-argument = "ignore"
too-many-positional-arguments = "ignore"
unknown-argument = "ignore"
"""
DJANGO_SECTION: Final = (
    "Django (this project looks like a Django project).\n"
    "The configuration for Django is the one shown above: django-stubs in the environment of the project (the series that matches the installed Django, never `replace-imports-with-any`), "
    "`missing-union-attribute` off, and the rules for attributes and arguments off for test files only. It replaces the all-ignore example of the general part. "
    "The commands for django-stubs are listed above next to those for ty.\n"
    "What this costs, tell the user: a typo in an ORM path (a lookup in `filter(...)`, a name in `select_related(...)`) is still not found. "
    "On code that did not change, ty reports many remaining findings with Django (measured: 77 attribute findings in a mid-size project, 804 in a large one), "
    "for example custom manager and queryset methods, `Field.choices` and false `missing-module-member` such as `from django.core.validators import ValidationError`; "
    "the gate reports only findings that a change brought new, so these do not disturb a change. "
    "With django-stubs 38 of 39 attribute errors built into test projects were found, in model, view and form classes too. "
    "Missing optional or development packages (for example psycopg2, ldap, playwright) give `import-not-found`: those are gaps of the environment. "
    "Without the environment ty reports thousands of `import-not-found` (3255 instead of 9 on one large project)."
)


def examples_text() -> str:
    """Return the two configuration examples."""
    return f"Example for pyproject.toml (an example, not a prescription):\n{PYPROJECT_EXAMPLE}\nExample for ty.toml (an example, not a prescription):\n{TY_TOML_EXAMPLE}"


CORE_GUIDE: Final = f"{REQUIREMENTS}\n\n{PROCEDURE}\n\n{EXTRA_PATHS}\n{NO_PYPROJECT}"
SETUP_GUIDE: Final = (
    f"{CORE_GUIDE}\n{examples_text()}\n{DEV_DEPENDENCY}\nExample for ty.toml without a pyproject.toml:\n{NO_PYPROJECT_EXAMPLE}"
)


#: the order in which the names of groups and extras are preferred for tools such as ty
PREFERRED_WORDS: Final = ("lint", "check", "type", "dev")
#: the most files that name an unresolved import in the report
IMPORTERS_SHOWN: Final = 3
#: the folders that ty searches for the modules of the project by itself (the root, and `src` next to it)
SEARCHED: Final = (".", "src")
#: folder names that hold sample projects, test data or code of others, not code of the project
SAMPLE_FOLDERS: Final = frozenset(
    {
        "fixture",
        "fixtures",
        "sample",
        "samples",
        "example",
        "examples",
        "testdata",
        "test_data",
        "vendor",
        "vendored",
        "third_party",
    }
)
CLOSING: Final = (
    "After setup call `fachwerk` with the topic `status`; no restart of the server is needed."
)
GENERIC_GUIDE: Final = f"{SETUP_GUIDE}\n\n{CLOSING}"
LAYOUTS: Final = {
    "pyproject": "`pyproject.toml` in the project root",
    "setup": "`setup.py` or `setup.cfg` without a `pyproject.toml`",
    "flat": "flat (no packaging files in the project root)",
}


def version_to_install(setup: TySetup) -> str:
    """Return the ty version the commands name: the one that is installed, else the one this server was tested with."""
    return setup.version or TESTED_TY


def facts_of(setup: TySetup) -> ty_probe.ProjectFacts:
    """Return what the files of the project say (nothing is started)."""
    return ty_probe.probe_project(
        setup.root, setup.searched, setup.python_kind, django=is_django(setup.root)
    )


def _interpreter_line(facts: ty_probe.ProjectFacts) -> str:
    """Return the line about the project interpreter."""
    if not facts.python or facts.python_kind == "path":
        return "- project interpreter: none found (only `python3` of the search path is left; the server looks in the project folder, in the places of the usual tools and at `FACHWERK_MCP_PYTHON`)"
    version = (
        f"Python {facts.python_version}"
        if facts.python_version
        else "Python version unknown"
    )
    kind = KIND_NAMES.get(facts.python_kind, facts.python_kind)
    return f"- project interpreter: {facts.python} ({version}; {kind})"


def _ty_line(setup: TySetup) -> str:
    """Return the line about the ty program."""
    if not setup.program:
        where = setup.searched or "no interpreter known"
        return f"- ty: not found (searched: {where}, then PATH)"
    return f"- ty: {setup.origin_text} at {setup.program}"


def _config_line(setup: TySetup) -> str:
    """Return the line about the ty configuration and the rules."""
    if not setup.config and setup.defaults:
        return f"- ty configuration: none in the project; Django is installed without django-stubs, so the server gives ty `{setup.defaults}` (Django is read as Any)"
    if not setup.config:
        return "- ty configuration: none (not needed: ty runs with its defaults, which report everything the server uses)"
    if not setup.program:
        return f"- ty configuration: {setup.config}"
    problems = [
        *(f"{name} (off)" for name in setup.ignored),
        *(
            f"{name} (off by an override for non-test files)"
            for name in setup.overridden
        ),
    ]
    rules = (
        "required rules missing: " + ", ".join(problems)
        if problems
        else "all required rules are on"
    )
    return f"- ty configuration: {setup.config}; {rules}"


def _managers_line(facts: ty_probe.ProjectFacts) -> str:
    """Return the line about the tool that manages the dependencies."""
    found = [f"{m.name} ({m.evidence})" for m in facts.managers]
    if facts.requirement_files:
        found.append(
            "requirements files: "
            + ", ".join(f"`{n}`" for n in facts.requirement_files)
        )
    if not found:
        return "- dependencies: no tool recognised (no lock file, no `[tool.*]` table, no requirements file)"
    return "- dependencies: " + "; ".join(found)


def facts_lines(setup: TySetup, facts: ty_probe.ProjectFacts) -> list[str]:
    """Return what the server found in the project, one line each (nothing was changed)."""
    target = (
        f"{facts.requires_python} ({facts.requires_source})"
        if facts.requires_python
        else "not declared (no `requires-python`, no `python_requires`)"
    )
    django = "no"
    if facts.django:
        stubs = (
            f"django-stubs {facts.stubs_version} installed"
            if facts.stubs_version
            else "django-stubs not installed"
        )
        version = facts.django_version or "version not found in the environment"
        django = f"yes (Django {version}; {stubs})"
    return [
        _interpreter_line(facts),
        _ty_line(setup),
        _config_line(setup),
        f"- target Python version: {target}",
        f"- layout: {LAYOUTS[facts.layout]}",
        _managers_line(facts),
        f"- Django: {django}",
    ]


def _requirements_file(facts: ty_probe.ProjectFacts) -> str:
    """Return the requirements file that development packages belong in: an existing one named for development or tests, else a new `requirements-dev.txt`."""
    for name in facts.requirement_files:
        if any(word in name for word in ("dev", "test")):
            return f"`{name}`"
    return "`requirements-dev.txt` (a new file)"


def preferred_group(names: tuple[str, ...]) -> str:
    """Return the group or extra that tools like ty belong in: one named for linting or checks, then for development, else the first (empty when there is none)."""
    for word in PREFERRED_WORDS:
        for name in names:
            if word in name.lower():
                return name
    return names[0] if names else ""


def _uv_command(facts: ty_probe.ProjectFacts, spec: str) -> str:
    """Return the `uv add` command that puts `spec` where the project keeps its tools: its dependency group or extra, `--dev` only when it has none."""
    if facts.dev_dependency_groups:
        return f"uv add --group {preferred_group(facts.dev_dependency_groups)} {spec}"
    if facts.dev_extras:
        return f"uv add --optional {preferred_group(facts.dev_extras)} {spec}"
    return f"uv add --dev {spec}"


def install_lines(facts: ty_probe.ProjectFacts, spec: str) -> list[str]:
    """Return the commands that install a package (`spec` such as `ty==1.1.0`) as a development dependency, one per tool the project uses."""
    names = {m.name for m in facts.managers}
    lines: list[str] = []
    if "uv" in names:
        note = (
            ""
            if shutil.which("uv")
            else " (`uv` is not on the PATH of the server: if it is missing there too, use the last line)"
        )
        lines.append(f"- uv: `{_uv_command(facts, spec)}`{note}")
    if "poetry" in names:
        lines.append(f"- poetry: `poetry add --group dev {spec}`")
    if "pdm" in names:
        lines.append(f"- pdm: `pdm add -dG dev {spec}`")
    if "hatch" in names:
        envs = ", ".join(f"`{e}`" for e in facts.hatch_envs)
        lines.append(
            f'- hatch: `"{spec}"` in the `dependencies` list of the hatch environment the project interpreter belongs to (`[tool.hatch.envs.<name>]`; environments: {envs}; `hatch env find` prints its folder)'
        )
    if "dependency groups" in names:
        group = preferred_group(facts.dev_dependency_groups) or "dev"
        lines.append(
            f'- `pyproject.toml`: add `"{spec}"` to the `{group}` group of `[dependency-groups]`, then install the group'
        )
    if facts.dev_extras and "setup.py extras" not in names:
        extra = preferred_group(facts.dev_extras)
        lines.append(
            f'- `pyproject.toml`: add `"{spec}"` to the `{extra}` extra of `[project.optional-dependencies]` (the project keeps its tools there), then install it into the environment'
        )
    if "setup.py extras" in names:
        lines.append(
            f'- `setup.py` or `setup.cfg`: add `"{spec}"` to the `dev` extra (`extras_require`), then install `.[dev]` into the environment'
        )
    if facts.requirement_files or not lines:
        lines.append(
            f"- requirements file: add the line `{spec}` to {_requirements_file(facts)}, then install it"
        )
    python = (
        facts.python
        if facts.python and facts.python_kind != "path"
        else "<interpreter>"
    )
    lines.append(
        f"- directly into the environment (nothing is recorded in the project): `{python} -m pip install {spec}`"
    )
    return lines


def django_stubs_spec(facts: ty_probe.ProjectFacts) -> str:
    """Return the requirement for django-stubs that matches the installed Django (the stubs follow the release series of Django)."""
    series = ".".join(facts.django_version.split(".")[:2])
    return (
        f"django-stubs~={series}.0"
        if series.count(".") == 1 and series[0].isdigit()
        else "django-stubs"
    )


def config_file(facts: ty_probe.ProjectFacts) -> str:
    """Return the file the ty configuration is proposed for: `pyproject.toml` when the project has one, else `ty.toml`."""
    return "pyproject.toml" if facts.has_pyproject else "ty.toml"


def config_block(facts: ty_probe.ProjectFacts) -> str:
    """Return the configuration to write, for the proposed file, with the Python version when the project declares none."""
    version = (
        ".".join(facts.python_version.split(".")[:2])
        or "<major.minor of the interpreter>"
    )
    if config_file(facts) == "pyproject.toml":
        text = DJANGO_PYPROJECT_EXAMPLE if facts.django else PYPROJECT_EXAMPLE
        if not facts.requires_python:
            text += f'\n[tool.ty.environment]\npython-version = "{version}"   # the project declares no `requires-python`\n'
        return text
    base = (
        DJANGO_TY_TOML_EXAMPLE + '\n[environment]\npython-version = "3.12"\n'
        if facts.django
        else NO_PYPROJECT_EXAMPLE
    )
    return base.replace('"3.12"', f'"{version}"')


def decisions(setup: TySetup, facts: ty_probe.ProjectFacts) -> list[str]:
    """Return the decisions that belong to the user, each with the proposed answer (ask them as concrete questions)."""
    version = version_to_install(setup)
    found = bool(facts.python) and facts.python_kind != "path"
    managed = facts.managers[0].name if facts.managers else ""
    groups = ", ".join(facts.dev_groups) or "none recognised"
    files = ", ".join(facts.requirement_files) or "none"
    items = [
        (
            "In which environment is ty installed?",
            (
                f"the project interpreter, {facts.python}"
                if found
                else "a new `.venv` in the project root (`python3 -m venv .venv` or `uv venv`), with the project installed in it"
            ),
        ),
        (
            "Is ty recorded as a development dependency?",
            (
                f"yes, with {managed} (the commands above)"
                if managed
                else "yes, in the file for development packages (the commands above)"
            ),
        ),
        (
            "Is the version pinned?",
            f"yes, exactly `ty=={version}` ({version} {'is installed' if setup.version else 'was tested with this server'}; another version may report differently)",
        ),
        ("Which file holds the ty configuration?", f"`{config_file(facts)}`"),
        (
            "Are the development, test and documentation packages of the project installed in that environment?",
            f"yes, all of them (groups and extras found: {groups}; requirements files: {files}); every missing package is an unresolved import for ty",
        ),
    ]
    if facts.django:
        items.append(
            (
                "Is django-stubs installed in that environment (it makes ty see Django models)?",
                f"yes, `{django_stubs_spec(facts)}`, matching the installed Django",
            )
        )
    return [
        f"{number}. {question} Proposed: {answer}."
        for number, (question, answer) in enumerate(items, start=1)
    ]


def instructions(setup: TySetup | None = None) -> str:
    """Return the instructions for the language model: what the server found in the project (when `setup` is given), the commands and the configuration derived from it, the decisions of the user, and the general part."""
    if setup is None:
        return GENERIC_GUIDE
    facts = facts_of(setup)
    version = version_to_install(setup)
    spec = f"ty=={version}"
    parts = [
        "What the server found in this project (nothing was changed):\n"
        + "\n".join(facts_lines(setup, facts)),
        f"Commands (proposals, the user decides where ty goes; ty {version} "
        + ("is installed" if setup.version else "was tested with this server")
        + "):\n"
        + "\n".join(install_lines(facts, spec)),
        *(
            [
                "Commands for django-stubs (the series of the installed Django; "
                + (
                    f"django-stubs {facts.stubs_version} is installed"
                    if facts.stubs_version
                    else "django-stubs is not installed"
                )
                + "):\n"
                + "\n".join(install_lines(facts, django_stubs_spec(facts)))
            ]
            if facts.django
            else []
        ),
        f"Configuration to write in `{config_file(facts)}` (a proposal):\n{config_block(facts)}",
        "Decisions that belong to the user (put each to the user as a question with the proposed answer; install and write only after the answers):\n"
        + "\n".join(decisions(setup, facts)),
        CORE_GUIDE,
    ]
    if facts.django:
        parts.append(DJANGO_SECTION)
    parts.append(CLOSING)
    return "\n\n".join(parts)


def setup_guide(setup: TySetup | None = None) -> str:
    """Return the instructions of the topic `setup` (for a project when `setup` is given)."""
    return instructions(setup)


#: the command that creates the environment, per tool that manages the dependencies (the first tool the project uses counts)
MANAGER_COMMANDS: Final = {
    "uv": "uv sync --all-extras --all-groups",
    "poetry": "poetry install",
    "pdm": "pdm install",
    "hatch": "hatch env create",
}
#: the steps after the command, for tools that keep the environment outside the project: the server cannot find it by itself, so it is named once (`fachwerk-mcp init --python`)
AFTER_COMMANDS: Final = {
    "hatch": 'fachwerk-mcp init --python "$(hatch env find)"',
}


def environment_steps(facts: ty_probe.ProjectFacts) -> list[str]:
    """Return the commands that create the environment of the project and, where the server cannot find it by itself, name it to the server; one command per line, run in the project root."""
    for manager in facts.managers:
        if manager.name in MANAGER_COMMANDS:
            after = AFTER_COMMANDS.get(manager.name)
            return [MANAGER_COMMANDS[manager.name], *([after] if after else [])]
    venv = "python3 -m venv .venv && .venv/bin/python -m pip install"
    if facts.requirement_files:
        return [f"{venv} " + " ".join(f"-r {name}" for name in facts.requirement_files)]
    if (facts.has_pyproject and facts.lists_dependencies) or facts.layout == "setup":
        extras = ",".join(facts.dev_extras)
        return [f'{venv} -e ".[{extras}]"' if extras else f"{venv} -e ."]
    return [
        "python3 -m venv .venv",
        ".venv/bin/python -m pip install <the packages your code imports>",
    ]


def install_steps(
    facts: ty_probe.ProjectFacts, python: str, names: list[str]
) -> list[str]:
    """Return the commands that put the dependencies of the project into its existing environment (`names`: the imports ty cannot find, used when the project lists no dependencies)."""
    for manager in facts.managers:
        if manager.name in MANAGER_COMMANDS:
            return [MANAGER_COMMANDS[manager.name]]
    pip = f"{python} -m pip install"
    if facts.requirement_files:
        return [f"{pip} " + " ".join(f"-r {name}" for name in facts.requirement_files)]
    if (facts.has_pyproject and facts.lists_dependencies) or facts.layout == "setup":
        extras = ",".join(facts.dev_extras)
        return [f'{pip} -e ".[{extras}]"' if extras else f"{pip} -e ."]
    return [f"{pip} {' '.join(names)}   # the import names; check the package names"]


def environment_command(facts: ty_probe.ProjectFacts) -> str:
    """Return the commands that create the environment of the project with its dependencies, for the tool the project uses (the commands run in the project root)."""
    return "; then ".join(environment_steps(facts))


def fix_lines(setup: TySetup, facts: ty_probe.ProjectFacts) -> list[str]:
    """Return one line per cause of the blocked state: what to do about it, with the command where there is one."""
    lines: list[str] = []
    if not setup.environment:
        lines.append(
            "- environment: create one for the project, in its root, with its dependencies: "
            f"`{environment_command(facts)}`. The server finds `.venv`, `venv`, `env` and `.conda` in the project folder by itself "
            "(`poetry`, `pipenv`, `conda` and `pyenv` environments too). An environment elsewhere (hatch keeps it outside the project): the user runs `fachwerk-mcp init --python <interpreter or environment folder>`, or you propose `python` with `config` and the user confirms; `FACHWERK_MCP_PYTHON` works too."
        )
    if not setup.program:
        lines.append(
            "- ty program: ty is installed together with fachwerk-mcp and was not found next to it. "
            "Install the package again in the environment that runs the server (`pip install --force-reinstall fachwerk-mcp`, or `uvx --refresh fachwerk-mcp`)."
        )
    if setup.ignored or setup.overridden:
        where = setup.config or "the ty configuration"
        named = ", ".join(
            f"{concept} ({'/'.join(RULE_CONCEPTS[concept])})"
            for concept in (*setup.ignored, *setup.overridden)
            if concept in RULE_CONCEPTS
        )
        lines.append(
            f"- rules: remove the `ignore` of these rules from {where}: {named}; or limit it to test files with an `[[overrides]]` entry whose `include` names tests. "
            "The server needs no ty configuration; deleting it is a fix too."
        )
    if setup.config_error:
        lines.append(
            "- configuration: correct it as ty says in the message under `Missing`, or delete it (ty runs with its defaults)."
        )
    return lines


def first_message(setup: TySetup) -> str:
    """Return the full answer of the first refused call: what is missing and what to do about each point, with the commands for this project (a few lines; the long instructions are the manual topic `setup`)."""
    facts = facts_of(setup)
    lines = [
        BLOCKED,
        "Missing:",
        *(f"- {item}" for item in setup.missing()),
        "",
        "How to fix it (run the commands yourself in the project root and tell the user what you ran; ask only if a command fails):",
        *fix_lines(setup, facts),
        "",
        "Then call `fachwerk` with the topic `status`; no restart of the server is needed. More: `fachwerk` with the topic `setup`.",
    ]
    return "\n".join(lines)


def blocked_state(setup: TySetup) -> tuple[str, ...]:
    """Return what identifies the state of a blocked project: when it changes, the next refused call is a first call again."""
    return (setup.program, setup.config, *setup.missing())


def short_message(setup: TySetup) -> str:
    """Return the short answer of every refused call after the first one: the points that are missing and where to read on (under 300 characters)."""
    points = []
    if not setup.program:
        points.append("ty program")
    if setup.config_error:
        points.append("valid ty configuration")
    if not setup.environment:
        points.append("environment")
    if setup.ignored or setup.overridden:
        points.append("required rules")
    return (
        f"fachwerk-mcp is not usable: ty is not set up (missing: {', '.join(points)}). "
        "The full instructions were in the first answer of this session; see `fachwerk` with the topic `status` and `fachwerk` with the topic `setup`."
    )


@dataclass(frozen=True)
class LiveChecks:
    """What ty says when it is run for `fachwerk` with the topic `status`: the sweep over the project and the environment it uses."""

    sweep: ty_probe.Sweep = field(default_factory=ty_probe.Sweep)
    #: the warning that ty uses another environment than the project interpreter (empty: the same, or not checked)
    mismatch: str = ""


def live_checks(setup: TySetup) -> LiveChecks:
    """Run ty over the project and compare its environment with the project interpreter (blocking: a few seconds at most). Nothing runs without a ty program, a configuration or when ty rejects it."""
    if not setup.program or setup.config_error:
        return LiveChecks()
    python = setup.searched if setup.python_kind != "path" else ""
    mismatch = ""
    if python:
        chosen = ty_probe.check_environment(
            setup.program, setup.root, python, config_file=setup.defaults
        )
        if (
            chosen.site_packages
            and setup.uses
            and set(chosen.site_packages) != set(setup.uses)
        ):
            mismatch = (
                f"ty uses {setup.uses[0] if setup.uses else 'no site-packages directory'}, the project interpreter is {python} (packages in {chosen.site_packages[0]}). "
                f'Set `environment.python = "{Path(python).parent.parent}"` in the ty configuration so that ty and the project use the same environment.'
            )
    return LiveChecks(
        ty_probe.sweep(setup.program, setup.root, python, setup.defaults), mismatch
    )


def _names_row(setup: TySetup) -> str:
    """Return the row about the version of ty and the rule names it knows."""
    if not setup.program:
        return "ty version: unknown (no ty program)"
    if not setup.names_known:
        return f"ty version: {setup.version or 'unknown'}; rule names: not available (`ty explain rule` gave nothing)"
    total = len(RULE_CONCEPTS)
    if not setup.unknown_concepts:
        return f"ty version: {setup.version}; rule names: all {total} known"
    return (
        f"ty version: {setup.version}; rule names: {total - len(setup.unknown_concepts)} of {total} known, "
        "this ty has no rule for: " + ", ".join(setup.unknown_concepts)
    )


def unresolved_rows(root: Path, sweep: ty_probe.Sweep) -> list[str]:
    """Return the rows that sort the unresolved imports: modules of the project itself (a folder for `extra-paths`), sample and fixture folders (to exclude), and packages that are not installed (install, or switch the rule off for the files that import them)."""
    names = [name for name, _ in sweep.modules if name]
    own = ty_probe.find_modules(root, names)
    searched = {name: folder for name, folder in own.items() if folder in SEARCHED}
    outside = {name: folder for name, folder in own.items() if folder not in SEARCHED}
    importers = {
        name: [_relative(root, path) for path in paths]
        for name, paths in sweep.importers
    }
    samples = sorted(
        {
            folder
            for files in importers.values()
            for file in files
            if (folder := sample_folder(file))
        }
    )
    rows: list[str] = []
    if outside:
        folders = sorted(set(outside.values()))
        listed = ", ".join(f'"{folder}"' for folder in folders)
        rows.append(
            f"unresolved, but modules of the project itself: {', '.join(sorted(outside))} (in {', '.join(f'`{f}`' for f in folders)}). "
            "They lie in folders that ty does not search: a script finds its sibling modules because its own folder is on `sys.path` when it runs, ty does not know that. "
            f"Add the folders to the environment settings of ty, `extra-paths = [{listed}]` (`[tool.ty.environment]` in `pyproject.toml`, `[environment]` in `ty.toml`)."
        )
    if searched:
        rows.append(
            f"unresolved although they lie where ty searches (the project root and `src`): {', '.join(sorted(searched))}. "
            "Look at the package itself (a folder without `__init__.py`, a name that differs from the folder) and at `src.root` in the ty configuration."
        )
    if samples:
        listed = ", ".join(f'"{folder}"' for folder in samples)
        rows.append(
            f"unresolved imports in sample or fixture folders: {', '.join(f'`{f}`' for f in samples)}. "
            "Sample projects, test data and code of others are not code of this project: ask the user, and exclude them from ty instead of installing their packages, "
            f"`exclude = [{listed}]` (`[tool.ty.src]` in `pyproject.toml`, `[src]` in `ty.toml`)."
        )
    missing = [
        name
        for name in names
        if name not in own
        and any(not sample_folder(file) for file in importers.get(name, [""]))
    ]
    if missing:
        parts: list[str] = []
        for name in missing[: ty_probe.NAMES_LIMIT]:
            files = [f for f in importers.get(name, []) if not sample_folder(f)]
            shown = ", ".join(files[:IMPORTERS_SHOWN])
            more = len(files) - IMPORTERS_SHOWN
            tail = f" and {more} more" if more > 0 else ""
            parts.append(f"{name} (imported in {shown}{tail})")
        more_names = len(missing) - ty_probe.NAMES_LIMIT
        rest = f"; and {more_names} more" if more_names > 0 else ""
        rows.append(
            "unresolved and not part of the project, so packages that are not installed: "
            + "; ".join(parts)
            + rest
            + ". Install them in the environment (development, test and documentation packages). "
            "Ask the user about those that are missing on purpose (an optional dependency, a script that needs a package nobody installs): "
            'switch the rule off for the files that import them only, with an `[[overrides]]` entry (`include = [<files>]`, `[overrides.rules]` `import-not-found = "ignore"`).'
        )
    return rows


def sample_folder(relative: str) -> str:
    """Return the folder up to and including the first one named like sample or fixture data on the way to a file (empty when there is none)."""
    parts = Path(relative).parts[:-1]
    for number, part in enumerate(parts, start=1):
        if part.lower() in SAMPLE_FOLDERS:
            return "/".join(parts[:number])
    return ""


def _relative(root: Path, path: str) -> str:
    """Return a path relative to the project root when it lies below it, else as it is."""
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return path


def _sweep_rows(setup: TySetup, live: LiveChecks) -> list[str]:
    """Return the rows about the sweep over the project and the environment (what is incomplete in it)."""
    sweep = live.sweep
    rows: list[str] = []
    if live.mismatch:
        rows.append(f"WARNING environment: {live.mismatch}")
    if not sweep.ran:
        reason = (
            sweep.reason
            or "needs the ty program, a configuration ty accepts and the environment"
        )
        rows.append(
            f"environment: {'found' if setup.environment else 'MISSING'}; ty check over the project: not run ({reason})"
        )
        return rows
    if sweep.error:
        rows.append(
            f"ty check over the project: ty does not accept the configuration:\n{sweep.error}"
        )
        return rows
    if sweep.unresolved:
        rows.append(
            f"environment: incomplete ({sweep.unresolved} unresolved imports in {len(sweep.modules)} modules, sorted below)"
        )
        rows.extend(unresolved_rows(setup.root, sweep))
    else:
        rows.append("environment: found, no unresolved imports")
    rows.append(
        f"ty check over the project: {sweep.total} findings of the configured rules in {ty_probe.SWEEP_SECONDS:g} s at most, {sweep.unresolved} of them unresolved imports"
        + (
            "; the gate reports only findings that a change brings new, the others stay as they are"
            if sweep.total > sweep.unresolved
            else ""
        )
    )
    rows.extend(
        f"ty warning about the configuration: {line}" for line in sweep.warnings
    )
    return rows


def status_text(setup: TySetup, live: LiveChecks | None = None) -> str:
    """Return the report of `fachwerk` with the topic `status`: each point of the requirement, present or missing, what ty found in the project (`live`), and the list of what is missing."""
    live = live or LiveChecks()
    if not setup.program:
        rules = "unknown (no ty program)"
    elif setup.ignored or setup.overridden:
        rules = "NO, switched off: " + ", ".join([*setup.ignored, *setup.overridden])
    else:
        rules = "yes (" + ", ".join(setup.rules) + ")"
    environment = f"environment: {'found' if setup.environment else 'MISSING (no project interpreter found, no environment in the ty configuration)'}"
    rows = [
        f"ty program: {'found, ' + setup.origin_text + ' (' + setup.program + ')' if setup.program else 'MISSING (searched: ' + (setup.searched or 'no interpreter known') + ', then PATH)'}",
        _names_row(setup),
        f"ty configuration: {setup.config or ('none in the project; Django is installed without django-stubs, so the server gives ty ' + setup.defaults + ' (Django is read as Any: models and managers raise no false findings; install django-stubs to have them checked)' if setup.defaults else 'none (not needed, ty runs with its defaults)')}",
        environment,
        f"rules active: {rules}",
    ]
    if setup.ready:
        extra = _sweep_rows(setup, live)
        if any(row.startswith("environment") for row in extra):
            rows.remove(environment)
        if not live.sweep.ran:
            extra.append(
                "Found means program, environment and rules; whether all development packages are installed was not checked."
            )
        return "\n".join(
            ["ty is set up: the server is usable for this project.", *rows, *extra]
        )
    return "\n".join(
        [
            "ty is NOT set up: the server refuses its tools until this is fixed.",
            *rows,
            "Missing:",
            *(f"- {item}" for item in setup.missing()),
            "Instructions: `fachwerk` with the topic `setup`.",
        ]
    )
