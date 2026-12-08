# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Command line entry point `fachwerk-mcp`: `stdio`, `serve`, `print-config`, `token`, `calls`, `config`, `gate`."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from mcp.server.transport_security import TransportSecuritySettings

from fachwerk_mcp import __version__, doctor
from fachwerk_mcp import settings as settings_module
from fachwerk_mcp.auth import TokenStore
from fachwerk_mcp.calls import log as call_log
from fachwerk_mcp.clients import config_lines, install, remove, wrapup
from fachwerk_mcp.code.env import skipped_project_environment
from fachwerk_mcp.measure import agent as measure_agent
from fachwerk_mcp.measure import report as measure_report
from fachwerk_mcp.measure import runner as measure_runner
from fachwerk_mcp.measure import tasks as measure_tasks
from fachwerk_mcp.projectconfig import commands as settings_commands
from fachwerk_mcp.server import build_server
from fachwerk_mcp.settings import (
    DEFAULT_LEVEL,
    LEVELS,
    SettingsError,
    canonical_level,
)
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from fachwerk_mcp.settings import Settings

LOOPBACK = ("127.0.0.1", "localhost", "::1")
CLIENTS = config_lines.CLIENTS


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        action="append",
        type=Path,
        help="project root (repeatable)",
    )
    parser.add_argument(
        "--level",
        type=canonical_level,
        choices=LEVELS,
        help="access level: write (default; edits through the write gate) or read (no edits)",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="fachwerk-mcp",
        description="MCP server for Python projects.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    commands = parser.add_subparsers(dest="command")

    stdio = commands.add_parser(
        "stdio",
        help="serve one client over stdin/stdout (the client starts this)",
    )
    _add_common(stdio)

    serve = commands.add_parser(
        "serve",
        help="serve several clients and projects over HTTP (loopback, bearer token; the first start creates a token)",
    )
    _add_common(serve)
    serve.add_argument("--host", help="bind address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port (default: 8808)")

    show = commands.add_parser(
        "print-config",
        help="print the entry that connects a client",
    )
    show.add_argument("client", choices=CLIENTS)
    show.add_argument(
        "--level",
        type=canonical_level,
        choices=LEVELS,
        default=DEFAULT_LEVEL,
        help=f"access level written into the entry (default: {DEFAULT_LEVEL})",
    )
    show.add_argument(
        "--root",
        action="append",
        type=Path,
        help="project root written into the entry (repeatable: one server for several projects)",
    )

    token = commands.add_parser("token", help="manage access tokens for `serve`")
    actions = token.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="create a token (printed once)")
    create.add_argument("name")
    create.add_argument(
        "--level", type=canonical_level, choices=LEVELS, default=DEFAULT_LEVEL
    )
    create.add_argument(
        "--root",
        action="append",
        type=Path,
        help="narrow the token to this root (repeatable)",
    )
    actions.add_parser("list", help="list token names and levels")
    revoke = actions.add_parser("revoke", help="remove a token")
    revoke.add_argument("name")

    calls = commands.add_parser(
        "calls",
        help="evaluate the call log: counts per tool, errors, refusals, slow calls, repeated reads",
    )
    calls.add_argument("--since", help="only calls from this day on (YYYY-MM-DD)")
    calls.add_argument("--tool", help="only this tool (for example code_grep)")
    calls.add_argument("--file", type=Path, help="evaluate this log file instead")
    calls.add_argument(
        "--slow",
        type=float,
        default=call_log.SLOW_SECONDS,
        help=f"seconds from which a call is listed as slow (default: {call_log.SLOW_SECONDS:g})",
    )
    init = commands.add_parser(
        "init",
        help="connect clients to the server for this project, asking for each client (safe to run again)",
        epilog="exit status: 0 the command ran (see the status of each client: 'entry differs' and 'manual step' need your action), 1 a client failed, 2 a wrong argument (nothing was changed)",
    )
    init.add_argument(
        "client",
        nargs="*",
        metavar="client",
        help=f"the clients to connect ({', '.join(CLIENTS)}); without one, init asks for each client it finds",
    )
    init.add_argument(
        "--all",
        action="store_true",
        help="connect every client found on this machine without asking",
    )
    init.add_argument(
        "--project",
        type=Path,
        default=None,
        help="the project folder (default: the current folder)",
    )
    init.add_argument(
        "--user",
        action="store_true",
        help="Claude Code: connect for every project, not only this one",
    )
    init.add_argument(
        "--force", action="store_true", help="replace an entry that exists"
    )
    init.add_argument(
        "--dry-run", action="store_true", help="only say what would be done"
    )
    init.add_argument(
        "--python",
        type=Path,
        default=None,
        help='the Python whose packages your code and tests import (the program, or the folder of the environment; not an environment for linters only); needed when the server cannot find it by itself, such as with hatch: --python "$(hatch env find)"',
    )
    init.add_argument(
        "--hatch",
        action="store_true",
        help="for a hatch project, let hatch list its environments without asking (hatch reads the configuration of the project and can run the code of its plugins)",
    )
    init.add_argument(
        "--no-check",
        action="store_true",
        help="do not run the checks of `doctor` after connecting",
    )
    init.add_argument(
        "--json",
        action="store_true",
        help="print what was done and what is still to do as JSON, and never ask (for scripts and language models)",
    )

    unconnect = commands.add_parser(
        "remove",
        help="take back what init wrote: the entry of a client, and the Python it remembered (never the rest of a file)",
        epilog="exit status: 0 the command ran (see the status of each entry: 'entry differs' and 'manual step' need your action), 1 a step failed, 2 a wrong argument (nothing was changed)",
    )
    unconnect.add_argument(
        "client",
        nargs="*",
        metavar="client",
        help=f"the clients to take the entry out of ({', '.join(CLIENTS)}); without one, remove asks for each entry it finds",
    )
    unconnect.add_argument(
        "--all",
        action="store_true",
        help="take out every entry found for the project, and forget the remembered Python, without asking",
    )
    unconnect.add_argument(
        "--python",
        action="store_true",
        help="forget the Python that `init --python` remembered for the project",
    )
    unconnect.add_argument(
        "--project",
        type=Path,
        default=None,
        help="the project folder (default: the current folder)",
    )
    unconnect.add_argument(
        "--user",
        action="store_true",
        help="Claude Code: take out the entry that holds for every project",
    )
    unconnect.add_argument(
        "--force",
        action="store_true",
        help="also take out an entry that is not the one init writes",
    )
    unconnect.add_argument(
        "--dry-run", action="store_true", help="only say what would be done"
    )
    unconnect.add_argument(
        "--json",
        action="store_true",
        help="print what was done as JSON, and never ask (for scripts and language models)",
    )

    diagnose = commands.add_parser(
        "doctor",
        help="check the installation and a project, and say what to do about each problem",
    )
    diagnose.add_argument(
        "--project",
        type=Path,
        default=None,
        help="the project folder (default: the current folder)",
    )
    diagnose.add_argument(
        "--hatch",
        action="store_true",
        help="let hatch list its environments for a hatch project (hatch reads the configuration of the project and can run the code of its plugins, so it runs only when you ask)",
    )
    diagnose.add_argument(
        "--no-start",
        action="store_true",
        help="do not start the server once as a client does",
    )
    diagnose.add_argument(
        "--json",
        action="store_true",
        help="print the report as JSON (for scripts and language models)",
    )
    _add_measure(commands.add_parser)
    settings_commands.add_parsers(commands.add_parser)
    return parser


