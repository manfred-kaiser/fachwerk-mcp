# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""Builders of the tests that work on a small project folder: writing files and the places of a definition."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from fachwerk_mcp.code.refs import Resolver
from fachwerk_mcp.code.rename import definition_places, scan_places
from fachwerk_mcp.code.toolbox.helpers import ToolError

if TYPE_CHECKING:
    from pathlib import Path

    from fachwerk_mcp.code.index import Index
    from fachwerk_mcp.code.refs import RefTarget
    from fachwerk_mcp.code.rename import Place
    from fachwerk_mcp.code.toolbox.files import FileAccess


def write_files(root: Path, files: dict[str, str]) -> None:
    """Write the files (path to text) below `root`, creating the folders."""
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def target_places(
    files: FileAccess,
    index: Index,
    target: RefTarget,
    family: set[tuple[str, str]],
) -> tuple[list[Place], bool, dict[str, str]]:
    """Return the places of a definition the way the rename module does: its definitions in the class `family` and the uses the syntax assigns to it, whether its name is defined once in the project, and the texts that were read."""
    texts: dict[str, str] = {}
    trees: dict[str, ast.Module | None] = {}

    def parse(rel: str) -> ast.Module | None:
        if rel not in trees:
            try:
                texts[rel] = files.read(rel)
                trees[rel] = ast.parse(texts[rel])
            except (ToolError, SyntaxError, ValueError):
                trees[rel] = None
        return trees[rel]

    modules = {
        dotted: rel
        for rel in sorted(index.files, key=len, reverse=True)
        for dotted in index.targets(rel)
    }
    resolver = Resolver(modules, parse)
    resolver.family = family
    name = target.name
    defined = sum(1 for _rel, sym in index.symbols(variables=True) if sym["n"] == name)
    scanned = [
        rel
        for rel, record in sorted(index.files.items())
        if name in record["uses"]
        or rel == target.rel
        or any(s["n"] == name for s in record["symbols"])
    ]
    places: list[Place] = []
    for rel in scanned:
        tree = parse(rel)
        if tree is not None:
            places.extend(scan_places(rel, tree, target, resolver))
    for rel, owner in sorted(family) or [(target.rel, "")]:
        tree = parse(rel)
        if tree is not None:
            places.extend(
                definition_places(rel, tree, owner, name, texts[rel].split("\n")),
            )
    return places, defined == 1, texts
