# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What a change deletes, said out loud: removed definitions and variables, deleted lines, a deleted file.

An agent that is told to satisfy a rule often does so by deleting the code that breaks it. The write gate therefore never keeps a removal quiet: the report names
the definitions and variables that are gone (not just changed), counts the lines, and says which earlier findings went away only because their lines were deleted.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from fachwerk_mcp.code import pyast

if TYPE_CHECKING:
    from collections.abc import Iterable

    from fachwerk_mcp.code.adapter_base import Finding

#: names listed for one removal or one deleted file; the rest is counted
SHOWN_NAMES = 8
#: lines (removed or added) from which a change is called out even when no definition is gone
NOTABLE_LINES = 10


def module_variables(tree: ast.Module) -> set[str]:
    """Return the names assigned at module level (plain and annotated assignments)."""
    names: set[str] = set()
    for stmt in tree.body:
        targets: list[ast.expr] = []
        if isinstance(stmt, ast.Assign):
            targets = list(stmt.targets)
        elif isinstance(stmt, ast.AnnAssign):
            targets = [stmt.target]
        for target in targets:
            names.update(
                node.id for node in ast.walk(target) if isinstance(node, ast.Name)
            )
    return names


def _without_members(removed: Iterable[str]) -> list[str]:
    """Return the removed units without the members of a removed class (`Foo.bar` when `Foo` is gone too), with the number of members noted on the class."""
    units = list(removed)
    top = [q for q in units if not any(q.startswith(other + ".") for other in units)]
    out = []
    for qual in top:
        members = sum(1 for other in units if other.startswith(qual + "."))
        out.append(f"{qual} (with {members} members)" if members else qual)
    return out


def removed_names(before: str, after: str) -> list[str]:
    """Return the definitions and module variables that `before` has and `after` has not (`SyntaxError` when one of them does not parse)."""
    old, new = ast.parse(before), ast.parse(after)
    gone = _without_members(pyast.structure_diff(before, after)[2])
    variables = sorted(module_variables(old) - module_variables(new))
    return [*gone, *(f"variable {name}" for name in variables)]


def line_counts(before: str, after: str) -> tuple[int, int]:
    """Return (lines of `before` that are gone, lines of `after` that are new); a changed line counts on both sides."""
    removed = added = 0
    for tag, i1, i2, j1, j2 in pyast.line_opcodes(before, after):
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    return removed, added


def deleted_lines(before: str, after: str) -> set[int]:
    """Return the line numbers (from 1) of `before` that were deleted outright: lines that were only changed do not count (changing a line may be the fix)."""
    found: set[int] = set()
    for tag, i1, i2, _j1, _j2 in pyast.line_opcodes(before, after):
        if tag == "delete":
            found.update(range(i1 + 1, i2 + 1))
    return found


def vanished_with_lines(
    before_findings: list[Finding],
    after_findings: list[Finding],
    lines: set[int],
) -> list[str]:
    """Return the earlier findings that are gone only because their lines were deleted (`F841 line 12`): a finding of `before_findings` on a deleted line that `after_findings` does not have."""
    left = [f.key() for f in after_findings]
    gone: list[str] = []
    for finding in before_findings:
        key = finding.key()
        if key in left:
            left.remove(key)
        elif finding.line in lines:
            gone.append(f"{finding.code or finding.source} line {finding.line}")
    return gone


def shown(names: list[str], limit: int = SHOWN_NAMES) -> str:
    """Return the names joined, at most `limit`, the rest counted."""
    text = ", ".join(names[:limit])
    return f"{text}, +{len(names) - limit} more" if len(names) > limit else text


def describe_deleted_file(rel: str, before: str) -> str:
    """Return the sentence for a deleted file: its size and, for Python, what it defined; a tool that deletes a file puts this into its answer."""
    lines = len(before.splitlines())
    text = f"Deleted file {rel} ({lines} lines)"
    if not rel.endswith((".py", ".pyi")):
        return text + "."
    try:
        tree = ast.parse(before)
    except SyntaxError:
        return text + "."
    defined = [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    ]
    defined.extend(f"variable {name}" for name in sorted(module_variables(tree)))
    if not defined:
        return text + "; it defined nothing at module level."
    return f"{text}; it defined: {shown(defined)}."
