# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Hints for the findings of ty: fix the code first, and which ignore comment ty honors if the author decides to keep a finding.

Nothing is suppressed here. The text says what ty honors on the line it reports: `# ty: ignore[rule]`, `# type: ignore[ty:rule]` and a bare `# type: ignore`, but not the
codes of other checkers (`# type: ignore[attr-defined]` is for mypy; ty#2928). A bare `# type: ignore` only counts on the line where ty reports, so it does not help on another
line of a statement that spans several lines. The comments are found with `tokenize` (a `#` in a string is no comment) and the statements with `ast`.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import re
import tokenize
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from fachwerk_mcp.code.findings import Finding

SESSION_NOTE: Final = (
    "These hints come from ty. ty honors `# ty: ignore[rule]`, `# type: ignore[ty:rule]` "
    "and a bare `# type: ignore` on the reported line, not the codes of mypy."
)
#: `# type: ignore` at the start of a comment, with the codes in brackets when there are any
_TYPE_IGNORE: Final = re.compile(r"#\s*type:\s*ignore(?:\[([^\]]*)\])?(?=\s|#|$)")


@dataclass(frozen=True)
class IgnoreComment:
    """A `# type: ignore` comment: the line it stands on and its codes (empty: a bare one)."""

    line: int
    codes: tuple[str, ...]


def type_ignores(text: str) -> dict[int, IgnoreComment]:
    """Return the `# type: ignore` comments of a text by line (from 1), found as comment tokens; an untokenizable text has none."""
    found: dict[int, IgnoreComment] = {}
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type != tokenize.COMMENT:
                continue
            match = _TYPE_IGNORE.match(token.string)
            if match:
                codes = tuple(
                    c.strip() for c in (match.group(1) or "").split(",") if c.strip()
                )
                found[token.start[0]] = IgnoreComment(token.start[0], codes)
    except (tokenize.TokenError, SyntaxError):
        return {}
    return found


def _header_end(node: ast.stmt) -> int:
    """Return the last line of the statement itself: for a compound statement the line before its body."""
    body = getattr(node, "body", None)
    if isinstance(body, list) and body and isinstance(body[0], ast.stmt):
        return max(node.lineno, body[0].lineno - 1)
    return node.end_lineno or node.lineno


def statement_lines(text: str, line: int) -> range:
    """Return the lines of the innermost statement that holds `line` (only the header of a compound statement); just `line` if there is none."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return range(line, line + 1)
    best = range(line, line + 1)
    size: int | None = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        first, last = node.lineno, _header_end(node)
        if first <= line <= last and (size is None or last - first < size):
            best, size = range(first, last + 1), last - first
    return best


def _ignore_text(rule: str) -> str:
    return f"`# ty: ignore[{rule}]`"


def hint_for(finding: Finding, text: str) -> str:
    """Return the hint for one finding of ty in the candidate `text`."""
    rule = finding.code
    lines = text.split("\n")
    comments = type_ignores(text)
    here = comments.get(finding.line)
    mypy_codes = [c for c in here.codes if not c.startswith("ty:")] if here else []
    if mypy_codes and 0 < finding.line <= len(lines):
        shown = ", ".join(mypy_codes)
        proposed = f"{lines[finding.line - 1].rstrip()}  # ty: ignore[{rule}]"
        return (
            f"The line already has `# type: ignore[{shown}]`. ty does not honor the codes of other checkers (ty#2928). "
            "Fix the code if you can. Otherwise keep the ignore and add the ty comment after it:\n"
            f"        {proposed}"
        )
    span = statement_lines(text, finding.line)
    if here is None or not here.codes:
        elsewhere = [
            n
            for n in span
            if n != finding.line and n in comments and not comments[n].codes
        ]
        if elsewhere:
            return (
                f"There is a `# type: ignore` on line {elsewhere[0]} of this statement. ty honors it only on the line it reports ({finding.line}). "
                f"Fix the code if you can. Otherwise put {_ignore_text(rule)} on line {finding.line}."
            )
    return (
        f"Fix the code. Add an ignore only if it cannot be fixed: {_ignore_text(rule)}."
    )


@dataclass
class TyHints:
    """The hints of one project: they say once per session where they come from."""

    told: bool = field(default=False)

    def annotate(self, findings: list[Finding], text: str) -> list[Finding]:
        """Return the findings of ty with the hint in `fix`; the first answer that has any starts with `SESSION_NOTE`."""
        out: list[Finding] = []
        for finding in findings:
            hint = hint_for(finding, text) if not finding.path else ""
            if hint and not self.told:
                hint = f"{SESSION_NOTE}\n    {hint}"
                self.told = True
            out.append(dataclasses.replace(finding, fix=hint) if hint else finding)
        return out
