# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Which tools the write gate runs for a project, with whose settings, and what to tell the user about it.

The **profile** (`GateSettings.profile`) decides:

- `recommended` (the default): the recommended chain (black, isort, ruff, flake8, pylint, mypy, bandit, ty) with the recommended policy (`fachwerk_mcp.code.recommended`). The
  settings of the project itself are ignored for what a policy decides; they are only used for what a tool cannot work without (Python version, source folders, own packages).
- `project`: only the tools the project names (dependencies, check scripts, configuration), run with the project's own settings and command lines.
- `custom`: per tool `recommended`, `project` or `off` (`GateSettings.chain`); a tool without an entry follows `project`.

`GatePlan` is the decision for one project. `profile_summary` is the pure question "what would the gate do here, and what differs from what the project does itself", for the
first-use question, `server_info` and the reports; `chain_lines` are the one or two short lines of a report that say so.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import chain as chain_module
from fachwerk_mcp.code import chain_run, recommended, toolconfig
from fachwerk_mcp.code.chain import (
    CHAIN_TOOLS,
    PROGRAM_TOOLS,
)
from fachwerk_mcp.code.project_settings import GateSettings

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from fachwerk_mcp.code.chain import (
        ChainProfile,
        ToolCommand,
    )

USED = "used"
NOT_INSTALLED = "not installed"
NOT_USED = "not used"
OFF = "off"
RECOMMENDED = "recommended"
PROJECT = "project"
#: what each state says in the summary (the first words of the label are the state)
STATE_LABELS = {
    USED: "used",
    NOT_INSTALLED: "named by project but not installed",
    NOT_USED: "recommended but not used by the project",
    OFF: "off by user choice",
}
#: the Python package a tool is imported as
MODULES = {"flake8": "flake8", "pylint": "pylint", "bandit": "bandit"}
#: adapters (by `Adapter.name`) that stand for a tool, in the reports
ADAPTER_TOOLS = {
    "black_api": "black",
    "isort_api": "isort",
    "ruff_lsp": "ruff",
    "ruff_cli": "ruff",
    "ty_lsp": "ty",
    "mypy_api": "mypy",
    "bandit": "bandit",
    "flake8": "flake8",
    "pylint": "pylint",
}
#: a statement about what the chain means for the user, in the reports and the first-use question
#: the most names a list of rules in a report shows (the rest is counted)
SHOWN_NAMES = 12
TESTED_STATEMENT = "only the recommended chain is what we test and measure; other combinations work, but we have not verified them"
#: how long the answer to "is the tool installed in the interpreter of the project" is kept (it is also dropped when the package folders change)
INSTALLED_SECONDS = 5.0


@dataclass(frozen=True)
class ToolPlan:
    """What the gate does with one tool: whose settings (`recommended`, `project`, empty when it is not used), the state, and why."""

    tool: str
    policy: str
    state: str
    reason: str = ""

    @property
    def label(self) -> str:
        """Return the state in words (`named by project but not installed`)."""
        if self.state == NOT_INSTALLED and not self.reason.startswith("named"):
            return "recommended but not installed"
        return STATE_LABELS[self.state]

    @property
    def runs(self) -> bool:
        """Tell whether the gate means to run the tool (used, or wanted but not installed)."""
        return self.state in {USED, NOT_INSTALLED}


