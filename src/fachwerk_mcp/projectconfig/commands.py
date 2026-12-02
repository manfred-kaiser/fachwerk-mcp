# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The command line side of the settings: `fachwerk-mcp config list|show|approve|reject` and `fachwerk-mcp gate show|set`.

This is where the user decides what the model only proposed, for a client that cannot show a question, and where the user chooses how the write gate checks (also the answer
to the first-use question for such a client). The functions take the streams and the prompt as parameters so that they can be tested; `fachwerk_mcp.cli` passes the real ones.
There is deliberately nothing here a model could reach through a tool: the proposals and the settings are in the state and configuration folders, which the sandbox hides.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO

from fachwerk_mcp.code.chain import CHAIN_TOOLS
from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.projectconfig import first_use, keys, proposals, service, store

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Sequence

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
    """Print how the write gate checks the project, where each setting comes from, and what the profile means."""
    table = store.gate_table(
        dirs,
        store.project_gate_overrides(dirs, root),
    )
    gate = GateSettings.from_table(table)
    sources = store.gate_sources(dirs, root)
    out.write(f"Project: {root}\n")
    state = (
        "chosen by the user"
        if gate.chosen
        else "the default, not confirmed by the user yet"
    )
    out.write(
        f"Profile: {gate.profile} ({state}; {sources.get('profile', 'default')})\n",
    )
    out.write(f"Mode: {gate.mode} ({sources.get('mode', 'default')})\n")
    out.write(
        f"A tool that cannot run: {gate.missing_tool} ({sources.get('missing_tool', 'default')})\n",
    )
    if gate.profile == "custom":
        out.writelines(
            f"  {tool}: {gate.chain.get(tool, 'project (not named)')}\n"
            for tool in CHAIN_TOOLS
        )
    facts = first_use.gather_facts(root, table)
    out.writelines(f"Difference: {line}\n" for line in facts.differences)
    out.writelines(
        f"Named by the project, not run by the gate: {name} ({where})\n"
        for name, where in facts.unsupported
    )
    out.write(
        (
            "With this profile: " + first_use.RECOMMENDED_NOTICE
            if gate.profile == "recommended"
            else "With this profile: " + first_use.PROJECT_NOTICE
        )
        + "\n",
    )
    out.write(first_use.TESTED_STATEMENT + "\n")
    return OK


def parse_tool_choices(items: Sequence[str]) -> dict[str, str]:
    """Return the `--tool NAME=choice` options as a table (`ValueError` for a malformed one)."""
    chain: dict[str, str] = {}
    for item in items:
        name, separator, choice = item.partition("=")
        if not separator or not name or not choice:
            msg = f"--tool wants NAME=off|project|recommended, not {item!r}"
            raise ValueError(msg)
        chain[name.strip()] = choice.strip()
    return chain


def gate_set(
    config: service.ConfigService,
    root: Path,
    profile: str,
    tools: Sequence[str],
    out: TextIO,
) -> int:
    """Store the user's choice of the gate profile (and the per-tool choices for `custom`) for the project."""
    try:
        done = first_use.choose(
            config,
            root,
            profile,
            parse_tool_choices(tools),
            via=service.CLI,
            by=whoami(),
        )
    except (first_use.GateChoiceError, ValueError, OSError) as error:
        out.write(f"error: {error}\n")
        return USAGE
    out.writelines(f"set: {line}\n" for line in done)
    out.write(
        "Confirmed: the write gate reads this at the next call; no restart is needed.\n",
    )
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
        help="how the write gate checks a project: show what is active, set recommended, project or custom",
    )
    gate_steps = gate.add_subparsers(dest="action", required=True)
    shown = gate_steps.add_parser("show", help="what is active and why")
    chosen = gate_steps.add_parser(
        "set",
        help="choose the profile: recommended (our chain, our settings), project (the tools your project names), custom (per tool)",
    )
    chosen.add_argument("profile", choices=("recommended", "project", "custom"))
    chosen.add_argument(
        "--tool",
        action="append",
        default=[],
        metavar="NAME=CHOICE",
        help="with custom: off, project or recommended for one tool (repeatable), for example bandit=off",
    )
    for step in (shown, chosen):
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
    """Run `gate show|set` for the project folder given with `--project` (default: the working directory)."""
    try:
        root = project_root(args.project)
    except FileNotFoundError as error:
        sys.stderr.write(f"error: {error}\n")
        return USAGE
    if args.action == "show":
        return gate_show(dirs, root, sys.stdout)
    return gate_set(
        service.ConfigService(dirs),
        root,
        args.profile,
        args.tool,
        sys.stdout,
    )