def _add_measure(add_parser: Callable[..., argparse.ArgumentParser]) -> None:
    """Add the arguments of `measure`."""
    measure = add_parser(
        "measure",
        help="run tasks with Claude Code, with its own tools and with the server, and compare turns, time and tokens (starts paid agent sessions)",
    )
    measure.add_argument(
        "tasks", type=Path, help="the tasks file (TOML, see docs/measurements.md)"
    )
    measure.add_argument(
        "--project",
        type=Path,
        default=None,
        help="the project folder (default: the current folder); it is copied for every run and never changed",
    )
    measure.add_argument(
        "--out",
        type=Path,
        default=None,
        help="the folder for the results (default: fachwerk-measure-<date> in the current folder); runs that are in its runs.csv are not repeated",
    )
    measure.add_argument(
        "--model", default="sonnet", help="the model of the agent (default: sonnet)"
    )
    measure.add_argument(
        "--arms",
        default=f"{measure_agent.OWN},{measure_agent.ALWAYS}",
        help=f"comma separated: {', '.join(measure_agent.ARMS)} (default: {measure_agent.OWN},{measure_agent.ALWAYS})",
    )
    measure.add_argument(
        "--runs", type=int, default=2, help="runs per task and arm (default: 2)"
    )
    measure.add_argument(
        "--max-budget",
        type=float,
        default=2.0,
        help="the most one run may spend, in US dollars, a limit set for Claude Code (default: 2)",
    )
    measure.add_argument(
        "--timeout",
        type=float,
        default=1200.0,
        help="the most seconds one run of the agent may take (default: 1200)",
    )
    measure.add_argument(
        "--warmup",
        action="store_true",
        help="make one run per arm first that is not counted, so that no arm pays for a cold prompt cache",
    )
    measure.add_argument(
        "--server",
        default="",
        help="the program that starts the server for the arms with the server (default: the one of this installation); to compare two installed versions",
    )
    measure.add_argument("--yes", action="store_true", help="start without asking")
    measure.add_argument(
        "--dry-run", action="store_true", help="only say what would be run"
    )


