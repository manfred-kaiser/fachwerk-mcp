# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The adapters of the write gate for the tools of the chain that run as programs: bandit, flake8, pylint, and ruff with the recommended settings.

Each runs on the **candidate text** (standard input, nothing is written), in the project's folder, and answers with `Finding`s (rule code, 1-based line) of the level `chain`.
Which settings it runs with is the decision of the profile (`fachwerk_mcp.code.gate_profile`):

- `recommended`: the tool of the server's own environment with the configuration the server rendered from the recommended policy (`fachwerk_mcp.code.recommended`);
  pylint also finds the project's packages (the site-packages of the project's interpreter are appended to its path);
- `project`: the tool of the project's own interpreter with the options of the project's own check command that covers the file (the relaxed `-s B101,...` of the tests
  command for a file under `tests/`, the stricter command for `src/`) and the project's own configuration files.

A tool that cannot run (not installed, crashed, timed out, a configuration it cannot read) is **not** a pass: the adapter says so in `StepResult.unavailable` and the gate
blocks the write (setting `missing_tool`), naming the tool.
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import baseline, chain_run, recommended, toolconfig
from fachwerk_mcp.code.abort import ABANDONED, CallCancelledError
from fachwerk_mcp.code.adapter_base import Adapter, Finding, StepResult
from fachwerk_mcp.code.gate_profile import PROJECT, RECOMMENDED
from fachwerk_mcp.lsp.adapters import ruff_level

if TYPE_CHECKING:

    from fachwerk_mcp.code.chain import ToolCommand
    from fachwerk_mcp.code.gate_profile import GatePlan

LEVEL = "chain"
#: the files of a project that hold the settings of the tools (their content is part of the key of cached results)
CONFIG_FILES = (
    "pyproject.toml",
    *toolconfig.INI_FILES,
    "ruff.toml",
    ".ruff.toml",
    "bandit.yaml",
    ".bandit",
)
MESSAGE_LIMIT = 300
FLAKE8_FIELDS = 4
FLAKE8_FORMAT = "%(row)d\t%(col)d\t%(code)s\t%(text)s"
#: what pylint is told on a write: the checks that need the whole project are not run on one file
PER_WRITE_DISABLE = "--disable=duplicate-code,cyclic-import"
NOT_INSTALLED_LINE = re.compile(r"No module named ['\"]?([\w.]+)")
NAME_CODES = frozenset({"F821", "F822", "F823", "E0602", "E0601"})


def _name_level(code: str) -> str:
    """Return the class of a finding by its rule: undefined names and syntax errors have their own, everything else is of the chain."""
    if code in NAME_CODES:
        return "name"
    return (
        "syntax"
        if code.startswith("E9") or code in {"E0001", "invalid-syntax"}
        else LEVEL
    )