@dataclass
class GatePlan:  # pylint: disable=too-many-instance-attributes
    """The decision for one project: the settings, what the project names, the facts the tools need from it, the interpreter, and the cache folder."""

    root: Path
    settings: GateSettings
    chain: ChainProfile
    tool_tables: Mapping[str, Any]
    facts: recommended.Facts
    python: str
    cache_dir: Path | None = None
    _installed: dict[tuple[str, str], tuple[float, bool]] = field(default_factory=dict)

    # -- what is wanted
    def names(self, tool: str) -> bool:
        """Tell whether the project names the tool (a dependency, a check script, a table or a file of the tool)."""
        return self.chain.names(tool) or tool in self.tool_tables

    def policy_of(self, tool: str) -> str:
        """Return whose settings the tool runs with: `recommended`, `project`, `off`, or empty (not used: the profile `project` and the project does not name it)."""
        settings = self.settings
        if tool == "ty":
            return (
                "off"
                if settings.profile == "custom" and settings.chain.get(tool) == "off"
                else RECOMMENDED
            )
        if settings.profile == RECOMMENDED:
            return RECOMMENDED
        choice = settings.chain.get(tool, "") if settings.profile == "custom" else ""
        if choice in {RECOMMENDED, "off"}:
            return choice
        return PROJECT if self.names(tool) else ""

    def installed(self, tool: str) -> bool:
        """Tell whether the interpreter of the project has a tool of the chain that runs as a program (the others come with the server)."""
        module = MODULES.get(tool)
        return True if module is None else self.installed_module(module, self.python)

    def installed_module(
        self, module: str, python: str, *, distribution: bool = False
    ) -> bool:
        """Tell whether an interpreter can import a module, or (`distribution`) has the distribution installed (asked again after `INSTALLED_SECONDS`)."""
        key = (python, ("dist:" if distribution else "") + module)
        now = time.monotonic()
        known = self._installed.get(key)
        if known is not None and now - known[0] < INSTALLED_SECONDS:
            return known[1]
        found = (chain_run.has_distribution if distribution else chain_run.has_module)(
            python, module, self.root
        )
        self._installed[key] = (now, found)
        return found

    def tool_plan(self, tool: str) -> ToolPlan:
        """Return the plan for one tool (the state asks whether a tool of the project is installed)."""
        policy = self.policy_of(tool)
        if policy == "off":
            return ToolPlan(tool, "off", OFF, "switched off by the user")
        if not policy:
            return ToolPlan(tool, "", NOT_USED, "the project does not name it")
        if policy == PROJECT and tool in PROGRAM_TOOLS and not self.installed(tool):
            return ToolPlan(
                tool,
                policy,
                NOT_INSTALLED,
                f"named by the project but not installed in {self.python}",
            )
        return ToolPlan(tool, policy, USED)

    def uses(self, tool: str) -> bool:
        """Tell whether the gate means to run the tool at all (even a tool that is missing: it is a failure, not a choice)."""
        return self.policy_of(tool) in {RECOMMENDED, PROJECT}

    # -- which files
    def in_scope(self, tool: str, rel: str) -> bool:
        """Tell whether the tool checks this file: with the recommended settings every file, with the project's settings the files its own check commands cover."""
        if self.policy_of(tool) != PROJECT:
            return True
        return self.chain.in_scope(tool, rel, self.root)

    def command(self, tool: str, rel: str) -> ToolCommand | None:
        """Return the project's own command of the tool that checks the file (None: it has none or none covers the file)."""
        return self.chain.command_for(tool, rel, self.root)

    def configs(self, rel: str) -> dict[str, Path]:
        """Return the files of the recommended policy for the area of the file (written to the cache folder on first use)."""
        area = recommended.area_of(rel)
        return recommended.render(self.root, self.facts, area, self.cache_dir)

    def strict_lint(self) -> bool:
        """Tell whether a new lint finding blocks a write: the chain has a linter that fails the project's own check (bandit, flake8, pylint, or `ruff check` in a script)."""
        if any(self.policy_of(t) in {RECOMMENDED, PROJECT} for t in PROGRAM_TOOLS):
            return True
        return self.policy_of("ruff") == RECOMMENDED or (
            self.policy_of("ruff") == PROJECT and self.chain.runs_ruff_check()
        )

    @staticmethod
    def superseded() -> frozenset[str]:
        """Return the adapters that another one replaces: ruff as a language server (the chain runs ruff as a program, with the settings of the profile, whether or not a language server is up)."""
        return frozenset({"ruff_lsp"})

    def python_for(self, tool: str) -> str:
        """Return the interpreter a program tool runs with: the server's own with the recommended settings (the tool and its plugins are ours), the project's with its own."""
        if self.policy_of(tool) == RECOMMENDED:
            return chain_run.server_python()
        if tool == "ruff" and not self.installed_module("ruff", self.python):
            return (
                chain_run.server_python()
            )  # the project names ruff but its interpreter has none: the server's is the closest there is
        return self.python


def build_plan(
    root: Path,
    settings: GateSettings,
    python: str,
    tool_tables: Mapping[str, Any],
    cache_dir: Path | None = None,
    chain: ChainProfile | None = None,
) -> GatePlan:
    """Return the plan for a project (what it names is read from its files)."""
    found = chain if chain is not None else chain_module.detect(root)
    return GatePlan(
        root,
        settings,
        found,
        tool_tables,
        recommended.detect_facts(root, dict(tool_tables)),
        python,
        cache_dir,
    )


