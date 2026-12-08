# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp doctor`: check that the installation works for a project and say what to do about each problem.

The checks look at the installation (ruff, ty, the Python that runs the server), at the project (its environment, whether ty finds its packages) and start the server
once over stdio the way a client does. Nothing in the project is changed.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, get_default_environment

from fachwerk_mcp import __version__, provenance
from fachwerk_mcp.clients import config_lines, editor_python, install
from fachwerk_mcp.code import hatch_envs, light, ty_guide, ty_probe, ty_setup
from fachwerk_mcp.code.env import (
    KIND_NAMES,
    broken_environments,
    project_environment,
    skipped_project_environment,
)
from fachwerk_mcp.lsp import config as lsp_config

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fachwerk_mcp.code.env import PythonEnv
    from fachwerk_mcp.storage.dirs import Dirs

#: the note when the start of the server is not part of the checks
START_SKIPPED: Final = "the start of the server was not checked (--no-start)"
#: why hatch is not run by itself, and what lets it run
HATCH_CONSENT: Final = (
    "hatch reads the configuration of the project and can run the code of its plugins, "
    "so it is run only when you ask: `fachwerk-mcp doctor --hatch`"
)
OK: Final = "ok"
#: something that is not wrong but was not checked or is not done (no client found, the start skipped, a client not connected)
NOTE: Final = "note"
WARN: Final = "warn"
FAIL: Final = "FAIL"
#: the variables a client does not pass on but that decide which settings and which Python the server finds (the start check passes them on)
PASSED_ON: Final = (
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "XDG_CACHE_HOME",
    "FACHWERK_MCP_PYTHON",
    "VIRTUAL_ENV",
)
START_SECONDS: Final = 60.0
#: the most unresolved packages named in one line
NAMES_SHOWN: Final = 8
#: the folders whose imports do not count as imports of the project itself: a package that only they import is a note, not a warning
SIDE_FOLDERS: Final = ("tests", "test", "doc", "docs")
#: files that only tests or tooling use
SIDE_FILES: Final = ("conftest.py", "noxfile.py")
#: the names of the tools that 0.3.0 removed: a hook or an allow list of Claude Code that still names one of them does not match any tool
REMOVED_TOOLS: Final = re.compile(
    r"(?<![A-Za-z0-9])(code_(outline|find_symbol|read_symbol|find_references|find_implementations|read_file"
    r"|read_library_source|find_strings|project_overview|check_changed|lsp_\w+|restart_language_server)"
    r"|mcp__\w+__(server_info|setup_status|fachwerk_info|config_get|config_status|config_propose))\b"
)
#: the files of Claude Code that may name tools, relative to the project (and to the home folder, for the first)
SETTINGS_FILES: Final = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/hooks/prefer_symbols.py",
)
#: the most removed names listed in one line
REMOVED_SHOWN: Final = 4
#: files whose presence in the project folder shows a Python project
PROJECT_FILES: Final = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "Pipfile",
    "manage.py",
)
#: how deep below the project folder a `.py` file shows a Python project, and the folders that are not looked into
PROJECT_DEPTH: Final = 3
SKIPPED_FOLDERS: Final = frozenset({"venv", "env", "node_modules", "site-packages"})
#: the lines of ty's own message that are shown
DETAIL_LINES: Final = 12
#: how many folders above a folder are searched for the project it belongs to
LEVELS_UP: Final = 3
PACKAGING_FILES: Final = ("pyproject.toml", "setup.py", "setup.cfg")
#: the indent of the lines below a check in the report
INDENT: Final = " " * 7


#: the commands of this program as they are named in advice
SUBCOMMANDS: Final = (
    "init|doctor|remove|config|gate|print-config|serve|stdio|token|measure|calls"
)
ADVISED: Final = re.compile(
    rf"(?<!uvx )(?<![\w/.-])fachwerk-mcp (?=(?:{SUBCOMMANDS})\b)"
)


