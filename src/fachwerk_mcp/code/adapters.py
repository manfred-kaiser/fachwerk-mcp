# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: C901, PLR0912
# pylint: disable=too-many-branches,unused-argument
"""The adapters of the write gate that do not need a language server: one small class per checking tool.

The server reaches the tools through their **public interfaces**, it does not run them as programs: black, isort and mypy as Python libraries in the work process
(`fachwerk_mcp.code.workers`); ruff and ty as language servers live in `fachwerk_mcp.lsp.adapters`. What a tool is told to do comes from the files of the project
(`pyproject.toml`, `ruff.toml`, `mypy.ini` ...), so the server finds what the project itself finds. A tool that is not installed or not set up is a *notice* in
the result of the call (once), never a silent skip.

New tools are added to `adapter_classes` without touching the gate. A fallback adapter `command` runs a command of the **user configuration**
(`[code_gate.tools.<extension>]`, an argument list, never from the model) for a tool without a public interface; it is the explicit exception.

The built-in `ast_check` needs no tool: syntax, names that are used but never defined, unused imports.
"""

from __future__ import annotations

import ast
import builtins
import contextlib
import re
import subprocess  # nosec B404
from typing import Any

from fachwerk_mcp.code import workers
from fachwerk_mcp.code.adapter_base import (
    PYTHON_SUFFIXES,
    Adapter,
    Finding,
    Project,
    StepResult,
    fix_touches_only,
    not_installed,
    pipeline_notice,
)
from fachwerk_mcp.code.chain_adapters import (
    BanditAdapter,
    Flake8Adapter,
    PylintAdapter,
    RuffCli,
)
from fachwerk_mcp.code.pyast import parameter_names
from fachwerk_mcp.lsp import adapters as lsp_adapters

LEVELS = ("syntax", "name", "lint", "type")
COMMAND_SECONDS = 30
MYPY_LINE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)? (?P<sev>error|warning|note): (?P<text>.*?)(?:  \[(?P<code>[\w-]+)\])?$",
)
CONCISE = re.compile(r"^(.+?):(\d+):(?:\d+:)? (.*)\Z")


def recommended_file(project: Project, tool: str, rel: str) -> str:
    """Return the file of the recommended policy for a tool when it runs with those settings, else an empty string (the project's own settings apply)."""
    plan = project.plan
    if plan is None or plan.policy_of(tool) != "recommended":
        return ""
    return str(plan.configs(rel)[tool])


# --------------------------------------------------------------------------------------------------------------------------- black and isort and mypy
class BlackApi(Adapter):
    """Format with `black.format_file_contents`, configured by the `pyproject.toml` of the project."""

    name = "black_api"
    roles = ("format",)

    def configured(self) -> bool:
        """Tell whether the project configures black."""
        return self.project.has("black")

    def detect(self) -> str:
        """Usable when the project configures black."""
        return "" if self.configured() else "black is not set up in the project"

    def format(self, rel: str, text: str) -> StepResult:
        """Format the text."""
        answer = workers.shared_worker().call(
            "black",
            text=text,
            root=str(self.project.root),
            rel=rel,
            config_file=recommended_file(self.project, "black", rel),
        )
        if "error" in answer:
            return StepResult(
                notice=pipeline_notice(
                    "black",
                    str(answer["error"]),
                    float(answer.get("seconds", 0)),
                    str(answer.get("detail", "")),
                ),
            )
        return StepResult(
            text=str(answer["text"]),
            detail=f"black {answer.get('version', '')}",
        )


class IsortApi(Adapter):
    """Sort and complete the imports with `isort.api.sort_code_string`, configured by the files of the project."""

    name = "isort_api"
    roles = ("fix",)

    def configured(self) -> bool:
        """Tell whether the project configures isort."""
        return self.project.has("isort")

    def detect(self) -> str:
        """Usable when the project configures isort."""
        return "" if self.configured() else "isort is not set up in the project"

    def fix(self, rel: str, text: str) -> StepResult:
        """Sort the imports."""
        answer = workers.shared_worker().call(
            "isort",
            text=text,
            root=str(self.project.root),
            rel=rel,
            config_file=recommended_file(self.project, "isort", rel),
        )
        if "error" in answer:
            return StepResult(
                notice=pipeline_notice(
                    "isort",
                    str(answer["error"]),
                    float(answer.get("seconds", 0)),
                    str(answer.get("detail", "")),
                ),
            )
        return StepResult(
            text=str(answer["text"]),
            detail=f"isort {answer.get('version', '')}",
        )