class ChainAdapter(Adapter):
    """The shared part: the plan, the process, and what a failure of the tool means."""

    roles: tuple[str, ...] = ("lint",)
    #: the tool of the chain this adapter runs
    tool = ""
    seconds = 30.0
    #: the tool is slow (pylint): the setting `pylint = "check"` keeps it from every write
    slow = False
    #: the old state is linted only when the candidate has findings (the common case, no findings, costs one run)
    lazy_baseline = True
    #: a tool of the chain that cannot run is a failure of the write, not a skipped step
    required = True

    @property
    def plan(self) -> GatePlan | None:
        """Return the plan of the gate for this project (None: an adapter used on its own, in a test)."""
        return self.project.plan

    def policy(self) -> str:
        """Return whose settings the tool runs with."""
        return self.plan.policy_of(self.tool) if self.plan else PROJECT

    def configured(self) -> bool:
        """Tell whether the chain of the project includes the tool."""
        return self.plan is not None and self.plan.uses(self.tool)

    def detect(self) -> str:
        """Return why the tool cannot run for this project (empty when it can): the plan does not use it, or the interpreter of the project does not have it."""
        if self.plan is None:
            return f"{self.tool} has no plan of the gate"
        state = self.plan.tool_plan(self.tool)
        return (
            "" if state.runs and state.state == "used" else state.reason or state.label
        )

    # -- running
    def _python(self) -> str:
        """Return the interpreter the tool runs with."""
        return self.plan.python_for(self.tool) if self.plan else self.project.python

    def _execute(
        self, argv: list[str], rel: str, text: str, env: dict[str, str] | None = None
    ) -> chain_run.RunResult | str:
        """Run the tool on the text: its result, or the reason it did not run (a text)."""
        planned = self.project.options.get("planned")
        others = (
            {k: v for k, v in planned.items() if k != rel}
            if isinstance(planned, dict) and self.tool == "pylint"
            else {}
        )
        if others:
            # the linted file is a copy too: pylint follows a link to its real place and would then read the other modules of the project from disk, not the planned ones
            with chain_run.overlay(self.project.root, {**others, rel: text}) as folder:
                done = chain_run.run(
                    argv, folder, text=text, seconds=self.seconds, env=env
                )
        else:
            done = chain_run.run(
                argv, self.project.root, text=text, seconds=self.seconds, env=env
            )
        if done.error == chain_run.CANCELLED:
            raise CallCancelledError(ABANDONED)
        if done.error == chain_run.TIMEOUT:
            return (
                f"stopped after {done.seconds:.0f} s (time limit {self.seconds:.0f} s)"
            )
        if done.error:
            return done.error
        missing = NOT_INSTALLED_LINE.search(done.stderr)
        if missing and missing.group(1).split(".")[0] in {
            self.tool,
            "flake8_pyproject",
            self.tool.replace("-", "_"),
        }:
            return f"{missing.group(1)} is not installed in {argv[0]}"
        return done

    def _unavailable(self, reason: str) -> StepResult:
        """Return the answer of a tool that could not check."""
        return StepResult(
            unavailable=reason, notice=f"{self.tool} could not check: {reason}"
        )

    def lint(self, rel: str, text: str) -> StepResult:
        """Return the findings of the tool for the candidate text."""
        if self.plan is None:
            return self._unavailable("no plan of the gate")
        try:
            return self._lint(rel, text, self.plan)
        except OSError as exc:
            return self._unavailable(f"cannot prepare the run: {exc}")

    def _lint(self, rel: str, text: str, plan: GatePlan) -> StepResult:
        """Run the tool (implemented by the tools)."""
        raise NotImplementedError

    def cache_key(self, rel: str) -> tuple[str, ...] | None:
        """Return the key of the cached before-state findings: tool, its version, whose settings, a hash of them, the version of the recommended policy, and the file."""
        plan = self.plan
        if plan is None:
            return None
        policy = self.policy()
        if policy == RECOMMENDED:
            config = plan.configs(rel).get(self.tool)
            settings = config.read_text(encoding="utf-8") if config else ""
        else:
            command = self._project_command(plan, rel)
            parts = [" ".join(command.options) if command else ""]
            parts.extend(
                (plan.root / name).read_text(encoding="utf-8", errors="replace")
                for name in CONFIG_FILES
                if (plan.root / name).is_file()
            )
            settings = "\x00".join(parts)
        return (
            self.tool,
            baseline.tool_version(self._python(), self.tool),
            policy,
            baseline.content_hash(settings),
            recommended.policy_version(),
            rel,
        )

    def _project_command(self, plan: GatePlan, rel: str) -> ToolCommand | None:
        """Return the command of the project's own check script that covers the file."""
        return plan.command(self.tool, rel)


# --------------------------------------------------------------------------------------------------------------------------- bandit
def bandit_excluded(rel: str, patterns: list[str]) -> bool:
    """Tell whether bandit would leave the file out (`exclude_dirs` of its configuration, `-x`): a glob matches the path, or the pattern is a part of it, as bandit does."""
    return any(fnmatch.fnmatch(rel, p) or p.strip("/") in rel for p in patterns if p)


class BanditAdapter(ChainAdapter):
    """bandit on the candidate text (`-f json -`): findings with the test id (B101 ...); the notices bandit prints about `# nosec` comments are not findings."""

    name = "bandit"
    tool = "bandit"

    def _arguments(self, plan: GatePlan, rel: str) -> list[str] | None:
        """Return the options of bandit for the file, or None when the project's own bandit leaves the file out."""
        if self.policy() == RECOMMENDED:
            return ["-c", str(plan.configs(rel)["bandit"])]
        command = self._project_command(plan, rel)
        options = list(command.options) if command else []
        table = plan.tool_tables.get("bandit", {})
        patterns = (
            list(table.get("exclude_dirs", [])) if isinstance(table, dict) else []
        )
        for index, option in enumerate(options):
            if option in {"-x", "--exclude"} and index + 1 < len(options):
                patterns += options[index + 1].split(",")
        if bandit_excluded(rel, patterns):
            return None
        configured = any(o in {"-c", "--configfile", "--ini"} for o in options)
        if (
            not configured
            and (plan.root / "pyproject.toml").is_file()
            and "bandit" in plan.tool_tables
        ):
            options = ["-c", "pyproject.toml", *options]
        return options

    def _lint(self, rel: str, text: str, plan: GatePlan) -> StepResult:
        """Run bandit and read its JSON."""
        options = self._arguments(plan, rel)
        if options is None:
            return StepResult(
                detail="bandit (the file is excluded by the project's own settings)"
            )
        done = self._execute(
            [self._python(), "-m", "bandit", "-q", "-f", "json", *options, "-"],
            rel,
            text,
        )
        if isinstance(done, str):
            return self._unavailable(done)
        start = done.stdout.find("{")
        try:
            data = json.loads(done.stdout[start:]) if start >= 0 else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return self._unavailable(
                f"no result (exit status {done.returncode}): {done.tail() or 'no output'}"
            )
        errors = [e for e in data.get("errors", []) if isinstance(e, dict)]
        if errors:
            return self._unavailable(
                f"bandit could not read the code: {errors[0].get('reason', '')}"[
                    :MESSAGE_LIMIT
                ]
            )
        findings = [
            _bandit_finding(item)
            for item in data.get("results", [])
            if isinstance(item, dict)
        ]
        return StepResult(findings=findings, detail="bandit")


