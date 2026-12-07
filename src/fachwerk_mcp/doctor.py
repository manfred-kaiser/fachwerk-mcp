# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""`fachwerk-mcp doctor`: check that the installation works for a project and say what to do about each problem.

The checks look at the installation (ruff, ty, the Python that runs the server), at the project (its environment, whether ty finds its packages) and start the server
once over stdio the way a client does. Nothing in the project is changed.
"""

from __future__ import annotations

import asyncio
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from fachwerk_mcp import __version__
from fachwerk_mcp.clients import config_lines, install
from fachwerk_mcp.code import light, ty_guide, ty_probe, ty_setup
from fachwerk_mcp.code.env import KIND_NAMES, project_environment
from fachwerk_mcp.lsp import config as lsp_config

if TYPE_CHECKING:
    from fachwerk_mcp.storage.dirs import Dirs

OK: Final = "ok"
WARN: Final = "warn"
FAIL: Final = "FAIL"
START_SECONDS: Final = 60.0
#: the most unresolved packages named in one line
NAMES_SHOWN: Final = 8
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


@dataclass(frozen=True)
class Check:
    """One line of the report."""

    status: str
    text: str


def installation() -> list[Check]:
    """Return the checks of the installation: this package, ruff and ty."""
    checks = [
        Check(
            OK,
            f"fachwerk-mcp {__version__} on Python {sys.version_info.major}.{sys.version_info.minor} ({sys.executable})",
        )
    ]
    ruff = lsp_config.bundled("ruff")
    checks.append(
        Check(OK, f"ruff {light.ruff_version()} (installed with fachwerk-mcp)")
        if ruff is not None
        else Check(
            FAIL,
            "ruff was not found next to the server. Install the package again: `pip install --force-reinstall fachwerk-mcp`",
        )
    )
    return checks


def _environment_checks(
    setup: ty_setup.TySetup, root: Path, kind: str, python: str
) -> list[Check]:
    """Return the checks of the project environment and of what ty needs of it."""
    facts = ty_guide.facts_of(setup)
    fixes = ty_guide.fix_lines(setup, facts)
    checks: list[Check] = []
    if setup.environment:
        checks.append(
            Check(OK, f"environment: {python} ({KIND_NAMES.get(kind, kind)})")
        )
    else:
        checks.append(
            Check(
                FAIL,
                "no environment of the project was found: "
                + next(
                    (
                        line.removeprefix("- environment: ")
                        for line in fixes
                        if line.startswith("- environment")
                    ),
                    "",
                ),
            )
        )
    if setup.program:
        checks.append(Check(OK, f"{setup.origin_text} at {setup.program}"))
    else:
        checks.append(
            Check(
                FAIL,
                next(
                    (line for line in fixes if line.startswith("- ty program")),
                    "no ty program",
                ),
            )
        )
    checks.extend(
        Check(FAIL, line)
        for line in fixes
        if line.startswith(("- rules", "- configuration"))
    )
    if setup.config_error:
        checks.append(
            Check(FAIL, f"ty does not accept the configuration: {setup.config_error}")
        )
    if setup.ready:
        checks.extend(_sweep_checks(setup, root))
    return checks


def _sweep_checks(setup: ty_setup.TySetup, root: Path) -> list[Check]:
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
        checks.append(
            Check(FAIL, f"ty does not accept the configuration: {sweep.error}")
        )
        return checks
    names = [name for name, _ in sweep.modules]
    local = ty_probe.find_modules(root, names)
    missing = [name for name in names if name not in local]
    if missing:
        shown = ", ".join(missing[:NAMES_SHOWN]) + (
            f" and {len(missing) - NAMES_SHOWN} more"
            if len(missing) > NAMES_SHOWN
            else ""
        )
        checks.append(
            Check(
                WARN,
                f"ty cannot resolve {len(missing)} imported packages: {shown}. Install the development, test and documentation packages of the project into its environment, so that ty knows them (`fachwerk` with the topic `status` lists the files)",
            )
        )
    else:
        checks.append(Check(OK, "ty resolves every package the project imports"))
    if local:
        checks.append(
            Check(
                WARN,
                f"modules of the project that ty does not search: {', '.join(sorted(local)[:NAMES_SHOWN])}. Set `extra-paths` in the ty configuration (`fachwerk` with the topic `status` names the folders)",
            )
        )
    return checks


async def _start(root: Path) -> Check:
    """Start the server the way a client does (stdio, in the project folder) and ask it for its tools and for `fachwerk` with the topic `status`."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fachwerk_mcp", "stdio"],
        cwd=str(root),
    )
    async with Client(params) as client:
        tools = await client.list_tools()
        result = await client.call_tool("fachwerk", {"topic": "status"})
    text = "".join(getattr(part, "text", "") for part in result.content)
    first = text.splitlines()[0] if text else "no answer"
    status = FAIL if result.is_error else WARN if "NOT set up" in first else OK
    return Check(
        status,
        f"the server starts over stdio and offers {len(tools.tools)} tools; `fachwerk` with the topic `status`: {first}",
    )


def start_check(root: Path) -> Check:
    """Return the result of one start of the server (a failure to start is a failed check, not an exception)."""
    try:
        return asyncio.run(asyncio.wait_for(_start(root), START_SECONDS))
    except Exception as error:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        return Check(
            FAIL,
            f"the server did not start or did not answer ({type(error).__name__}: {error})",
        )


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


def clients_check() -> Check:
    """Return the line about the clients found on this machine and the command that connects them."""
    found = install.detected()
    start = " ".join(config_lines.launcher())
    if not found:
        return Check(
            OK,
            f"no client program found on the PATH; connect one with `fachwerk-mcp init <client>` ({', '.join(config_lines.CLIENTS)}). The entry starts the server with `{start}`",
        )
    return Check(
        OK,
        f"clients found: {', '.join(found)}; connect them with `fachwerk-mcp init`. The entry starts the server with `{start}`",
    )


def project_checks(
    root: Path, dirs: Dirs, *, start: bool = True, home: Path | None = None
) -> list[Check]:
    """Return the checks of the installation and of one project; `home` is the home folder whose Claude Code settings are read (default: the one of the user)."""
    checks = installation()
    if not root.is_dir():
        checks.append(Check(FAIL, f"{root} is not a folder"))
        return checks
    env = project_environment(
        root, global_file=dirs.config_file, project_file=dirs.project_config(root)
    )
    setup = ty_setup.inspect_ty(root, env, dirs.state / "ty")
    checks.extend(_environment_checks(setup, root, env.kind, env.python))
    if start:
        checks.append(start_check(root))
    removed = removed_tools_check(root, Path.home() if home is None else home)
    if removed is not None:
        checks.append(removed)
    checks.append(clients_check())
    return checks


def render(root: Path, checks: list[Check]) -> str:
    """Return the report: one line per check and the summary."""
    lines = [f"fachwerk-mcp doctor for {root}", ""]
    lines.extend(f"[{check.status:>4}] {check.text}" for check in checks)
    failed = sum(check.status == FAIL for check in checks)
    warned = sum(check.status == WARN for check in checks)
    lines.append("")
    if failed:
        lines.append(
            f"{failed} problem(s) keep the server from working: fix the lines marked FAIL, then run `fachwerk-mcp doctor` again."
        )
    elif warned:
        lines.append(
            f"The server works. {warned} warning(s): the checks are less complete than they could be."
        )
    else:
        lines.append("Everything is in order.")
    return "\n".join(lines)


def exit_code(checks: list[Check]) -> int:
    """Return 1 when a check failed, else 0."""
    return int(any(check.status == FAIL for check in checks))
