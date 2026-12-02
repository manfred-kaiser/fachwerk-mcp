# Copyright 2026 The Fachwerk authors. Released under the MIT license.
# ruff: noqa: ARG002
# pylint: disable=unused-argument
"""The shared parts of the adapters of the write gate: the `Adapter` base class, the result types and the notices.

An adapter has a `name`, `roles` (`format`, `fix`, `lint`, `types`, `check` after the write), `detect()` (empty when the adapter can work, else the reason) and
the methods of its roles. The adapters themselves live in `fachwerk_mcp.code.adapters` (black, isort, mypy, built-in syntax checks, a configured command) and
`fachwerk_mcp.lsp.adapters` (ruff and ty as language servers); both import this module, so the gate and the language-server layer stay independent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code import workers
from fachwerk_mcp.code.pyast import line_opcodes
from fachwerk_mcp.code.toolconfig import read_tool_tables

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.gate_profile import GatePlan
    from fachwerk_mcp.lsp.hub import LspHub

#: the files the Python tools (index, syntax tree, type server) understand
PYTHON_SUFFIXES = (".py", ".pyi")
LEVELS = ("syntax", "name", "lint", "chain", "type")


@dataclass(frozen=True)
class Finding:
    """One finding: where, which tool, which rule, how serious, what, and of which class (`syntax`, `name`, `lint`, `chain`, `type`).

    `chain` is a finding of a tool of the project's chain (bandit, flake8, pylint, ruff with the recommended settings, or ruff when the project's own chain fails on it): a new one
    stops the write. `path` is the file when it is not the one that was written (a file that uses it).
    """

    line: int
    code: str
    text: str
    level: str = "lint"
    col: int = 0
    source: str = ""
    severity: str = "error"
    fix: str = ""
    path: str = ""

    def key(self) -> tuple[str, str]:
        """Return what identifies the finding without its position (to tell new findings from old ones)."""
        return self.code, f"{self.path}: {self.text}" if self.path else self.text

    def dedupe_key(self) -> tuple[int, str]:
        """Return what makes two reports of the same problem (a language server and a linter) one."""
        return self.line, self.code or self.text[:40]


@dataclass
class StepResult:
    """The answer of one step: a changed text (`text`), findings, and a notice when the step could not run (`notice`)."""

    text: str | None = None
    findings: list[Finding] = field(default_factory=list)
    notice: str = ""
    detail: str = ""
    #: why a tool of the chain could not check (not installed, crashed, timed out): the gate does not take that for a pass
    unavailable: str = ""


@dataclass
class Project:
    """What the adapters need to know about the project: folder, interpreter, the `[tool]` tables, the user configuration and the language servers."""

    root: Path
    python: str
    tool: dict[str, Any]
    config_file: Path | None = None
    lsp: LspHub | None = None
    options: dict[str, Any] = field(default_factory=dict)
    #: the folder that holds the caches of the server (mypy keeps its cache there instead of in the project); None: the temporary folder
    cache_dir: Path | None = None
    #: which tools run with whose settings (`fachwerk_mcp.code.gate_profile`); None: the tools the project configures, with its settings
    plan: GatePlan | None = None

    @classmethod
    def read(
        cls,
        root: Path,
        python: str,
        config_file: Path | None = None,
        lsp: LspHub | None = None,
        options: dict[str, Any] | None = None,
        cache_dir: Path | None = None,
        plan: GatePlan | None = None,
    ) -> Project:
        """Read the configuration files of the project."""
        return cls(
            root,
            python,
            read_tool_tables(root),
            config_file,
            lsp,
            options or {},
            cache_dir,
            plan,
        )

    def has(self, *names: str) -> bool:
        """Tell whether the gate runs one of the tools: with a plan the profile decides, else the project configures it (a `[tool.<name>]` table or the file of the tool)."""
        if self.plan is not None:
            return any(
                self.plan.policy_of(n) in {"recommended", "project"} for n in names
            )
        files = {
            "black": (),
            "isort": (".isort.cfg",),
            "mypy": ("mypy.ini", ".mypy.ini"),
            "ruff": ("ruff.toml", ".ruff.toml"),
            "ty": ("ty.toml",),
        }
        return any(
            n in self.tool or any((self.root / f).is_file() for f in files.get(n, ()))
            for n in names
        )


class Adapter:
    """The base of an adapter: subclasses set `name` and `roles` and implement what they promise."""

    name = ""
    roles: tuple[str, ...] = ()
    #: the tool is slow (pylint): the setting `pylint = "check"` keeps it from every write
    slow = False
    #: the old state is linted only when the candidate has findings
    lazy_baseline = False
    #: a tool of the chain that cannot run is a failure of the write (the gate blocks it), not a skipped step
    required = False

    def __init__(self, project: Project) -> None:
        """Take the project."""
        self.project = project

    def detect(self) -> str:
        """Return an empty string when the adapter can work for this project, else the reason."""
        return ""

    def cache_key(self, rel: str) -> tuple[str, ...] | None:
        """Return what its findings depend on besides the text (tool, version, configuration, policy version, file), or None when they are not kept in the result cache of the baseline."""
        return None

    def configured(self) -> bool:
        """Tell whether the project asks for this tool: only then a tool that cannot work is a notice (not a tool the project never used)."""
        return False

    def format(
        self,
        rel: str,
        text: str,
    ) -> StepResult:
        """Return the formatted text (`text` None: nothing could be done)."""
        return StepResult()

    def fix(self, rel: str, text: str) -> StepResult:
        """Return the text with the safe corrections applied (imports, safe lint fixes)."""
        return StepResult()

    def lint(self, rel: str, text: str) -> StepResult:
        """Return the findings of a text."""
        return StepResult()

    def types(self, rel: str, text: str) -> StepResult:
        """Return the type findings of a candidate text (before it is written)."""
        return StepResult()

    def check(
        self,
        rels: list[str],
        shadow: dict[str, str] | None = None,
    ) -> StepResult:
        """Return findings of files (tools that only work on files: mypy). `shadow` maps files to candidate texts the tool must see instead of the files on disk (the check before the write)."""
        return StepResult()


def not_installed(tool: str) -> str:
    """Return the notice for a tool that is missing in the environment of the server."""
    return f"{tool} is not installed in the environment of the server (reinstall fachwerk-mcp)."


def pipeline_notice(
    tool: str,
    error: str,
    seconds: float = 0,
    detail: str = "",
) -> str:
    """Return the notice for a tool that did not finish: not installed, time limit, cancelled, crashed (with the reason `detail`), or the text of the tool."""
    if error == workers.NOT_INSTALLED:
        return not_installed(tool)
    if error == workers.TIMEOUT:
        return f"{tool} was stopped after {seconds:g} s (time limit); the check is missing. The file is valid all the same; check it again later."
    if error == workers.CANCELLED:
        return (
            f"{tool} was stopped because the call was cancelled; the check is missing."
        )
    if error == workers.CRASHED:
        why = f" ({detail})" if detail else ""
        return f"{tool}: the work process crashed{why} and is started again next time; the check is missing. Check again."
    return f"{tool} could not check: {error}"


# --------------------------------------------------------------------------------------------------------------------------- helpers for the gate
def fix_touches_only(before: str, fixed: str, allowed: set[int]) -> bool:
    """Tell whether a fix changed only lines of `before` that are in `allowed` (the lines the model wrote): a fix elsewhere is not applied."""
    for tag, i1, i2, _j1, _j2 in line_opcodes(before, fixed):
        if tag == "equal":
            continue
        lines = range(i1 + 1, i2 + 1) if i2 > i1 else (i1, i1 + 1)
        if not any(n in allowed for n in lines):
            return False
    return True
