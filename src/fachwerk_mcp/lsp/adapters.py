# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The language servers as steps of the write gate: ruff (format, safe fixes, lint) and ty (types of a candidate text).

Both go through the `LspHub` of the project (`Project.lsp`): the candidate text is opened on a server that is in step with the disk, its diagnostics are pulled,
and the document is closed again. A server that is missing, crashed or switched off after crashing is a *notice* in the result, never an exception and never a
silent skip; the other steps of the gate (black, isort, mypy) go on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import (
    PYTHON_SUFFIXES,
    Adapter,
    Finding,
    StepResult,
)
from fachwerk_mcp.lsp.client import LspUnavailableError
from fachwerk_mcp.lsp.hub import ROLE_LINT, ROLE_TYPES

if TYPE_CHECKING:
    from fachwerk_mcp.lsp.models import Diagnostic
    from fachwerk_mcp.lsp.operations import Operations

NO_ACCESS = "no language-server access"
MESSAGE_LIMIT = 300
SYNTAX_CODES = frozenset({"invalid-syntax", "E999"})
NAME_CODES = frozenset({"F821", "F822", "F823", "unresolved-reference"})


def skipped(server: str, rel: str, reason: str) -> str:
    """Return the notice for a file a server did not check: why, and that this says nothing about the code."""
    return f"{server} did not check {rel}: {reason} That says nothing about your code; the other checks go on."


def to_findings(
    items: list[Diagnostic], source: str, level: str = "lint"
) -> list[Finding]:
    """Turn diagnostics into findings (lines and columns from 1)."""
    return [
        Finding(
            item.range.start.line,
            item.code or source,
            " ".join(item.message.split())[:MESSAGE_LIMIT],
            level,
            item.range.start.column,
            item.source or source,
            item.severity,
        )
        for item in items
    ]


def ruff_level(finding: Finding) -> str:
    """Return the class of a ruff finding: syntax error, undefined name or lint."""
    if (
        finding.code in SYNTAX_CODES
        or finding.code.startswith("E9")
        or finding.text.startswith("SyntaxError")
    ):
        return "syntax"
    return "name" if finding.code in NAME_CODES else "lint"


class _LspAdapter(Adapter):
    """The part both adapters share: reaching the operations of the server of a role."""

    role = ""
    server = ""

    def detect(self) -> str:
        """Usable when the project has language-server access and the program of the role is installed."""
        hub = self.project.lsp
        if hub is None:
            return NO_ACCESS
        problem = hub.problem(self.role)
        return f"{self.server} {problem}" if problem else ""

    def _operations(self) -> Operations:
        """Return the operations of the server for this project; `LspUnavailableError` when there is none."""
        if self.project.lsp is None:
            raise LspUnavailableError(NO_ACCESS)
        return self.project.lsp.operations(self.project.root, self.role)


class RuffLsp(_LspAdapter):
    """Lint, format and fix with the language server of ruff (`ruff server`): diagnostics, formatting, the code actions `source.organizeImports` and `source.fixAll`."""

    name = "ruff_lsp"
    roles = ("format", "fix", "lint")
    role = ROLE_LINT
    server = "ruff"

    def configured(self) -> bool:
        """Tell whether the project configures ruff."""
        return self.project.has("ruff")

    def detect(self) -> str:
        """Usable when the project configures ruff and the server is available."""
        if not self.configured():
            return "ruff is not set up in the project"
        return super().detect()

    def lint(self, rel: str, text: str) -> StepResult:
        """Return the diagnostics of ruff for the text."""
        try:
            answer = self._operations().diagnostics(rel, text)
        except LspUnavailableError as exc:
            return StepResult(notice=skipped("ruff", rel, exc.text()))
        if not answer.ok:
            return StepResult(notice=skipped("ruff", rel, answer.unavailable))
        out = [
            Finding(f.line, f.code, f.text, ruff_level(f), f.col, "ruff", f.severity)
            for f in to_findings(answer.value, "ruff")
        ]
        return StepResult(findings=out, detail="ruff")

    def format(self, rel: str, text: str) -> StepResult:
        """Return the text formatted by `ruff server`."""
        try:
            answer = self._operations().format(rel, text)
        except LspUnavailableError as exc:
            return StepResult(notice=skipped("ruff", rel, exc.text()))
        if not answer.ok:
            return StepResult(notice=skipped("ruff", rel, answer.unavailable))
        return StepResult(text=answer.value, detail="ruff format")

    def fix(self, rel: str, text: str) -> StepResult:
        """Return the text with the safe fixes of ruff applied (`source.organizeImports`, `source.fixAll`); suppression comments are never added."""
        try:
            answer = self._operations().fix(rel, text)
        except LspUnavailableError as exc:
            return StepResult(notice=skipped("ruff", rel, exc.text()))
        if not answer.ok:
            return StepResult(notice=skipped("ruff", rel, answer.unavailable))
        return StepResult(text=answer.value, detail="ruff fix")


class TyLsp(_LspAdapter):
    """Types and semantics from the language server `ty`: the diagnostics of a candidate text, as a fresh server would give them."""

    name = "ty_lsp"
    roles = ("types",)
    role = ROLE_TYPES
    server = "ty"

    def types(self, rel: str, text: str) -> StepResult:
        """Return the findings of the server for the text, errors and warnings."""
        if not rel.endswith(PYTHON_SUFFIXES):
            return StepResult()
        try:
            planned = self.project.options.get("planned")
            overlay = (
                {k: v for k, v in planned.items() if k != rel}
                if isinstance(planned, dict)
                else None
            )
            answer = self._operations().diagnostics(rel, text, overlay=overlay)
        except LspUnavailableError as exc:
            return StepResult(notice=skipped("ty", rel, exc.text()))
        if not answer.ok:
            return StepResult(notice=skipped("ty", rel, answer.unavailable))
        found = [
            f
            for f in to_findings(answer.value, "ty", "type")
            if f.severity in ("error", "warning")
        ]
        return StepResult(findings=found, detail="ty")


__all__ = ["NO_ACCESS", "RuffLsp", "TyLsp", "ruff_level", "skipped", "to_findings"]