def _settings(
    dirs: Dirs,
    args: argparse.Namespace,
    *,
    default_to_cwd: bool,
) -> Settings:
    base = settings_module.load(dirs.config_file)
    roots = (
        tuple(path.expanduser().resolve() for path in args.root) if args.root else None
    )
    result = base.with_overrides(
        roots=roots,
        level=args.level,
        host=getattr(args, "host", None),
        port=getattr(args, "port", None),
    )
    if not result.roots and default_to_cwd:
        result = result.with_overrides(roots=(Path.cwd().resolve(),))
    return result


def _run_stdio(dirs: Dirs, args: argparse.Namespace) -> int:
    server = build_server(_settings(dirs, args, default_to_cwd=True), dirs)
    server.run("stdio")
    return 0


class ServeError(SettingsError):
    """`serve` cannot start with what it was given."""


def prepare_serve(
    dirs: Dirs,
    args: argparse.Namespace,
) -> tuple[Settings, TokenStore, str | None]:
    """Return settings and token store for `serve`; a first token is created when there is none.

    Returns the settings, the store and the clear text of a token created just now (else `None`).
    """
    settings = _settings(dirs, args, default_to_cwd=True)
    if settings.host not in LOOPBACK and not settings.allowed_hosts:
        msg = "a non-loopback --host needs `allowed_hosts` in the configuration file"
        raise ServeError(msg)
    store = TokenStore(dirs.token_file)
    created = None if store.names() else store.create("default", settings.level)
    return settings, store, created


def _run_serve(dirs: Dirs, args: argparse.Namespace) -> int:
    settings, store, created = prepare_serve(dirs, args)
    base_url = f"http://{settings.host}:{settings.port}"
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            *settings.allowed_hosts,
            "127.0.0.1:*",
            "localhost:*",
            "[::1]:*",
        ],
        allowed_origins=[
            *settings.allowed_origins,
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
        ],
    )
    server = build_server(settings, dirs, token_store=store, public_url=base_url)
    names = ", ".join(root.name for root in settings.roots)
    print(f"serving {names} at {base_url}/mcp", file=sys.stderr)
    if created is not None:
        print(
            "first start: created the token `default` (shown once, only its hash is stored):",
            file=sys.stderr,
        )
        print(f"  {created}", file=sys.stderr)
        print(
            f'  connect OpenCode with this entry under mcp.servers in opencode.jsonc: "fachwerk": {{"type": "remote", "url": "{base_url}/mcp", "oauth": false, "headers": {{"Authorization": "Bearer {created}"}}}}\n'
            f"  connect Claude Code with: {config_lines.claude_code_http(base_url + '/mcp', created)}",
            file=sys.stderr,
        )
    server.run(
        "streamable-http",
        host=settings.host,
        port=settings.port,
        transport_security=security,
    )
    return 0


def _print_config(args: argparse.Namespace) -> int:
    roots = [str(root.expanduser().resolve()) for root in args.root or ()]
    print(config_lines.stdio_config(args.client, args.level, roots))
    note = config_lines.launcher_note()
    if note:
        print(note, file=sys.stderr)
    print(config_lines.destination(args.client), file=sys.stderr)
    return 0


def _stdin_is_terminal() -> bool:
    """Tell whether a person can be asked (standard input is a terminal; a process started without standard input has none)."""
    return sys.stdin is not None and sys.stdin.isatty()


