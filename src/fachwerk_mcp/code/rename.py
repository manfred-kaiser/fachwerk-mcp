# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Positions for renaming one definition (`rename_symbol` by symbol): the definition itself, its overrides and every use that the syntax assigns to it.

The assignment is the one of `find_references` (`fachwerk_mcp.code.refs`: imports, aliases, modules, `self`/`cls`/`super()`, the family of the class, local variables that shadow a
name); this module only adds *where* in the line the name stands. A use whose receiver is unknown stays out unless the name belongs to one definition in the whole
project (then it is *likely*, like in `find_references`). Standard library only.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fachwerk_mcp.code.refs import LIKELY, MAYBE, Scan

if TYPE_CHECKING:
    from collections.abc import Iterable

    from fachwerk_mcp.code.refs import RefTarget, Resolver


@dataclass(frozen=True)
class Place:
    """One spelling of the name to change: file, line (from 1), column (UTF-8 byte offset, like the syntax tree) and how sure the assignment is."""

    rel: str
    line: int
    col: int
    how: str
    note: str = ""


class PositionScan(Scan):
    """The scan of `fachwerk_mcp.code.refs` that also remembers the position of every use it counts."""

    def __init__(
        self, rel: str, tree: ast.Module, target: RefTarget, resolver: Resolver
    ) -> None:
        """Start a scan of one file for one target."""
        super().__init__(rel, tree, target, resolver)
        self.places: list[Place] = []

    def _visit(
        self,
        node: ast.AST,
        classes: tuple[str, ...],
        method_self: str,
        locals_: frozenset[str],
    ) -> None:
        """Judge one node as the base scan does and keep where the name stands when it counts."""
        before = len(self.refs)
        super()._visit(node, classes, method_self, locals_)
        for ref in self.refs[before:]:
            for line, col in node_places(node, self.target.name):
                self.places.append(Place(self.rel, line, col, ref.how, ref.note))


def node_places(node: ast.AST, name: str) -> list[tuple[int, int]]:
    """Return (line, byte column) of the spelling of `name` in a node: a name, the attribute of `a.name`, or the aliases of an import."""
    if isinstance(node, ast.Name):
        return [(node.lineno, node.col_offset)]
    if isinstance(node, ast.Attribute) and node.end_lineno is not None:
        return [(node.end_lineno, (node.end_col_offset or 0) - len(name.encode()))]
    if isinstance(node, ast.ImportFrom):
        return [(a.lineno, a.col_offset) for a in node.names if a.name == name]
    return []


def scan_places(
    rel: str, tree: ast.Module, target: RefTarget, resolver: Resolver
) -> list[Place]:
    """Return the places of the uses of the target in one file."""
    scan = PositionScan(rel, tree, target, resolver)
    scan.run()
    return scan.places


def class_node(tree: ast.Module, qual: str) -> ast.ClassDef | None:
    """Return the class with the qualified name `qual` (`Outer.Inner`), or None."""
    body: list[ast.stmt] = tree.body
    found: ast.ClassDef | None = None
    for part in qual.split("."):
        found = next(
            (n for n in body if isinstance(n, ast.ClassDef) and n.name == part), None
        )
        if found is None:
            return None
        body = found.body
    return found


def _node_places(
    rel: str, node: ast.stmt, owner: str, name: str, lines: list[str]
) -> list[Place]:
    """Return where one statement of a module or class body defines `name`."""
    found: list[Place] = []
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        if node.name == name:
            match = re.search(
                rf"\b(?:def|class)\s+({re.escape(name)})\b", lines[node.lineno - 1]
            )
            if match:
                col = len(lines[node.lineno - 1][: match.start(1)].encode())
                found.append(Place(rel, node.lineno, col, "Definition"))
        if owner:
            found.extend(
                Place(
                    rel,
                    decorator.value.lineno,
                    decorator.value.col_offset,
                    "Definition",
                )
                for decorator in node.decorator_list
                if isinstance(decorator, ast.Attribute)
                and isinstance(decorator.value, ast.Name)
                and decorator.value.id == name
            )
    elif isinstance(node, ast.Assign):
        found.extend(
            Place(rel, t.lineno, t.col_offset, "Definition")
            for t in node.targets
            if isinstance(t, ast.Name) and t.id == name
        )
    elif (
        isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == name
    ):
        found.append(
            Place(rel, node.target.lineno, node.target.col_offset, "Definition")
        )
    return found


def definition_places(
    rel: str, tree: ast.Module, owner: str, name: str, lines: list[str]
) -> list[Place]:
    """Return where `name` is defined directly in the module (`owner` empty) or in the class `owner`: functions, classes, assignments, and `@name.setter` decorators."""
    if owner:
        holder = class_node(tree, owner)
        if holder is None:
            return []
        body: list[ast.stmt] = holder.body
    else:
        body = tree.body
    found: list[Place] = []
    for node in body:
        found.extend(_node_places(rel, node, owner, name, lines))
    return found


def apply_places(
    text: str, places: Iterable[Place], old: str, new: str
) -> tuple[str, int]:
    """Return the text with `old` replaced by `new` at the places (nothing is replaced where the text at the place is not `old`) and the number of replacements."""
    lines = text.split("\n")
    count = 0
    for line, col in sorted({(p.line, p.col) for p in places}, reverse=True):
        row = lines[line - 1]
        start = len(row.encode()[:col].decode("utf-8", "ignore"))
        if row[start : start + len(old)] != old:
            continue
        lines[line - 1] = row[:start] + new + row[start + len(old) :]
        count += 1
    return "\n".join(lines), count


def split_by_sureness(
    places: Iterable[Place], *, unique: bool
) -> tuple[list[Place], list[Place]]:
    """Return (places to change, places left alone): sure ones and definitions change; a use with an unknown receiver changes only when the name belongs to one definition in the project."""
    change: list[Place] = []
    leave: list[Place] = []
    for place in places:
        if place.how == MAYBE and not unique:
            leave.append(place)
        else:
            change.append(
                place
                if place.how != MAYBE
                else Place(place.rel, place.line, place.col, LIKELY, place.note)
            )
    return change, leave


def refs_to_notes(
    places: Iterable[Place], lines_of: dict[str, list[str]], limit: int = 8
) -> list[str]:
    """Return lines `file:line  source  [receiver: x]` for places that were left alone."""
    rows = []
    for place in list(places)[:limit]:
        source = lines_of.get(place.rel, [])
        snippet = (
            source[place.line - 1].strip()[:90] if 0 < place.line <= len(source) else ""
        )
        receiver = f"  [receiver: {place.note}]" if place.note else ""
        rows.append(f"{place.rel}:{place.line}  {snippet}{receiver}")
    return rows
