# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Command line entry point `fachwerk-mcp`: `stdio`, `serve`, `print-config`, `token`, `calls`, `config`, `gate`."""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from mcp.server.transport_security import TransportSecuritySettings

from fachwerk_mcp import __version__
from fachwerk_mcp import settings as settings_module
from fachwerk_mcp.auth import TokenStore
from fachwerk_mcp.calls import log as call_log
from fachwerk_mcp.clients import config_lines
from fachwerk_mcp.code.baseline import Baseline
from fachwerk_mcp.projectconfig import commands as settings_commands
from fachwerk_mcp.server import build_server
from fachwerk_mcp.settings import LEVELS, SettingsError
from fachwerk_mcp.storage.dirs import Dirs

if TYPE_CHECKING:
    from collections.abc import Sequence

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
        choices=LEVELS,
        help="access level: run (default; edits through the write gate, tests and commands in a sandbox), write (no commands) or read (no edits)",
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
        choices=LEVELS,
        default="run",
        help="access level written into the entry (default: run)",
    )

    token = commands.add_parser("token", help="manage access tokens for `serve`")
    actions = token.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="create a token (printed once)")
    create.add_argument("name")
    create.add_argument("--level", choices=LEVELS, default="run")
    create.add_argument(
        "--root",
        action="append",
        type=Path,
        help="narrow the token to this root (repeatable)",
    )
    actions.add_parser("list", help="list token names and levels")
    revoke = actions.add_parser("revoke", help="remove a token")
    revoke.add_argument("name")

    baseline = commands.add_parser(
        "baseline",
        help="the baseline of the write gate (which findings existed before your work)",
    )
    baseline_actions = baseline.add_subparsers(dest="action", required=True)
    clear = baseline_actions.add_parser(
        "clear",
        help="forget the cached results and the first-look snapshots of projects (the next check starts from git HEAD or from the state it then sees)",
    )
    clear.add_argument(
        "--project",
        type=Path,
        help="only this project folder (default: every project of the server)",
    )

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
    settings_commands.add_parsers(commands.add_parser)
    return parser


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
            f'  connect Claude Code with: claude mcp add --transport http fachwerk {base_url}/mcp --header "Authorization: Bearer {created}"',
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
    print(config_lines.stdio_config(args.client, args.level))
    print(config_lines.destination(args.client), file=sys.stderr)
    return 0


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


def _baseline(dirs: Dirs, args: argparse.Namespace) -> int:
    """Forget the baseline data of one project (`--project`) or of all; print how many files were removed."""
    if args.project:
        root = args.project.resolve()
        folders = [dirs.project_cache(root)]
    else:
        folders = [path for path in dirs.cache.glob("*") if path.is_dir()]
    removed = sum(Baseline(Path(), folder).clear() for folder in folders)
    print(f"baseline cleared: {removed} files removed")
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
        handler = {
            "token": _token,
            "calls": _calls,
            "config": settings_commands.run_config,
            "gate": settings_commands.run_gate,
            "baseline": _baseline,
            "stdio": _run_stdio,
        }.get(args.command, _run_serve)
        return handler(dirs, args)
    except SettingsError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
