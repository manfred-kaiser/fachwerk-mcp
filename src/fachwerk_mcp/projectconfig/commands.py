# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The command line side of the settings: `fachwerk-mcp config list|show|approve|reject` and `fachwerk-mcp gate show|versions|accept-versions`.

This is where the user decides what the model only proposed, for a client that cannot show a question, and where the user looks at how the write gate checks. The functions take the streams and the prompt as parameters so that they can be tested; `fachwerk_mcp.cli` passes the real ones.
There is deliberately nothing here a model could reach through a tool: the proposals and the settings are in the state and configuration folders, which the file tools of the project do not reach.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from fachwerk_mcp.code import light
from fachwerk_mcp.code.project_settings import GATE_PROFILE, GateSettings
from fachwerk_mcp.projectconfig import (
    keys,
    proposals,
    service,
    store,
    tool_versions,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from fachwerk_mcp.storage.dirs import Dirs

OK: Final = 0
FAILED: Final = 1
USAGE: Final = 2


def project_root(given: Path | None) -> Path:
    """Return the project folder of a command: `--project`, else the working directory (`FileNotFoundError` when it is no folder)."""
    root = (given or Path.cwd()).expanduser().resolve()
    if not root.is_dir():
        msg = f"{root} is not a folder"
        raise FileNotFoundError(msg)
    return root


def whoami() -> str:
    """Return the name of the person at the keyboard (the account name; `cli` when it cannot be told)."""
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "cli"


# -- config ---------------------------------------------------------------------------------------------


def config_list(
    config: service.ConfigService,
    out: TextIO,
    *,
    show_all: bool = False,
) -> int:
    """Print the proposals that wait for the user (all with `show_all`), over all projects."""
    found = [
        p for p in config.log.listing() if show_all or p.status == proposals.PENDING
    ]
    if not found:
        out.write("No proposals wait for you.\n" if not show_all else "No proposals.\n")
        return OK
    out.writelines(service.describe(proposal, long=True) + "\n" for proposal in found)
    return OK


def config_show(config: service.ConfigService, ident: str, out: TextIO) -> int:
    """Print one proposal with what to look out for."""
    try:
        proposal = config.log.get(ident)
    except proposals.ProposalError as error:
        out.write(f"error: {error}\n")
        return FAILED
    out.write(service.describe(proposal, long=True) + "\n")
    checked = keys.check(proposal.changes, Path(proposal.root))
    out.writelines(
        f"  {line}\n"
        for line in service.warnings_for(Path(proposal.root), checked.values)
    )
    out.writelines(f"  no longer valid: {p}\n" for p in checked.problems)
    return OK


def config_approve(
    config: service.ConfigService,
    ident: str,
    out: TextIO,
    *,
    assume_yes: bool,
    interactive: bool,
    ask: Callable[[str], str],
) -> int:
    """Apply a proposal after the user confirmed it here.

    The proposal is shown first. Without `--yes` the user answers a question; without a keyboard (`interactive` false) and without `--yes` nothing is applied.
    """
    if config_show(config, ident, out) != OK:
        return FAILED
    if not assume_yes:
        if not interactive:
            out.write(
                "error: no keyboard to answer on; read the proposal and run again with --yes to apply it\n",
            )
            return USAGE
        if ask("Apply this change? [y/N] ").strip().lower() not in ("y", "yes"):
            out.write(
                "Not applied. The proposal stays as it is (`config reject` declines it).\n",
            )
            return FAILED
    try:
        done = config.approve(ident, whoami(), service.CLI)
    except (service.ConfigError, proposals.ProposalError) as error:
        out.write(f"error: {error}\n")
        return FAILED
    out.writelines(f"applied: {change.line()}\n" for change in done)
    return OK


def config_reject(config: service.ConfigService, ident: str, out: TextIO) -> int:
    """Decline a proposal."""
    try:
        found = config.reject(ident, whoami(), service.CLI)
    except (service.ConfigError, proposals.ProposalError) as error:
        out.write(f"error: {error}\n")
        return FAILED
    out.write(f"rejected {found.id}\n")
    return OK


# -- gate -----------------------------------------------------------------------------------------------


def gate_show(dirs: Dirs, root: Path, out: TextIO) -> int:
    """Print how the write gate checks the project: the rules, the target version of the syntax check, what is not checked, and where the settings come from."""
    table = store.gate_table(
        dirs,
        store.project_gate_overrides(dirs, root),
    )
    gate = GateSettings.from_table(table)
    sources = store.gate_sources(dirs, root)
    out.write(f"Project: {root}\n")
    out.write(f"Profile: {GATE_PROFILE} (the only profile)\n")
    out.write(
        f"A tool that cannot run: {gate.missing_tool} ({sources.get('missing_tool', 'default')})\n",
    )
    out.writelines(f"Problem: {problem}\n" for problem in gate.problems)
    out.writelines(line + "\n" for line in light.describe(root))
    return gate_versions(dirs, root, out, short=True)


def gate_versions(dirs: Dirs, root: Path, out: TextIO, *, short: bool = False) -> int:
    """Print the version of the checking tool recorded for the project, the one the gate runs with now, and the difference (with what it means unless `short`)."""
    found = tool_versions.status(dirs, root)
    out.writelines(line + "\n" for line in found.lines(root))
    if found.changed and not short:
        out.write(tool_versions.MEANING + "\n")
    return OK


def gate_accept_versions(dirs: Dirs, root: Path, out: TextIO) -> int:
    """Record the versions the gate runs with now as accepted by the user (audited); the warning about them stops."""
    before = tool_versions.read(dirs, root)
    done, changed = tool_versions.record(
        dirs, root, tool_versions.ACCEPTED, by=whoami(), via=service.CLI
    )
    if changed:
        out.writelines(f"accepted: {d.line().removeprefix('- ')}\n" for d in changed)
    elif before is None:
        out.write("Nothing was recorded for this project before.\n")
    else:
        out.write(
            "The versions were already the recorded ones; the time of the record is renewed.\n"
        )
    out.write(f"Recorded: {tool_versions.describe(done.versions)}\n")
    out.write("The warning stops at once, also in a running server.\n")
    return OK


# -- the command line -----------------------------------------------------------------------------------


def add_parsers(add_parser: Callable[..., argparse.ArgumentParser]) -> None:
    """Add `config` (decide what the model proposed) and `gate` (how the write gate checks) to the parser of the command line."""
    config = add_parser(
        "config",
        help="the proposals of the model for the settings of a project: list, show, approve, reject (only you decide)",
    )
    steps = config.add_subparsers(dest="action", required=True)
    listing = steps.add_parser("list", help="list the proposals that wait for you")
    listing.add_argument("--all", action="store_true", help="also the decided ones")
    for name, text in (
        ("show", "show one proposal with what to look out for"),
        ("approve", "apply a proposal (asks first)"),
        ("reject", "decline a proposal"),
    ):
        step = steps.add_parser(name, help=text)
        step.add_argument(
            "id",
            help="the id of the proposal (the start of it is enough)",
        )
        if name == "approve":
            step.add_argument("--yes", action="store_true", help="apply without asking")
    gate = add_parser(
        "gate",
        help="how the write gate checks a project: show what is active, show and accept the version of its checking tool",
    )
    gate_steps = gate.add_subparsers(dest="action", required=True)
    shown = gate_steps.add_parser("show", help="what is active and why")
    versions = gate_steps.add_parser(
        "versions",
        help="the version of the checking tool recorded for the project and the one that runs now",
    )
    accepted = gate_steps.add_parser(
        "accept-versions",
        help="accept the version of the checking tool that runs now (the warning about a changed version stops)",
    )
    for step in (shown, versions, accepted):
        step.add_argument(
            "--project",
            type=Path,
            help="the project folder (default: the working directory)",
        )


def run_config(dirs: Dirs, args: argparse.Namespace) -> int:
    """Run `config list|show|approve|reject`."""
    config = service.ConfigService(dirs)
    match args.action:
        case "list":
            return config_list(config, sys.stdout, show_all=args.all)
        case "show":
            return config_show(config, args.id, sys.stdout)
        case "approve":
            return config_approve(
                config,
                args.id,
                sys.stdout,
                assume_yes=args.yes,
                interactive=sys.stdin.isatty(),
                ask=input,
            )
        case _:
            return config_reject(config, args.id, sys.stdout)


def run_gate(dirs: Dirs, args: argparse.Namespace) -> int:
    """Run `gate show|versions|accept-versions` for the project folder given with `--project` (default: the working directory)."""
    try:
        root = project_root(args.project)
    except FileNotFoundError as error:
        sys.stderr.write(f"error: {error}\n")
        return USAGE
    if args.action == "show":
        return gate_show(dirs, root, sys.stdout)
    if args.action == "versions":
        return gate_versions(dirs, root, sys.stdout)
    return gate_accept_versions(dirs, root, sys.stdout)
