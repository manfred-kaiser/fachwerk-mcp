# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""The result of the write gate for one candidate text and the report the agent reads.

The report names every finding completely (file, line, column, source, rule, severity, message, the source lines around it, a hint for the fix), sorted, without
doubles, capped with "+N more". A step that could not run is a **notice** of its own, never a silent skip. Removed code is named in its own line
(`fachwerk_mcp.code.gate_removals`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fachwerk_mcp.code.adapter_base import PYTHON_SUFFIXES
from fachwerk_mcp.code.gate_profile import tools_in
from fachwerk_mcp.code.gate_removals import NOTABLE_LINES, shown

if TYPE_CHECKING:
    from fachwerk_mcp.code.adapter_base import Finding

#: findings (after the first ones, only errors) with the source lines around them
CONTEXT_FINDINGS = 3
SHOWN_FINDINGS = 10
CONTEXT_LINES = 2
#: lines named in the note about an automatic fix
FIXED_LINES_SHOWN = 4
#: what the `ran` entries stand for in the report
TOOL_NAMES = (("types", "ty"), ("check", "mypy"))


@dataclass
class Verdict:  # pylint: disable=too-many-instance-attributes
    """What the gate found about one candidate text: the text to write, why it must not be written (empty: it may), and everything for the report."""

    text: str
    rel: str = ""
    blocked: str = ""
    summary: str = ""
    formatted: str = ""
    fixed: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)
    steps: int = 0
    note: str = ""
    #: the candidate text as the tool handed it in (before fixes and formatting)
    submitted: str = ""
    #: the type check of the file ran (or was tried) before the write: nothing is left to check after it
    pre_checked: bool = False
    #: findings on the changed lines that the file had before the change (not listed, only counted)
    known: int = 0
    #: type errors on the changed lines that the file had before (same rule and message): counted, not listed
    known_types: int = 0
    #: definitions and module variables the change removed (not changed): named in the report
    removed: list[str] = field(default_factory=list)
    lines_removed: int = 0
    lines_added: int = 0
    #: earlier findings that are gone only because their lines were deleted (`F841 line 12`)
    removal_fixed: list[str] = field(default_factory=list)
    #: the adapters that ran (names of the adapters): the report names their tools
    tools: list[str] = field(default_factory=list)
    #: tools of the chain that could not check (text: which tool, why, that the write was not checked by it)
    skipped: list[str] = field(default_factory=list)
    #: checks that ran at reduced scope or not at all on this write (one short line each)
    reduced: list[str] = field(default_factory=list)
    #: findings of the recommended policy that the file had before the change (they do not block; counted)
    legacy: int = 0
    #: where the before state came from when findings were matched against it (`git HEAD`, `the first look of the server`)
    baseline_source: str = ""
    #: conflicts between two tools that the gate found (which rewrite brought in which finding)
    conflicts: list[str] = field(default_factory=list)
    #: the lines about the chain (profile, linters the gate does not run); empty when the project matches the recommended chain
    chain: list[str] = field(default_factory=list)

    def count(self, *levels: str) -> int:
        """Return the number of findings of the given classes."""
        return sum(1 for f in self.findings if f.level in levels)

    def card_line(self) -> str:
        """Return the one line of a summary card: `Checks: formatted · lint 0 · types 0` (no format part for a file that is not Python and was not formatted)."""
        parts: list[str] = []
        if self.formatted:
            parts.append("formatted")
        elif self.rel.endswith(PYTHON_SUFFIXES):
            parts.append("not reformatted")
        if self.fixed:
            parts.append("autofix")
        if "lint" in self.ran:
            parts.append(f"lint {self.count('lint', 'chain', 'name', 'syntax')}")
        if "types" in self.ran or "check" in self.ran:
            parts.append(f"types {self.count('type')}")
        return "Checks: " + (" · ".join(parts) or "none (not a Python file)")

    def _done_parts(self) -> list[str]:
        """Return what the gate did, one phrase each."""
        done: list[str] = []
        if self.formatted:
            done.append(f"formatted: yes ({self.formatted}), do not format yourself")
        elif self.rel.endswith(PYTHON_SUFFIXES):
            done.append("formatted: no")
        if self.fixed:
            done.append("fixed automatically: " + ", ".join(self.fixed))
        if "lint" in self.ran:
            linters = [t for t in tools_in(self.tools) if t not in {"ty", "mypy"}]
            done.append(
                f"lint: {self.count('lint', 'chain', 'name', 'syntax')} open"
                + (f" ({', '.join(linters)})" if linters else "")
            )
        tools = [name for key, name in TOOL_NAMES if key in self.ran]
        if tools:
            done.append(f"types: {self.count('type')} open ({', '.join(tools)})")
        if "types-skipped" in self.ran:
            done.append("types of the language server: not checked (see the notes)")
        if self.summary:
            done.append(self.summary)
        return done

    def removal_lines(self) -> list[str]:
        """Return the lines that say what the change deleted: named definitions and variables, the line counts, earlier findings that went away with their lines. Empty for a change that deletes nothing worth a line."""
        notable = self.removed or self.removal_fixed
        if not notable and self.lines_removed < NOTABLE_LINES:
            return []
        counts = f"{self.lines_removed} lines removed, {self.lines_added} added"
        lines = []
        if self.removed:
            lines.append(
                f"Removed, not just changed: {shown(self.removed)} ({counts}). Check that deleting this was intended: deleting code is not a fix for a rule violation."
            )
        else:
            lines.append(f"Deleted code: {counts}.")
        if self.removal_fixed:
            lines.append(
                f"Earlier findings that are gone only because their lines were deleted: {shown(self.removal_fixed)}. Make sure the code was not needed."
            )
        return lines

    def report(self, text: str | None = None, limit: int | None = None) -> str:
        """Return the report for the agent: what was done automatically, what stays open (complete, with the source lines), what was removed, and the notices. A file that is not Python gets no format line unless a formatter of the configuration ran."""
        done = self._done_parts()
        lines = [
            (
                "Checks: " + "; ".join(done) + "."
                if done
                else "Checks: none (not a Python file)."
            ),
        ]
        if self.findings:
            lines.append("Open, you decide (fix it in the next step):")
        lines.extend(self.finding_lines(text, limit))
        lines.extend(self.removal_lines())
        if self.known:
            lines.append(
                f"({self.known} lint findings on the changed lines existed before; they are not listed, `check` shows them.)",
            )
        if self.legacy:
            lines.append(
                f"({self.legacy} existing findings in this file (before your change, {self.baseline_source or 'earlier text'}); they do not block, `check` with existing=true lists them.)",
            )
        if self.known_types:
            lines.append(
                f"({self.known_types} type errors on the changed lines existed before; they are not listed, `check` shows them.)",
            )
        lines.extend(f"Note on the checks: {n}" for n in self.notices)
        lines.extend(dict.fromkeys(self.reduced))
        lines.extend(self.chain)
        if self.note:
            lines.append(self.note)
        return "\n".join(lines)

    def finding_lines(
        self,
        text: str | None = None,
        limit: int | None = None,
        tool: str = "check",
    ) -> list[str]:
        """Return the findings as lines: where, source, rule, severity, message, the source lines around it and the hint for the fix; capped at `limit` (default `SHOWN_FINDINGS`), the rest counted by rule. `tool` is the tool whose `all_findings` the cap names. A rule that is only the name of the source (a server that gave no code) is not repeated."""
        limit = SHOWN_FINDINGS if limit is None else limit
        lines: list[str] = []
        source = (text if text is not None else self.text).split("\n")
        for position, f in enumerate(self.findings[:limit]):
            where = f"{f.path or self.rel}:{f.line}" + (f":{f.col}" if f.col else "")
            rule = f" {f.code}" if f.code and f.code != f.source else ""
            lines.append(
                f"- {where} {f.source or '?'}{rule} [{f.severity}] {f.text}",
            )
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


def _rest_line(rest: list[Finding], tool: str) -> str:
    """Return the line that counts the findings beyond the cap, by rule."""
    counts: dict[str, int] = {}
    for f in rest:
        counts[f.code] = counts.get(f.code, 0) + 1
    top = sorted(counts.items(), key=lambda item: -item[1])[:5]
    by_rule = ", ".join(f"{code} ({number}x)" for code, number in top)
    more = " ..." if len(counts) > len(top) else ""
    return f"(+{len(rest)} more findings, by rule: {by_rule}{more}; `{tool}` with all_findings=true shows all)"