class MypyApi(Adapter):
    """Check written files with `mypy.api.run` (the project interpreter finds the packages of the project, the configuration comes from the project)."""

    name = "mypy_api"
    roles = ("check",)
    seconds = 120.0

    def configured(self) -> bool:
        """Tell whether the project configures mypy."""
        return self.project.has("mypy")

    def detect(self) -> str:
        """Usable when the project configures mypy."""
        return "" if self.configured() else "mypy is not set up in the project"

    def check(
        self,
        rels: list[str],
        shadow: dict[str, str] | None = None,
    ) -> StepResult:
        """Check the files and return the findings of them: after they were written, or (with `shadow`) as the candidate texts would be."""
        arguments: dict[str, Any] = {
            "paths": rels,
            "root": str(self.project.root),
            "python": self.project.python,
        }
        if shadow:
            arguments["shadow"] = shadow
        if self.project.cache_dir is not None:
            arguments["cache_base"] = str(self.project.cache_dir)
        arguments["config_file"] = recommended_file(
            self.project, "mypy", rels[0] if rels else ""
        )
        answer = workers.shared_worker().call("mypy", self.seconds, **arguments)
        if "error" in answer:
            return StepResult(
                notice=pipeline_notice(
                    "mypy",
                    str(answer["error"]),
                    self.seconds,
                    str(answer.get("detail", "")),
                ),
            )
        if int(answer.get("status", 0)) >= workers.MYPY_FAILED:
            reason = (str(answer.get("err", "")) or str(answer.get("out", ""))).strip()
            return StepResult(
                notice=f"mypy could not check: {reason.splitlines()[-1][:300] if reason else 'error in the configuration'}; the type check is missing (command: python -m mypy <file>).",
            )
        findings = []
        for row in str(answer.get("out", "")).splitlines():
            match = MYPY_LINE.match(row.strip())
            if match and match.group("sev") != "note" and match.group("file") in rels:
                findings.append(
                    Finding(
                        int(match.group("line")),
                        match.group("code") or "mypy",
                        match.group("text"),
                        "type",
                        int(match.group("col") or 0),
                        "mypy",
                        match.group("sev"),
                    ),
                )
        extra = (
            " (without the plugins of the configuration)"
            if answer.get("without_plugins")
            else ""
        )
        return StepResult(
            findings=findings,
            detail=f"mypy {answer.get('version', '')}{extra}",
        )


