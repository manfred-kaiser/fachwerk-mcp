# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""What a deleted file held, said out loud: its size and the definitions and variables it defined."""

from __future__ import annotations

import ast

#: names listed for one removal or one deleted file; the rest is counted
SHOWN_NAMES = 8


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