def _choose(found: Sequence[str], project: Path) -> list[str]:
    """Ask for each client found whether to connect it (nothing is the default); stops at the end of the input. A client that is connected already is not asked but stays in the list: its outcome says "already configured", and the closing lines still say what is left."""
    chosen: list[str] = []
    for client in found:
        if install.connection(client, project)[0] == install.CONNECTED:
            chosen.append(client)
            continue
        try:
            answer = input(f"Connect {client}? It {install.EFFECTS[client]}. [y/N] ")
        except EOFError:
            break
        if answer.strip().lower() in ("y", "yes"):
            chosen.append(client)
    return chosen


def _error(args: argparse.Namespace, text: str) -> None:
    """Say why `init` stops: on the error output, and with `--json` also as `{"error": ...}` on the standard output, so that a script that reads the standard output finds the reason there."""
    print(f"error: {text}", file=sys.stderr)
    if args.json:
        print(json.dumps({"error": text}))


def _clients_to_connect(
    args: argparse.Namespace, project: Path
) -> tuple[list[str], int]:
    """Return the clients `init` works on and the exit status when there are none: the ones named; else the ones found, after asking (`--all`: without asking; no terminal, or `--json`: nothing is connected)."""
    if args.client:
        return list(args.client), 0
    found = install.detected()
    if not found:
        _error(
            args,
            "no client found on this machine (looked for their programs on the PATH and for their folders in your home folder); "
            f"name one: fachwerk-mcp init {' | '.join(CLIENTS)}",
        )
        return [], 2
    if args.all:
        return found, 0
    others = [name for name in CLIENTS if name not in found]
    hint = (
        f"Not found on this machine: {', '.join(others)}; connect one anyway with `fachwerk-mcp init <client>`."
        if others
        else ""
    )
    if _stdin_is_terminal() and not args.json:
        chosen = _choose(found, project)
        if not chosen:
            print(f"Nothing connected. {hint}".strip())
        return chosen, 0
    listed = ", ".join(f"{name} ({install.how_found(name)})" for name in found)
    _error(
        args,
        f"clients found: {listed}. No client was connected: name the ones to connect "
        f"(`fachwerk-mcp init {found[0]}`), or use `--all` for all of them. {hint}".strip(),
    )
    return [], 2


def _project_refusal(project: Path, *, user: bool) -> str:
    """Return why `init` does not work on this folder (empty: it does); a connection for every project (`--user`) does not depend on the folder being a project."""
    return doctor.folder_problem(project, need_project=not user)


def _environment_choice(
    dirs: Dirs, project: Path, *, hatch: bool = False
) -> Path | None:
    """Ask the user, on a terminal, about the Python of the project when there is a reason to: none found (choose one; for a hatch project `hatch` says that hatch may be run to list its environments, else the user is asked), an activated one or one that an editor selected (fix it or keep following). An environment found in the project, with nothing that points to another one, raises no question: `doctor` says when that changes."""
    if not wrapup.environment_found(dirs, project):
        return wrapup.choose_python(dirs, project, hatch=hatch)
    if wrapup.environment_of(dirs, project).kind == "activated":
        return wrapup.choose_activated(dirs, project)
    if wrapup.editor_selection(dirs, project) is not None:
        return wrapup.choose_editor(dirs, project)
    return None


def _python_step(
    dirs: Dirs, project: Path, args: argparse.Namespace
) -> tuple[str, int]:
    """Remember the Python of the project when the user gave it (`--python`) or chooses it now (on a terminal: none found, one that a client may override, or one activated); return the line that says so (empty: nothing was asked or given) and the exit status (2: the path does not name a Python)."""
    given = args.python
    if given is None and _stdin_is_terminal() and not args.json and not args.dry_run:
        given = _environment_choice(dirs, project, hatch=args.hatch)
    if given is None:
        return "", 0
    worked, line = wrapup.remember_python(dirs, project, given, dry_run=args.dry_run)
    if not worked:
        _error(args, line.removeprefix("error: "))
    elif not args.json:
        print(line)
    return line, 0 if worked else 2


def _editor_data(dirs: Dirs, project: Path) -> dict[str, str] | None:
    """Return the environment an editor selected for the project when it differs from the one the server finds (for `--json`), else `None`."""
    chosen = wrapup.editor_selection(dirs, project)
    return (
        None
        if chosen is None
        else {"editor": chosen.editor, "python": chosen.python, "source": chosen.source}
    )