def _bandit_finding(item: dict[str, Any]) -> Finding:
    """Turn one result of bandit's JSON into a finding."""
    code = str(item.get("test_id", "bandit"))
    return Finding(
        int(item.get("line_number", 1)),
        code,
        " ".join(str(item.get("issue_text", "")).split())[:MESSAGE_LIMIT],
        _name_level(code),
        int(item.get("col_offset", 0)) + 1,
        "bandit",
        "error",
        str(item.get("more_info", "")),
    )


# --------------------------------------------------------------------------------------------------------------------------- flake8
class Flake8Adapter(ChainAdapter):
    """flake8 on the candidate text (`--stdin-display-name`, so `per-file-ignores` and `exclude` see the real path)."""

    name = "flake8"
    tool = "flake8"

    def _lint(self, rel: str, text: str, plan: GatePlan) -> StepResult:
        """Run flake8 and read its lines."""
        if self.policy() == RECOMMENDED:
            options = ["--config", str(plan.configs(rel)["flake8"])]
        else:
            command = self._project_command(plan, rel)
            options = list(command.options) if command else []
            if (
                "flake8" in plan.tool_tables
                and (plan.root / "pyproject.toml").is_file()
                and not plan.installed_module(
                    "flake8-pyproject", self._python(), distribution=True
                )
            ):
                return self._unavailable(
                    "the project configures flake8 in pyproject.toml, but flake8-pyproject is not installed, so flake8 would ignore that configuration"
                )
        argv = [
            self._python(),
            "-m",
            "flake8",
            *options,
            "--stdin-display-name",
            rel,
            f"--format={FLAKE8_FORMAT}",
            "-",
        ]
        done = self._execute(argv, rel, text)
        if isinstance(done, str):
            return self._unavailable(done)
        findings: list[Finding] = []
        for row in done.stdout.splitlines():
            parts = row.split("\t", 3)
            if (
                len(parts) == FLAKE8_FIELDS
                and parts[0].isdigit()
                and parts[1].isdigit()
            ):
                code = parts[2]
                findings.append(
                    Finding(
                        int(parts[0]),
                        code,
                        " ".join(parts[3].split())[:MESSAGE_LIMIT],
                        _name_level(code),
                        int(parts[1]),
                        "flake8",
                        "error",
                    )
                )
        if done.returncode not in {0, 1} or (done.returncode == 1 and not findings):
            return self._unavailable(
                f"exit status {done.returncode}: {done.tail() or done.stdout[:200] or 'no output'}"
            )
        return StepResult(findings=findings, detail="flake8")


