# Copyright 2026 Manfred Kaiser. Released under the MIT license.
"""Reference tools of the toolbox: `find_references` and `find_implementations`.

`find_references` assigns the uses of a definition through imports, `self` and the class family (`fachwerk_mcp.code.refs`) and groups them by how sure the assignment is;
a name without a single definition is searched syntactically. `find_implementations` lists subclasses, overrides and structural fits (`fachwerk_mcp.code.impl`).
"""

from __future__ import annotations

import ast
import re

from fachwerk_mcp.code.impl import render as implementation_report
from fachwerk_mcp.code.refs import (
    LIKELY,
    MAYBE,
    OVERRIDE,
    SURE,
    Ref,
    RefTarget,
    Resolver,
    references,
)
from fachwerk_mcp.code.search import source_lines
from fachwerk_mcp.code.toolbox.constants import (
    MAX_TARGETS,
    REFERENCES_MAYBE,
    REFERENCES_SHOWN,
)
from fachwerk_mcp.code.toolbox.helpers import (
    ToolError,
    clip,
    is_test_path,
    local_use_lines,
    output_limit,
)
from fachwerk_mcp.code.toolbox.surface import ToolboxSurface

#: the most uses listed when a name is searched without a definition to assign them to
BY_NAME_LIMIT = 60
#: the most definitions named in the head of the report, and in the list of an ambiguous name
HEAD_TARGETS = 4
AMBIGUOUS_SHOWN = 8
#: the longest source line shown with a use
SNIPPET_CHARS = 110

REFERENCE_TITLES = {
    SURE: "assigned",
    LIKELY: "likely, the name belongs to this definition only in the project, the receiver is not proven",
    MAYBE: "possible, receiver unknown; code_read with view=refs and precise checks more precisely",
}
REFERENCE_TAGS = {OVERRIDE: "  [override]"}


class _Parsed:
    """The files read and parsed during one call (a file that does not read or parse is remembered as None)."""

    def __init__(self, box: ToolboxSurface) -> None:
        """Remember the toolbox the files are read through."""
        self.box = box
        self.texts: dict[str, str] = {}
        self.trees: dict[str, ast.Module | None] = {}

    def parse(self, rel: str) -> ast.Module | None:
        """Return the syntax tree of a file, or None when it cannot be read or parsed."""
        if rel not in self.trees:
            try:
                self.texts[rel] = self.box.files.read(rel)
                self.trees[rel] = ast.parse(self.texts[rel])
            except (ToolError, SyntaxError, ValueError):
                self.trees[rel] = None
        return self.trees[rel]