def _init_data(
    dirs: Dirs,
    project: Path,
    args: argparse.Namespace,
    python: str,
    outcomes: list[install.Outcome],
) -> dict[str, object]:
    """Return what `init` did and what is still to do, as data (for `--json`): `changed` is what this run wrote, `still_to_do` what stops the server from being ready, `notes` what does not stop it but is good to know (an environment an editor activates instead of the one found, for example)."""
    checked = not args.no_check and not args.dry_run
    env = wrapup.environment_of(dirs, project)
    todo, notes = wrapup.todo_and_notes(
        dirs,
        project,
        check=checked,
        started=[
            item.client
            for item in outcomes
            if item.status in (install.STATUS_DONE, install.STATUS_PRESENT)
        ],
        hatch=args.hatch,
    )
    return {
        "project": str(project),
        "dry_run": args.dry_run,
        "environment": {
            "python": env.python,
            "found": wrapup.environment_found(dirs, project),
            "found_by": env.kind,
            "passed_over": skipped_project_environment(project, env),
            "editor_selected": _editor_data(dirs, project),
        },
        "checked": checked,
        "ready": checked and not todo and wrapup.all_connected(outcomes),
        "changed": [
            *(["python"] if python and not args.dry_run else []),
            *(item.client for item in outcomes if item.status == install.STATUS_DONE),
        ],
        "reload": wrapup.reload_steps(outcomes),
        "python_message": python,
        "clients": [
            {"client": item.client, "status": item.status, "text": item.text}
            for item in outcomes
        ],
        "still_to_do": [
            {"status": entry.status, "text": entry.text, "fix": list(entry.fix)}
            for entry in todo
        ],
        "notes": [{"text": entry.text, "fix": list(entry.fix)} for entry in notes],
    }


def _print_lines(lines: list[str]) -> None:
    """Print the lines when any of them says something."""
    if any(lines):
        print("\n".join(lines))


def _argument_problem(args: argparse.Namespace, project: Path) -> str:
    """Return what is wrong with the arguments of `init` (empty: nothing): an unknown client, `--all` together with names, a folder that is no project (Codex has one entry for all projects and needs none)."""
    unknown = [name for name in args.client if name not in CLIENTS]
    if unknown:
        return f"unknown client {unknown[0]!r}; use one of {', '.join(CLIENTS)}"
    if args.all and args.client:
        return (
            "name the clients to connect, or use --all for every client found, not both"
        )
    only_global = bool(args.client) and set(args.client) <= {"codex"}
    return _project_refusal(project, user=args.user or only_global)


def _print_editor_note(dirs: Dirs, project: Path) -> None:
    """Say which environment a client started from an editor will use, when the editor selected another one than the server finds (a terminal has the menu for it instead)."""
    text, steps = wrapup.editor_note(dirs, project)
    if text:
        print("\n".join([text, *(f"  {step}" for step in steps)]))


def _init(dirs: Dirs, args: argparse.Namespace) -> int:
    """Connect clients to the server for one project and say what is still to do; 1 when a client failed, 2 for a wrong argument (an unknown client, a folder that is no project, a path that is no Python, nothing named and nobody to ask)."""
    project = (args.project or Path.cwd()).expanduser().resolve()
    problem = _argument_problem(args, project)
    if problem:
        _error(args, problem)
        return 2
    line, status = _python_step(dirs, project, args)
    if status:
        return status
    if args.dry_run and not args.json:
        _print_editor_note(dirs, project)
    clients: list[str] = []
    status = 0
    if args.python is None or args.client or args.all:
        clients, status = _clients_to_connect(args, project)
    if not clients and not line:
        if status == 0 and not args.json and not args.no_check:
            _print_lines(
                wrapup.closing_lines(dirs, project, [], check=True, hatch=args.hatch)
            )
        return status
    outcomes = [
        install.configure(
            client,
            project,
            user=args.user,
            force=args.force,
            dry_run=args.dry_run,
        )
        for client in clients
    ]
    if args.json:
        print(json.dumps(_init_data(dirs, project, args, line, outcomes), indent=2))
    else:
        for outcome in outcomes:
            print(f"{outcome.client}: {outcome.status}: {outcome.text}")
        if args.dry_run:
            print("Nothing was changed (dry run).")
        else:
            _print_lines(
                wrapup.closing_lines(
                    dirs,
                    project,
                    outcomes,
                    check=not args.no_check,
                    hatch=args.hatch,
                )
            )
    return 0 if all(outcome.ok for outcome in outcomes) else 1


