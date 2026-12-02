# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""`server_info`: what this conversation can do and what is degraded, in plain words.

Profile and tools, interpreter, checking tools, language servers (missing or degraded ones are named with their effect), the sandbox, the index, the settings of the
project and the limits. Nothing here changes anything; the self test (`self_test`) works on a temporary copy.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Final

from fachwerk_mcp import __version__
from fachwerk_mcp.calls import toolbase
from fachwerk_mcp.code import gate_profile, workers
from fachwerk_mcp.code.env import project_environment
from fachwerk_mcp.code.project_settings import GateSettings
from fachwerk_mcp.lsp import config as lsp_config
from fachwerk_mcp.projectconfig import effective, first_use, proposals, store
from fachwerk_mcp.sandbox import bwrap
from fachwerk_mcp.sandbox import config as sandbox_config
from fachwerk_mcp.toolsets.code import health, manual

if TYPE_CHECKING:
    from fachwerk_mcp.toolsets.code.runtime import Caller, CodeRuntime

#: what a language server that is missing or degraded costs, by role
EFFECTS: Final = {
    lsp_config.ROLE_TYPES: "the language-server tools (code_lsp_*) answer that no server is available, and the write gate checks types with mypy only",
    lsp_config.ROLE_LINT: "lint findings and fixes of ruff are missing from the reports of the write gate",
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
        config = lsp_config.for_role(hub.configs, role)
        named = " ".join(filter(None, (config.name, config.version))) if config else ""
        label = f"Language server for {role}" + (f" ({named})" if named else "")
        problem = hub.problem(role)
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


def _checker_line() -> str:
    """Return the versions of the checking tools (black, isort, mypy), or why they do not answer."""
    versions = workers.shared_worker().call("versions", 30)
    if "error" in versions:
        return f"Checking tools: NOT ANSWERING ({versions.get('detail') or versions['error']}). The write gate cannot run its format and type steps."
    return (
        "Checking tools in the library worker (the others of the chain run as programs, see the gate profile): "
        + ", ".join(
            f"{name} {version or 'MISSING'}" for name, version in versions.items()
        )
    )


def _sandbox_line(runtime: CodeRuntime) -> str:
    """Return whether commands can run: the state of the sandbox and the shared places of the configuration."""
    paths, problems = sandbox_config.load(runtime.state.dirs.config_file)
    state = bwrap.probe(enabled=paths.enabled)
    if not state.available:
        return f"Sandbox: NOT AVAILABLE, so code_run_tests and code_run_command refuse to run. {state.reason or bwrap.NOT_USABLE}"
    shared = len(paths.paths_ro) + len(paths.paths_rw) + len(paths.programs)
    note = f", {shared} shared place(s) from the configuration" if shared else ""
    return (
        "Sandbox: ready (no network, only the project folder writable)"
        + note
        + "".join(f". Configuration problem: {p}" for p in problems)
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
    """Return what the user decided about the gate profile (and what is still the default), the open questions of the settings and the proposals that wait."""
    dirs = runtime.state.dirs
    root = caller.project.root
    gate = GateSettings.from_table(store.gate_table(dirs, caller.settings.code_gate))
    if gate.chosen:
        state = "chosen by the user"
    else:
        state = "the default, NOT confirmed by the user (`fachwerk-mcp gate set recommended|project|custom`)"
    notice = (
        first_use.RECOMMENDED_NOTICE
        if gate.profile == "recommended"
        else first_use.PROJECT_NOTICE
    )
    lines = [f"Gate profile: {gate.profile}, {state}. {notice}"]
    # the first line of the summary is the profile again; the rest says per tool what runs, and where the project's own settings differ
    lines.extend(gate_profile.profile_summary(root, gate).lines()[1:])
    questions = effective.compute(root, dirs).questions
    if questions:
        names = ", ".join(q.key for q in questions)
        lines.append(
            f"Open questions about the settings: {names} (config_get lists the candidates)",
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
        f"fachwerk-mcp {__version__}, project {caller.project.name}",
        f"Level {caller.principal.level}, profile {rights.name}"
        + (f" ({' '.join(rights.notes)})" if rights.notes else ""),
        f"Tools ({len(offered)}), version {tool_digest(offered)}: {', '.join(offered)}",
        environment.describe(root),
        _checker_line(),
        *_server_lines(runtime, caller),
        _sandbox_line(runtime),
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
    return "\n".join(lines)