# --------------------------------------------------------------------------------------------------------------------------- the summary
@dataclass(frozen=True)
class ProfileSummary:
    """What the gate would do for a project: per tool its state, the linters it does not run, and where the project's own settings differ from the recommended policy."""

    profile: str
    chosen: bool
    tools: tuple[ToolPlan, ...]
    #: linters the project names that the gate does not run (name, where)
    unsupported: tuple[tuple[str, str], ...] = ()
    #: where the project's own policy settings differ from the recommended ones (what the profile `recommended` ignores and what that changes)
    differences: tuple[str, ...] = ()
    statement: str = TESTED_STATEMENT
    #: what the project already has under the chain (`baseline_report.Magnitude.lines()`; empty until it was measured: the summary itself only reads files)
    existing: tuple[str, ...] = ()

    def with_existing(self, lines: Sequence[str]) -> ProfileSummary:
        """Return the summary with the lines about the existing findings (the estimate from a sample, the serious ones)."""
        return replace(self, existing=tuple(lines))

    def state_of(self, tool: str) -> ToolPlan:
        """Return the plan of a tool."""
        return next(t for t in self.tools if t.tool == tool)

    @property
    def matches_recommended(self) -> bool:
        """Tell whether every tool of the recommended chain is in use (with whoever's settings the profile gives)."""
        return all(t.state == USED for t in self.tools)

    def lines(self) -> list[str]:
        """Return the summary as lines for a person: the profile, each tool with its state, what the gate does not run, and the differences."""
        out = [
            f"Profile: {self.profile}"
            + ("" if self.chosen else " (default, not yet confirmed)")
        ]
        out.extend(
            f"- {t.tool}: {t.label}"
            + (f" ({t.reason})" if t.reason and t.state != USED else "")
            for t in self.tools
        )
        out.extend(
            f"- named by the project, not run by the gate: {name} ({where})"
            for name, where in self.unsupported
        )
        out.extend(f"- {line}" for line in self.differences)
        out.extend(self.existing)
        out.append(self.statement[0].upper() + self.statement[1:] + ".")
        return out


def profile_summary(
    root: Path,
    settings: Any,  # noqa: ANN401 - a `ProjectSettings` (its `code_gate` table is read), a `GateSettings` or a plain table
    python: str | None = None,
    chain: ChainProfile | None = None,
    tool_tables: Mapping[str, Any] | None = None,
) -> ProfileSummary:
    """Say what the gate would do for the project in `root` under the settings: the state of every tool of the chain, the linters named but not run, the policy differences.

    `settings` is a `ProjectSettings` (its `code_gate` table is used), a `GateSettings`, or a plain `code_gate` table. The interpreter is asked whether the tools the profile
    takes from the project are installed there. Only files are read.
    """
    gate = (
        settings
        if isinstance(settings, GateSettings)
        else GateSettings.from_table(getattr(settings, "code_gate", settings))
    )
    tables = (
        tool_tables if tool_tables is not None else toolconfig.read_tool_tables(root)
    )
    interpreter = python or getattr(settings, "python", "") or chain_run.server_python()
    plan = build_plan(root, gate, interpreter, tables, None, chain)
    unsupported = tuple(
        (name, ", ".join(places[:2]))
        for name, places in sorted(plan.chain.unsupported.items())
    )
    differences = policy_differences(plan) if gate.profile != PROJECT else ()
    return ProfileSummary(
        gate.profile,
        gate.chosen,
        tuple(plan.tool_plan(tool) for tool in CHAIN_TOOLS),
        unsupported,
        differences,
    )


# --------------------------------------------------------------------------------------------------------------------------- what the project does differently
def _names(value: object) -> set[str]:
    """Return a list of rule names (a list or a comma separated string) as a set."""
    if isinstance(value, str):
        return {
            part.strip() for part in value.replace("\n", ",").split(",") if part.strip()
        }
    return {str(v) for v in value} if isinstance(value, list) else set()


def _option_values(plan: GatePlan, tool: str, *flags: str) -> set[str]:
    """Return the values of an option in the project's command lines of a tool (`-s B101,B404`, `--disable=x`)."""
    found: set[str] = set()
    for command in plan.chain.commands.get(tool, []):
        options = list(command.options)
        for index, option in enumerate(options):
            name, _, value = option.partition("=")
            if name in flags:
                found |= _names(
                    value or (options[index + 1] if index + 1 < len(options) else "")
                )
    return found


def _joined(items: set[str]) -> str:
    """Return a set of names sorted and comma separated (at most twelve; the rest is counted)."""
    shown = sorted(items)
    return ", ".join(shown[:SHOWN_NAMES]) + (
        f" and {len(shown) - SHOWN_NAMES} more" if len(shown) > SHOWN_NAMES else ""
    )