def _what_to_remove(
    dirs: Dirs, args: argparse.Namespace, project: Path
) -> tuple[list[str], bool] | None:
    """Return the clients to take the entry out of and whether to forget the remembered Python: what was named, everything that exists (`--all`), or what the user picks on a terminal; `None` when nothing was named and nobody can be asked."""
    if args.all:
        return remove.with_entry(project), bool(remove.remembered_python(dirs, project))
    if args.client or args.python:
        return list(args.client), args.python
    if _stdin_is_terminal() and not args.json:
        return remove.ask(dirs, project)
    return None


def _remove(dirs: Dirs, args: argparse.Namespace) -> int:
    """Take back what `init` wrote for one project: the entry of each client named (or found, with `--all`) and, with `--python`, the remembered Python; 1 when a step failed, 2 for a wrong argument or nothing named and nobody to ask."""
    project = (args.project or Path.cwd()).expanduser().resolve()
    problem = _remove_problem(args, project)
    if problem:
        _error(args, problem)
        return 2
    chosen = _what_to_remove(dirs, args, project)
    if chosen is None:
        _error(
            args,
            "name what to remove: a client (`fachwerk-mcp remove cursor`), `--python` for the remembered Python, or `--all` for everything init wrote",
        )
        return 2
    clients, forget = chosen
    outcomes = [
        install.unconfigure(
            client, project, user=args.user, force=args.force, dry_run=args.dry_run
        )
        for client in clients
    ]
    if forget:
        outcomes.append(remove.forget_python(dirs, project, dry_run=args.dry_run))
    if args.json:
        print(
            json.dumps(
                {
                    "project": str(project),
                    "dry_run": args.dry_run,
                    "removed": [
                        item.client
                        for item in outcomes
                        if item.status == install.STATUS_REMOVED
                    ],
                    "results": [
                        {
                            "target": item.client,
                            "status": item.status,
                            "text": item.text,
                        }
                        for item in outcomes
                    ],
                },
                indent=2,
            )
        )
    else:
        if not outcomes:
            print("Nothing to remove.")
        for item in outcomes:
            print(f"{item.client}: {item.status}: {item.text}")
        if args.dry_run:
            print("Nothing was changed (dry run).")
        elif any(
            item.status == install.STATUS_REMOVED and item.client != remove.PYTHON
            for item in outcomes
        ):
            print("Start the clients again so that they drop the server.")
    return 0 if all(item.ok for item in outcomes) else 1


def _remove_problem(args: argparse.Namespace, project: Path) -> str:
    """Return what is wrong with the arguments of `remove` (empty: nothing): an unknown client, `--all` together with names, a project folder that does not exist."""
    unknown = [name for name in args.client if name not in CLIENTS]
    if unknown:
        return f"unknown client {unknown[0]!r}; use one of {', '.join(CLIENTS)}"
    if args.all and args.client:
        return "name the clients to remove, or use --all for everything init wrote, not both"
    if not project.is_dir():
        return f"{project} is not a folder"
    return ""


def _doctor(dirs: Dirs, args: argparse.Namespace) -> int:
    """Print the report of `doctor` for one project; 1 when a check failed."""
    project = (args.project or Path.cwd()).expanduser().resolve()
    checks = doctor.project_checks(
        project, dirs, start=not args.no_start, hatch=args.hatch
    )
    if args.json:
        print(json.dumps(doctor.as_data(project, checks), indent=2))
    else:
        print(doctor.render(project, checks))
    return doctor.exit_code(checks)


def _measure_options(
    args: argparse.Namespace, *, need_claude: bool
) -> measure_runner.Options:
    """Return the options of `measure` from the arguments; raise MeasureError for a value that cannot work."""
    if need_claude and shutil.which("claude") is None:
        message = "Claude Code (`claude`) is not on the PATH"
        raise measure_tasks.MeasureError(message)
    arms = tuple(arm.strip() for arm in args.arms.split(",") if arm.strip())
    unknown = [arm for arm in arms if arm not in measure_agent.ARMS]
    if not arms or unknown:
        message = f"unknown arm {unknown[0]!r}" if unknown else "no arm named"
        message += f"; the arms are {', '.join(measure_agent.ARMS)}"
        raise measure_tasks.MeasureError(message)
    if args.runs < 1:
        message = "--runs must be at least 1"
        raise measure_tasks.MeasureError(message)
    server = shutil.which(args.server) or "" if args.server else ""
    if args.server and not server:
        message = f"--server: {args.server} is not a program that can be started"
        raise measure_tasks.MeasureError(message)
    project = (args.project or Path.cwd()).expanduser().resolve()
    stamp = dt.datetime.now(tz=dt.UTC).strftime("%Y-%m-%d")
    out = (args.out or Path.cwd() / f"fachwerk-measure-{stamp}").expanduser().resolve()
    return measure_runner.Options(
        project=project,
        out=out,
        model=args.model,
        arms=arms,
        runs=args.runs,
        budget=args.max_budget,
        seconds=args.timeout,
        warmup=args.warmup,
        server=server,
    )