# --------------------------------------------------------------------------------------------------------------------------- pylint
class PylintAdapter(ChainAdapter):
    """pylint on the candidate text (`--from-stdin`), run in the project's folder so that it imports the project; the checks of the whole project are not run on one file."""

    name = "pylint"
    tool = "pylint"
    seconds = 120.0
    slow = True

    def _lint(self, rel: str, text: str, plan: GatePlan) -> StepResult:
        """Run pylint and read its JSON."""
        env: dict[str, str] = {}
        if self.policy() == RECOMMENDED:
            hook = _init_hook(chain_run.project_site_packages(plan.python, plan.root))
            options = (
                [f"--rcfile={plan.configs(rel)['pylint']}", f"--init-hook={hook}"]
                if hook
                else [f"--rcfile={plan.configs(rel)['pylint']}"]
            )
        else:
            command = self._project_command(plan, rel)
            options = list(command.options) if command else []
        argv = [
            self._python(),
            "-m",
            "pylint",
            *options,
            PER_WRITE_DISABLE,
            "--from-stdin",
            "--persistent=n",
            "--score=n",
            "--reports=n",
            "--output-format=json",
            rel,
        ]
        done = self._execute(argv, rel, text, env)
        if isinstance(done, str):
            return self._unavailable(done)
        try:
            data = json.loads(done.stdout) if done.stdout.strip() else []
        except ValueError:
            data = None
        if not isinstance(data, list) or (
            done.returncode is not None and done.returncode & 32
        ):
            return self._unavailable(
                f"exit status {done.returncode}: {done.tail() or done.stdout[:200] or 'no output'}"
            )
        findings: list[Finding] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "fatal":
                return self._unavailable(
                    f"{item.get('symbol')}: {item.get('message')}"[:MESSAGE_LIMIT]
                )
            code = str(item.get("message-id", "pylint"))
            findings.append(
                Finding(
                    int(item.get("line", 1)),
                    code,
                    f"{' '.join(str(item.get('message', '')).split())[:MESSAGE_LIMIT]} ({item.get('symbol', '')})",
                    _name_level(code),
                    int(item.get("column", 0)) + 1,
                    "pylint",
                    "error",
                ),
            )
        return StepResult(findings=findings, detail="pylint")


def _init_hook(site_packages: list[str]) -> str:
    """Return the `--init-hook` that appends the project's site-packages to the path of the server's pylint (appended: the server's own tools are found first)."""
    if not site_packages:
        return ""
    return f"import sys; sys.path.extend({json.dumps(site_packages)})"


# --------------------------------------------------------------------------------------------------------------------------- ruff with the recommended settings
class RuffCli(ChainAdapter):
    """ruff (`ruff check`) with the configuration rendered from the recommended policy: findings, and the safe fixes (never an unsafe one)."""

    name = "ruff_cli"
    tool = "ruff"
    roles = ("fix", "lint")
    seconds = 30.0

    def detect(self) -> str:
        """Usable when the plan uses ruff (its settings are the recommended ones, or the project's own: ruff finds them from the folder of the project)."""
        return "" if self.configured() else "ruff is not used by this profile"

    def _argv(self, plan: GatePlan, rel: str, *more: str) -> list[str]:
        """Return the command line of ruff for a file: the recommended configuration, or the options of the project's own command (its configuration files are found from the folder)."""
        if self.policy() == RECOMMENDED:
            settings = ["--config", str(plan.configs(rel)["ruff"])]
        else:
            command = self._project_command(plan, rel)
            settings = list(command.options) if command else []
        return [
            self._python(),
            "-m",
            "ruff",
            "check",
            *settings,
            "--no-cache",
            "--quiet",
            "--stdin-filename",
            rel,
            *more,
            "-",
        ]

    def _lint(self, rel: str, text: str, plan: GatePlan) -> StepResult:
        """Run `ruff check` and read its JSON."""
        done = self._execute(self._argv(plan, rel, "--output-format=json"), rel, text)
        if isinstance(done, str):
            return self._unavailable(done)
        try:
            data = json.loads(done.stdout) if done.stdout.strip() else []
        except ValueError:
            data = None
        if not isinstance(data, list) or done.returncode not in {0, 1}:
            return self._unavailable(
                f"exit status {done.returncode}: {done.tail() or done.stdout[:200] or 'no output'}"
            )
        found: list[Finding] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            where = (
                item.get("location", {})
                if isinstance(item.get("location"), dict)
                else {}
            )
            code = str(item.get("code") or "invalid-syntax")
            finding = Finding(
                int(where.get("row", 1)),
                code,
                " ".join(str(item.get("message", "")).split())[:MESSAGE_LIMIT],
                "lint",
                int(where.get("column", 0)),
                "ruff",
                "error",
            )
            found.append(
                replace(finding, level=ruff_level(finding))
            )  # a "lint" finding of ruff blocks only when the chain fails on ruff (`gate.promoted`)
        return StepResult(findings=found, detail="ruff")

    def fix(self, rel: str, text: str) -> StepResult:
        """Return the text with the safe fixes of ruff applied (`ruff check --fix` changes only what ruff calls safe)."""
        if self.plan is None:
            return StepResult()
        try:
            done = self._execute(
                self._argv(self.plan, rel, "--fix", "--exit-zero"), rel, text
            )
        except OSError as exc:
            return self._unavailable(f"cannot prepare the run: {exc}")
        if isinstance(done, str):
            return self._unavailable(done)
        if done.returncode != 0 or not done.stdout:
            return self._unavailable(
                f"exit status {done.returncode}: {done.tail() or 'no output'}"
            )
        return StepResult(text=done.stdout, detail="ruff fix")
