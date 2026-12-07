# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Command line entry point `fachwerk-mcp`: `stdio`, `serve`, `print-config`, `token`, `calls`, `config`, `gate`."""

from __future__ import annotations

import argparse
import datetime as dt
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
from fachwerk_mcp.clients import config_lines, install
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
        "--no-start",
        action="store_true",
        help="do not start the server once as a client does",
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
    """Tell whether a person can be asked (standard input is a terminal)."""
    return sys.stdin.isatty()


def _choose(found: Sequence[str]) -> list[str]:
    """Ask for each client found whether to connect it (nothing is the default); stops at the end of the input."""
    chosen: list[str] = []
    for client in found:
        try:
            answer = input(f"Connect {client}? It {install.EFFECTS[client]}. [y/N] ")
        except EOFError:
            break
        if answer.strip().lower() in ("y", "yes"):
            chosen.append(client)
    return chosen


def _clients_to_connect(args: argparse.Namespace) -> tuple[list[str], int]:
    """Return the clients `init` works on and the exit status when there are none: the ones named; else the ones found, after asking (`--all`: without asking; no terminal: nothing is written)."""
    if args.client:
        return list(args.client), 0
    found = install.detected()
    if not found:
        print(
            "no client program found on the PATH; name one: "
            f"fachwerk-mcp init {' | '.join(CLIENTS)}",
            file=sys.stderr,
        )
        return [], 1
    if args.all:
        return found, 0
    if _stdin_is_terminal():
        chosen = _choose(found)
        if not chosen:
            print("Nothing connected.")
        return chosen, 0
    print(
        f"clients found: {', '.join(found)}. Nothing was written: name the ones to connect "
        f"(`fachwerk-mcp init {found[0]}`), or use `--all` for all of them.",
        file=sys.stderr,
    )
    return [], 1


def _init(args: argparse.Namespace) -> int:
    """Connect clients to the server for one project; 1 when one failed or nothing was named and nobody could be asked, 2 for an unknown client."""
    project = (args.project or Path.cwd()).expanduser().resolve()
    unknown = [name for name in args.client if name not in CLIENTS]
    if unknown:
        print(
            f"error: unknown client {unknown[0]!r}; use one of {', '.join(CLIENTS)}",
            file=sys.stderr,
        )
        return 2
    clients, status = _clients_to_connect(args)
    if not clients:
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
    for outcome in outcomes:
        print(f"{outcome.client}: {outcome.status}: {outcome.text}")
    print(
        f"Start the client in {project}; check the installation with `fachwerk-mcp doctor`."
    )
    return 0 if all(outcome.ok for outcome in outcomes) else 1


def _doctor(dirs: Dirs, args: argparse.Namespace) -> int:
    """Print the report of `doctor` for one project; 1 when a check failed."""
    project = (args.project or Path.cwd()).expanduser().resolve()
    checks = doctor.project_checks(project, dirs, start=not args.no_start)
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
    try:
        if args.command == "print-config":
            return _print_config(args)
        if args.command == "init":
            return _init(args)
        handler = {
            "token": _token,
            "calls": _calls,
            "doctor": _doctor,
            "measure": _measure,
            "config": settings_commands.run_config,
            "gate": settings_commands.run_gate,
            "stdio": _run_stdio,
        }.get(args.command, _run_serve)
        return handler(dirs, args)
    except SettingsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
