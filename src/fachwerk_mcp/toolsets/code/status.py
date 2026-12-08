# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The topic `info` of `fachwerk`: what this conversation can do and what is degraded, in plain words.

Profile and tools, interpreter, checking tool, language servers (missing or degraded ones are named with their effect), the index, the settings of the
project and the limits. Nothing here changes anything; the self test (`self_test`) works on a temporary copy.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Final

from fachwerk_mcp import __version__, provenance
from fachwerk_mcp.calls import toolbase
from fachwerk_mcp.code import light
from fachwerk_mcp.code.env import project_environment, skipped_project_environment
from fachwerk_mcp.code.project_settings import GATE_PROFILE, GateSettings
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.projectconfig import (
    effective,
    proposals,
    store,
    tool_versions,
)
from fachwerk_mcp.toolsets.code import health, manual

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.env import PythonEnv
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime

#: what a language server that is missing or degraded costs, by role
EFFECTS: Final = {
    lsp_config.ROLE_TYPES: "the language-server views and checks (code_read with view def or type, code_check with severity) answer that no server is available",
    lsp_config.ROLE_LINT: "the language-server tools cannot use ruff",
}


def tool_digest(names: list[str]) -> str:
    """Return a short identifier of the list of tools (it changes when a tool is added or removed)."""
    return hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()[:8]


def offered_tools(runtime: CodeRuntime, caller: Caller) -> list[str]:
    """Return the tools this caller sees: the level of the caller and the exclusions of the project applied."""
    excluded = caller.rights.excluded
    return sorted(
        name
        for name, level in runtime.tools.items()
        if caller.principal.allows(level) and name.removeprefix("code_") not in excluded
    )


def _server_lines(runtime: CodeRuntime, caller: Caller) -> list[str]:
    """Return one line per language server role: what it is, whether it can be used, and what is lost when it cannot."""
    hub = runtime.hub
    lines = []
    for role in (lsp_config.ROLE_TYPES, lsp_config.ROLE_LINT):
        config = hub.server(role, caller.project.root)
        named = " ".join(filter(None, (config.name, config.version))) if config else ""
        label = f"Language server for {role}" + (f" ({named})" if named else "")
        problem = hub.problem(role, caller.project.root)
        if problem:
            lines.append(f"{label}: NOT AVAILABLE, {problem}. Effect: {EFFECTS[role]}.")
            continue
        client = next(
            (
                c
                for c in hub.clients()
                if c.role == role and c.root == caller.project.root
            ),
            None,
        )
        if client is not None and client.degraded:
            lines.append(
                f"{label}: DEGRADED for this project, {client.degraded_reason} Effect: {EFFECTS[role]}.",
            )
        elif client is not None and client.live:
            lines.append(f"{label}: running")
        else:
            lines.append(f"{label}: ready, starts at the first use")
    return lines


def _passed_over_lines(root: Path, environment: PythonEnv) -> list[str]:
    """Return the line that says the project has an environment of its own that is passed over because another one is activated (`VIRTUAL_ENV`, often set by an editor); empty when there is none. The agent proposes the one the user wants with `config`; the user confirms."""
    skipped = skipped_project_environment(root, environment)
    if not skipped:
        return []
    return [
        f"The project has its own environment, which is passed over because another one is activated (VIRTUAL_ENV): {skipped}. Ask the user which one holds the packages the code and tests import; to use the other, propose `python` with `config` (the user confirms)."
    ]


def _checker_line() -> str:
    """Return the checking tool of the write gate and what it is run with."""
    return f"Checking tool: ruff {light.ruff_version()} (the ruff of the server, no configuration of the project is read)"


def _ty_line(runtime: CodeRuntime, caller: Caller) -> str:
    """Return the state of the requirement ty: found (version, where from), configuration, environment, rules, or what is missing."""
    setup = runtime.ty_setup(caller.project.root)
    return (
        f"ty: set up ({setup.origin_text}; configuration {setup.config or 'none, ty defaults'}; environment found; rules active: {', '.join(setup.rules)})"
        if setup.ready
        else "ty: NOT SET UP, the server refuses its tools (see `fachwerk` with the topic `status`): "
        + "; ".join(setup.missing())
    )