def policy_differences(plan: GatePlan) -> tuple[str, ...]:
    """Return where the project's own settings let more through than the recommended policy (what `recommended` ignores, and what that changes), one sentence each."""
    policy = recommended.load_policy()
    tables = plan.tool_tables
    out: list[str] = []
    bandit = tables.get("bandit", {}) if isinstance(tables.get("bandit"), dict) else {}
    skips = _names(bandit.get("skips")) | _option_values(plan, "bandit", "-s", "--skip")
    extra = skips - _names(policy["bandit"]["skips"])
    if extra:
        out.append(
            f"bandit skips {_joined(extra)} in your project; the recommended profile does not (findings of those tests would now be reported)"
        )
    excluded = _names(bandit.get("exclude_dirs"))
    if excluded:
        out.append(
            f"bandit leaves out {_joined(excluded)} in your project; the recommended profile checks those files too"
        )
    ruff = tables.get("ruff", {}) if isinstance(tables.get("ruff"), dict) else {}
    lint = ruff.get("lint", {}) if isinstance(ruff.get("lint"), dict) else {}
    ignored = _names(lint.get("ignore", ruff.get("ignore"))) - _names(
        policy["ruff"]["lint"]["ignore"]
    )
    if ignored:
        out.append(
            f"ruff ignores {_joined(ignored)} in your project; the recommended profile does not"
        )
    flake8 = tables.get("flake8", {}) if isinstance(tables.get("flake8"), dict) else {}
    flake_ignored = (
        _names(flake8.get("ignore"))
        | _option_values(plan, "flake8", "--ignore", "--extend-ignore")
    ) - _names(policy["flake8"]["ignore"])
    if flake_ignored:
        out.append(
            f"flake8 ignores {_joined(flake_ignored)} in your project; the recommended profile does not"
        )
    pylint = tables.get("pylint", {}) if isinstance(tables.get("pylint"), dict) else {}
    disabled = _names(pylint.get("disable")) | _option_values(
        plan, "pylint", "--disable", "-d"
    )
    for section in ("messages control", "messages_control", "main"):
        part = pylint.get(section)
        if isinstance(part, dict):
            disabled |= _names(part.get("disable"))
    more = disabled - _names(policy["pylint"]["messages control"]["disable"])
    if more:
        out.append(
            f"pylint disables {_joined(more)} in your project; the recommended profile does not"
        )
    mypy = tables.get("mypy", {}) if isinstance(tables.get("mypy"), dict) else {}
    if (
        isinstance(mypy, dict)
        and mypy
        and mypy.get("strict") is not True
        and "mypy" in plan.chain.named
    ):
        out.append(
            "mypy is not strict in your project; the recommended profile checks with strict = true"
        )
    if mypy.get("disable_error_code"):
        out.append(
            f"mypy disables the error codes {_joined(_names(mypy['disable_error_code']))} in your project; the recommended profile does not"
        )
    return tuple(out)


# --------------------------------------------------------------------------------------------------------------------------- the lines of a report
def chain_lines(
    plan: GatePlan | None, summary: ProfileSummary | None = None
) -> list[str]:
    """Return the lines a report carries about the chain: none when the project matches the recommended chain, otherwise one or two short lines."""
    if plan is None:
        return []
    shown = summary or profile_summary(
        plan.root, plan.settings, plan.python, plan.chain, plan.tool_tables
    )
    lines: list[str] = []
    if shown.profile != RECOMMENDED:
        lines.append(
            f"chain: profile {shown.profile}: the server can no longer ensure that our strict rules are all kept: only the tools your project names ran, with your settings ({TESTED_STATEMENT}).",
        )
    elif shown.unsupported or shown.differences:
        named = ", ".join(
            f"{name} (not run by the gate)" for name, _where in shown.unsupported
        )
        parts = ["chain: recommended"]
        if named:
            parts.append(f"project also names: {named}")
        if shown.differences:
            parts.append(
                "your own settings differ materially (profile_summary lists them)"
            )
        lines.append(
            "; ".join(parts)
            + "; results can differ from your own checks, keep running them."
        )
    return lines


def tools_in(names: list[str]) -> list[str]:
    """Return the tools that stand behind a list of adapter names, without doubles and in the order of the chain."""
    found = {ADAPTER_TOOLS[n] for n in names if n in ADAPTER_TOOLS}
    return [tool for tool in CHAIN_TOOLS if tool in found]


def adapter_filter(plan: GatePlan | None) -> Callable[[str, str], str]:
    """Return a function that says why the plan does not use an adapter for a file (empty: it is used)."""

    def reason(adapter: str, rel: str) -> str:
        tool = ADAPTER_TOOLS.get(adapter, "")
        if plan is None or not tool:
            return ""
        policy = plan.policy_of(tool)
        causes = (
            (adapter in plan.superseded(), "superseded"),
            (policy == "off", "off by user choice"),
            (not policy, "not named by the project"),
            (not plan.in_scope(tool, rel), "not covered by the project's own command"),
        )
        return next((text for found, text in causes if found), "")

    return reason