def runnable(text: str) -> str:
    """Return `text` with the commands of this program written so that they run on this machine: a user who started it with `uvx fachwerk-mcp ...` has no `fachwerk-mcp` on the search path, so advice that says `fachwerk-mcp init` would fail for them."""
    if shutil.which("fachwerk-mcp") is not None or shutil.which("uvx") is None:
        return text
    return ADVISED.sub("uvx fachwerk-mcp ", text)


@dataclass(frozen=True)
class Check:
    """One entry of the report: the finding (its first line is the headline) and the steps that fix it, one command or sentence each (commands of this program are written so that they run on this machine, see `runnable`)."""

    status: str
    text: str
    fix: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Write the commands in the text and the steps so that they run here."""
        object.__setattr__(self, "text", runnable(self.text))
        object.__setattr__(self, "fix", tuple(runnable(step) for step in self.fix))


def looks_like_python_project(root: Path) -> bool:
    """Tell whether a folder looks like a Python project: a packaging or requirements file, or a `.py` file near the top."""
    if any((root / name).is_file() for name in PROJECT_FILES):
        return True
    if any(root.glob("requirements*.txt")):
        return True
    for current, folders, files in os.walk(root):
        depth = len(Path(current).relative_to(root).parts)
        if any(name.endswith((".py", ".pyi")) for name in files):
            return True
        folders[:] = (
            []
            if depth + 1 >= PROJECT_DEPTH
            else [
                name
                for name in folders
                if not name.startswith(".") and name not in SKIPPED_FOLDERS
            ]
        )
    return False


def project_root_above(root: Path) -> Path | None:
    """Return the folder above `root` that holds the packaging files of the project `root` is a part of (`root` itself has none); `None` when there is none."""
    if any((root / name).is_file() for name in PACKAGING_FILES):
        return None
    home = Path.home().resolve()
    for parent in root.parents[:LEVELS_UP]:
        if parent == home:
            return None
        if any((parent / name).is_file() for name in PACKAGING_FILES):
            return parent
    return None


def folder_problem(root: Path, *, need_project: bool = True) -> str:
    """Return why a folder is not the folder of a project (empty: it is); `need_project` false asks only whether it is a folder at all."""
    if not root.is_dir():
        return f"{root} is not a folder"
    if not need_project:
        return ""
    if root == Path.home().resolve():
        return f"{root} is your home folder, not the folder of a project"
    above = project_root_above(root)
    if above is not None:
        return f"{root} is part of the project in {above}\nrun from {above}, or name that folder with --project"
    if not looks_like_python_project(root):
        return f"{root} does not look like a Python project\n(no pyproject.toml, setup.py, requirements file or .py file in it)"
    return ""


def installation() -> list[Check]:
    """Return the checks of the installation: this package and where it comes from, ruff and ty."""
    origin = provenance.find()
    checks = [
        Check(
            OK,
            f"fachwerk-mcp {__version__} on Python {sys.version_info.major}.{sys.version_info.minor}",
        ),
        Check(OK if origin.published else NOTE, origin.describe()),
    ]
    ruff = lsp_config.bundled("ruff")
    checks.append(
        Check(OK, f"ruff {light.ruff_version()} (installed with fachwerk-mcp)")
        if ruff is not None
        else Check(
            FAIL,
            "ruff was not found next to the server",
            ("pip install --force-reinstall fachwerk-mcp",),
        )
    )
    return checks


def _hatch_choices(
    root: Path, facts: ty_probe.ProjectFacts, current: str, *, allowed: bool
) -> list[str]:
    """Return one `init --python` line for each environment that hatch has for the project and that is not `current`; empty when the user did not ask for hatch to be run (`allowed`: hatch reads the configuration of the project and can run the code of its plugins), for a project that is not a hatch project, when hatch is not found, or when no environment was created yet."""
    if not allowed or not any(manager.name == "hatch" for manager in facts.managers):
        return []
    return [
        f'fachwerk-mcp init --python "{each.python}"   # {each.name}: {each.summary}'
        for each in hatch_envs.environments(root, allowed=True)
        if each.python != current
    ]


def _no_environment(
    root: Path, facts: ty_probe.ProjectFacts, *, hatch: bool = False
) -> Check:
    """Return the failed check for a project without a usable environment: a broken environment folder is named as such; for a hatch project the environments hatch has are offered; else the commands that create one. The lines below the headline say which environment is meant."""
    steps = ty_guide.environment_steps(facts)
    broken = broken_environments(root)
    meant = "meant: the environment that holds the packages your code and tests import (ty and the language server read them from it; ruff and ty themselves come with fachwerk-mcp)"
    existing = _hatch_choices(root, facts, "", allowed=hatch)
    if existing:
        steps = [
            "hatch has these environments; name the one that holds those packages (not one for linters or documentation only):",
            *existing,
        ]
    elif len(facts.hatch_envs) > 1:
        meant += f"\nhatch has several environments here ({', '.join(facts.hatch_envs)}): `hatch env show` lists them, `hatch env find <name>` prints the folder of one; environments for linters or documentation only are not the one. {HATCH_CONSENT}"
    if any(manager.name == "hatch" for manager in facts.managers) and not (
        hatch_envs.hatch_program()
    ):
        steps = [
            "hatch is not installed (not found on the PATH): install it first, for example `uv tool install hatch` or `pipx install hatch`",
            *steps,
        ]
    if broken:
        names = ", ".join(path.name for path in broken)
        repair = (
            (
                "create it again in place:",
                steps[0].replace(
                    "python3 -m venv .venv", "python3 -m venv --clear .venv", 1
                ),
                *steps[1:],
            )
            if steps[0].startswith("python3 -m venv .venv") and names == ".venv"
            else (
                f"delete it (`rm -rf {' '.join(path.name for path in broken)}`) and create it again:",
                *steps,
            )
        )
        return Check(
            FAIL,
            f"the environment folder {names} holds no Python interpreter that can be run (it is broken, or was never finished)\n{meant}",
            repair,
        )
    return Check(
        FAIL,
        f"no Python environment found for this project\n{meant}",
        tuple(steps),
    )


def _detail(message: str) -> str:
    """Return the lines of a message of ty, for the lines below a headline: the lines that name the problem first, then the rest, up to `DETAIL_LINES`."""
    lines = [line.rstrip() for line in message.splitlines() if line.strip()]
    key = [
        line
        for line in lines
        if re.search(
            r"unknown field|expected|invalid|error|not a valid", line, re.IGNORECASE
        )
    ]
    rest = [line for line in lines if line not in key]
    shown = [*key, *rest][:DETAIL_LINES]
    if len(lines) > len(shown):
        shown.append("...")
    return "\n".join(shown)


def _config_problem(setup: ty_setup.TySetup, message: str) -> Check:
    """Return the failed check for a ty configuration that ty rejects: the file is named, and deleting it is offered only where that is a fix."""
    mentions_pyproject = "pyproject.toml" in message or setup.config.endswith(
        "pyproject.toml"
    )
    where = (
        "pyproject.toml"
        if mentions_pyproject
        else (setup.config or "the ty configuration")
    )
    fix = (
        "correct pyproject.toml as the message above says (it must be valid TOML; ty reads only its `[tool.ty]` table)"
        if mentions_pyproject
        else f"correct {where} as the message above says, or delete it (ty then runs with its defaults)"
    )
    return Check(
        FAIL,
        f"ty does not accept {where}:\n{_detail(message)}",
        (fix,),
    )


def _tool_checks(
    setup: ty_setup.TySetup, env: PythonEnv, facts: ty_probe.ProjectFacts
) -> list[Check]:
    """Return the checks of the ty program, of the rules its configuration switches off and of the configuration itself."""
    checks: list[Check] = []
    if setup.program:
        where = {
            ty_setup.PROJECT_ORIGIN: " in the project environment",
            ty_setup.BUNDLED_ORIGIN: " installed with fachwerk-mcp",
        }.get(setup.origin, " found on the PATH")
        checks.append(
            Check(
                OK,
                (
                    f"ty {setup.version or '(version unknown)'} ({where.strip()})"
                    if setup.environment or setup.origin != ty_setup.PROJECT_ORIGIN
                    else f"ty {setup.version or '(version unknown)'}"
                ),
            )
        )
    else:
        checks.append(
            Check(
                FAIL,
                "ty was not found next to the server (it is installed together with fachwerk-mcp)",
                (
                    "pip install --force-reinstall fachwerk-mcp",
                    "or, with uv: uvx --refresh fachwerk-mcp",
                ),
            )
        )
    off = [
        name
        for name in (*setup.ignored, *setup.overridden)
        if name in ty_setup.RULE_CONCEPTS
    ]
    if off:
        where = setup.config or "the ty configuration"
        listed = "\n".join(
            f"{name} (rule {' or '.join(ty_setup.RULE_CONCEPTS[name])})" for name in off
        )
        checks.append(
            Check(
                FAIL,
                f"{where} switches off rules the server needs:\n{listed}",
                (
                    "remove those `ignore` lines, or limit them to test files with an `[[overrides]]` entry whose `include` names tests",
                    "or delete the ty configuration: ty then runs with its defaults",
                ),
            )
        )
    if setup.config_error:
        if "site-packages" in setup.config_error:
            if not env.found:
                return checks  # the missing environment is reported on its own
            checks.append(
                Check(
                    FAIL,
                    f"ty cannot read the Python environment {env.python}:\n{_detail(setup.config_error)}",
                    (
                        "create the environment again:",
                        *ty_guide.environment_steps(facts),
                    ),
                )
            )
        else:
            checks.append(_config_problem(setup, setup.config_error))
    return checks


def _activated_note(root: Path, env: PythonEnv) -> Check:
    """Return the note for an environment that is taken from `VIRTUAL_ENV`: an editor or a terminal sets it, so it changes with them and not with the project; name the environment of the project when it is passed over, and the commands that fix one."""
    skipped = skipped_project_environment(root, env)
    text = "the Python environment is the activated one (VIRTUAL_ENV): an editor or a terminal sets it, so it changes with them, not with the project"
    fix = [
        f'fachwerk-mcp init --python "{env.python}"   # keep this one, whatever is activated'
    ]
    if skipped:
        text += (
            f"\nthe project has its own environment, which is passed over: {skipped}"
        )
        fix.append(
            f'fachwerk-mcp init --python "{skipped}"   # use the environment of the project'
        )
    return Check(NOTE, text, tuple(fix))


def _environment_checks(
    setup: ty_setup.TySetup,
    root: Path,
    env: PythonEnv,
    facts: ty_probe.ProjectFacts,
    *,
    hatch: bool = False,
) -> list[Check]:
    """Return the checks of the project environment and of what ty needs of it."""
    checks = [Check(WARN, note) for note in env.notes]
    if setup.environment:
        checks.append(
            Check(
                OK,
                f"Python environment: {env.python} ({KIND_NAMES.get(env.kind, env.kind)})",
            )
        )
    else:
        checks.append(_no_environment(root, facts, hatch=hatch))
    if env.kind == "activated" and not env.inside(root):
        checks.append(_activated_note(root, env))
    selected = editor_python.differing(root, env)
    if selected is not None:
        text, steps = editor_python.note(selected, env.python)
        checks.append(Check(NOTE, text, steps))
    if env.kind == "forced":
        checks.append(
            Check(
                WARN,
                "FACHWERK_MCP_PYTHON is set in this shell; a client starts the server without it unless its own entry sets it",
                (
                    f'fachwerk-mcp init --python "{env.python}"   # remembers it for this project',
                ),
            )
        )
    checks.extend(_tool_checks(setup, env, facts))
    if setup.ready:
        checks.extend(_sweep_checks(setup, root, env, facts, hatch=hatch))
    return checks


def _is_side_file(relative: Path) -> bool:
    """Tell whether a file is a test, documentation or tooling file: one in a side folder at the top, a `conftest.py`, a `test_*.py` or `*_test.py` file, or `noxfile.py`."""
    name = relative.name
    return (
        relative.parts[0] in SIDE_FOLDERS
        or name in SIDE_FILES
        or (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
    )


def _side_modules(
    root: Path, sweep: ty_probe.Sweep, missing: list[str]
) -> dict[str, str]:
    """Return the missing modules that only tests or documentation import, each with the first file that does (relative to the project)."""
    wanted = set(missing)
    side: dict[str, str] = {}
    for name, files in sweep.importers:
        if name not in wanted or not files:
            continue
        relative = [Path(os.path.relpath(path, root)) for path in files]
        if all(_is_side_file(rel) for rel in relative):
            side[name] = relative[0].as_posix()
    return side


def _side_packages(env: PythonEnv, side: dict[str, str]) -> Check:
    """Return the note for packages that only tests or documentation import: the server works without them, and only those files are checked less exactly."""
    listed = ", ".join(f"{name} ({where})" for name, where in side.items())
    return Check(
        NOTE,
        f"ty cannot find {len(side)} package(s) that only tests or documentation import: {listed}\nthe server works; only those files are checked less exactly\nenvironment read: {env.python}",
        (
            f"only if you want those files checked fully: {env.python} -m pip install {' '.join(side)}   # the import names; check the package names",
        ),
    )


def _missing_packages(
    root: Path,
    env: PythonEnv,
    facts: ty_probe.ProjectFacts,
    missing: list[str],
    *,
    hatch: bool = False,
) -> Check:
    """Return the warning for imports that ty cannot find in the environment: which environment was read, whether it may be the environment of a tool, and how to get the packages there or to name another environment."""
    shown = ", ".join(missing[:NAMES_SHOWN]) + (
        f" and {len(missing) - NAMES_SHOWN} more" if len(missing) > NAMES_SHOWN else ""
    )
    text = f"ty cannot find {len(missing)} package(s) that the project imports: {shown}\nenvironment read: {env.python}"
    tool = hatch_envs.holds_a_tool(env.python)
    if tool:
        text += f"\nthat environment has {tool} installed: it may be the environment of the tool, not of the project"
    others = _hatch_choices(root, facts, env.python, allowed=hatch)
    if others:
        fix = (
            "they are not in that environment; hatch has other environments that may hold them:",
            *others,
        )
    elif any(manager.name == "hatch" for manager in facts.managers) and not env.inside(
        root
    ):
        fix = (
            "they are not in that environment: `hatch env show` lists the environments, `hatch env find <name>` prints the folder of one; name the one that holds them ("
            + HATCH_CONSENT
            + "):",
            'fachwerk-mcp init --python "<folder of that environment>"',
        )
    else:
        fix = (
            "install the dependencies of the project into its environment, so that ty knows them (without them its checks are less exact):",
            *ty_guide.install_steps(
                replace(facts, managers=()) if env.inside(root) else facts,
                env.python,
                missing,
            ),
        )
    return Check(WARN, text, fix)


def _sweep_checks(
    setup: ty_setup.TySetup,
    root: Path,
    env: PythonEnv,
    facts: ty_probe.ProjectFacts,
    *,
    hatch: bool = False,
) -> list[Check]:
    """Return what `ty check` over the project says about the packages ty finds."""
    live = ty_guide.live_checks(setup)
    checks: list[Check] = []
    if live.mismatch:
        checks.append(Check(WARN, live.mismatch))
    sweep = live.sweep
    if not sweep.ran:
        checks.append(
            Check(
                WARN,
                f"ty check over the project did not run ({sweep.reason or 'no reason given'})",
            )
        )
        return checks
    if sweep.error:
        checks.append(_config_problem(setup, sweep.error))
        return checks
    names = [name for name, _ in sweep.modules]
    local = ty_probe.find_modules(root, names)
    missing = [name for name in names if name not in local]
    side = _side_modules(root, sweep, missing)
    core = [name for name in missing if name not in side]
    if core:
        checks.append(_missing_packages(root, env, facts, core, hatch=hatch))
    if side:
        checks.append(_side_packages(env, side))
    if not missing:
        checks.append(Check(OK, "ty finds every package the project imports"))
    if local:
        checks.append(
            Check(
                WARN,
                f"ty does not search these modules of the project: {', '.join(sorted(local)[:NAMES_SHOWN])}",
                (
                    "set `extra-paths` in the ty configuration to the folders that hold them",
                ),
            )
        )
    return checks


async def _start(
    root: Path, params: StdioServerParameters, *, explained: bool
) -> Check:
    """Start the server the way a client does (stdio, in the project folder) with the program in `params`, and ask it for its tools and for its own state; `explained`: an earlier check already names why the server refuses its tools."""
    del root  # the folder is in `params`
    async with Client(params) as client:
        tools = await client.list_tools()
        result = await client.call_tool("fachwerk", {"topic": "status"})
    text = "".join(getattr(part, "text", "") for part in result.content)
    first = text.splitlines()[0] if text else "no answer"
    offers = f"the server starts and offers {len(tools.tools)} tools"
    if result.is_error:
        return Check(FAIL, f"{offers}, but its own report is an error: {first}")
    if "NOT set up" not in first:
        return Check(OK, offers)
    if explained:
        return Check(
            NOTE, f"{offers}; it refuses them until the problems above are fixed"
        )
    return Check(FAIL, f"{offers}, but it refuses them: {first}")


def _reason(error: BaseException) -> str:
    """Return why a start failed in a few words: the errors inside a task group (which hide behind `unhandled errors in a TaskGroup`) are named, not the group."""
    if isinstance(error, BaseExceptionGroup):
        parts = [_reason(inner) for inner in error.exceptions]
        return "; ".join(dict.fromkeys(parts))
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


def _attempt(root: Path, params: StdioServerParameters, *, explained: bool) -> Check:
    """Return the result of one start of the server with `params` (a failure to start is a failed check, not an exception)."""
    try:
        return asyncio.run(
            asyncio.wait_for(_start(root, params, explained=explained), START_SECONDS)
        )
    except Exception as error:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        return Check(
            FAIL,
            f"the server did not start or did not answer ({_reason(error)})",
        )


def start_check(root: Path, *, explained: bool = False) -> Check:
    """Return the result of one start of the server as this installation runs it (the variables that decide which settings and which Python it finds are passed on)."""
    passed = {name: os.environ[name] for name in PASSED_ON if name in os.environ}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fachwerk_mcp", "stdio"],
        cwd=str(root),
        env={**get_default_environment(), **passed},
    )
    return _attempt(root, params, explained=explained)


def _entry_start(
    root: Path, launch: install.Launch, names: list[str], *, explained: bool
) -> Check:
    """Start the server with the program the entry of the clients `names` names, the way a client does (the program as found on the search path, the folder of the project, the variables of the entry and nothing else of this shell)."""
    shown = shlex.join(launch.command)
    who = ", ".join(names)
    program = shutil.which(launch.command[0])
    if program is None:
        return Check(
            FAIL,
            f"{who}: the program of the entry, `{launch.command[0]}`, is not on the PATH ({shown})",
            (
                f"fachwerk-mcp init {names[0]} --force   # writes an entry that works on this machine",
            ),
        )
    fix = (
        f"{shown} </dev/null   # run it by hand: its first error line says why it does not start",
    )
    params = StdioServerParameters(
        command=program,
        args=list(launch.command[1:]),
        cwd=str(root),
        env={**get_default_environment(), **dict(launch.env)},
    )
    result = _attempt(root, params, explained=explained)
    text = f"{who}: the entry (`{shown}`) {result.text.removeprefix('the server ')}"
    return Check(result.status, text, () if result.status in (OK, NOTE) else fix)


def entry_start_checks(
    root: Path, clients: Sequence[str], *, explained: bool = False
) -> list[Check]:
    """Start the server once for each different program that the entries of the clients name (clients with the same entry share one start); a client without a file entry (Claude Code, whose `claude mcp get` says whether it connected) or without an entry gives nothing."""
    groups: dict[install.Launch, list[str]] = {}
    for name in clients:
        launch = install.launch_of(name, root)
        if launch is not None:
            groups.setdefault(launch, []).append(name)
    return [
        _entry_start(root, launch, names, explained=explained)
        for launch, names in groups.items()
    ]


def removed_tools_check(root: Path, home: Path) -> Check | None:
    """Return a warning when a settings file or hook of Claude Code (of the project or of the user) names a tool that 0.3.0 removed; `None` when none does."""
    found: dict[str, set[str]] = {}
    for base in (root, home):
        for rel in SETTINGS_FILES:
            path = base / rel
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            names = {match.group(0) for match in REMOVED_TOOLS.finditer(text)}
            if names:
                found[str(path)] = names
    if not found:
        return None
    parts = []
    for where, names in found.items():
        listed = ", ".join(sorted(names)[:REMOVED_SHOWN])
        parts.append(f"{where} ({listed})")
    return Check(
        WARN,
        "tools of 0.2 that 0.3.0 removed are still named in: "
        + "; ".join(parts)
        + ". Run `fachwerk-mcp init` again, or use the new names (code_read, code_find, code_grep, code_check, fachwerk, config).",
    )


def client_checks(root: Path, *, ask_claude: bool = True) -> list[Check]:
    """Return the checks of the clients: which hold the entry of the server for this project, which cannot be read, which differ, and the command that connects the others. A client counts when it is on this machine or when its file in the project exists. Claude Code is asked with `claude mcp get`, which starts the server, so it is left out when `ask_claude` is false."""
    found = install.detected()
    names = [
        name
        for name in config_lines.CLIENTS
        if name in found
        or any((root / file).is_file() for file in install.PROJECT_FILES.get(name, ()))
    ]
    if not names:
        return [
            Check(
                NOTE,
                "no client found on this machine",
                (
                    f"when you have one: fachwerk-mcp init {' | '.join(config_lines.CLIENTS)}",
                ),
            )
        ]
    left_out = (
        [
            Check(
                NOTE,
                "claude-code was not asked (--no-start): `claude mcp get` starts the server",
            )
        ]
        if not ask_claude and "claude-code" in names
        else []
    )
    states = {
        name: result
        for name in names
        if (ask_claude or name != "claude-code")
        and (
            (result := install.connection(name, root))[1]
            or result[0] != install.UNKNOWN
        )
    }
    if not states:
        return left_out or [
            Check(
                NOTE,
                f"the clients found ({', '.join(names)}) take their entry by hand",
                (f"fachwerk-mcp print-config {names[0]}",),
            )
        ]
    connected = [n for n, (state, _) in states.items() if state == install.CONNECTED]
    checks: list[Check] = list(left_out)
    for name, (state, where) in states.items():
        if state == install.DIFFERENT:
            checks.append(
                Check(
                    WARN,
                    f"{name}: the entry in {where} is not the one init writes now",
                    (
                        (
                            f"edit the table [mcp_servers.fachwerk] in {where} by hand: `fachwerk-mcp print-config codex` prints it",
                        )
                        if name == "codex"
                        else (f"fachwerk-mcp init {name} --force",)
                    ),
                )
            )
        elif state == install.FAILING:
            checks.append(
                Check(
                    FAIL,
                    f"{name}: the entry exists but the server does not start with it ({where})",
                    (
                        f"fachwerk-mcp init {name} --force   # writes the entry again",
                        "the reason is in the line above; run `fachwerk-mcp doctor` for the start check",
                    ),
                )
            )
        elif state == install.UNKNOWN:
            checks.append(
                Check(
                    NOTE if where.endswith("not on the PATH") else WARN,
                    f"{name}: cannot check whether it is connected ({where})",
                    (
                        f"fachwerk-mcp print-config {name}   # the entry that has to be in it",
                    ),
                )
            )
    if connected:
        checks.append(
            Check(OK, f"entry found for this project: {', '.join(connected)}")
        )
    elif len(checks) == len(left_out):
        checks.append(
            Check(
                WARN,
                f"no client is connected to the server for this project yet (found: {', '.join(names)})",
                ("fachwerk-mcp init",),
            )
        )
    others = [n for n, (state, _) in states.items() if state == install.NOT_CONNECTED]
    if connected and others:
        checks.append(
            Check(
                NOTE,
                f"not connected: {', '.join(others)}",
                (f"fachwerk-mcp init {others[0]}",),
            )
        )
    return checks


def project_checks(
    root: Path,
    dirs: Dirs,
    *,
    start: bool = True,
    home: Path | None = None,
    clients: bool = True,
    hatch: bool = False,
) -> list[Check]:
    """Return the checks of the installation and of one project; `home` is the home folder whose Claude Code settings are read (default: the one of the user); `clients` false leaves out the checks of the clients; `hatch` lets the checks run hatch to list its environments (hatch reads the configuration of the project and can run the code of its plugins, so it is run only when asked for)."""
    checks = installation()
    problem = folder_problem(root)
    if problem:
        above = project_root_above(root) if root.is_dir() else None
        fix = (
            f"cd {above}"
            if above is not None
            else "go to the project folder, or name it: fachwerk-mcp doctor --project <folder>"
        )
        checks.append(Check(FAIL, problem, (fix,)))
        return checks
    env = project_environment(
        root, global_file=dirs.config_file, project_file=dirs.project_config(root)
    )
    setup = ty_setup.inspect_ty(root, env, dirs.state / "ty")
    checks.extend(
        _environment_checks(setup, root, env, ty_guide.facts_of(setup), hatch=hatch)
    )
    if start:
        explained = any(check.status == FAIL for check in checks)
        checks.append(start_check(root, explained=explained))
    else:
        checks.append(Check(NOTE, START_SKIPPED))
    removed = removed_tools_check(root, Path.home() if home is None else home)
    if removed is not None:
        checks.append(removed)
    if clients:
        checks.extend(client_checks(root, ask_claude=start))
        if start:
            explained = any(check.status == FAIL for check in checks)
            checks.extend(
                entry_start_checks(root, config_lines.CLIENTS, explained=explained)
            )
    return checks


def render(root: Path, checks: list[Check]) -> str:
    """Return the report: a line per check with its details and its steps below it, and the summary."""
    lines = [f"fachwerk-mcp doctor for {root}", ""]
    for check in checks:
        head, *detail = check.text.splitlines() or [""]
        lines.append(f"[{check.status:>4}] {head}")
        lines.extend(f"{INDENT}{line}" for line in detail)
        label = "Tip: " if check.status in (OK, NOTE) else "Fix: "
        lines.extend(
            f"{INDENT}{label if number == 0 else ' ' * len(label)}{step}"
            for number, step in enumerate(check.fix)
        )
    failed = sum(check.status == FAIL for check in checks)
    warned = sum(check.status == WARN for check in checks)
    lines.append("")
    if failed:
        lines.append(
            f"{failed} problem{'s' if failed > 1 else ''} {'keep' if failed > 1 else 'keeps'} the server from working: fix the lines marked FAIL, then run `fachwerk-mcp doctor` again."
        )
    elif warned:
        lines.append(
            f"The server works. {warned} warning{'s' if warned > 1 else ''}: the lines marked warn say what is missing."
        )
    elif any(check.status == NOTE for check in checks):
        lines.append(
            "No problem found. The lines marked note say what was not checked or not connected."
        )
    else:
        lines.append("Everything is in order.")
    return "\n".join(lines)


def as_data(root: Path, checks: list[Check]) -> dict[str, object]:
    """Return the report as data (for `--json`): every check with its status, text and steps, and the counts."""
    return {
        "project": str(root),
        "failed": sum(check.status == FAIL for check in checks),
        "warned": sum(check.status == WARN for check in checks),
        "checks": [
            {"status": check.status, "text": check.text, "fix": list(check.fix)}
            for check in checks
        ],
    }


def exit_code(checks: list[Check]) -> int:
    """Return 1 when a check failed, else 0."""
    return int(any(check.status == FAIL for check in checks))