def _settings_line(caller: Caller) -> str:
    """Return what the user configured for this project, and what is wrong in it."""
    settings = caller.settings
    shown = []
    if settings.ignore:
        shown.append("ignored: " + ", ".join(settings.ignore))
    if settings.exclude_tools:
        shown.append("excluded tools: " + ", ".join(sorted(settings.exclude_tools)))
    if settings.read_only:
        shown.append("read only")
    if settings.python:
        shown.append(f"interpreter: {settings.python}")
    return "; ".join([*shown, *(f"ERROR {problem}" for problem in settings.problems)])


def _config_lines(runtime: CodeRuntime, caller: Caller) -> list[str]:
    """Return how the write gate checks (the profile `light`: rules, target version, what is not checked), the problems of its settings, the open questions of the settings and the proposals that wait."""
    dirs = runtime.state.dirs
    root = caller.project.root
    gate = GateSettings.from_table(store.gate_table(dirs, caller.settings.code_gate))
    lines = [f"Gate profile: {GATE_PROFILE} (the only profile)"]
    lines.extend(light.describe(root))
    lines.extend(f"ERROR gate setting {problem}" for problem in gate.problems)
    lines.extend(_version_lines(runtime, caller))
    questions = effective.compute(root, dirs).questions
    if questions:
        names = ", ".join(q.key for q in questions)
        lines.append(
            f"Open questions about the settings: {names} (`fachwerk` with the topic `settings` lists the candidates)",
        )
    pending = [
        p
        for p in proposals.ProposalLog(dirs.proposals_file).listing(str(root))
        if p.status == proposals.PENDING
    ]
    if pending:
        lines.append(
            f"{len(pending)} proposal(s) of settings wait for the user (`fachwerk-mcp config list`)",
        )
    return lines


def _version_lines(runtime: CodeRuntime, caller: Caller) -> list[str]:
    """Return the state of the versions of the checking tools against the record of the project; differences shown here count as the warning of this session."""
    root = caller.project.root
    found = tool_versions.status(runtime.state.dirs, root)
    if found.changed:
        runtime.versions.shown(root, caller.principal.name)
        return [*found.lines(root), tool_versions.MEANING]
    return found.lines(root)


def server_info(
    runtime: CodeRuntime,
    caller: Caller,
    *,
    self_test: bool = False,
) -> str:
    """Return the state of this conversation as lines (blocking: run it in a worker thread)."""
    state = runtime.state
    dirs = state.dirs
    root = caller.project.root
    rights = caller.rights
    offered = offered_tools(runtime, caller)
    environment = project_environment(
        root,
        global_file=dirs.config_file,
        project_file=dirs.project_config(root),
    )
    lines = [
        f"fachwerk-mcp {__version__}, project {caller.project.name} ({root}; below, paths in it are written <project>/...)",
        provenance.find().describe(),
        f"Level {caller.principal.level}, profile {rights.name}"
        + (f" ({' '.join(rights.notes)})" if rights.notes else ""),
        f"Tools ({len(offered)}), version {tool_digest(offered)}: {', '.join(offered)}",
        environment.describe(root),
        *_passed_over_lines(root, environment),
        _checker_line(),
        _ty_line(runtime, caller),
        *_server_lines(runtime, caller),
    ]
    box = runtime.boxes.get((root, caller.principal.name))
    if box is None:
        lines.append("Index: not built yet (the first call of a project builds it)")
    else:
        symbols = sum(len(record["symbols"]) for record in box.index.files.values())
        lines.append(
            f"Index: {len(box.index.files)} files, {symbols} definitions, generation {box.index.generation}",
        )
    configured = _settings_line(caller)
    if configured:
        lines.append(f"Settings of the project: {configured}")
    lines.extend(_config_lines(runtime, caller))
    snapshot = runtime.monitor.snapshot()
    lines.append(
        f"Calls since the start: {snapshot['calls']}, {snapshot['errors']} not ok",
    )
    lines.append(
        "Limits: " + manual.limits_text(toolbase.max_chars(), runtime.call_seconds),
    )
    if self_test:
        report = health.run(
            root,
            hub=runtime.hub,
            python=environment.python,
            config_file=dirs.config_file,
            overrides=caller.settings.code_gate,
        )
        lines += [
            "",
            "Self test (in a temporary copy, the project is not written):",
            *report.lines(),
        ]
    head, *rest = lines
    return "\n".join([head, *(line.replace(f"{root}/", "<project>/") for line in rest)])