def _measure_confirmed(
    args: argparse.Namespace, count: int, options: measure_runner.Options
) -> bool:
    """Ask whether to start `count` paid sessions; without a terminal only `--yes` starts them."""
    if args.yes:
        return True
    if not _stdin_is_terminal():
        print(
            "error: this starts paid Claude Code sessions; pass --yes to start without a terminal",
            file=sys.stderr,
        )
        return False
    try:
        answer = input(
            f"Start {count} runs? Each may spend up to ${options.budget:g}. [y/N] "
        )
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _measure(_dirs: Dirs, args: argparse.Namespace) -> int:
    """Run the tasks of a tasks file with Claude Code and print the summary; 2 when the input or the setup is wrong, 1 when a run was not solved."""
    try:
        tasks = measure_tasks.load(args.tasks)
        options = _measure_options(args, need_claude=not args.dry_run)
        planned = measure_runner.plan(tasks, options)
        print(
            f"{len(planned)} runs: {len(tasks.tasks)} tasks, arms {', '.join(options.arms)}, {options.runs} per task and arm, model {options.model}"
        )
        print(
            f"project {options.project} (copied for every run), results in {options.out}"
        )
        for warning in measure_runner.preflight(tasks, options.project):
            print(f"warning: {warning}", file=sys.stderr)
        if args.dry_run:
            return 0
        if not _measure_confirmed(args, len(planned), options):
            print("nothing started")
            return 2
        rows = measure_runner.execute(tasks, options, print)
    except measure_tasks.MeasureError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print()
    print(measure_report.summary(rows))
    return 0 if all(row.solved for row in rows) else 1


def _token(dirs: Dirs, args: argparse.Namespace) -> int:
    store = TokenStore(dirs.token_file)
    match args.action:
        case "create":
            roots = (
                tuple(path.expanduser().resolve() for path in args.root)
                if args.root
                else None
            )
            print(store.create(args.name, args.level, roots))
            print("This token is shown once; only its hash is stored.", file=sys.stderr)
        case "list":
            for name, level in store.names():
                print(f"{name}\t{level}")
        case "revoke":
            if not store.revoke(args.name):
                print(f"no token named {args.name!r}", file=sys.stderr)
                return 1
    return 0


def _calls(dirs: Dirs, args: argparse.Namespace) -> int:
    """Print the evaluation of the call log (counts, errors, refusals, slow calls, repeated reads); 1 when there is no log, 2 for a wrong date."""
    if args.since:
        try:
            dt.date.fromisoformat(args.since)
        except ValueError:
            print("error: --since needs a date like 2026-12-01", file=sys.stderr)
            return 2
    path = args.file or call_log.log_path(dirs.state)
    if path is None or not path.is_file():
        print(
            f"no call log at {path or 'the configured place (the log is off)'}",
            file=sys.stderr,
        )
        return 1
    rows = [
        row
        for row in call_log.read_records(path)
        if (not args.since or str(row.get("t", ""))[:10] >= args.since)
        and (not args.tool or row.get("tool") == args.tool)
    ]
    print(call_log.report(rows, args.slow))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line tool and return the exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    dirs = Dirs.from_environment(os.environ)
    handler = {
        "print-config": lambda _dirs, namespace: _print_config(namespace),
        "init": _init,
        "remove": _remove,
        "token": _token,
        "calls": _calls,
        "doctor": _doctor,
        "measure": _measure,
        "config": settings_commands.run_config,
        "gate": settings_commands.run_gate,
        "stdio": _run_stdio,
    }.get(args.command, _run_serve)
    try:
        return handler(dirs, args)
    except SettingsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130  # the status a shell gives a program that Ctrl-C ended