class ReferenceTools(ToolboxSurface):
    """Reference tools: uses of a definition, subclasses and overrides."""

    def _references_by_name(self, name: str, prefix: str) -> tuple[list[str], int]:
        """List the syntactic uses of a name (names, attributes, imports) without a definition to assign them to: `(rows, candidate files)`; local variables of a function do not count."""
        rows: list[str] = []
        candidates = [
            rel
            for rel, record in sorted(self.index.files.items())
            if name in record["uses"] and rel.startswith(prefix)
        ]
        candidates.sort(key=lambda rel: ("/migrations/" in rel, "test" in rel, rel))
        for rel in candidates:
            try:
                text = self.files.read(rel)
                tree = ast.parse(text)
            except (ToolError, SyntaxError, ValueError):
                continue
            lines = text.splitlines()
            local = local_use_lines(tree, name)
            numbers = {
                node.lineno
                for node in ast.walk(tree)
                if (
                    isinstance(node, ast.Name)
                    and node.id == name
                    and node.lineno not in local
                )
                or (isinstance(node, ast.Attribute) and node.attr == name)
                or (
                    isinstance(node, ast.ImportFrom | ast.Import)
                    and any(a.name.rsplit(".", 1)[-1] == name for a in node.names)
                )
            }
            rows.extend(
                f"{rel}:{number} in {self.owner_of(rel, number)}:  {lines[number - 1].strip()[:SNIPPET_CHARS]}"
                for number in sorted(numbers)
            )
            if len(rows) >= BY_NAME_LIMIT:
                break
        return rows, len(candidates)

    def _reference_targets(self, name: str) -> list[RefTarget]:
        """Return the definitions a name stands for: one for a path (`Class.name`, `path.py:name`, `name#2`), every definition of that name for a plain name."""
        wanted = name.strip()
        if re.search(r"[./:#\[]", wanted):
            rel, sym = self.locate(wanted)
            return [RefTarget(rel, sym["q"], sym["k"], sym["l"], sym["e"])]
        return [
            RefTarget(rel, sym["q"], sym["k"], sym["l"], sym["e"])
            for rel, sym in self.index.symbols(variables=True)
            if sym["n"] == wanted
        ]

    def _family(self, target: RefTarget) -> set[tuple[str, str]]:
        """Return the classes whose members can be the target: its owner class, the project base classes and the subclasses (empty for a module level definition)."""
        if not target.owner:
            return set()
        start = (target.rel, target.owner)
        family = {start, *self._ancestors(*start)}
        _classes, subs = self.class_map()
        pending = [start]
        while pending:
            _rel, qual = pending.pop()
            for child in subs.get(qual.rsplit(".", 1)[-1], []):
                if child not in family:
                    family.add(child)
                    pending.append(child)
        return family

    def find_references(self, name: str, path: str = "", max_chars: int = 0) -> str:
        """Find the uses of a definition (name, `Class.method`, `path.py:name`), assigned to it through imports, `self` and the class family; each hit shows the surrounding definition and the line. Hits whose receiver is not proven (the index does not use declared types) are listed apart.

        `path` narrows the search to a file or folder.
        """
        limit = output_limit(max_chars)
        prefix = self.files.rel(path) if path else ""
        prefix = "" if prefix == "." else prefix
        targets = self._reference_targets(name)
        if not targets or len(targets) > MAX_TARGETS:
            return self._by_name_report(name, prefix, len(targets), limit)
        parsed = _Parsed(self)
        modules: dict[str, str] = {}
        for rel in sorted(self.index.files, key=len, reverse=True):
            for dotted in self.index.targets(rel):
                modules[dotted] = rel
        groups: dict[str, list[Ref]] = {SURE: [], LIKELY: [], MAYBE: []}
        resolver = Resolver(modules, parsed.parse)
        for target in targets:
            self._collect_references(target, prefix, resolver, groups)
        return clip(self._references_text(targets, groups, parsed), limit)

    def _references_text(
        self,
        targets: list[RefTarget],
        groups: dict[str, list[Ref]],
        parsed: _Parsed,
    ) -> str:
        """Return the report of the uses of the targets, grouped by how sure the assignment is."""
        ordered = _unique_groups(groups)
        head = "; ".join(
            f"{t.rel}:{t.first}-{t.last} {t.kind} {t.qual}"
            for t in targets[:HEAD_TARGETS]
        )
        out = [f"References to {head}{' ...' if len(targets) > HEAD_TARGETS else ''}"]
        if len(targets) > 1:
            out.append(
                f"{len(targets)} definitions have this name; Class.name or path.py:name narrows it down.",
            )
        for group, refs in ordered.items():
            if not refs:
                continue
            shown = REFERENCES_SHOWN if group == SURE else REFERENCES_MAYBE
            out.append(f"{REFERENCE_TITLES[group]} ({len(refs)}):")
            for ref in refs[:shown]:
                parsed.parse(ref.rel)
                out.append(self._reference_row(ref, parsed.texts.get(ref.rel, "")))
            if len(refs) > shown:
                out.append(f"[{len(refs) - shown} more, narrow down with path]")
        if not ordered[SURE]:
            out.insert(1, "No assigned uses.")
        return "\n".join(out)

    def _by_name_report(self, name: str, prefix: str, count: int, limit: int) -> str:
        """Return the report of a name searched without a definition to assign the uses to (`count` definitions share the name, none or too many to follow one by one)."""
        rows, candidates = self._references_by_name(name, prefix)
        if not rows:
            return f"{name} is not used in the indexed Python files."
        why = (
            f"{count} definitions have this name; searched by name, Class.name or path.py:name narrows it down."
            if count
            else "No definition in the project; searched by name."
        )
        more = (
            f"\n[stopped at {BY_NAME_LIMIT} of {candidates} candidates, narrow down with path]"
            if len(rows) >= BY_NAME_LIMIT
            else ""
        )
        return clip(why + "\n" + "\n".join(rows[:BY_NAME_LIMIT]) + more, limit)

    def _collect_references(
        self,
        target: RefTarget,
        prefix: str,
        resolver: Resolver,
        groups: dict[str, list[Ref]],
    ) -> None:
        """Add the uses of one target (and the overrides in its class family) to the groups by sureness."""
        resolver.family = self._family(target)
        defined = sum(
            1
            for _rel, sym in self.index.symbols(variables=True)
            if sym["n"] == target.name
        )
        files = [
            rel
            for rel, record in sorted(self.index.files.items())
            if (target.name in record["uses"] or rel == target.rel)
            and rel.startswith(prefix)
        ]
        for ref in references(target, files, resolver):
            how = (
                LIKELY
                if ref.how == MAYBE and target.owner and defined == 1
                else ref.how
            )
            groups[SURE if how == OVERRIDE else how].append(
                Ref(ref.rel, ref.line, how, ref.note),
            )
        for rel, qual in sorted(resolver.family - {(target.rel, target.owner)}):
            over = self._symbol(rel, f"{qual}.{target.name}")
            if over is not None and rel.startswith(prefix):
                groups[SURE].append(Ref(rel, over["l"], OVERRIDE))

    def _reference_row(self, ref: Ref, text: str) -> str:
        """Return the row of one use: `file:line in definition:  source line  [tag]`."""
        lines = source_lines(text)
        snippet = (
            lines[ref.line - 1].strip()[:SNIPPET_CHARS]
            if 0 < ref.line <= len(lines)
            else ""
        )
        tag = REFERENCE_TAGS.get(ref.how) or (
            f"  [receiver: {ref.note}]" if ref.how in {LIKELY, MAYBE} else ""
        )
        return f"{ref.rel}:{ref.line} in {self.owner_of(ref.rel, ref.line)}:  {snippet}{tag}"

    def find_implementations(self, name: str, max_chars: int = 0) -> str:
        """Find the subclasses of a class (also indirect), or for `Class.method` the overrides and the subclasses that only inherit it; for a Protocol or ABC also the classes that fit by names only (marked as such)."""
        targets = [
            t for t in self._reference_targets(name) if t.kind in ("class", "method")
        ]
        if not targets:
            return f"No class and no method named {name}. code_find searches by parts of a name."
        if len(targets) > 1:
            listing = "; ".join(
                f"{t.rel}:{t.first} {t.qual}" for t in targets[:AMBIGUOUS_SHOWN]
            )
            return f"{len(targets)} definitions have this name: {listing}. Class.name or path.py:name narrows it down."
        _classes, subs = self.class_map()
        report = implementation_report(
            targets[0],
            self.index.files,
            subs,
            self._base_classes,
        )
        return clip(report, output_limit(max_chars))


def _unique_groups(groups: dict[str, list[Ref]]) -> dict[str, list[Ref]]:
    """Return the groups without a line that an earlier (surer) group already has, each sorted: sources before tests, migrations last."""
    taken: set[tuple[str, int]] = set()
    ordered: dict[str, list[Ref]] = {}
    for group, refs in groups.items():
        unique: dict[tuple[str, int], Ref] = {}
        for ref in sorted(refs, key=lambda r: r.how != SURE):
            if (ref.rel, ref.line) not in taken:
                unique.setdefault((ref.rel, ref.line), ref)
        taken |= set(unique)
        ordered[group] = sorted(
            unique.values(),
            key=lambda r: (
                "/migrations/" in r.rel,
                is_test_path(r.rel),
                r.rel,
                r.line,
            ),
        )
    return ordered