# --------------------------------------------------------------------------------------------------------------------------- built in
class AstCheck(Adapter):
    """The check that needs no tool: syntax, names that are used but defined nowhere, unused imports (the rules `F821` and `F401` of the usual linters)."""

    name = "ast_check"
    roles = ("lint",)

    def lint(self, rel: str, text: str) -> StepResult:
        """Return the findings of the text."""
        if not rel.endswith(".py"):
            return StepResult()
        try:
            tree = ast.parse(text)
        except SyntaxError as error:
            return StepResult(
                findings=[
                    Finding(
                        error.lineno or 1,
                        "E999",
                        error.msg,
                        "syntax",
                        error.offset or 0,
                        "ast",
                        "error",
                    ),
                ],
            )
        findings: list[Finding] = []
        bound: set[str] = set(dir(builtins)) | {
            "__file__",
            "__name__",
            "__doc__",
            "__spec__",
            "__path__",
            "__package__",
            "__builtins__",
            "__class__",
            "__debug__",
        }
        loaded: list[ast.Name] = []
        used: set[str] = set()
        star = False
        imports: list[tuple[str, int, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    loaded.append(node)
                    used.add(node.id)
                else:
                    bound.add(node.id)
            elif isinstance(node, ast.Attribute):
                base = node
                while isinstance(base, ast.Attribute):
                    base = base.value  # type: ignore[assignment]
                if isinstance(base, ast.Name):
                    used.add(base.id)
            elif isinstance(
                node,
                ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
            ):
                bound.add(node.name)
                if not isinstance(node, ast.ClassDef):
                    bound.update(parameter_names(node.args))
            elif isinstance(node, ast.Lambda):
                bound.update(parameter_names(node.args))
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bound.add(node.name)
            elif isinstance(node, ast.Global | ast.Nonlocal):
                bound.update(node.names)
            elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
                bound.add(node.name)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                bound.add(node.rest)
            elif isinstance(node, ast.Import | ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        star = True
                        continue
                    name = alias.asname or alias.name.split(".")[0]
                    bound.add(name)
                    reexport = alias.asname is not None and alias.asname == alias.name
                    if (
                        not (
                            isinstance(node, ast.ImportFrom)
                            and node.module == "__future__"
                        )
                        and not reexport
                    ):
                        imports.append((name, node.lineno, alias.name))
        exported = _dunder_all(tree)
        if not star:
            seen: set[tuple[int, str]] = set()
            for node in loaded:
                if node.id not in bound and (node.lineno, node.id) not in seen:
                    seen.add((node.lineno, node.id))
                    findings.append(
                        Finding(
                            node.lineno,
                            "F821",
                            f"Undefined name `{node.id}`",
                            "name",
                            node.col_offset,
                            "ast",
                            "error",
                        ),
                    )
        if not rel.endswith("__init__.py"):
            findings.extend(
                Finding(
                    line,
                    "F401",
                    f"`{full}` imported but unused",
                    "lint",
                    0,
                    "ast",
                    "warning",
                    "remove the import",
                )
                for name, line, full in imports
                if name not in used and name not in exported
            )
        return StepResult(findings=findings)


def _dunder_all(tree: ast.Module) -> set[str]:
    """Return the names in `__all__` of a module."""
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in stmt.targets
        ):
            with contextlib.suppress(ValueError):
                value = ast.literal_eval(stmt.value)
                if isinstance(value, list | tuple):
                    return {str(v) for v in value}
    return set()


# --------------------------------------------------------------------------------------------------------------------------- the exception: a command from the configuration
class CommandAdapter(Adapter):
    """A command of the **user configuration** for a tool without a public interface (`[code_gate.tools.<extension>] format = ["prettier", "--stdin-filepath", "{file}"]`). Never from the model."""

    name = "command"
    roles = ("format", "lint")

    def __init__(self, project: Project) -> None:
        """Read the table `[code_gate.tools]` of the options."""
        super().__init__(project)
        self.tools: dict[str, dict[str, list[str]]] = project.options.get("tools", {})

    def configured(self) -> bool:
        """Tell whether the configuration names a command."""
        return bool(self.tools)

    def detect(self) -> str:
        """Usable when the configuration names a command."""
        return "" if self.tools else "no command in [code_gate.tools]"

    def _run(
        self,
        command: list[str],
        rel: str,
        text: str,
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(  # noqa: S603  # nosec B603
                [
                    str(self.project.root / rel) if part == "{file}" else part
                    for part in command
                ],
                input=text,
                capture_output=True,
                text=True,
                timeout=COMMAND_SECONDS,
                check=False,
                cwd=self.project.root,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def format(self, rel: str, text: str) -> StepResult:
        """Format with the configured command for the extension."""
        command = self.tools.get(rel.rsplit(".", 1)[-1], {}).get("format")
        if not command:
            return StepResult()
        done = self._run(command, rel, text)
        if done is None or done.returncode != 0 or not done.stdout:
            return StepResult(
                notice=f"Formatting with `{command[0]}` failed or took too long.",
            )
        return StepResult(text=done.stdout, detail=command[0])

    def lint(self, rel: str, text: str) -> StepResult:
        """Lint with the configured command (output lines `file:line[:col]: code text`)."""
        command = self.tools.get(rel.rsplit(".", 1)[-1], {}).get("lint")
        if not command:
            return StepResult()
        done = self._run(command, rel, text)
        if done is None:
            return StepResult(
                notice=f"Checking with `{command[0]}` failed or took too long.",
            )
        findings = []
        for row in done.stdout.splitlines():
            match = CONCISE.match(row)
            if match:
                code, _, said = match.group(3).partition(" ")
                findings.append(
                    Finding(
                        int(match.group(2)),
                        code,
                        said or code,
                        "lint",
                        0,
                        command[0],
                        "warning",
                    ),
                )
        return StepResult(findings=findings, detail=command[0])


def adapter_classes() -> list[type[Adapter]]:
    """Return the adapters in the order they are tried (the language-server adapters come from `fachwerk_mcp.lsp.adapters`)."""
    return [
        BlackApi,
        IsortApi,
        lsp_adapters.RuffLsp,
        RuffCli,
        lsp_adapters.TyLsp,
        MypyApi,
        BanditAdapter,
        Flake8Adapter,
        PylintAdapter,
        CommandAdapter,
        AstCheck,
    ]


__all__ = [
    "LEVELS",
    "PYTHON_SUFFIXES",
    "Adapter",
    "AstCheck",
    "BlackApi",
    "CommandAdapter",
    "Finding",
    "IsortApi",
    "MypyApi",
    "Project",
    "StepResult",
    "adapter_classes",
    "fix_touches_only",
    "not_installed",
    "pipeline_notice",
]
