# Copyright 2026 The Fachwerk authors. Released under the MIT license.
"""A tiny in-memory project for the tests of the syntax based tools: texts in, the records the engine works on out.

It builds what the toolbox normally gets from the index (the files by dotted name, the parsed trees, the symbol and class records, the family of a class), so the engine modules can be tested without the index.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Any

from fachwerk_mcp.code.refs import RefTarget, Resolver, references

if TYPE_CHECKING:
    from fachwerk_mcp.code.refs import Ref

Key = tuple[str, str]


def dotted_name(rel: str) -> str:
    """Return the dotted module name of a path: `pkg/core.py` is `pkg.core`, `pkg/__init__.py` is `pkg`."""
    parts = rel.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def add_subclasses(family: set[Key], start: Key, subs: dict[str, list[Key]]) -> None:
    """Add every direct and indirect subclass of the class `start` to `family` (`subs` maps a class name to its direct subclasses)."""
    pending = [start]
    while pending:
        _rel, qual = pending.pop()
        for child in subs.get(qual.rsplit(".", 1)[-1], []):
            if child not in family:
                family.add(child)
                pending.append(child)


class MiniProject:
    """Files by path; everything else is derived from them."""

    def __init__(self, files: dict[str, str]) -> None:
        """Parse the files and derive the module names and the records."""
        self.files = files
        self.trees = {rel: ast.parse(text) for rel, text in files.items()}
        self.modules = {dotted_name(rel): rel for rel in files}
        self.records = {rel: self._record(tree) for rel, tree in self.trees.items()}
        self.resolver = Resolver(self.modules, self.trees.get)

    @staticmethod
    def _record(tree: ast.Module) -> dict[str, Any]:
        """Return the index record of a module: its symbols and the bases of its classes."""
        symbols: list[dict[str, Any]] = []
        classes: dict[str, dict[str, list[str]]] = {}

        def collect(body: list[ast.stmt], prefix: str, *, in_class: bool) -> None:
            for node in body:
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    kind = "method" if in_class else "function"
                    symbols.append(MiniProject._symbol(node.name, prefix, kind, node))
                elif isinstance(node, ast.ClassDef):
                    symbols.append(
                        MiniProject._symbol(node.name, prefix, "class", node)
                    )
                    classes[prefix + node.name] = {
                        "b": [ast.unparse(base) for base in node.bases]
                    }
                    collect(node.body, f"{prefix}{node.name}.", in_class=True)

        collect(tree.body, "", in_class=False)
        MiniProject._variables(tree.body, "", symbols)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                MiniProject._variables(node.body, f"{node.name}.", symbols)
        return {"symbols": symbols, "classes": classes, "imps": []}

    @staticmethod
    def _variables(
        body: list[ast.stmt], prefix: str, symbols: list[dict[str, Any]]
    ) -> None:
        """Add the variables assigned directly in a module or class body."""
        for node in body:
            names: list[ast.Name] = []
            if isinstance(node, ast.Assign):
                names = [t for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target]
            symbols.extend(
                MiniProject._symbol(name.id, prefix, "variable", node) for name in names
            )

    @staticmethod
    def _symbol(name: str, prefix: str, kind: str, span: ast.stmt) -> dict[str, Any]:
        """Return the record of a definition: `span` is the statement that gives the lines."""
        return {
            "q": prefix + name,
            "n": name,
            "k": kind,
            "l": span.lineno,
            "e": span.end_lineno,
        }

    def target(self, spec: str) -> RefTarget:
        """Return the target `path.py:qualified.name`."""
        rel, _, qual = spec.partition(":")
        for symbol in self.records[rel]["symbols"]:
            if symbol["q"] == qual:
                return RefTarget(rel, qual, symbol["k"], symbol["l"], symbol["e"])
        owner = qual.rpartition(".")[0]
        for symbol in self.records[rel]["symbols"]:
            if owner and symbol["q"] == owner and symbol["k"] == "class":
                # an attribute that is only set in a method (`self.name = ...`)
                return RefTarget(rel, qual, "attribute", symbol["l"], symbol["e"])
        msg = f"no definition {spec}"
        raise LookupError(msg)

    def subclasses(self) -> dict[str, list[Key]]:
        """Return the base class name to the direct subclasses (project wide, by name)."""
        subs: dict[str, list[Key]] = {}
        for rel, record in self.records.items():
            for qual, info in record["classes"].items():
                if "." in qual:
                    continue
                for base in info["b"]:
                    name = base.split("[")[0].rsplit(".", 1)[-1]
                    subs.setdefault(name, []).append((rel, qual))
        return subs

    def base_of(self, rel: str, qual: str) -> list[Key]:
        """Return the project classes a class names as its bases (same file first, then the files it imports from, else any other)."""
        found: list[Key] = []
        for base in self.records[rel]["classes"].get(qual, {"b": []})["b"]:
            name = base.split("[")[0].rsplit(".", 1)[-1]
            candidates = [
                (r, q)
                for r, record in self.records.items()
                for q in record["classes"]
                if q == name and (r, q) != (rel, qual)
            ]
            same = [c for c in candidates if c[0] == rel]
            imported = [c for c in candidates if c[0] in self._imported_files(rel)]
            found.extend(same or imported or candidates)
        return found

    def _imported_files(self, rel: str) -> set[str]:
        """Return the project files a file imports from (`from x import y`, `import x`)."""
        found: set[str] = set()
        for node in ast.walk(self.trees[rel]):
            if isinstance(node, ast.ImportFrom) and node.module:
                found.add(self.modules.get(node.module, ""))
            elif isinstance(node, ast.Import):
                found.update(self.modules.get(alias.name, "") for alias in node.names)
        return found - {""}

    def family(self, target: RefTarget) -> set[Key]:
        """Return the owner class of a member, its project bases and all subclasses (empty for a module level definition)."""
        if not target.owner:
            return set()
        start = (target.rel, target.owner)
        family = {start}
        pending = [start]
        while pending:
            current = pending.pop()
            for base in self.base_of(*current):
                if base not in family:
                    family.add(base)
                    pending.append(base)
        add_subclasses(family, start, self.subclasses())
        return family

    def refs(self, spec: str) -> list[Ref]:
        """Return the uses of a definition in all files."""
        target = self.target(spec)
        self.resolver.family = self.family(target)
        return references(target, sorted(self.files), self.resolver)

    def uses(self, spec: str, how: str = "sure") -> set[tuple[str, int]]:
        """Return (file, line) of the uses of a definition with one judgement."""
        return {(r.rel, r.line) for r in self.refs(spec) if r.how == how}
