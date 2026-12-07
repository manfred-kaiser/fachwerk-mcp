# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""The result of the write gate for one candidate text and the report the agent reads.

The report names every finding completely (file, line, column, rule, severity, message, the source lines around it), sorted, without doubles, capped with "+N more".
A step that could not run is a **notice** of its own, never a silent skip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fachwerk_mcp.code import light

if TYPE_CHECKING:
    from fachwerk_mcp.code.findings import Finding

#: findings (after the first ones, only errors) with the source lines around them
CONTEXT_FINDINGS = 3
SHOWN_FINDINGS = 10
CONTEXT_LINES = 2
NOT_PYTHON = "Checks: none (not a Python file)"


@dataclass
class Verdict:
    """What the gate found about one candidate text: the text to write, why it must not be written (empty: it may), and everything for the report."""

    text: str
    rel: str = ""
    blocked: str = ""
    summary: str = ""
    findings: list[Finding] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    note: str = ""
    #: findings of the old text that the new one still has (they do not block; counted)
    legacy: int = 0
    #: findings in the list that would block a write (a read-only check lists them with the advice)
    errors: int = 0
    #: the line about the time the steps of the call took (empty for a quick call)
    timing: str = ""
    #: the one `Checks:` line (empty for a file that is not Python)
    light_line: str = ""
    #: who gave the advice, for the header of the list (default: the ruff of the server)
    advice_by: str = ""

    def card_line(self) -> str:
        """Return the one line of a summary card: `Checks: syntax ok; universal lint: 0 new findings (ruff 0.17.6)`."""
        return self.light_line or NOT_PYTHON

    def report(self, text: str | None = None, limit: int | None = None) -> str:
        """Return the report for the agent: what was checked, what stays open (complete, with the source lines), and the notices."""
        lines = [self.light_line or NOT_PYTHON + "."]
        if self.timing:
            lines.append(self.timing)
        if self.findings and self.errors:
            lines.append(
                f"Findings (ruff {light.ruff_version()}): {self.errors} would block a write, the others are advice:"
            )
        elif self.findings:
            lines.append(
                f"Advice ({self.advice_by or 'ruff ' + light.ruff_version()}; advice never blocks a write, you decide):"
            )
        lines.extend(self.finding_lines(text, limit))
        if self.legacy:
            lines.append(
                f"({self.legacy} existing findings in this file were there before your change; they do not block.)"
            )
        lines.extend(f"Note on the checks: {n}" for n in self.notices)
        if self.note:
            lines.append(self.note)
        return "\n".join(lines)

    def finding_lines(
        self,
        text: str | None = None,
        limit: int | None = None,
        tool: str = "code_check",
    ) -> list[str]:
        """Return the findings as lines: where, source, rule, severity, message and the source lines around it; capped at `limit` (default `SHOWN_FINDINGS`), the rest counted by rule. `tool` is the tool whose `all_findings` the cap names."""
        limit = SHOWN_FINDINGS if limit is None else limit
        lines: list[str] = []
        source = (text if text is not None else self.text).split("\n")
        if source[-1] == "":
            source.pop()  # the line break that ends the text is no line of its own
        for position, f in enumerate(self.findings[:limit]):
            where = f"{f.path or self.rel}:{f.line}" + (f":{f.col}" if f.col else "")
            rule = f" {f.code}" if f.code and f.code != f.source else ""
            lines.append(f"- {where} {f.source or '?'}{rule} [{label_of(f)}] {f.text}")
            if position >= CONTEXT_FINDINGS and f.severity != "error":
                continue  # the source lines only for the first findings and for errors: a long list of warnings stays short
            first = max(f.line - CONTEXT_LINES, 1)
            last = min(f.line + CONTEXT_LINES, len(source))
            lines.extend(
                f"    {number}{'>' if number == f.line else ' '} {source[number - 1][:140]}"
                for number in range(first, last + 1)
            )
            if f.fix:
                lines.append(f"    Suggestion: {f.fix}")
        rest = self.findings[limit:]
        if rest:
            lines.append(_rest_line(rest, tool))
        return lines


def label_of(finding: Finding) -> str:
    """Return the label of a finding in the report: `hint` for advice (it never blocks), else the severity."""
    if finding.level == "advice" or (
        finding.level == "type" and finding.severity != "error"
    ):
        return "hint"
    return finding.severity


@dataclass
class BatchVerdict:
    """What the gate found about a change over several files: one `Verdict` per file, and why nothing may be written (empty: every file may)."""

    verdicts: dict[str, Verdict] = field(default_factory=dict)
    blocked: str = ""

    @property
    def writable(self) -> bool:
        """Tell whether the whole batch may be written (all or nothing)."""
        return not self.blocked


def _rest_line(rest: list[Finding], tool: str) -> str:
    """Return the line that counts the findings beyond the cap, by rule."""
    counts: dict[str, int] = {}
    for f in rest:
        counts[f.code] = counts.get(f.code, 0) + 1
    top = sorted(counts.items(), key=lambda item: -item[1])[:5]
    by_rule = ", ".join(f"{code} ({number}x)" for code, number in top)
    more = " ..." if len(counts) > len(top) else ""
    return f"(+{len(rest)} more findings, by rule: {by_rule}{more}; `{tool}` with all_findings=true shows all)"
